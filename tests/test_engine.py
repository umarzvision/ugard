# -*- coding: utf-8 -*-
"""Сквозной тест движка uGard на синтетическом видео с известным движением.

Кадры 0..29: белый квадрат на градиенте, сдвиг 8 px/кадр; кадр 12 заменён копией кадра 11 (выпавший кадр).
Кадры 30..49: другая сцена (склейка) — тёмный фон, квадрат едет вниз.
"""
import json
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import ugard_core as core  # noqa: E402

W, H, FPS = 320, 176, 25
OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)


def scene_frame(k):
    y, x = np.mgrid[0:H, 0:W]
    if k < 30:
        img = np.stack([x * 255 / W * 0.6 + 40, y * 255 / H * 0.5 + 60, np.full_like(x, 120.0)], -1)
        kk = 11 if k == 12 else k              # выпавший кадр → дубль
        x0 = 20 + 8 * kk
        img[60:100, x0:x0 + 40] = 250
    else:
        img = np.stack([np.full_like(x, 20.0), np.full_like(x, 30.0), y * 100 / H + 30], -1)
        y0 = 10 + 6 * (k - 30)
        img[y0:y0 + 30, 140:180] = [240, 200, 40]
    return img.clip(0, 255).astype(np.uint8)


def make_src(path, codec):
    frames = np.stack([scene_frame(k) for k in range(50)])
    args = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
            "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv"]
    if codec == "h264":
        args += ["-c:v", "libx264", "-crf", "4", "-pix_fmt", "yuv420p", "-g", "12", "-bf", "2"]
    else:
        args += ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le"]
    args += ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", path]
    subprocess.run(args, input=frames.tobytes(), check=True)


def read(path):
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf",
                        "scale=in_color_matrix=bt709:in_range=tv,format=rgb24", "-f", "rawvideo", "-"],
                       capture_output=True, check=True)
    return np.frombuffer(p.stdout, np.uint8).reshape(-1, H, W, 3)


def box_x(f):
    m = (f[60:100].min(axis=2) > 200).any(axis=0)
    xs = np.where(m)[0]
    return (xs.min() + xs.max()) / 2 if len(xs) else None


def box_y(f):
    m = (f[:, 140:180, 2] < 100) & (f[:, 140:180, 0] > 180)
    ys = np.where(m.any(axis=1))[0]
    return (ys.min() + ys.max()) / 2 if len(ys) else None


def run(codec, quality="fast", speed=0.25, frames=(0, 50), reversed_=False):
    src = os.path.join(OUT, f"src_{codec}.mov")
    if not os.path.exists(src):
        make_src(src, codec)
    T = core.TICKS
    f0, f1 = frames
    job = {"src": src, "out": os.path.join(OUT, f"res_{codec}_{quality}{'_rev' if reversed_ else ''}.mov"),
           "in_ticks": str(T * f0 // FPS), "out_ticks": str(T * f1 // FPS),
           "seq_frame_ticks": str(T // FPS), "clip_speed": speed, "reversed": reversed_,
           "timeline_ticks": str(int(T * (f1 - f0) / FPS / speed)),
           "quality": quality, "codec": "prores_hq", "scene_protect": True, "dedupe": True, "gpu": 0}
    logs = []
    res = core.render(job, log=logs.append)
    return res, read(res["out"]), logs


def check_forward(res, out, label):
    print(f"\n== {label}: {json.dumps(res, ensure_ascii=False)}")
    n = len(out)
    assert n == 200, n
    xs = [box_x(out[j]) for j in range(0, 120)]           # первая сцена: 30 кадров × 4
    ys = [box_y(out[j]) for j in range(120, 197)]
    ex = [20 + 2 * j + 20 for j in range(120)]
    err = [abs(a - b) for a, b in zip(xs, ex) if a is not None]
    print("сцена 1: ср. ошибка позиции %.2f px, макс %.2f px" % (np.mean(err), np.max(err)))
    # кадр 12 был дублем: дорисованные позиции 44..51 должны идти ровно
    seg = xs[44:52]
    print("вокруг выпавшего кадра:", seg)
    assert max(err) < 3.0, "квадрат должен ехать ровно по 2 px"
    # склейка: кадры 116..123 — каждый либо чистая сцена 1, либо чистая сцена 2
    for j in range(114, 126):
        f = out[j].astype(int)
        dark = f[:, :, 0].mean() < 40
        bright = f[:, :, 0].mean() > 70
        assert dark or bright, f"кадр {j} похож на смесь двух сцен (R={f[:, :, 0].mean():.1f})"
    print("склейка: смесей нет ✓")
    ey = [10 + 6 * (j / 4) + 15 for j in range(77)]
    erry = [abs(a - b) for a, b in zip(ys, ey) if a is not None]
    print("сцена 2: ср. ошибка %.2f px, макс %.2f" % (np.mean(erry), np.max(erry)))
    assert max(erry) < 3.0


def check_real_frames(src_codec, out_path):
    """Настоящие кадры результата (каждый 4-й) против исходника — сравнение в YUV 10 бит."""
    src = os.path.join(OUT, f"src_{src_codec}.mov")
    fc = ("[0]format=yuv444p10le,trim=end_frame=49,setpts=N/25/TB[a];"
          "[1]select='not(mod(n\\,4))',setpts=N/25/TB,format=yuv444p10le,trim=end_frame=49[b];[a][b]psnr=stats_file=-")
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", src, "-i", out_path, "-filter_complex", fc, "-f", "null", "-"],
                       capture_output=True, text=True)
    rows = [dict(kv.split(":") for kv in l.split()) for l in p.stdout.splitlines() if l.startswith("n:")]
    ys = {int(r["n"]) - 1: float(r["psnr_y"]) for r in rows}
    ys.pop(12, None)                      # кадр 12 — дубль, его uGard заменил честным промежуточным
    print("настоящие кадры vs исходник, PSNR Y: мин %.1f дБ, ср %.1f дБ" % (min(ys.values()), np.mean(list(ys.values()))))
    assert min(ys.values()) > 50, "настоящие кадры должны совпадать с исходником"


if __name__ == "__main__":
    res, out, logs = run("h264")
    print("\n".join(logs))
    check_forward(res, out, "H.264 8 бит")
    check_real_frames("h264", res["out"])
    res, out, logs = run("prores")
    check_forward(res, out, "ProRes 10 бит (16-битный путь)")
    check_real_frames("prores", res["out"])
    res, out, logs = run("h264", reversed_=True)
    rx = [box_x(out[j]) for j in range(80, 200)]
    fx = [20 + 2 * (119 - i) + 20 for i in range(120)]
    e = [abs(a - b) for a, b in zip(rx, fx) if a is not None]
    print("\nобратное: ср. ошибка %.2f, макс %.2f" % (np.mean(e), max(e)))
    assert max(e) < 3.0
    print("\nВСЕ ТЕСТЫ ПРОЙДЕНЫ")

# -*- coding: utf-8 -*-
"""uGard — плавное замедление: дорисовка недостающих кадров нейросетью RIFE (ncnn/Vulkan).

Конвейер (без временных картинок на диске):
    ffmpeg (декод, точное RGB по матрице исходника) → RIFE на видеокарте → ffmpeg (ProRes, те же цветовые теги)

Настоящие кадры исходника проходят без изменений (в 10-битных исходниках — в 16-битной точности).
Дорисованные кадры собираются из настоящих пикселей соседних кадров (оптический поток RIFE v4).
Защиты: склейки и вспышки внутри клипа не «размазываются», дубли кадров (провалы VFR,
повторы) заменяются честными промежуточными кадрами.
"""
from __future__ import annotations

import json
import math
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from fractions import Fraction

import numpy as np

VERSION = "1.0.0"
TICKS = 254016000000            # тики Premiere в секунде
APP_DIR = os.path.dirname(os.path.abspath(__file__))
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

QUALITY = {
    # имя: (модель, описание)
    "fast":    ("rife-v4.22-lite", "Быстро"),
    "balance": ("rife-v4.26", "Баланс"),
    "max":     ("rife-v4.25-heavy", "Максимум"),
}
CODECS = {
    # имя: (профиль prores_ks, pix_fmt, описание)
    "prores_hq":   (3, "yuv422p10le", "ProRes 422 HQ"),
    "prores_4444": (4, "yuv444p10le", "ProRes 4444"),
}

DUP_THR = 0.35          # средняя разница миниатюр (0..255), ниже — кадр-дубль
DUP_MAX_RUN = 2         # сколько дублей подряд считаем провалом; длиннее — это статичный кадр
CUT_ABS = 26.0          # разница миниатюр, выше которой может быть склейка
CUT_REL = 2.6           # во сколько раз скачок больше обычного движения
CUT_HIST = 0.42         # расстояние гистограмм яркости для склейки


class UGardError(Exception):
    pass


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------- ffmpeg
def find_tool(name: str) -> str:
    exe = name + (".exe" if os.name == "nt" else "")
    env = os.environ.get("UGARD_" + name.upper())
    cands = [env] if env else []
    cands += [os.path.join(APP_DIR, "ffmpeg", "bin", exe), os.path.join(APP_DIR, "ffmpeg", exe)]
    w = shutil.which(name)
    if w:
        cands.append(w)
    cands += ["/opt/homebrew/bin/" + name, "/usr/local/bin/" + name]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    raise UGardError(f"Не найден {name}. Переустановите uGard (установщик ставит ffmpeg сам).")


def _run(cmd: list[str]) -> str:
    p = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise UGardError(p.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["ffprobe error"])
    return p.stdout.decode("utf-8", "replace")


def _frac(s, default=None):
    try:
        if isinstance(s, (int, float)):
            return Fraction(s).limit_denominator(1001)
        n, _, d = str(s).partition("/")
        f = Fraction(int(n), int(d or 1))
        return f if f > 0 else default
    except Exception:
        return default


def _bits(pix_fmt: str, raw) -> int:
    try:
        if raw and int(raw) > 0:
            return int(raw)
    except Exception:
        pass
    m = re.search(r"p(\d\d)(le|be)?$", pix_fmt or "")
    if m:
        return int(m.group(1))
    if pix_fmt in ("p010le", "p010be", "v210", "y210le"):
        return 10
    if (pix_fmt or "").startswith(("rgb48", "rgba64", "bgr48", "gray16")):
        return 16
    return 8


MATRIX = {"bt709": "bt709", "smpte170m": "bt601", "bt470bg": "bt601", "bt2020nc": "bt2020",
          "bt2020c": "bt2020", "smpte240m": "smpte240m", "fcc": "fcc"}


def probe(path: str) -> dict:
    if not os.path.isfile(path):
        raise UGardError(f"Файл исходника не найден: {path}")
    out = _run([find_tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries",
                "stream=codec_name,width,height,pix_fmt,r_frame_rate,avg_frame_rate,nb_frames,duration,"
                "bits_per_raw_sample,color_space,color_range,color_primaries,color_transfer,field_order,start_time"
                ":stream_side_data=rotation:format=duration,start_time", "-of", "json", path])
    j = json.loads(out)
    if not j.get("streams"):
        raise UGardError("В файле нет видео")
    s, f = j["streams"][0], j.get("format", {})
    r = _frac(s.get("r_frame_rate"))
    a = _frac(s.get("avg_frame_rate"))
    fps = r if r and r <= 240 else a
    if not fps:
        raise UGardError("Не удалось определить частоту кадров исходника")
    rot = 0
    for sd in s.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"]) % 360
    w, h = int(s["width"]), int(s["height"])
    if rot in (90, 270):
        w, h = h, w
    dur = float(s.get("duration") or f.get("duration") or 0)
    nb = int(s["nb_frames"]) if str(s.get("nb_frames", "")).isdigit() else int(round(dur * fps))
    cs = s.get("color_space") or ""
    matrix = MATRIX.get(cs) or ("bt709" if h >= 720 or w >= 1280 else "bt601")
    vfr = bool(a and r and abs(float(a) - float(r)) / float(r) > 0.002)
    return {
        "path": path, "codec": s.get("codec_name", ""), "width": w, "height": h,
        "fps": [fps.numerator, fps.denominator], "fps_float": round(float(fps), 4),
        "vfr": vfr, "nb_frames": nb, "duration": dur,
        "start_time": float(s.get("start_time") or f.get("start_time") or 0),
        "pix_fmt": s.get("pix_fmt", ""), "bits": _bits(s.get("pix_fmt", ""), s.get("bits_per_raw_sample")),
        "matrix": matrix, "range": "pc" if s.get("color_range") == "pc" or (s.get("pix_fmt", "").startswith("yuvj")) else "tv",
        "color_space": cs or {"bt709": "bt709", "bt601": "smpte170m", "bt2020": "bt2020nc"}.get(matrix, "bt709"),
        "color_primaries": s.get("color_primaries") or ("bt709" if matrix == "bt709" else ""),
        "color_transfer": s.get("color_transfer") or ("bt709" if matrix == "bt709" else ""),
        "interlaced": (s.get("field_order") or "progressive") not in ("progressive", "unknown"),
        "rotation": rot,
    }


# --------------------------------------------------------------------------- GPU
def list_gpus() -> list[dict]:
    """Имена видеокарт Vulkan. ncnn печатает их в stderr при первом обращении — запускаем в отдельном процессе."""
    code = ("import rife_ncnn_vulkan_python.rife_ncnn_vulkan_wrapper as w, sys;"
            "sys.stdout.write(str(w.get_gpu_count()))")
    try:
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=60, creationflags=NO_WINDOW)
    except Exception as e:
        return [{"id": -1, "name": f"Процессор (Vulkan недоступен: {e})"}]
    names = {}
    for line in p.stderr.decode("utf-8", "replace").splitlines():
        m = re.match(r"^\[(\d+) (.+?)\]\s+queueC", line)
        if m:
            names[int(m.group(1))] = m.group(2)
    try:
        n = int(p.stdout.decode().strip() or 0)
    except ValueError:
        n = 0
    gpus = [{"id": i, "name": names.get(i, f"Видеокарта {i + 1}")} for i in range(n)]
    gpus.sort(key=lambda g: ("llvmpipe" in g["name"].lower() or "swiftshader" in g["name"].lower()))
    return gpus


def best_gpu(gpus: list[dict]) -> int:
    """Дискретная видеокарта важнее встроенной."""
    if not gpus:
        return -1
    def score(g):
        n = g["name"].lower()
        if "llvmpipe" in n or "swiftshader" in n:
            return 0
        if any(k in n for k in ("nvidia", "geforce", "rtx", "quadro", "radeon rx", "radeon pro", "arc ", "apple")):
            return 3
        if "intel" in n or "uhd" in n or "iris" in n or "vega" in n or "radeon(tm) graphics" in n:
            return 1
        return 2
    return max(gpus, key=score)["id"]


# --------------------------------------------------------------------------- время
def plan_positions(job: dict, info: dict) -> dict:
    """Позиции кадров исходника (в кадрах, дробные) для каждого выходного кадра.

    Всё считается в тиках Premiere (254016000000 в секунде) — без накопления ошибок.
      fps_i   — частота, с которой Premiere интерпретирует файл (Interpret Footage), иначе родная
      speed   — скорость клипа (0.25 = 25%)
      шаг     — сколько кадров исходника приходится на кадр секвенции = speed · fps_i / fps_seq
    """
    native = Fraction(*info["fps"])
    fps_i = _frac(job.get("interp_fps") or 0) or native
    if abs(float(fps_i) - float(native)) / float(native) < 0.0005:
        fps_i = native
    seq_fps = Fraction(TICKS, int(job["seq_frame_ticks"]))
    t_in = Fraction(int(job["in_ticks"]), TICKS)
    t_out = Fraction(int(job["out_ticks"]), TICKS)
    span = t_out - t_in                               # секунды исходника (в интерпретации)
    if span <= 0:
        raise UGardError("У клипа нулевая длина")
    clip_speed = Fraction(abs(float(job.get("clip_speed") or 1))).limit_denominator(100000)
    target = job.get("target_speed")
    speed = Fraction(abs(float(target))).limit_denominator(100000) if target else clip_speed
    if speed <= 0:
        raise UGardError("Скорость должна быть больше нуля")
    if target or not job.get("timeline_ticks"):
        count = int(round(span / speed * seq_fps))
    else:
        count = int(round(Fraction(int(job["timeline_ticks"]), TICKS) * seq_fps))
    count = max(1, count)
    step = speed * fps_i / seq_fps
    x0 = t_in * fps_i
    last = max(0, info["nb_frames"] - 1)
    pos = []
    for j in range(count):
        k = (count - 1 - j) if job.get("reversed") else j
        x = x0 + k * step
        xf = float(x)
        if abs(xf - round(xf)) < 1e-4:
            xf = float(round(xf))
        pos.append(min(max(xf, 0.0), float(last)))
    return {"positions": pos, "count": count, "step": float(step), "seq_fps": seq_fps,
            "speed": float(speed), "fps_i": float(fps_i)}


# --------------------------------------------------------------------------- декодер / кодер
class Decoder:
    """Читает кадры [k0 … k0+n) исходника в RGB (8 или 16 бит) в отдельном потоке."""

    def __init__(self, info: dict, k0: int, n: int, deep: bool):
        self.info, self.k0, self.deep = info, k0, deep
        self.w, self.h = info["width"], info["height"]
        self.bpp = 6 if deep else 3
        self.size = self.w * self.h * self.bpp
        fps = Fraction(*info["fps"])
        ss = max(0.0, (k0 - 0.5) / float(fps)) if k0 > 0 else 0.0
        vf = []
        if info.get("interlaced"):
            vf.append("bwdif=mode=send_frame:deint=interlaced")
        if info.get("vfr"):
            vf.append(f"fps={fps.numerator}/{fps.denominator}")
        vf.append(f"scale=in_color_matrix={info['matrix']}:in_range={info['range']}"
                  f":flags=accurate_rnd+full_chroma_int+full_chroma_inp")
        vf.append("format=" + ("rgb48le" if deep else "rgb24"))
        cmd = [find_tool("ffmpeg"), "-nostdin", "-v", "error", "-ss", f"{ss:.6f}", "-i", info["path"],
               "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", ",".join(vf), "-frames:v", str(n),
               "-f", "rawvideo", "-"]
        self.p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW,
                                  bufsize=self.size * 2)
        self.q: queue.Queue = queue.Queue(maxsize=6)
        self.err = b""
        threading.Thread(target=self._errs, daemon=True).start()
        threading.Thread(target=self._read, daemon=True).start()

    def _errs(self):
        self.err = self.p.stderr.read()

    def _read(self):
        dt = np.uint16 if self.deep else np.uint8
        try:
            while True:
                buf = self.p.stdout.read(self.size)
                if not buf or len(buf) < self.size:
                    break
                self.q.put(np.frombuffer(buf, dtype=dt).reshape(self.h, self.w, 3))
        finally:
            self.q.put(None)

    def next(self):
        return self.q.get()

    def close(self):
        try:
            self.p.kill()
        except Exception:
            pass


class Encoder:
    def __init__(self, path: str, info: dict, w: int, h: int, fps: Fraction, deep: bool, codec: str):
        prof, pix, _ = CODECS.get(codec, CODECS["prores_hq"])
        vf = [f"scale=out_color_matrix={info['matrix']}:out_range=tv:flags=accurate_rnd+full_chroma_int",
              f"format={pix}"]
        if w % 2 or h % 2:
            vf.insert(0, "pad=ceil(iw/2)*2:ceil(ih/2)*2")
        tags = ["-color_range", "tv", "-colorspace", info["color_space"] or "bt709"]
        if info.get("color_primaries"):
            tags += ["-color_primaries", info["color_primaries"]]
        if info.get("color_transfer"):
            tags += ["-color_trc", info["color_transfer"]]
        cmd = [find_tool("ffmpeg"), "-nostdin", "-v", "error", "-y",
               "-f", "rawvideo", "-pix_fmt", "rgb48le" if deep else "rgb24", "-s", f"{w}x{h}",
               "-r", f"{fps.numerator}/{fps.denominator}", "-i", "-",
               "-vf", ",".join(vf), "-c:v", "prores_ks", "-profile:v", str(prof), "-vendor", "apl0",
               *tags, "-movflags", "+write_colr", "-metadata", f"encoder=uGard {VERSION}",
               "-f", "mov", path]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        self.q: queue.Queue = queue.Queue(maxsize=8)
        self.err = b""
        self.failed = None
        threading.Thread(target=self._errs, daemon=True).start()
        self.t = threading.Thread(target=self._write, daemon=True)
        self.t.start()

    def _errs(self):
        self.err = self.p.stderr.read()

    def _write(self):
        while True:
            fr = self.q.get()
            if fr is None:
                break
            if self.failed:
                continue
            try:
                self.p.stdin.write(np.ascontiguousarray(fr).tobytes())
            except Exception as e:
                self.failed = e
        try:
            self.p.stdin.close()
        except Exception:
            pass

    def put(self, fr):
        if self.failed:
            raise UGardError("Кодировщик остановился: " + self.err.decode("utf-8", "replace")[-300:])
        self.q.put(fr)

    def finish(self):
        self.q.put(None)
        self.t.join()
        rc = self.p.wait()
        if rc != 0 or self.failed:
            raise UGardError("Ошибка записи файла: " + self.err.decode("utf-8", "replace").strip()[-400:])

    def abort(self):
        try:
            self.p.kill()
        except Exception:
            pass


# --------------------------------------------------------------------------- анализ кадров
def thumb(fr: np.ndarray) -> np.ndarray:
    """Миниатюра ~160 px по ширине (усреднение блоков, шкала 0..255)."""
    h, w = fr.shape[:2]
    s = max(1, w // 160)
    hh, ww = (h // s) * s, (w // s) * s
    t = fr[:hh, :ww].reshape(hh // s, s, ww // s, s, 3).mean(axis=(1, 3), dtype=np.float32)
    if fr.dtype == np.uint16:
        t /= 257.0
    return t


def tdiff(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a - b).mean())


def hist_dist(a: np.ndarray, b: np.ndarray) -> float:
    la, lb = a.mean(axis=2), b.mean(axis=2)
    ha = np.histogram(la, bins=32, range=(0, 256))[0].astype(np.float32)
    hb = np.histogram(lb, bins=32, range=(0, 256))[0].astype(np.float32)
    return float(np.abs(ha / ha.sum() - hb / hb.sum()).sum() / 2)


class Store:
    """Кадры исходника по индексам + признаки «дубль» и «склейка». Кадры читаются лениво."""

    def __init__(self, dec: Decoder, k0: int):
        self.dec, self.k0 = dec, k0
        self.fr: dict[int, np.ndarray] = {}
        self.th: dict[int, np.ndarray] = {}
        self.d: dict[int, float] = {}       # разница кадра k с k-1
        self.next_k = k0
        self.eof = False
        self.last = k0 - 1

    def load(self, k: int) -> bool:
        while not self.eof and self.next_k <= k:
            f = self.dec.next()
            if f is None:
                self.eof = True
                break
            kk = self.next_k
            self.fr[kk] = f
            self.th[kk] = thumb(f)
            if kk - 1 in self.th:
                self.d[kk] = tdiff(self.th[kk], self.th[kk - 1])
            self.last = kk
            self.next_k += 1
        return k <= self.last

    def get(self, k: int) -> np.ndarray:
        k = max(self.k0, k)
        if not self.load(k):
            k = self.last
        if k < self.k0:
            raise UGardError("Не удалось прочитать кадры исходника")
        return self.fr[k]

    def drop_before(self, k: int):
        for kk in [x for x in self.fr if x < k]:
            del self.fr[kk]
        for kk in [x for x in self.th if x < k - 8]:
            del self.th[kk]
            self.d.pop(kk, None)

    # --- дубли
    def _cand(self, k: int) -> bool:
        return k in self.d and self.d[k] < DUP_THR

    def is_dup(self, k: int) -> bool:
        """Кадр k — повтор предыдущего, а не статичная сцена (серия дублей короче DUP_MAX_RUN+1)."""
        self.load(k + DUP_MAX_RUN + 1)
        if not self._cand(k):
            return False
        a = k
        while a - 1 >= self.k0 and self._cand(a - 1) and k - a < DUP_MAX_RUN + 1:
            a -= 1
        b = k
        while self._cand(b + 1) and b - k < DUP_MAX_RUN + 1:
            b += 1
        if b + 1 > self.last:        # конец материала — не знаем, что дальше
            return False
        return (b - a + 1) <= DUP_MAX_RUN

    # --- склейки
    def is_cut(self, a: int, b: int) -> bool:
        self.load(b + 1)
        ta, tb = self.th.get(a), self.th.get(b)
        if ta is None or tb is None:
            return False
        d = tdiff(ta, tb) / max(1, b - a)
        if d < CUT_ABS * 0.6:
            return False
        around = [self.d[k] for k in (a - 1, a, b + 1, b + 2) if k in self.d and k != b]
        around = [x for x in around if x is not None]
        base = max(np.median(around) if around else 0.0, 3.0)
        hd = hist_dist(ta, tb)
        if d > CUT_ABS and d > CUT_REL * base:
            return True
        return hd > CUT_HIST and d > CUT_ABS * 0.6 and d > 1.8 * base


# --------------------------------------------------------------------------- RIFE
class Interp:
    def __init__(self, quality: str, gpu: int, uhd: bool, log):
        from rife_ncnn_vulkan_python import Rife   # импорт здесь: вывод ncnn не мешает --probe
        model = QUALITY.get(quality, QUALITY["balance"])[0]
        mdir = os.path.join(APP_DIR, "models", model)
        if not os.path.isdir(mdir):
            raise UGardError(f"Нет модели {model}. Переустановите uGard.")
        self.gpu = gpu
        try:
            self.r = Rife(gpuid=gpu, model=mdir, uhd_mode=uhd, num_threads=1 if gpu >= 0 else max(1, (os.cpu_count() or 2) - 1))
        except Exception as e:
            if gpu < 0:
                raise
            log(f"⚠ Видеокарта не запустилась ({e}) — считаю на процессоре, будет медленно")
            self.gpu = -1
            self.r = Rife(gpuid=-1, model=mdir, uhd_mode=uhd, num_threads=max(1, (os.cpu_count() or 2) - 1))
        self.cache_key = None

    def __call__(self, a8: np.ndarray, b8: np.ndarray, t: float) -> np.ndarray:
        out = self.r.process_cv2(np.ascontiguousarray(a8), np.ascontiguousarray(b8), float(t))
        return out.copy()


def to8(f: np.ndarray) -> np.ndarray:
    if f.dtype == np.uint8:
        return f
    return ((f.astype(np.uint32) * 255 + 32767) // 65535).astype(np.uint8)


def lift16(g8: np.ndarray, a16: np.ndarray, b16: np.ndarray, a8: np.ndarray, b8: np.ndarray, t: float) -> np.ndarray:
    """Дорисованный кадр (8 бит) → 16 бит. Младшие биты берутся из соседних настоящих кадров,
    чтобы плавные градиенты 10-битного исходника не «полосили» на дорисованных кадрах."""
    ra = a16.astype(np.int32) - a8.astype(np.int32) * 257
    rb = b16.astype(np.int32) - b8.astype(np.int32) * 257
    res = ((1.0 - t) * ra + t * rb).astype(np.int32)
    return np.clip(g8.astype(np.int32) * 257 + res, 0, 65535).astype(np.uint16)


# --------------------------------------------------------------------------- рендер
def render(job: dict, progress=None, log=None, cancel_file: str | None = None) -> dict:
    """job: src, out, in_ticks, out_ticks, seq_frame_ticks, clip_speed, target_speed?, timeline_ticks?,
    reversed?, interp_fps?, quality, codec, scene_protect, dedupe, fast_motion, gpu (None = авто)"""
    log = log or (lambda m: None)
    progress = progress or (lambda d: None)
    t_start = time.time()
    info = probe(job["src"])
    plan = plan_positions(job, info)
    pos = plan["positions"]
    n_out = len(pos)
    deep = info["bits"] > 8
    w, h = info["width"], info["height"]
    seq_fps = plan["seq_fps"]
    scene = job.get("scene_protect", True)
    dedupe = job.get("dedupe", True)
    uhd = bool(job.get("fast_motion")) or max(w, h) > 2600

    need_ai = any(p != int(p) for p in pos) or dedupe
    log(f"Исходник: {w}×{h}, {info['fps_float']:g} к/с, {info['bits']} бит, {info['codec']}"
        + (" (переменная частота)" if info["vfr"] else ""))
    log(f"Скорость {plan['speed'] * 100:g}% → {n_out} кадров при {float(seq_fps):g} к/с, шаг {plan['step']:.4f} кадра")

    out = job["out"]
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    tmp = out + ".part.mov"
    enc = Encoder(tmp, info, w, h, seq_fps, deep, job.get("codec", "prores_hq"))
    interp = None
    stats = {"real": 0, "ai": 0, "cut": 0, "dup": 0}
    dups_seen: set[int] = set()

    def get_interp():
        nonlocal interp
        if interp is None:
            g = job.get("gpu")
            if g is None or g == "auto":
                g = best_gpu(list_gpus())
            interp = Interp(job.get("quality", "balance"), int(g), uhd, log)
            log("Нейросеть: " + QUALITY.get(job.get("quality", "balance"), QUALITY["balance"])[1]
                + (" · на видеокарте" if interp.gpu >= 0 else " · на процессоре"))
        return interp

    # Обратное воспроизведение: позиции убывают → обрабатываем кусками, каждый кусок читаем заново.
    if job.get("reversed"):
        frame_mb = w * h * (6 if deep else 3) / 1e6
        chunk = int(max(8, min(120, 900 / max(frame_mb, 1))))
        chunks = [(j, min(n_out, j + chunk)) for j in range(0, n_out, chunk)]
    else:
        chunks = [(0, n_out)]

    done = 0
    last_p = 0.0
    try:
        for (j0, j1) in chunks:
            part = pos[j0:j1]
            lo, hi = min(part), max(part)
            k0 = max(0, int(math.floor(lo)) - (DUP_MAX_RUN + 2))
            k1 = min(info["nb_frames"] + 2, int(math.ceil(hi)) + DUP_MAX_RUN + 3)
            dec = Decoder(info, k0, max(1, k1 - k0 + 1), deep)
            st = Store(dec, k0)
            order = sorted(range(j0, j1), key=lambda j: pos[j])
            frames_out: dict[int, np.ndarray] = {}
            pending = j0                # следующий кадр для записи по порядку
            try:
                for j in order:
                    if cancel_file and os.path.exists(cancel_file):
                        raise Cancelled()
                    x = pos[j]
                    fl = int(math.floor(x))
                    st.load(fl + 1)
                    if fl > st.last:
                        fl = st.last
                        x = float(fl)

                    def unique(k):
                        return not (dedupe and st.is_dup(k))

                    a = fl
                    while a > st.k0 and not unique(a):
                        a -= 1
                    if a != fl or (x == fl and not unique(fl)):
                        dups_seen.add(fl)
                    if x == a and unique(a):
                        frame = st.get(a)
                        stats["real"] += 1
                    else:
                        b = a + 1
                        while b <= st.last and not unique(b):
                            b += 1
                        st.load(b)
                        if b > st.last:
                            frame = st.get(a)
                            stats["real"] += 1
                        else:
                            t = (x - a) / (b - a)
                            if t <= 1e-4:
                                frame = st.get(a); stats["real"] += 1
                            elif t >= 1 - 1e-4:
                                frame = st.get(b); stats["real"] += 1
                            elif scene and st.is_cut(a, b):
                                frame = st.get(a if t < 0.5 else b)
                                stats["cut"] += 1
                            else:
                                fa, fb = st.get(a), st.get(b)
                                a8, b8 = to8(fa), to8(fb)
                                g8 = get_interp()(a8, b8, t)
                                frame = lift16(g8, fa, fb, a8, b8, t) if deep else g8
                                stats["ai"] += 1
                    frames_out[j] = frame
                    st.drop_before(int(math.floor(x)) - (DUP_MAX_RUN + 2))
                    while pending in frames_out:
                        enc.put(frames_out.pop(pending))
                        pending += 1
                        done += 1
                    now = time.time()
                    if now - last_p > 0.25 or done == n_out:
                        last_p = now
                        el = now - t_start
                        rate = done / el if el > 0 else 0
                        progress({"done": done, "total": n_out, "fps": round(rate, 2),
                                  "eta": round((n_out - done) / rate) if rate > 0 else None,
                                  "real": stats["real"], "ai": stats["ai"]})
                while pending < j1:
                    if pending in frames_out:
                        enc.put(frames_out.pop(pending))
                    pending += 1
                    done += 1
            finally:
                dec.close()
        enc.finish()
    except BaseException:
        enc.abort()
        time.sleep(0.2)
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    if os.path.exists(out):
        os.remove(out)
    os.replace(tmp, out)
    stats["dup"] = len(dups_seen)
    el = time.time() - t_start
    progress({"done": n_out, "total": n_out, "fps": round(n_out / el, 2) if el else 0, "eta": 0,
              "real": stats["real"], "ai": stats["ai"]})
    return {"out": out, "frames": n_out, "seconds": round(el, 1), "width": w, "height": h,
            "fps": float(seq_fps), "duration": round(n_out / float(seq_fps), 3),
            "speed": plan["speed"], **stats, "need_ai": need_ai,
            "gpu": None if interp is None else interp.gpu}

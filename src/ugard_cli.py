# -*- coding: utf-8 -*-
"""uGard — командная строка для панели Premiere.

    python ugard_cli.py --probe FILE           → JSON со свойствами исходника
    python ugard_cli.py --gpus                 → JSON со списком видеокарт
    python ugard_cli.py --render JOB.json      → строки @@P {прогресс}, @@LOG текст, @@RESULT {…} / @@ERROR текст
    python ugard_cli.py --check                → проверка установки
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback

try:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
except Exception:
    pass

import ugard_core as core


def emit(tag: str, payload) -> None:
    s = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    sys.stdout.write(f"@@{tag} {s}\n")
    sys.stdout.flush()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe")
    ap.add_argument("--gpus", action="store_true")
    ap.add_argument("--render")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--version", action="store_true")
    a = ap.parse_args()
    try:
        if a.version:
            print(core.VERSION)
        elif a.probe:
            print(json.dumps(core.probe(a.probe), ensure_ascii=False))
        elif a.gpus:
            g = core.list_gpus()
            print(json.dumps({"gpus": g, "best": core.best_gpu(g)}, ensure_ascii=False))
        elif a.check:
            res = {"version": core.VERSION, "python": sys.version.split()[0]}
            res["ffmpeg"] = core.find_tool("ffmpeg")
            res["models"] = {q: os.path.isdir(os.path.join(core.APP_DIR, "models", m)) for q, (m, _) in core.QUALITY.items()}
            try:
                import rife_ncnn_vulkan_python  # noqa: F401
                res["rife"] = True
            except Exception as e:
                res["rife"] = f"нет: {e}"
            res["gpus"] = core.list_gpus()
            print(json.dumps(res, ensure_ascii=False))
        elif a.render:
            with open(a.render, encoding="utf-8") as f:
                job = json.load(f)
            res = core.render(job, progress=lambda d: emit("P", d), log=lambda m: emit("LOG", m),
                              cancel_file=job.get("cancel_file"))
            emit("RESULT", res)
        else:
            ap.print_help()
        return 0
    except core.Cancelled:
        emit("ERROR", "Отменено")
        return 0
    except core.UGardError as e:
        emit("ERROR", str(e))
        return 0
    except Exception as e:
        traceback.print_exc()
        emit("ERROR", f"{type(e).__name__}: {e}")
        return 0


if __name__ == "__main__":
    sys.exit(main())

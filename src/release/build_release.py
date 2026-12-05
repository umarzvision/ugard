# -*- coding: utf-8 -*-
"""Сборка релиза uGard.

    python3 release/build_release.py [--base https://umarzvision.github.io/ugard] [--notes "что нового"]

Делает в папке dist/ (её содержимое кладётся в папку ugard/ сайта umarzvision.github.io):
    latest.json                         ← его читает кнопка «Проверить обновления»
    uGard_Setup.exe                   ← установщик последней версии (постоянная ссылка)
    releases/uGard_Setup_<v>.exe
    releases/uGard_update_<v>.zip     ← архив для обновления изнутри панели
Версия берётся из version.json и прописывается в ugard_core.py и manifest.xml.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PANEL = os.path.join(ROOT, "premiere_panel", "com.asiaplus.ugard")
SKIP_DIRS = {"__pycache__", "release", "output", ".git"}
SKIP_FILES = {"install_state.json", "update_local.json"}


def sync_version(v: str) -> None:
    p = os.path.join(ROOT, "ugard_core.py")
    s = open(p, encoding="utf-8").read()
    s = re.sub(r'^VERSION = "[^"]*"', f'VERSION = "{v}"', s, count=1, flags=re.M)
    open(p, "w", encoding="utf-8").write(s)
    p = os.path.join(PANEL, "CSXS", "manifest.xml")
    s = open(p, encoding="utf-8").read()
    s = re.sub(r'ExtensionBundleVersion="[^"]*"', f'ExtensionBundleVersion="{v}"', s)
    s = re.sub(r'(<Extension Id="com\.asiaplus\.ugard\.panel" Version=")[^"]*"', rf'\g<1>{v}"', s)
    open(p, "w", encoding="utf-8").write(s)


def stage(dst: str) -> None:
    if os.path.exists(dst):
        shutil.rmtree(dst)
    for base, dirs, files in os.walk(ROOT):
        rel = os.path.relpath(base, ROOT)
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not (rel == "." and d in ("dist", "build"))]
        # ffmpeg-бинарники не возим: установщик ставит свои
        if rel.startswith("ffmpeg"):
            continue
        for f in files:
            if f in SKIP_FILES or f.endswith(".pyc"):
                continue
            out = os.path.join(dst, rel, f)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copy2(os.path.join(base, f), out)


def make_zip(app_dir: str, zip_path: str) -> None:
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for base, _, files in os.walk(app_dir):
            for f in files:
                full = os.path.join(base, f)
                rel = os.path.relpath(full, app_dir).replace(os.sep, "/")
                if rel.startswith("models/"):      # модели только в установщике — обновления лёгкие
                    continue
                z.write(full, "app/" + rel)
                if rel.startswith("premiere_panel/com.asiaplus.ugard/"):
                    z.write(full, "panel/" + rel[len("premiere_panel/"):])


MAC_README = """uGard — установка на Mac (нужен Mac на Apple Silicon: M1 и новее)

1. Дважды щёлкните «uGard Installer».
2. Если macOS пишет «не удалось проверить разработчика»: Системные настройки → Конфиденциальность и безопасность →
   внизу «uGard Installer» → «Всё равно открыть». Это нужно один раз.
3. Нажмите «Установить» и дождитесь окна «uGard установлен» (3–10 минут).
4. Откройте Premiere Pro → Окно → Расширения → uGard.

Дальше uGard обновляется сам: кнопка «Обновления» внизу панели.
Журнал установки: ~/Library/Logs/uGard-install.log
"""


def make_dmg(stage_dir: str, v: str, out: str) -> None:
    from PIL import Image
    root = os.path.join(os.path.dirname(stage_dir), "dmg")
    if os.path.exists(root):
        shutil.rmtree(root)
    app = os.path.join(root, "uGard Installer.app", "Contents")
    os.makedirs(os.path.join(app, "MacOS"))
    os.makedirs(os.path.join(app, "Resources"))
    shutil.copy2(os.path.join(ROOT, "installer", "mac", "install.sh"), os.path.join(app, "MacOS", "install"))
    shutil.copytree(stage_dir, os.path.join(app, "Resources", "uGard"))
    ico = Image.open(os.path.join(ROOT, "installer", "ugard.ico"))
    ico.size = max(ico.ico.sizes())
    ico.load()
    ico.convert("RGBA").resize((512, 512), Image.LANCZOS).save(os.path.join(app, "Resources", "ugard.icns"))
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
 <key>CFBundleName</key><string>uGard Installer</string>
 <key>CFBundleDisplayName</key><string>uGard Installer</string>
 <key>CFBundleIdentifier</key><string>com.asiaplus.ugard.installer</string>
 <key>CFBundleVersion</key><string>{v}</string>
 <key>CFBundleShortVersionString</key><string>{v}</string>
 <key>CFBundleExecutable</key><string>install</string>
 <key>CFBundleIconFile</key><string>ugard</string>
 <key>CFBundlePackageType</key><string>APPL</string>
 <key>LSMinimumSystemVersion</key><string>11.0</string>
 <key>NSAppleEventsUsageDescription</key><string>uGard показывает окна установки.</string>
</dict></plist>
"""
    open(os.path.join(app, "Info.plist"), "w", encoding="utf-8").write(plist)
    open(os.path.join(root, "Как установить.txt"), "w", encoding="utf-8").write(MAC_README)
    for base, dirs, files in os.walk(root):
        for d in dirs:
            os.chmod(os.path.join(base, d), 0o755)
        for f in files:
            fp = os.path.join(base, f)
            os.chmod(fp, 0o755 if (f in ("install",) or f.endswith((".command", ".sh"))) else 0o644)
    subprocess.run(["genisoimage", "-quiet", "-V", "uGard", "-R", "-J", "-joliet-long", "-input-charset", "utf-8",
                    "-o", out, root], check=True)


def sha256(p: str) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="https://umarzvision.github.io/ugard", help="адрес папки с релизами")
    ap.add_argument("--notes", default="")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(ROOT), "dist"))
    ap.add_argument("--no-exe", action="store_true")
    a = ap.parse_args()
    a.out = os.path.abspath(a.out)

    v = json.load(open(os.path.join(ROOT, "version.json"), encoding="utf-8"))["version"]
    raw = a.base.rstrip("/")
    # куда смотрит кнопка «Проверить обновления»
    json.dump({"manifest": raw + "/latest.json"}, open(os.path.join(ROOT, "update.json"), "w", encoding="utf-8"))
    sync_version(v)

    build = os.path.join(os.path.expanduser("~"), ".ugard_build", "stage")
    stage(build)
    rel_dir = os.path.join(a.out, "releases")
    os.makedirs(rel_dir, exist_ok=True)

    zp = os.path.join(rel_dir, f"uGard_update_{v}.zip")
    make_zip(build, zp)
    print("update:", zp, os.path.getsize(zp) // 1024, "KB")

    exe = os.path.join(rel_dir, f"uGard_Setup_{v}.exe")
    if not a.no_exe:
        subprocess.run(["makensis", "-V2", f"-DVERSION={v}", f"-DSTAGE={build}", f"-DOUTFILE={exe}",
                        os.path.join(ROOT, "installer", "ugard.nsi")], check=True)
        shutil.copy2(exe, os.path.join(a.out, "uGard_Setup.exe"))
        print("setup:", exe, os.path.getsize(exe) // 1024, "KB")

    dmg = os.path.join(rel_dir, f"uGard_{v}.dmg")
    make_dmg(build, v, dmg)
    shutil.copy2(dmg, os.path.join(a.out, "uGard.dmg"))
    print("dmg:", dmg, os.path.getsize(dmg) // 1024, "KB")

    latest = {
        "version": v,
        "url": f"{raw}/releases/uGard_update_{v}.zip",
        "sha256": sha256(zp),
        "setup": f"{raw}/uGard_Setup.exe",
        "dmg": f"{raw}/uGard.dmg",
        "notes": a.notes,
    }
    json.dump(latest, open(os.path.join(a.out, "latest.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("latest.json:", latest["version"], latest["sha256"][:12])


if __name__ == "__main__":
    main()

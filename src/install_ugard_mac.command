#!/bin/bash
# uGard — установка на Mac. Запуск: двойной щелчок или в Терминале:  bash install_ugard_mac.command
cd "$(dirname "$0")" || exit 1
echo "=== uGard — установка (Mac) ==="
xattr -dr com.apple.quarantine . 2>/dev/null   # снять «скачано из интернета»
chmod +x ./*.command 2>/dev/null

pause() { [ -n "$UGARD_NONINTERACTIVE" ] || read -r -p "$1"; }

# 1. Python: 3.12 (у движка RIFE готовые сборки для 3.12)
okpy() { "$1" -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3,12) else 1)' >/dev/null 2>&1; }
PY=""
for c in "$UGARD_PY" python3.12 /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12 \
         /Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12 ; do
  [ -z "$c" ] && continue
  if command -v "$c" >/dev/null 2>&1 && okpy "$(command -v "$c")"; then PY="$(command -v "$c")"; break; fi
done
[ -z "$PY" ] && { echo "[!] Python 3.12 не найден. Установите: brew install python@3.12 или с python.org"; pause "Enter…"; exit 1; }
echo "Python: $PY ($("$PY" --version))"

# 2. Библиотеки и нейросеть (у Homebrew-Python бывает защита PEP 668 — обходим для своих пакетов)
pipi() { "$PY" -m pip install -q "$@" 2>/dev/null || "$PY" -m pip install -q --break-system-packages "$@"; }
echo "Ставлю numpy, OpenCV и RIFE (ncnn-vulkan)…"
pipi -r requirements.txt || { echo "[!] Не удалось поставить библиотеки"; pause "Enter…"; exit 1; }
"$PY" -c "import rife_ncnn_vulkan_python" || echo "[!] RIFE не импортируется — нужен Mac на Apple Silicon (M1 и новее)"

# 3. ffmpeg
if ! command -v ffmpeg >/dev/null 2>&1 && [ ! -x /opt/homebrew/bin/ffmpeg ] && [ ! -x /usr/local/bin/ffmpeg ]; then
  if command -v brew >/dev/null 2>&1; then echo "Ставлю ffmpeg…"; brew install ffmpeg; else echo "[!] ffmpeg не найден: brew install ffmpeg"; fi
fi

# 4. Панель Premiere
CEP="$HOME/Library/Application Support/Adobe/CEP/extensions"
mkdir -p "$CEP"; rm -rf "$CEP/com.asiaplus.ugard"
cp -R premiere_panel/com.asiaplus.ugard "$CEP/com.asiaplus.ugard"
"$PY" -c "import json,sys,os;json.dump({'toolDir':os.path.abspath(sys.argv[1]),'python':sys.argv[2]},open(sys.argv[3],'w',encoding='utf-8'),ensure_ascii=False)" "$(pwd)" "$PY" "$CEP/com.asiaplus.ugard/config.json"
for v in 9 10 11 12 13 14; do defaults write com.adobe.CSXS.$v PlayerDebugMode 1; done

echo
echo "Готово. Перезапустите Premiere Pro: Window > Extensions > uGard"
pause "Нажмите Enter, чтобы закрыть…"
exit 0

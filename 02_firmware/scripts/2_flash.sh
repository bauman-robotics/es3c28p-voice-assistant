#!/usr/bin/env bash
# role: firmware-flash
# Прошить ESP32-S3 ES3C28P через USB Serial/JTAG.
# Порт выбирается по /dev/serial/by-id/*Espressif*; можно задать PORT=/dev/ttyACMx.
#   ./2_flash.sh          — прошить
#   ./2_flash.sh --help   — эта справка
set -euo pipefail

case "${1:-}" in
-h|--help)
  sed -n '2,6p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 0
  ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FW_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT="$(cd "$FW_DIR/.." && pwd)"
IDF_PATH="${IDF_PATH:-$HOME/esp/esp-idf}"
export IDF_PATH
export IDF_TOOLS_PATH="${IDF_TOOLS_PATH:-$ROOT/.espressif}"
export IDF_COMPONENT_CACHE_PATH="${IDF_COMPONENT_CACHE_PATH:-$ROOT/.cache/component_manager}"
[ -d "$HOME/esp/shims" ] && export PATH="$HOME/esp/shims:$PATH"

PORT="${PORT:-}"
if [ -z "$PORT" ]; then
  for f in /dev/serial/by-id/*Espressif*; do
    [ -e "$f" ] || continue
    PORT="$(readlink -f "$f")"
    break
  done
fi
if [ -z "${PORT:-}" ] || [ ! -e "$PORT" ]; then
  echo "не найден ESP32-порт (искал /dev/serial/by-id/*Espressif*)" >&2
  exit 1
fi
echo "ESP32-порт: $PORT"
# shellcheck disable=SC1091
. "$IDF_PATH/export.sh" >/dev/null
cd "$FW_DIR"
idf.py -p "$PORT" flash "$@"

#!/usr/bin/env bash
# role: firmware-flash
# Прошить ESP32-S3 ES3C28P через USB Serial/JTAG.
# Порт выбирается по /dev/serial/by-id/*Espressif*; можно задать PORT=/dev/ttyACMx.
#   ./2_flash.sh          — прошить
#   ./2_flash.sh --help   — эта справка
# Настройки для отладки можно положить в 02_firmware/flash_opts.env:
#   FLASH_BAUD=115200, FLASH_BEFORE=default_reset, FLASH_AFTER=hard_reset,
#   FLASH_EXTRA="--no-stub", FLASH_NO_STUB=1
set -euo pipefail

case "${1:-}" in
-h|--help)
  sed -n '2,9p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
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

OPTS="$FW_DIR/flash_opts.env"
if [ -f "$OPTS" ]; then
  # shellcheck disable=SC1090
  . "$OPTS"
fi
BAUD="${FLASH_BAUD:-460800}"
BEFORE="${FLASH_BEFORE:-default_reset}"
AFTER="${FLASH_AFTER:-hard_reset}"
NO_STUB="${FLASH_NO_STUB:-0}"
EXTRA="${FLASH_EXTRA:-}"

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
echo "ESP32-порт: $PORT, baud=$BAUD, before=$BEFORE, after=$AFTER, no_stub=$NO_STUB"

# shellcheck disable=SC1091
. "$IDF_PATH/export.sh" >/dev/null
cd "$FW_DIR/build"

args=(--chip esp32s3 -p "$PORT" -b "$BAUD"
      --before "$BEFORE" --after "$AFTER" --connect-attempts 10)
if [ "$NO_STUB" = "1" ]; then
  args+=(--no-stub)
fi
# shellcheck disable=SC2086
if [ -n "$EXTRA" ]; then
  args+=($EXTRA)
fi
args+=(write_flash @flash_args)

echo "esptool: ${args[*]}"
if command -v lsof >/dev/null 2>&1; then
  echo "--- кто держит $PORT"
  lsof "$PORT" 2>/dev/null || true
fi
python "$IDF_PATH/components/esptool_py/esptool/esptool.py" "${args[@]}"

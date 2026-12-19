#!/usr/bin/env bash
# role: firmware-build
# Сборка прошивки ESP32-S3 ES3C28P.
#   ./1_build.sh            — собрать
#   ./1_build.sh --help     — эта справка
#   ./1_build.sh clean      — очистить build/
# Зависимости IDF-инструментов — в <проект>/.espressif, кэш компонентов — в .cache.
set -euo pipefail

case "${1:-}" in
-h|--help)
  sed -n '2,7p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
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

if [ "${1:-}" = "clean" ]; then
  rm -rf "$FW_DIR/build"
  echo "build/ очищен"
  exit 0
fi

if [ ! -x "$IDF_PATH/export.sh" ]; then
  echo "нет ESP-IDF: $IDF_PATH" >&2
  exit 1
fi
# shellcheck disable=SC1091
. "$IDF_PATH/export.sh" >/dev/null
cd "$FW_DIR"
if [ ! -f sdkconfig ]; then
  idf.py set-target esp32s3
fi
idf.py build "$@"

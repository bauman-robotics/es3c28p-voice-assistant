#!/usr/bin/env bash
# role: firmware-install-tools
# Один раз установить xtensa-инструменты ESP-IDF для esp32s3 в <проект>/.espressif.
# Системный ESP-IDF (исходники) остаётся там, где установлен ($HOME/esp/esp-idf).
set -euo pipefail

case "${1:-}" in
-h|--help)
  sed -n '2,4p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 0
  ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
IDF_PATH="${IDF_PATH:-$HOME/esp/esp-idf}"
export IDF_PATH
export IDF_TOOLS_PATH="${IDF_TOOLS_PATH:-$ROOT/.espressif}"
export IDF_COMPONENT_CACHE_PATH="${IDF_COMPONENT_CACHE_PATH:-$ROOT/.cache/component_manager}"
[ -d "$HOME/esp/shims" ] && export PATH="$HOME/esp/shims:$PATH"

mkdir -p "$IDF_TOOLS_PATH" "$IDF_COMPONENT_CACHE_PATH"
"$IDF_PATH/install.sh" esp32s3

#!/usr/bin/env bash
# Прошить STM32F411 через ST-Link (SWD).
#   ./flash.sh                 # INMP441
#   ./flash.sh es8311          # ES8311 + NS4150B
set -euo pipefail
cd "$(dirname "$0")"
VARIANT="${1:-${VARIANT:-inmp441}}"
if [ "$VARIANT" = "es8311" ]; then
  BIN=build/es8311/LGVL_STM32F411.bin
else
  BIN=build/LGVL_STM32F411.bin
fi
[ -f "$BIN" ] || { echo "нет $BIN — сначала ./build.sh $VARIANT" >&2; exit 1; }
st-info --probe
st-flash --reset write "$BIN" 0x08000000

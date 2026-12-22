#!/usr/bin/env bash
# Прошить STM32F411 через ST-Link (SWD).
#   ./flash.sh
set -euo pipefail
cd "$(dirname "$0")"
BIN=build/LGVL_STM32F411.bin
[ -f "$BIN" ] || { echo "нет $BIN — сначала ./build.sh" >&2; exit 1; }
st-info --probe
st-flash --reset write "$BIN" 0x08000000

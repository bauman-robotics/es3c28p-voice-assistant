#!/usr/bin/env bash
# Прошить STM32F411 через ST-Link (SWD).
#   ./flash.sh                 # INMP441
#   ./flash.sh es8311          # ES8311 + NS4150B
set -euo pipefail
cd "$(dirname "$0")"
VARIANT="${1:-${VARIANT:-inmp441}}"
case "$VARIANT" in
  es8311) BIN=build/es8311/LGVL_STM32F411.bin ;;
  es8311_adc) BIN=build/es8311_adc/LGVL_STM32F411.bin ;;
  es8311_inmp441) BIN=build/es8311_inmp441/LGVL_STM32F411.bin ;;
  es8311_inmp441_dma) BIN=build/es8311_inmp441_dma/LGVL_STM32F411.bin ;;
  es8311_inmp441_irq) BIN=build/es8311_inmp441_irq/LGVL_STM32F411.bin ;;
  inmp441_pb4) BIN=build/inmp441_pb4/LGVL_STM32F411.bin ;;
  *) BIN=build/LGVL_STM32F411.bin ;;
esac
[ -f "$BIN" ] || { echo "нет $BIN — сначала ./build.sh $VARIANT" >&2; exit 1; }
st-info --probe
st-flash --reset write "$BIN" 0x08000000

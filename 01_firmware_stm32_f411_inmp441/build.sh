#!/usr/bin/env bash
# Сборка STM32F411 + ILI9341 + INMP441/ES8311.
#   ./build.sh                 # INMP441 (по умолчанию)
#   ./build.sh es8311          # ES8311 + NS4150B
#   VARIANT=es8311 ./build.sh
#   ARM=/path/to/.armgcc ./build.sh
set -euo pipefail
cd "$(dirname "$0")"
VARIANT="${1:-${VARIANT:-es8311_adc}}"
if ! command -v arm-none-eabi-gcc >/dev/null 2>&1; then
  ARM="${ARM:-$HOME/projects/07_Manipulator_no_BLDC_motors/.armgcc}"
  export PATH="$ARM/wrap:$ARM/bin:$PATH"
fi
if ! command -v arm-none-eabi-gcc >/dev/null 2>&1; then
  echo "не найден arm-none-eabi-gcc; задай ARM=/path/to/.armgcc" >&2
  exit 1
fi
make -j"$(nproc)" VARIANT="$VARIANT"
if [ "$VARIANT" = "es8311" ]; then
  OUT="build/es8311/LGVL_STM32F411.bin"
elif [ "$VARIANT" = "es8311_adc" ]; then
  OUT="build/es8311_adc/LGVL_STM32F411.bin"
elif [ "$VARIANT" = "es8311_inmp441" ]; then
  OUT="build/es8311_inmp441/LGVL_STM32F411.bin"
elif [ "$VARIANT" = "es8311_inmp441_dma" ]; then
  OUT="build/es8311_inmp441_dma/LGVL_STM32F411.bin"
elif [ "$VARIANT" = "es8311_inmp441_irq" ]; then
  OUT="build/es8311_inmp441_irq/LGVL_STM32F411.bin"
elif [ "$VARIANT" = "inmp441_pb4" ]; then
  OUT="build/inmp441_pb4/LGVL_STM32F411.bin"
else
  OUT="build/LGVL_STM32F411.bin"
fi
echo "вариант: $VARIANT"
echo "прошивка: $(pwd)/$OUT"

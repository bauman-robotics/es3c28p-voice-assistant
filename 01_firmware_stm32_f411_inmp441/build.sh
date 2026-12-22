#!/usr/bin/env bash
# Сборка STM32F411 + ILI9341 + INMP441 (локальная копия проекта 31).
#   ./build.sh
#   ARM=/path/to/.armgcc ./build.sh
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v arm-none-eabi-gcc >/dev/null 2>&1; then
  ARM="${ARM:-$HOME/projects/07_Manipulator_no_BLDC_motors/.armgcc}"
  export PATH="$ARM/wrap:$ARM/bin:$PATH"
fi
if ! command -v arm-none-eabi-gcc >/dev/null 2>&1; then
  echo "не найден arm-none-eabi-gcc; задай ARM=/path/to/.armgcc" >&2
  exit 1
fi
make -j"$(nproc)"
echo "прошивка: $(pwd)/build/LGVL_STM32F411.bin"

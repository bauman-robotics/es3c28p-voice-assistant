# STM32F411 + ILI9341 + INMP441

Локальная копия прошивки из проекта 31 (`ILI9341_stm32f411_LVGL`).
Драйверы STM32 HAL/CMSIS и LVGL лежат в этой папке (без symlink).

## Что добавлено к исходной прошивке

- `CMD:id` → ответ `BOARD:STM32F411`;
- `CMD:micmark <строка>` — временная строка-приглашение (например, `.`).
  Следующая обычная строка удаляет её и встаёт на место приглашения;
- драйверы, LVGL, USB CDC, интерфейс ассистента и микрофон INMP441 — из
  исходного проекта без изменений.

## Сборка

```bash
./build.sh
# или вручную:
export PATH=$HOME/projects/07_Manipulator_no_BLDC_motors/.armgcc/wrap:$PATH
make -j$(nproc)
```

Результат: `build/LGVL_STM32F411.bin` (~343 КБ). Для сборки нужен
`arm-none-eabi-gcc`; на этой машине он находится в `.armgcc` проекта 07.

## Прошивка

```bash
./flash.sh
```

Нужен ST-Link, подключённый по SWD. После прошивки плата появляется как
USB CDC (`/dev/serial/by-id/usb-bauman-robotics_STM32F411...`).

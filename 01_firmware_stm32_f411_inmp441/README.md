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
./build.sh              # INMP441 (по умолчанию)
./build.sh es8311       # ES8311 + NS4150B
# или вручную:
export PATH=$HOME/projects/07_Manipulator_no_BLDC_motors/.armgcc/wrap:$PATH
make -j$(nproc) VARIANT=es8311
```

Результат:

- `build/LGVL_STM32F411.bin` — INMP441;
- `build/es8311/LGVL_STM32F411.bin` — ES8311 + NS4150B.

Для сборки нужен
`arm-none-eabi-gcc`; на этой машине он находится в `.armgcc` проекта 07.

## Варианты платы

`VARIANT=inmp441` — I2S3 RX с INMP441 (PB5 вход).

`VARIANT=es8311` — ES8311/NS4150B: I2C1 PB6/PB7 (адрес 0x18), I2S3
full-duplex (PB4 — DO, PB5 — DI), PB12 — SD усилителя, MCLK берётся
из BCK (PA8 не используется). Проверено на плате: `CMD:es8311` → `ready=1`,
I2C 0x18, I2S-поток микрофона идёт. DAC инициализируется, но хост-тракт
воспроизведения TTS пока не подключён.

Визуализация звука в этом варианте берёт waveform из кольца опроса ES8311
(`MIC_GetWaveform`), а не из DMA I2S3ext; экран «Аудио» работает.

## Прошивка

```bash
./flash.sh              # INMP441
./flash.sh es8311       # ES8311 + NS4150B
```

Нужен ST-Link, подключённый по SWD. После прошивки плата появляется как
USB CDC (`/dev/serial/by-id/usb-bauman-robotics_STM32F411...`).


## ES8311: протокол (VARIANT=es8311)

| Команда | Ответ |
|---|---|
| `CMD:esregs` | `ES8311:{"ready":1,"pga":4,"pga_db":12,"adc":4,"adc_db":24,"r14":"0x14","r16":"0x24","r1b":"0x0A","r1c":"0x6A"}` |
| `CMD:espga N` | установить PGA 0..10, вернуть `ES8311:{...}` |
| `CMD:esadc N` | установить ADC_SCALE 0..7, вернуть `ES8311:{...}` |
| `CMD:esreg 0x1C 0x6A` | записать регистр, ответ `ES8311:REG 0x1C=0x6A` |
| `CMD:esreg 0x1C` | прочитать регистр, ответ `ES8311:REG 0x1C=0x6A` |

Цифровое усиление — существующая `CMD:micgain 0..6` (x1…x64); для ES8311
ограничение x8 снято (ответственность за перегруз — на пользователе).

# 02_firmware — прошивка ESP32-S3 ES3C28P

ESP-IDF v5.5.6, цель `esp32s3`. Плата: ES3C28P (ESP32-S3R8, 16 МБ flash,
8 МБ OPI PSRAM, ILI9341V 240×320 + FT6336G, ES8311, MEMS-микрофон, динамик).

## Пины

| Узел | Пины |
|---|---|
| I2C (ES8311 + тач) | SCL=15, SDA=16 |
| I2S (ES8311) | MCLK=4, BCLK=5, DIN=6, WS=7, DOUT=8 |
| Усилитель | PA_EN=1 (низкий уровень = включён) |
| LCD | SCK=12, MOSI=11, CS=10, DC=46, BL=45 (MISO=13) |
| Тач | INT=17, RST=18, адрес 0x38 |
| Кнопка | BOOT=0 |
| RGB | 42 |

Дисплей: 320×240, landscape (`swap_xy`, `mirror_y`), SPI2, 40 МГц,
инициализация ILI9341 — последовательность из xiaozhi-порта платы.

## Сборка

Инструменты ESP-IDF ставятся в `.espressif` **внутри проекта**, кэш
managed-компонентов — в `.cache/component_manager` (домашний каталог в
песочнице только для чтения):

```bash
./scripts/0_install_idf_tools.sh    # один раз, если ещё нет xtensa-esp32s3
./scripts/1_build.sh
```

Системный ESP-IDF берётся из `$HOME/esp/esp-idf` (переопределяется `IDF_PATH`).
Проект собирается через `IDF_TOOLS_PATH=<проект>/.espressif` и
`IDF_COMPONENT_CACHE_PATH=<проект>/.cache/component_manager`.

Managed-компоненты (не в git): `lvgl 9.2.0`, `esp_lcd_ili9341 1.2.0`,
`esp_lcd_touch 1.2.1`, `esp_lcd_touch_ft5x06 1.1.1`, `esp_codec_dev 1.6.2`.

## Протокол

Сохранён протокол STM32-проекта:

- USB Serial/JTAG: текстовые команды `CMD:...` + строки для окна текста;
- COBS-кадры `0x00 <COBS(opcode|data)> 0x00` (PING/IMG/TEXT/CMD);
- поток микрофона: `CMD:micstream 1` → строки `M` + 4 hex на отсчёт + CRLF,
  **16 740 Гц** (ES8311 16 кГц → линейный ресемплинг в прошивке);
- консоль IDF уведена на UART0 (IO43/44), USB Serial/JTAG отдан протоколу.

## Состояние переноса

Перенесено в первом приближении:

- инициализация LCD/LVGL и тача FT6336G;
- меню, часы, экран «Ассистент», большое текстовое окно, цвета;
- клавиатура EN/RU с двумя регистрами (перенесена из STM32-проекта);
- вращающийся 3D-куб (перенесён из STM32-проекта);
- экран «Аудио»: осциллограф, спектр, зеркальный спектр и совмещённый режим;
  команды `audioviz`, `audioperiod`, `audiotime`;
- буфер картинки RGB565 в PSRAM через LVGL canvas;
- микрофон ES8311, `micrun/micstop/micgain/micstream/micseq/mic`;
- COBS PING/CMD/TEXT/IMG_BEGIN/IMG_DATA/IMG_END;
- спикер: `audiovol 0..100`, бинарные кадры
  `0x07 AUDIO_BEGIN` (u32 rate, u16 channels, u16 bits),
  `0x08 AUDIO_DATA` (PCM s16le mono), `0x09 AUDIO_END`, `0x0A AUDIO_STOP`;
  выход через ES8311, PA_EN; громкость и playback сохраняются до перезагрузки;
- TTS-фразы: `data/phrases/*.wav` + `phrases.json` (16 кГц; хост ресемплит
  под текущую частоту I2S).

Проверено на живой плате: прошивка загружается, `CMD:micseq` и `CMD:mic`
отвечают, поток идёт (≈49 792 отсчёта за 2.97 с = 16 740 Гц), GUI видит
ESP32 через супервизор. При первом запуске был boot-loop: `audio_init`
повторно включал I2S после `esp_codec_dev_open`; исправлено.

Пока заглушки/не перенесено: калибровка тача, автономное демо, полная
диагностика STM32. Touch-ориентация и усиление ES8311 проверяются
на живой плате.

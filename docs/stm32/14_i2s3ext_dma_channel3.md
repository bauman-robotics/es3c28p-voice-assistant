# I2S3ext DMA: ключ — Channel3 (Stream0) / Channel2 (Stream2), а не Channel0

Дата: 2026-12-22.

## Что было не так

Ранее Stream0 и Stream2 для RX I2S3ext настраивались с **Channel 0**
(это запрос SPI3_RX). Поэтому оба варианта давали HT/TC=0 и samples=0 —
это не доказывало отсутствие DMA у I2S3ext.

По **RM0383 Table 27 (DMA1 request mapping, STM32F411xC/E)**:

| Запрос | Stream | Channel |
|---|---|---|
| I2S3_EXT_RX | DMA1 Stream0 | Channel 3 |
| I2S3_EXT_RX | DMA1 Stream2 | Channel 2 |

Stream3 для I2S3_EXT_RX в таблице отсутствует; проверять его не нужно.
Нужен именно **Channel3** на Stream0 (или Channel2 на Stream2).

## Проверка

Прошивка `es8311_inmp441_dma` с `DMA1_Stream0`, `DMA_CHANNEL_3`:

- `CMD:micrun` → запись идёт, samples 16740 (не 0);
- ESP32 «hello», INMP441, gain 5:
  - rms 531, peak 5696, clipped 0%;
  - 300–1000 Гц — 74% энергии, 1000–4000 Гц — 23%;
  - top 634 Гц (ESP hello);
- при gain 0 samples есть, сигнал тише (rms 16, peak 175).

То есть I2S3ext DMA **работает**; прежние Stream0/Stream2 тесты были
некорректны из-за Channel0.

## Следствия

- Для DMA-микрофона: `hdma_i2s_rx.Init.Channel = DMA_CHANNEL_3` при
  `Instance = DMA1_Stream0` (или Channel2 при Stream2).
- DMA-вариант можно использовать как отдельную mic-прошивку; 32-bit
  ES8311 DAC в ней по-прежнему не годится для динамика.
- Актуальный combined/runtime-переключатель всё ещё WIP: audio 16-bit
  работает, mic после переключения требует отдельной проверки;
  DMA-режим mic теперь подтверждён.

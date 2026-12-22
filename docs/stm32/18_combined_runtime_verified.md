# Combined-прошивка: 16-bit audio TX + 32-bit mic RX DMA — проверено

Дата: 2026-12-22. Прошивка: `es8311_inmp441_dma` (Stream0 Channel3).

## Что реализовано

- Audio-режим: 16-bit TX, ES8311 SDP 16-bit (`0x09/0x0A=0x0C`),
  DMA TX HALFWORD; экран/тон/TTS.
- Mic-режим: 32-bit RX DMA `I2S3_EXT_RX` = DMA1 Stream0 Channel3;
  INMP441, L_MSB, gain 0..5; ES8311/усилитель выключены.
- Переключение runtime: останов I2S/DMA, смена формата I2S,
  SDP ES8311, DMA TX alignment WORD/HALFWORD, amp off/on.
- Усилитель NS4150B включён только на время вывода.

## Проверки

1. Audio 16-bit (D4/D5/D9): 32 BCLK/кадр, top 1000.6 Гц,
   L/R идентичны, rms 2311.8.
2. Mic после audio (`CMD:micrun`, ESP hello, gain 5):
   - samples 16740;
   - rms 544, peak 5632, клиппинг 0 %;
   - 300–1000 Гц 74.8 %, 1000–4000 Гц 23 %;
   - top 634 Гц.
3. После `CMD:micstop` audio снова: D4/D5/D9 32 BCLK/кадр,
   top 1000.6 Гц, rms 2311.8.

Доступ к I2S3ext DMA: `DMA1_Stream0` + `DMA_CHANNEL_3` (RM0383 Table 27).

## Подтверждение пользователя

Микрофон работает хорошо; громкость ответов установлена 4 %. Подробнее —
[19](19_volume_and_board_label.md).

## Текущее состояние

- На макетной: `es8311_inmp441_dma` (combined, verified), усилитель
  выключен, `micrun` остановлен.
- 32-bit TX ES8311 не используется (см. [17](17_strategy_16bit_audio_32bit_mic.md)).
- Polling-вариант `es8311_inmp441` после runtime-переключения остаётся
  историческим/WIP; DMA-вариант его заменяет.
- INMP441 отдельного shutdown не имеет; в audio-режиме ext/такты
  отключаются, усилитель выключен.

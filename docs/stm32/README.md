# STM32F411: документация по железу

- [37_mic_measurements_report.md](37_mic_measurements_report.md) — итоговый
  отчёт: три синхронные 5-с записи (ESP32/Maket/NanoVna), I2S-тон,
  настройка PGA/ADC, текущее состояние плат и профилей.

- [01_two_mics_inmp441_es8311.md](01_two_mics_inmp441_es8311.md) — варианты
  аудиотракта: INMP441, ES8311/NS4150B, две I2S-линии, AEC/шумоподавление.
- [02_es8311_f411_connections.txt](02_es8311_f411_connections.txt) — таблица
  подключения модуля WeAct ES8311 + NS4150B к Blackpill F411.
- [03_es8311_tone_test.md](03_es8311_tone_test.md) — проверка тона 1 кГц
  с динамика ESP32, запись микрофоном ES8311 и причина «игл» (x64).
- [04_board_comparison.md](04_board_comparison.md) — сравнение ES8311 и
  INMP441: тон 1 кГц, три готовые фразы, частота потока и клиппинг.
- [05_es8311_hum.md](05_es8311_hum.md) — разбор записи 13:54: инфраниз
  46 Гц после подключения ST-Link/второй платы.
- [06_es8311_vs_inmp441_1_8.md](06_es8311_vs_inmp441_1_8.md) — спектры
  счёта 1–8 на ES8311 и INMP441, разница и причины.
  PDF-версия: [06_es8311_vs_inmp441_1_8.pdf](06_es8311_vs_inmp441_1_8.pdf).
- [07_es8311_registers.md](07_es8311_registers.md) — текущие регистры ES8311
  и эксперименты с HPF/PGA/ADC gain.
- [09_es8311_i2s_stereo_fix.md](09_es8311_i2s_stereo_fix.md) — разбор и
  исправление I2S TX: моно-отсчёт в L/R, тон 1 кГц вместо 2 кГц, кнопки
  синуса/стопа и привязка плат; итог — динамик макетной работает.
- [10_i2s3ext_dma_polling_modes.md](10_i2s3ext_dma_polling_modes.md) —
  I2S3ext: DMA не работает, polling 32-bit INMP441 работает с gain 0;
  план чередования 16-bit динамик / 32-bit микрофон.
- [11_stm32_tone_phase.md](11_stm32_tone_phase.md) — щелчки внутреннего
  тона: скачок фазы на границе DMA-буфера, исправление через DMA-callback.
- [12_crackle_amp_shutdown.md](12_crackle_amp_shutdown.md) — треск при
  простое: NS4150B был включён; запись/спектр 65.4 Гц, выключение усилителя
  без активного вывода.
- [29_audio_playback_20s.md](29_audio_playback_20s.md) — режим одного
  микрофона INMP441; 20-секундное воспроизведение файла с ESP32/STM32,
  выравнивание уровней, анализ D9: нарастающее отставание/underrun и
  рекомендации по кольцу/пачкам.
- [30_stm32_audio_buffers.md](30_stm32_audio_buffers.md) — размеры буферов
  STM32 (кольцо 61 мс, DMA, USB CDC, COBS), запас RAM (~140 Б), почему
  4096 не влезает; анализ D9/30-с/120-с записей и выводы.
- [31_stm32_usb_cdc_asr_hang.md](31_stm32_usb_cdc_asr_hang.md) — баг:
  ассистент запущен, но плата не отвечает на CMD:info, блоки не идут,
  «поток тихий»; Vosk ни при чём; восстановление ST-Link reset и смена
  порта ACM0→ACM1.
- [32_memory_current.md](32_memory_current.md) — текущая память после
  LVGL 32 КБ и кольца 4096 (~2.2 КБ свободно), крупнейшие буферы,
  что активно из UART (USART1 выключен, peer-USART2) и экономия
  `PEER_UART=0` (~808 Б RAM).
- [33_duplicate_asr_text.md](33_duplicate_asr_text.md) — дублирование
  распознанного текста из-за двух webui (8077 и 8079) на одном порту
  макета; 8079 отключён, рекомендации.
- [34_supervisor_shutdown.md](34_supervisor_shutdown.md) — штатная
  остановка супервизора теперь гасит webui/ассистентов/I2S/PulseView;
  `/api/restart` сервисы сохраняет; закрытие вкладки — нет.
- [35_audio_profile_flash.md](35_audio_profile_flash.md) — громкость 10 %,
  x32, PGA/ADC и 0x44 сохраняются во flash STM32 и восстанавливаются после
  сброса; кнопки в ES8311/Ассистент/Спикер.
- [36_new_es_mic_tuning.md](36_new_es_mic_tuning.md) — новый микрофон на ES:
  свип PGA/ADC, выбран PGA30/ADC24, сравнение SNR с прошлыми ES и INMP.
- [28_es8311_asr_phase_noise.md](28_es8311_asr_phase_noise.md) — почему
  ES8311 ADC в ASR даёт шум/клиппинг: прошивка `es8311_adc` ищет фазу по
  нулевому правому каналу (INMP441), а ES8311 дублирует L/R и выбирает
  то старшие, то младшие 16 бит. Синус D6 на анализаторе при этом чистый.
  Обходной путь: `0x44=0x18` (`ADCDAT_SEL=ADC+0`, только левый канал);
  проверено — ASR-запись чистая. Микрофон ES8311 рабочий: при PGA 18 +
  ADC 24 дБ SNR 20.7 дБ против 26.3 дБ у INMP441; 30/36 дБ SNR хуже.
- [27_es8311_adc_vs_inmp441_sine.md](27_es8311_adc_vs_inmp441_sine.md) —
  сравнение ES8311 ADC (D6) и INMP441 (D8) на синусе 1 кГц с ESP32:
  при PGA/ADC 0/0 дБ сигнал ES8311 на уровне 1 LSB, при 18/24 дБ — чистый
  синус, сравнимый с INMP441.
- [26_es8311_adc_experiment_summary.md](26_es8311_adc_experiment_summary.md) —
  итог эксперимента ES8311 ADC; решение: прошивку оставить, микрофон INMP441,
  gain 64.
- [TODO.md](TODO.md) — что проверить дальше (сравнение ES8311 ADC/INMP
  логическим анализатором).
- [25_es8311_asr_224631.md](25_es8311_asr_224631.md) — ES8311 ADC:
  после снятия клиппинга ASR всё равно не распознаёт; чистый 22:35 не
  подтверждает текущий аналоговый тракт; INMP441 остаётся рабочим.
- [24_es8311_adc_clipping.md](24_es8311_adc_clipping.md) — ASR «помехи»:
  клиппинг 24.6% из-за ADC_SCALE+PGA+gain; снижены до 0 dB/0/gain0;
  тест без клиппинга, нужна свежая ASR-запись.
- [23_es8311_adc_test_result.md](23_es8311_adc_test_result.md) — ES8311
  ADC на DO в 32-bit DMA: цифра идёт, аналоговый микрофон даёт шум;
  INMP441 оставлен рабочим.
- [22_agent_handoff.md](22_agent_handoff.md) — handoff новому агенту:
  карта плат, железо, логический анализатор, методика, грабли и остаток.
- [21_micrun_stops_audio.md](21_micrun_stops_audio.md) — остановка звука
  через 3–4 с: `CMD:micrun` переключал I2S на 32-bit; audio priority в MIC_Run.
- [20_audio_dropouts.md](20_audio_dropouts.md) — прерывания звука:
  файловый плеер слал 2048-сэмпловые чанки в кольцо 1024; исправлено
  512/prebuffer=1; тест 15 с без пауз.
- [19_volume_and_board_label.md](19_volume_and_board_label.md) —
  громкость спикера STM32 (`CMD:audiovol`), подпись платы в UI,
  подтверждение рабочего микрофона и громкость 4 %.
- [18_combined_runtime_verified.md](18_combined_runtime_verified.md) —
  combined runtime проверен: 16-bit audio TX + 32-bit mic RX DMA Ch3;
  оба перехода, gain 5, amp-off.
- [17_strategy_16bit_audio_32bit_mic.md](17_strategy_16bit_audio_32bit_mic.md) —
  стратегия: 16-bit audio TX + 32-bit mic RX DMA; 32-bit TX не используем
  (внешняя рекомендация + наш тест D9).
- [16_32bit_audio_test.md](16_32bit_audio_test.md) — изолированный тест
  32-bit ES8311: x4/32-bit SDP недостаточно, D9 тоже не 1 кГц; 16-bit
  восстановлен, 32-bit требует дальнейшей отладки.
- [15_current_status.md](15_current_status.md) — сводка текущего состояния:
  решённые и нерешённые проблемы, рабочие прошивки и следующие шаги.
- [14_i2s3ext_dma_channel3.md](14_i2s3ext_dma_channel3.md) — I2S3ext DMA:
  правильный I2S3_EXT_RX = Stream0 Channel3 / Stream2 Channel2; Channel0
  был ошибкой, после исправления DMA-микрофон работает.
- [13_mic_status_es8311_inmp441.md](13_mic_status_es8311_inmp441.md) —
  текущая стадия по микрофону: ES8311 ADC не используется, INMP441 PB4,
  отдельные прошивки, грабли (DMA ext, фаза/слово, DC/gain, 32-bit DAC,
  amp) и что осталось.
- Распиновка INMP441/дисплея/тача:
  [45_pinout.md](../../01_firmware_stm32_f411_inmp441/info/45_pinout.md)
- Выводы MSP2807: [00_pinouts.md](../../01_firmware_stm32_f411_inmp441/info/00_pinouts.md)
- Схемы: [../../kicad/blackpill_f411_ili9341](../../kicad/blackpill_f411_ili9341)
  и [../../kicad/blackpill_f411_ili9341_es8311](../../kicad/blackpill_f411_ili9341_es8311)

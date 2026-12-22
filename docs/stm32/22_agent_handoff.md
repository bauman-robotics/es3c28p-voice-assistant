# Handoff: STM32F411 + ES8311/INMP441 — доска, методика, состояние

Дата: 2026-12-22. Репозиторий: `es3c28p-voice-assistant`
(ветка `main`; push только по SSH:
`GIT_SSH_COMMAND="ssh -F /dev/null -o BatchMode=yes" git push git@github.com:bauman-robotics/es3c28p-voice-assistant.git main`).
Симлинки в проекте не использовать.

## 1. Платы и роли

| Плата | UID STM32 | Webui | Роль |
|---|---|---|---|
| макетная | `002B004D3535511836323431` | `:8077` | **целевая**: ES8311 + NS4150B (динамик) + INMP441 (PB4, I2S3ext) |
| старая STM32 | `002E001A3535511836323431` | `:8079` | **эталонный микрофон**: INMP441 на PB5 (I2S3 main), динамика нет |
| ESP32 | — | `:8078` | **источник звука** (голос/1 кГц) и отдельный объект |

Порты `ACM*` **плавают** после ST-Link reset/USB. Идентифицировать по
`/api/boards` (UID/by-id), а не по имени ACM. Рабочие окна:
`pick_port()` webui идёт по `board == stm32`; при двух STM32
обязательно проверять UID в `/api/state`.

### Железо макетной

- PB3 = BCLK, PA15 = WS.
- PB5 = ES8311 DI (TX от STM32), PB12 = NS4150B SD (активный высокий).
- PB4 = INMP441 SD (I2S3ext RX); PB6/PB7 = I2C1 ES8311.
- ES8311 **ADC не используется** — `ES8311 DO` не подключён.
- INMP441: L/R=GND, правый канал 0; данные в **L_MSB** 32-bit слота.
- Питание/земля общие; анализатор подключать с общим GND.

## 2. Что отлаживаем

Цель: combined-прошивка STM32F411:
- **audio:** 16-bit I2S TX → ES8311 DAC → NS4150B (проверенный путь);
- **mic:** 32-bit I2S RX → INMP441 на I2S3ext, DMA1 **Stream0 Channel3**
  (`I2S3_EXT_RX`; альтернатива Stream2 Channel2), L_MSB, gain 0…5;
- чередование режимов, один регулятор громкости, усилитель выключен,
  пока нет вывода.

**32-bit TX ES8311 не используем:** ES8311 формально поддерживает S32_LE,
но изолированный тест дал неверный поток уже на D9 (см. 16, 17). Для F411
32-bit TX считается ненадёжным (внешняя рекомендация; наш тест с ней
согласуется). Не тратить время на 32-bit TX, пока не появится отдельное
доказательство обратного.

## 3. Логический анализатор

Saleae Logic16, доступ через sigrok/PulseView. Разводка сейчас:

```text
D4 → PB3  (I2S3 BCLK)
D5 → PA15 (I2S3 WS/LRCLK)
D8 → PB4  (INMP441 SD, I2S3ext)
D9 → PB5  (ES8311 DI / TX; исторически)
GND — общий
```

- Снимать **коротко**: 0.1 с, `rate=8_000_000` (D4/D5/D8/D9 по 16 каналов
  можно, но смотреть нужные).
- Команда через супервизор:
  `POST http://127.0.0.1:8095/api/logic/capture_saleae`
  `{"rate":8000000,"samples":800000,"channels":"4,5,9"}`.
  Она сама останавливает PulseView на время записи.
- Разбор: `sigrok-cli -i file.sr -C 4,5,9 -O csv`, затем Python/NumPy.
- 16-bit audio: 32 BCLK/кадр; 32-bit: 64 BCLK/кадр.
  - 16-bit: `[L][R]`, L/R должны быть равны (моно дублируется).
  - 32-bit INMP: `[L_MSB][L_LSB][R_MSB=0][R_LSB=0]`, брать L_MSB.
  - 16-bit ES8311 ранее ошибочно давал 2 кГц из-за DMA TX WORD вместо
    HALFWORD — теперь переключается.
- Анализатор видит **пины**, а не то, что реально слышно; для акустики
  всегда использовать старую STM32 как микрофон.

## 4. Методика (как мы работаем)

1. **Сначала baseline.** Проверенный путь:
   - динамик: `es8311` 16-bit;
   - микрофон: старая STM32 (PB5) / `es8311_inmp441_dma` Stream0 Ch3.
2. **Один эксперимент — одно изменение.** Не смешивать DMA, формат,
   громкость, amp и UI в одном тесте.
3. **Короткие тесты.** Тон 0.5–1 с; запись/воспроизведение 5–20 с только
   по запросу; не оставлять тон/звук включённым. После теста:
   `CMD:tone off`, `CMD:micstop`, `/api/audio/player/stop`.
4. **Проверять по слоям:**
   - host/webui: player state, assistant volume, HTTP/аудит UART;
   - firmware: `CMD:info`, `CMD:audioparams`, I2S format/ампер;
   - акустика: запись старой STM32;
   - цифра: анализатор D4/D5/D8/D9.
5. **Не верить подписям UI.** Кнопка/статус может говорить ESP32, а окно —
   STM32. Проверять `/api/state` + UID.
6. **Остановка звука через 3–4 с** чаще всего была не в аудио-коде, а в
   `CMD:micrun` (11 байт в audit UART), который переключал I2S 16→32.
   В `MIC_Run()` теперь приоритет аудио: пока `audio_play_active`,
   `micrun`/`micstop` игнорируются.
7. **Если звук «прерывается»:** сравнить host player position, старую
   запись (RMS по секундам), D9 (32/64 BCLK), UART audit. Сначала
   исключать host/chunk, потом формат/режим, потом ампер/динамик.
8. **После изменения `webui/app.py`** перезапускать STM32-webui через
   `POST /api/services/stm32/start` (или `/restart`), затем проверить
   `/api/state`. **Не** использовать общий `/api/webui/start` в профиле
   esp32: он может поднять ESP32-профиль на 8077.
9. **После ST-Link reset** плата может сменить ACM; заново
   `POST /api/port {"device":"/dev/ttyACM…"}` и проверить UID.
10. **Документировать** каждую находку в `docs/stm32/` и `CHANGELOG.md`,
    коммитить и пушить. Не оставлять ложный вывод (как «DMA не работает»
    при неверном Channel0).
11. **IMNP/ES8311:** не путать микрофон ES8311 с INMP441; INMP441 не
    имеет shutdown-пина, в audio-режиме отключаются I2S3ext/такты.

## 5. Громкость и усилитель (актуально)

- Один эффективный регулятор для STM32: **assistant volume** (сейчас 4 %).
- Firmware master = **100 %**; `CMD:audiovol` поддерживается, но
  webui-слайдер STM32 управляет assistant-громкостью.
- Файловый плеер STM32 масштабирует PCM на хосте (`_apply_playback_volume`);
  TTS использует тот же путь.
- Вкладка «Спикер ES8311»: верхний и нижний слайдеры меняют assistant;
  кнопка/статус показывают STM32/ESP32 по `/api/state`.
- NS4150B SD = PB12: `ES8311_Init` оставляет amp **off**; amp включается
  только на `MIC_ToneOn`/`MIC_AudioBegin`, выключается на
  End/Stop/ClockOnly(0)/mic-режиме. Треск 65.4 Гц был из-за amp on при
  32-bit idle.

## 6. Рабочие прошивки

| Вариант | Звук | Микрофон | Статус |
|---|---|---|---|
| `es8311` | 16-bit TX | нет | проверенный динамик/тон/TTS |
| `es8311_inmp441_dma` | 16-bit TX | 32-bit RX DMA Stream0 Ch3 | **целевая combined**, проверены оба перехода |
| `es8311_inmp441` | 16-bit TX (runtime) | 32-bit polling | polling после переключения ещё WIP; не использовать вместо DMA |
| `es8311_inmp441_irq` | — | IRQ | шум/DC, оставлено |
| `inmp441` / старая плата | — | PB5 main | чистый эталон |

Сборка/прошивка:

```bash
./01_firmware_stm32_f411_inmp441/build.sh es8311_inmp441_dma
# ../bin -> supervisor/data/debug/…
curl -X POST http://127.0.0.1:8095/api/stlink/probe
curl -X POST http://127.0.0.1:8095/api/stlink/write -H 'Content-Type: application/json' \
  -d '{"name":"es8311_inmp441_dma.bin","address":"0x08000000","serial":"16004A002933353739303541"}'
curl -X POST http://127.0.0.1:8095/api/stlink/reset -H 'Content-Type: application/json' \
  -d '{"serial":"16004A002933353739303541"}'
```

ST-Link: serial `16004A002933353739303541`; в части сессий он пропадает
(проверять probe).

## 7. Известные результаты/грабли

- INMP441 32-bit: звук в L_MSB; правый канал 0; DC offset большой;
  gain 0…5, иначе клиппинг.
- I2S3ext DMA: **Stream0 Channel3** (или Stream2 Channel2). Channel0 —
  это SPI3_RX, поэтому ранние Stream0/2 тесты были неверны; Stream3 для
  I2S3_EXT_RX отсутствует (RM0383 Table 27).
- 16-bit audio: ES8311 SDP 0x0C; 32-bit TX проверен и не используется.
- Тон: phase-continuous через DMA callbacks; иначе буфер 256 кадров
  повторялся (65.4 Гц, 980.8 Гц вместо 1000).
- Файловый плеер: для STM32 чанк 512/prebuffer=1; 2048/prebuffer=7
  переполняли кольцо 1024 и давали паузы.
- Громкость: не перемножать assistant × firmware master; master 100.
- После `webui` restart проверять `/api/state`; общий `/api/webui/start`
  может поднять ESP32-профиль на 8077.

## 7a. ES8311 ADC — попытка (неудачная)

При заведении ES8311 DO на PB4 и исправленных `0x14=0x10`/`0x44=0x08`
цифровые данные на D8 появились, но аналоговый микрофон ES8311 даёт
широкополосный шум без речи. Пользователь уточнил, что физически сейчас
используется именно аналоговый ES8311 (не INMP); ASR-запись от 22:35
чистая, но свежие измерения ES8311 ADC шумят. Требуется контрольная запись;
подробно — [23](23_es8311_adc_test_result.md).

## 8. Что осталось

1. Проверить длительное воспроизведение >15 с и TTS/файлы/ASR при
   включённом мониторинге микрофона (audio priority guard должен
   защищать).
2. Довести/убрать polling-вариант `es8311_inmp441` после переключения
   (DMA-вариант его заменяет).
3. Проверить `CMD:audioparams`/`CMD:audiovol`/UI после холодного старта.
4. При желании — аппаратный shutdown INMP441 (VDD через GPIO); сейчас
   только отключение I2S3ext/тактов.
5. Не отлаживать 32-bit TX ES8311 без нового изолированного теста.

## 9. Ссылки

Архитектура/статус: [15_current_status.md](15_current_status.md),
[18_combined_runtime_verified.md](18_combined_runtime_verified.md),
[19_volume_and_board_label.md](19_volume_and_board_label.md),
[20_audio_dropouts.md](20_audio_dropouts.md),
[21_micrun_stops_audio.md](21_micrun_stops_audio.md).
DMA: [14_i2s3ext_dma_channel3.md](14_i2s3ext_dma_channel3.md).
Тон/треск: [11](11_stm32_tone_phase.md), [12](12_crackle_amp_shutdown.md).
Микрофон: [10](10_i2s3ext_dma_polling_modes.md),
[13](13_mic_status_es8311_inmp441.md).
32-bit: [16](16_32bit_audio_test.md), [17](17_strategy_16bit_audio_32bit_mic.md).

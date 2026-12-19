# CHANGELOG — es3c28p-voice-assistant

## 2026-12-19

### Добавлено
- Перенесён веб-интерфейс из `31_Dsh_ili9341_stm32f411/webui/` без изменений
  (консоль, картинки, ассистент, поток микрофона, настройки).
- Перенесены голосовые утилиты: `mic_stream.py`, `mic_record.py`,
  `voice_bridge.py`, `tts.py`, `asr_test.py`, `count_test.py`.
- Локальная small-модель Vosk `data/models/vosk-model-small-ru-0.22` (88 МБ,
  в git не входит; большая модель намеренно не переносится).
- `.gitignore`, корневой `README.md`, `requirements.txt`.

### Правила
- Приняты конвенции из `09_agent_skills_36_I2c_T_sensor`: русский язык,
  CHANGELOG и коммит после каждой правки, отчёты с таблицами в `.txt`,
  без симлинков, зависимости проекта — в `.venv` внутри проекта.

### 2026-12-19 — каркас ESP-IDF
- Добавлен проект `02_firmware/` для ESP32-S3 (ESP-IDF v5.5.6):
  `CMakeLists.txt`, `partitions.csv`, `sdkconfig.defaults`.
- Зафиксированы пины ES3C28P, инициализация I2C, управление усилителем (GPIO1).
- Добавлены COBS-кодек и стартовый `main.c` с USB Serial/JTAG эхом.
- Целевые managed-компоненты: `lvgl 9.2`, `esp_lcd_ili9341`,
  `esp_lcd_touch_ft5x06`, `esp_codec_dev`.

### 2026-12-19 — ESP32: экран, звук, протокол
- Собран ESP-IDF-проект `02_firmware/` под `esp32s3`:
  `display.c` (ILI9341V + LVGL 9.2 + FT6336G), `audio.c` (ES8311, I2S,
  ресемплинг 16 кГц → 16,74 кГц), `ui.c`, `proto.c`, `cobs.c`.
- Перенесены команды `CMD:micrun/micstop/micgain/micstream/micseq/mic`,
  экраны меню/часы/ассистент/текст/цвета, картинка RGB565 через LVGL canvas,
  COBS PING/CMD/TEXT/IMG.
- Добавлены скрипты `02_firmware/scripts/{0_install_idf_tools,1_build,2_flash}.sh`.
- Локальные зависимости: `.espressif/` (тулчейн esp32s3) и `.cache/`
  (managed-компоненты), оба в `.gitignore`; добавлен `dependencies.lock`.
- Создано `.venv` проекта, установлены Python-зависимости из `requirements.txt`.
- Проверка: `idf.py build` — успешно; бинарник 0x0a31d0 (667 КБ), свободно 84 %.
- Пока не перенесено: куб, клавиатура, калибровка, демо, полноценная
  визуализация звука; вывод TTS на динамик; touch-ориентация и усиление
  ES8311 требуют проверки на живой плате.
- Исправлены `scripts/1_build.sh` и `2_flash.sh`: `export.sh` проверяется по `-f` (в системе он не исполняемый); повторная сборка проходит, 0xa31e0.
- `CMD:micgain` с отрицательным значением теперь отвечает строкой с «усиление» (ожидание GUI).

### 2026-12-19 — клавиатура и куб
- Перенесены из STM32-проекта экраны `keyboard.c` (EN/RU, два регистра,
  отправка строки по OK) и `cube.c` (вращающийся 3D-куб, FPS через
  собственный счётчик кадров дисплея).
- В `ui.c` добавлены `ui_set_sink` и `ui_register_mode_timer`; клавиатура
  подключена к общему приёмнику текста, куб — к меню.
- `display.c` отдаёт `display_frame_count`; тач переведён на
  `esp_lcd_touch_get_data` без deprecated-предупреждения.
- Сборка: `es3c28p_voice_assistant.bin` — 0xa5770 (677 КБ), свободно 84 %.

### 2026-12-19 — собственный супервизор и скрипты запуска
- Добавлен `supervisor/supervisor.py`: совместим с GUI, собирает и прошивает
  ESP-IDF через `02_firmware/scripts/1_build.sh` и `2_flash.sh`.
- Для `/dev/ttyACM*` фоновый читатель и writer используют ключ только по
  устройству, а не по `(порт, baud)`: исключён второй читатель и деление потока.
- Добавлены корневые скрипты `0_supervisor_stop.sh`, `1_supervisor_start.sh`,
  `2_webui_start.sh` (:8078), `3_webui_stop.sh`; чужие супервизоры на порту
  не останавливаются.
- Новый супервизор проверен на тестовом порту 8196: `/api/ping`, `/api/status`,
  `/api/ports` и поле `project` работают; проект и путь к прошивке корректны.

### 2026-12-19 — экран визуализации звука
- Перенесён `audio_screen.c` из STM32-проекта: осциллограф (`audioviz 0`),
  спектр (`1`), зеркальный спектр (`2`), осциллограф+спектр (`3`), без
  визуализации (`4`); период кадров `audioperiod`.
- `ui.c`: `ui_show_audio` теперь вызывает полноценный экран; при уходе с него
  `ui_audio_stop` гасит микрофон, если не идёт поток на хост.
- `audio.c`: добавлены `audio_mic_run_active` и `audio_mic_stream_active`.
- `proto.c`: добавлены команды `audioviz`, `audioperiod`, `audiotime`.
- Сборка: `es3c28p_voice_assistant.bin` — 0xa65d0 (681 КБ), свободно 84 %.

### 2026-12-19 — проверочный скрипт ESP32
- Добавлен `tools/check_esp32.py`: через супервизор находит ESP32 по
  `by-id`, проверяет `CMD:micseq`/`CMD:mic`, снимает поток `M`+hex,
  пишет WAV 16 740 Гц и распознаёт его small-моделью Vosk.
- README: добавлен раздел проверки после прошивки (`tools/check_esp32.py`),
  уточнён запуск GUI на :8078 и актуальный размер бинарника.

### 2026-12-19 — прошивка через свой супервизор
- `2_flash.sh` переведён на прямой `esptool` с параметрами
  `FLASH_BAUD`, `FLASH_BEFORE`, `FLASH_AFTER`, `FLASH_NO_STUB`, `FLASH_EXTRA`;
  локальные настройки можно класть в `02_firmware/flash_opts.env` (в git не входит).
- Попытка прошивки через `/api/flash` супервизора `:8095`: ESP32-S3 определился
  (MAC c4:9e:7e:23:de:68), flash стёрт, bootloader записан, но затем
  USB Serial/JTAG отвалился с «device reports readiness to read but returned no data».
  Автоматический reset после этого не подключается (115200, no-stub, no-reset
  проверены) — нужен ручной перевод в download mode (BOOT + RESET).

### 2026-12-19 — диагностика занятого порта
- `2_flash.sh` перед esptool печатает `lsof` по выбранному порту. Это выявило,
  что ACM0 держал сам супервизор из-за фонового читателя, созданного GUI на
  `:8078` (он выбрал ACM0). После остановки GUI, перезапуска супервизора и
  перевода платы в BOOT-режим прошивка прошла полностью: bootloader, app и
  partition table записаны, SHA проверены.

### 2026-12-19 — исправлен boot-loop на audio_init
- По USB-логу платы после первой прошивки найдено:
  `ESP_ERROR_CHECK failed: 0x103 (ESP_ERR_INVALID_STATE)`, `audio.c:275`,
  `i2s_channel_enable(s_tx)`. `esp_codec_dev_open()` уже включает оба
  I2S-канала, повторный `i2s_channel_enable()` не нужен.
- Убраны оба явных `i2s_channel_enable()` из `audio.c`.
- Сборка: `es3c28p_voice_assistant.bin` — 0xa6560 (681 КБ), свободно 84 %.

### 2026-12-19 — проверка на живой плате
- Прошивка запущена на ES3C28P: `CMD:micseq`/`CMD:mic` отвечают, поток
  `M`+hex идёт, 49 792 отсчёта за 2.97 с (16 740 Гц); `tools/check_esp32.py`
  завершился с `OK`.
- Boot-loop `audio_init` исправлен в `304b66d`; плата грузится.
- GUI запущен на `http://127.0.0.1:8078`, видит супервизор `:8095` и порт
  ESP32; старый GUI `:8077` ещё работает и теперь тоже видит ACM0.
- В GUI остались старые STM32-пути вкладок конфигурации/исходников.

### 2026-12-19 — усиление микрофона ES8311
- В `audio.c` добавлен сброс ES8311 перед инициализацией (как в референсе
  xiaozhi для ES3C28P) и `esp_codec_dev_set_in_gain(..., 30.0)` — +30 дБ
  аппаратного усиления микрофона.
- Протокольная шкала `CMD:micgain 0..6` сохранена: теперь она задаёт
  software shift относительно `gain=5` (x32 суммарно: +30 дБ аппаратно и
  software shift 0). Это должно убрать «гребёнку» на осциллографе и дать
  нормальный уровень записи/Vosk.
- Сборка: `es3c28p_voice_assistant.bin` — 0xa6590 (681 КБ), свободно 84 %.
- GUI-эндпоинт `/api/mic/record` проверен: запись 3 с даёт WAV 16 740 Гц,
  файл появляется в `/api/mic/files`.

### 2026-12-19 — HTTP-управление GUI и супервизором
- Добавлены маршруты супервизора:
  `POST /api/webui/start`, `/api/webui/stop`, `/api/webui/restart`, `/api/restart`.
- `3_webui_stop.sh` теперь находит GUI и по pidfile, и по слушающему порту
  (`lsof`/`fuser`), если pidfile потерян; `2_webui_start.sh` проверяет
  уже запущенный HTTP-интерфейс.
- Исправлены имя сервиса и version в ответе `/`.

### 2026-12-19 — проверка усиления ES8311 и HTTP-управления
- После прошивки `e17534b` плата запустилась. Через curl проверены новые
  маршруты: `/api/webui/stop` остановил GUI `:8078`, `/api/restart`
  перезапустил супервизор (новый pid, читатель ACM0 сброшен), `/api/flash`
  прошил плату, `/api/webui/start` поднял GUI снова.
- Запись через GUI-API после усиления: 50 220 отсчётов (3.00 с),
  пик 1332 (-27.8 dBFS), rms 32, файл `data/mic/mic_20261219_141121.wav`.
  До усиления пик был ~150–190 при том же `gain=5`.
- Сборка после усиления: `0xa6590` (681 КБ), свободно 84 %.

### 2026-12-19 — адаптация GUI под ESP32 и прошивка при открытом GUI
- `webui/app.py` и `webui/static/index.html`: `FW_DIR` → `02_firmware`,
  конфиг → `main/app_config.h`, картинки → `data/photos`, подписи
  STM32/INMP441/XPT2046 заменены на ESP32-S3/ES8311/FT6336G, порт по
  умолчанию 8078, список команд обновлён под ESP32.
- Добавлен `02_firmware/main/app_config.h`; `ENABLE_UI_MENU` и
  `ENABLE_IMAGE_MODE` реально используются в `ui.c`/`proto.c`. Из GUI
  редактируются `APP_IFACE` (CDC), `ENABLE_IMAGE_MODE`, `ENABLE_UI_MENU`.
- `webui /api/reset` переведён на новый маршрут супервизора `/api/esp/reset`.
- Супервизор на время прошивки выставляет `UART_SUSPENDED`, закрывает все
  UART-tap и writer, а новые запросы к UART временно отклоняет. Проверено:
  `/api/flash` успешно прошил плату при открытом GUI `:8078` и работающем
  фоновом опросе; `/api/esp/reset` сбрасывает ESP32 в приложение.
- Сборка: `es3c28p_voice_assistant.bin` — 681 360 байт.
- Проверено через GUI: `/api/flash` (сборка + прошивка) успешно проходит
  при открытом `:8078`; UART-tap на время esptool закрывается и больше не
  мешает. `/api/reset` через GUI вызывает `/api/esp/reset` и плата
  поднимается в приложении.

### 2026-12-19 — проверка потока и синуса 1 кГц
- Запись через GUI-API 5 с: `data/mic/mic_20261219_142601.wav`,
  83 700 отсчётов, 5.00 с, 16 740 Гц, пик 271 (-41.7 dBFS), rms 11.2;
  в этом фрагменте только фон (50 Гц и низкочастотный шум), речи нет.
- Через звуковую карту сгенерирован и проигран синус 1 кГц (48 кГц WAV,
  `paplay`). Запись с ESP32: `data/mic/mic_20261219_142653.wav`, 4.00 с,
  пик 51, rms 10.1; в FFT доминирует 1 000.0 Гц — тракт микрофона и
  поток передают частоту правильно.
- Вторая плата сейчас не видна супервизору: в `/api/ports` только
  `/dev/ttyACM0` (Espressif). Для сравнения нужно подключить STM32 по USB;
  тогда снимем тот же синус с `/dev/ttyACM1`.

### 2026-12-19 — выравнивание усиления и сравнение ESP32/STM32
- Убрана компенсация `-5` в `feed_input`: ES8311 даёт +30 дБ аппаратно,
  а `CMD:micgain 0..6` снова задаёт software shift x1..x64. При `gain=5`
  обе платы работают с x32; после этого «сырые» уровни на фоне совпали
  (ESP32 пик 1288/rms 290, STM32 пик 1024/rms 301).
- Добавлен `tools/compare_boards.py`: генерирует синус, проигрывает его
  через `paplay`, снимает по 5 с с обеих плат и пишет
  `data/compare/{esp,stm}.wav`, `*_raw.wav`, `report.txt`.
- Сравнение на синусе 1 кГц, `gain=5`: ESP32 — пик 1725 (-25.6 dBFS),
  RMS 444.9 (-37.3 dBFS); STM32 — пик 15904 (-6.3 dBFS), RMS 1384.2
  (-27.5 dBFS); доминирующая частота 999.9/999.7 Гц. STM32 громче
  примерно на 9.9 дБ (разница микрофонов/расстояния до колонок).
- Для прослушивания `data/compare/esp.wav` и `stm.wav` собраны с общим
  усилением x1.89; сырые уровни — в `*_raw.wav` и `report.txt`.
- `data/compare/` добавлен в `.gitignore` (записи не коммитятся).

### 2026-12-19 — варианты аудиотракта и notch 8 кГц
- `AUDIO_IN_RATE` и `MIC_HW_GAIN_DB` вынесены в `app_config.h` и доступны
  из GUI (16/24 кГц, 0..40 дБ); добавлен флаг `MIC_NOTCH_8K`.
- `tools/compare_boards.py` теперь настраивает микрофоны до старта тона,
  поддерживает `--out/--esp-name/--stm-name/--volume` и сохраняет варианты.
- Проверено: 16 и 24 кГц не убирают паразитный 8 кГц (-43.0/-43.1 dBc),
  24 кГц + notch 8 кГц даёт -59.1 dBc и THD 1.01 %; 0 дБ даёт THD 10.74 %
  и уровень на 32 дБ ниже. STM32 INMP441: 8 кГц -59 dBc, THD 0.52 %.
- Варианты и отчёты лежат в `data/compare_variants/` (в git не входят):
  `esp_16k_30db`, `esp_24k_30db`, `esp_24k_30db_notch8k`, `esp_24k_0db`,
  `stm_ref`, `report_all.txt`; диагностика 1.5 кГц — в `diag_1500/`.
- Прошивка по умолчанию возвращена на 16 кГц / +30 дБ / notch выкл.
- Помеха 8 кГц подтверждена на ESP32; по умолчанию включён вариант
  24 кГц / +30 дБ / `MIC_NOTCH_8K=1` (notch снижает 8 кГц с −43 до −59 dBc).

### 2026-12-19 — кнопка копирования пути к записям
- В GUI («Звук» → «Записи») добавлена кнопка «Скопировать путь к записям»:
  копирует абсолютный путь `data/mic` в буфер обмена (Clipboard API с
  fallback через `execCommand`), результат показывается в интерфейсе.
- `/api/state` и `/api/mic/files` теперь возвращают `mic_dir` / `dir`.

### 2026-12-19 — управление частотой и notch на лету
- Добавлены команды `CMD:audioparams`, `CMD:audiorate 16000|24000`,
  `CMD:audionotch 0|1`.
- В `audio.c` добавлен мьютекс кодека; смена частоты переоткрывает ES8311
  (24/16 кГц) без перезагрузки; notch пересчитывается под частоту, на 16 кГц
  принудительно выключается.
- В GUI вкладки «Звук» добавлены кнопки «16 кГц», «24 кГц»,
  «Notch 8k вкл/выкл» и строка текущего состояния; кнопки используют
  `/api/audio/settings`.
- Проверено: 24k/notch1 → 16k/notch0 → 24k/notch0 → 24k/notch1,
  поток после смены частоты продолжает идти.

### 2026-12-19 — спикер: TTS-фразы, протокол и громкость
- Добавлен бинарный протокол AUDIO: `0x07 AUDIO_BEGIN` (rate/channels/bits),
  `0x08 AUDIO_DATA` (PCM s16le mono), `0x09 AUDIO_END`, `0x0A AUDIO_STOP`.
- `audio.c`: вывод через ES8311, включение PA, таймер выключения PA после
  паузы, громкость 0..100 (`CMD:audiovol`), сохранение volume в params.
- В GUI добавлена вкладка «Спикер»: кнопки фраз, ползунок и числовое поле
  громкости, «Стоп»; данные отправляются кадрами COBS с реальным темпом,
  чтобы не переполнять RX USB Serial/JTAG.
- Сгенерированы 5 русских TTS-фраз (Yandex SpeechKit, 16 кГц):
  `data/phrases/01_hello.wav` … `05_error.wav` и `phrases.json`; хост
  ресемплит их под текущую частоту I2S.
- Проверено: `/api/speaker/phrases` возвращает 5 фраз, `/api/speaker/play`
  отправляет фразу, плата остаётся на связи; `/api/audio/settings` управляет
  rate/notch/volume.

### 2026-12-19 — диагностика звука спикера: синус на плате и кольцевой буфер
- `CMD:sine <freq> <ms>`: синус генерируется задачей на ESP32 и пишется
  в ES8311; кнопка «Синус 1 кГц (плата)» на вкладке «Спикер».
- Причина «плохого» звука с хоста: отправка по кадру ждала HTTP-ответ,
  поток шёл медленнее реального времени, I2S недополучал данные.
  Добавлены кольцевой буфер 16 384 отсчёта, отдельная задача playback,
  отправка пачками по 4 КБ с предбуфером; убраны провалы.
- `tools/capture_speaker.py` — синхронный захват со второй платы:
  запуск спикера после первого кадра M... от STM32.
- Проверка: синус 1 кГц на плате — 1000 Гц, THD ≈ 0.1 %, звучит 3 с;
  фраза «Привет! Я голосовой терминал на ESP32-S3.» записана STM32 и
  распознана Vosk: «привет я голосовой терминов на тридцать два три».

### 2026-12-19 — исправлен «Поток в ПК»
- `LiveSink` после копирования из ассистента ссылался на отсутствующие
  `_prestarted`/`_warmup_*` — отсюда ошибка
  `'LiveSink' object has no attribute '_prestarted'`. Лишний код warmup
  удалён, `rearms` инициализирован.
- `LiveSink.start` теперь проверяет sink `dsh_mic` и при необходимости
  создаёт его через `pactl load-module module-null-sink`; источник для
  программ — `dsh_mic.monitor`.
- В GUI добавлены пояснения: «Мониторинг» — только индикатор уровня,
  «Поток в ПК» — виртуальный микрофон.
- Проверено: `/api/mic/live/start` и `/api/mic/live/state` работают,
  `parec` с `dsh_mic.monitor` получает 2 с звука, стоп возвращает
  `running=false` без ошибки.

### 2026-12-19 — выбор ASR: локально или на ops
- `Assistant.asr_backend`: `local` (Vosk на ПК) / `ops` (HTTP-сессии к
  `192.168.31.53:18080`). В режиме `ops` локальная модель не грузится;
  реализованы `/session`, `/feed`, `/end`, повтор при истёкшей сессии и
  защита от одновременного старта из кнопки GUI и сторожа экрана.
- `/api/assistant/backend`, сохранение в `data/asr_settings.json`; выбор
  добавлен на вкладке «Ассистент» и в «Конфиг → Хост-настройки».
- На ops создан `asr_server.py` (Vosk small, 16 кГц, stdlib HTTP) и
  `README.md`; локально в репозиторий добавлен `tools/ops_asr_server.py`.
- Проверено: сервер `/health` и сессия `session → feed → end` дают текст
  «привет я голосовой терминал на тридцать два три»; локальный клиент
  `Assistant` в режиме ops получает тот же финальный текст; start/stop
  работают, при `ops` локальная модель не предзагружается.

### 2026-12-19 — замер скорости распознавания: локально vs ops
- Добавлен `tools/bench_asr_modes.py`: один WAV с микрофона второй платы
  подаётся в локальный Vosk и в HTTP-сессию ops; время ops включает сеть.
- Сценарий: ESP32-спикер проигрывает 5 TTS-фраз, STM32-микрофон пишет их
  (16 740 Гц); после ресемплинга 16 кГц и обрезки тишины — 3 прогона.
- Результат (Vosk small, медианы): локально 3.38 с на 5 фраз (RTF 0.252),
  ops HTTP 3.56 с (RTF 0.265); разница ~0.18 с на 5 фраз (~5 %), текст
  одинаковый. Удалённый режим пригоден; сеть добавляет ~30–70 мс на блок.
- Записи и отчёт: `data/compare/asr_modes/` (в git не добавляются).

### 2026-12-19 — сравнение всех ASR-моделей local vs ops
- Добавлен `tools/bench_models.py`: Vosk/faster-whisper, модель грузится один
  раз, несколько WAV, замер по файлам и RSS.
- На 5 записях STM32 (ESP32-спикер, 13.44 с аудио) получены:
  Vosk small local 2.92 с / ops 3.15 с; Vosk large local 3.97 с (RSS 10.7 ГБ),
  ops OOM; Whisper small local 14.82 с / ops 22.58 с; Whisper large-v3
  local 86.97 с / ops 160.04 с.
- Локальная Whisper large-v3 скопирована на ops; Vosk large на ops
  по-прежнему не запускается из-за нехватки RAM.
- Отчёт: `data/compare/asr_modes/all_models_report.txt`.

### 2026-12-19 — docs: отчёт №1 по ASR-моделям
- Создана папка `docs/` с индексом `docs/README.md`.
- Отчёт №1: `docs/01_asr_models_benchmark.md` — методика и результаты
  сравнения Vosk small/large и Whisper small/large-v3 локально и на ops.

### 2026-12-19 — docs: отчёт №1 переименован
- `docs/1_asr_models_benchmark.md` → `docs/01_asr_models_benchmark.md`;
  ссылки в индексе и CHANGELOG обновлены.

### 2026-12-19 — локальный Piper и выбор TTS в спикере
- Установлен `piper-tts` в локальное `.venv`, скачан русский голос
  `ru_RU-irina-medium` (61 МБ) в `data/models/tts/piper/`.
- `webui/tts.py`: локальный Piper и облачный Yandex SpeechKit возвращают
  PCM; движки выбираются на лету.
- Вкладка «Спикер»: селектор синтеза (Piper/Yandex), сохранение в
  `data/speaker_settings.json`; фразы синтезируются выбранным движком,
  при ошибке играет готовый WAV-фолбэк.
- Добавлена фраза «Хорошо, спасибо, пожалуйста» (кнопка + fallback WAV
  `06_ok_thanks_please.wav`).
- Проверено: Piper-фраза 3,59 с, Yandex — 2,40 с; переключение движка и
  воспроизведение на спикере работают.

### 2026-12-19 — исправлено воспроизведение поверх другой фразы
- `_audio_params` больше не вызывается в каждом `speaker/play`: частота
  платы кешируется после успешного опроса.
- После `AUDIO_END` сервер ждёт, пока кольцевой буфер платы (16 384
  отсчёта) доиграет, и только потом отпускает `SPEAKER_LOCK`. Второе
  нажатие во время звучания ставится в очередь, а не шлёт
  `CMD:audioparams` в занятый приёмник.
- Проверено: два одновременных Piper-запроса оба завершаются `ok`,
  громкость/настройки платы остаются 70/24000, ошибка
  «плата не ответила на CMD:audioparams» не повторяется.

### 2026-12-19 — коллекция TTS-фраз по движкам
- Созданы `data/tts/piper/irina/` и `data/tts/yandex/alena/`.
- `tools/collect_tts.py` синтезирует все фразы из `phrases.json` через
  выбранные движки, сохраняет WAV в нативных частотах и пишет
  `data/tts/manifest.json`.
- Собраны все 6 фраз для Piper и Yandex; добавлен `data/tts/README.md`.

### 2026-12-19 — Silero TTS локально
- Создано отдельное окружение `.venv-silero` (Python 3.12, torch CPU,
  torchaudio, omegaconf, scipy); зависимости — `requirements-silero.txt`.
- Silero v5_ru, голос `xenia`, 48 кГц; модель и репозиторий кешируются в
  `data/models/tts/silero/`.
- `webui/tts.py` получил третий движок `silero`; вкладка «Спикер» —
  селектор Piper / Yandex / Silero.
- `tools/silero_say.py` — CLI-обёртка для Silero; `collect_tts.py` собирает
  `data/tts/silero/xenia/`; все 6 фраз добавлены.
- Проверено: Silero-фраза «Хорошо, спасибо, пожалуйста» — 2,09 с, 48 кГц;
  воспроизведение на спикере работает, плата отвечает.

### 2026-12-19 — Piper и Silero на ops, замер скорости TTS
- На ops установлены Piper (в `.venv`) и Silero (в `.venv-silero`, torch CPU),
  скопированы голоса/модели, `tools/silero_say.py`, `tools/bench_tts.py`.
- Добавлен отчёт №2: `docs/02_tts_benchmark.md`.
- Замер на 6 фразах: Piper local 6,10 с / ops 6,03 с; Silero local 34,51 с /
  ops 31,56 с. Piper ~1 с/фразу; Silero ~5–6 с из-за загрузки модели в
  каждом процессе. ops-выигрыша для TTS нет.

### 2026-12-19 — чекбокс готовых фраз и дефолты в конфиге
- Вкладка «Спикер»: чекбокс «брать готовые фразы из data/tts».
  Включён — звук из `data/tts/<engine>/<voice>/`, выключен — синтез на лету.
- `/api/speaker/play` принимает `use_prebuilt`; `/api/speaker/settings`
  хранит `engine` и `use_prebuilt`.
- Дефолтное состояние вынесено в `data/speaker_settings.default.json`
  (`piper`, `use_prebuilt: true`); текущее — в `data/speaker_settings.json`.
- Проверено: Piper prebuilt → source=prebuilt, Piper generate → source=tts,
  Silero prebuilt → source=prebuilt; плата отвечает.

### 2026-12-19 — текстовый чат DeepSeek
- Добавлен DeepSeek-клиент `webui/llm.py` (модель `deepseek-flash`,
  OpenAI-compatible Chat Completions, `thinking: disabled`, max_tokens 250).
- Ключ взят из Lichess-проекта и положен в `.secrets/llm.env` (не в git).
- Системный промпт: `data/prompts/voice_assistant.yaml`; дефолты:
  `data/llm_settings.default.json`; usage-лог: `data/llm_usage.jsonl`.
- Вкладка «Чат»: история последних 6 реплик, отправка, очистка, счётчики
  prompt/completion/total/cache-hit.
- Проверено: ответ «Я голосовой ассистент устройства ES3C28P.»;
  prompt=180, completion=15, total=195, 658 мс; usage-лог пишется.

### 2026-12-19 — иконка в Dock с индикацией supervisor/webui
- Добавлены SVG-иконки `assets/icons/voice-assistant-dark*.svg` (две точки:
  supervisor и webui/окно).
- `scripts/sh/4_open_webui.sh` — идемпотентно поднимает supervisor и webui,
  затем открывает вкладку через `xdg-open`.
- `scripts/sh/9_install_launcher.sh` — ставит ярлык, иконки, autostart
  демона и закрепляет `es3c28p-assistant.desktop` в GNOME Dock.
- `scripts/python/webui-icon-daemon.py` — каждые 2 с меняет Icon/Comment:
  on / webui-off / supervisor-off / off / error.
- Проверено: ярлык в favorite-apps, вкладка Firefox открывается, лаунчер
  поднимает остановленный webui, индикатор переходит webui-off → on.

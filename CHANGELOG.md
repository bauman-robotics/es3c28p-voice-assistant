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

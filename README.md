# es3c28p-voice-assistant

Голосовой терминал на плате **ES3C28P (ESP32-S3R8, 2.8" ILI9341V + ёмкостный тач
FT6336G, ES8311, MEMS-микрофон, динамик)**.

Репозиторий создан для переноса функционала проекта
`31_Dsh_ili9341_stm32f411` на новую плату **без изменения существующего протокола**.
На первом этапе переносится GUI и пишется прошивка для ESP32-S3.

## Структура

```
webui/                  общее окно ESP32/STM32 (профиль BOARD=esp32|stm32)
stm32_webui/            лаунчер STM32-окна :8077 (тот же webui/app.py)
assets/icons/           SVG-иконки приложения и статусов
scripts/sh/             лаунчер Dock и его установка
scripts/python/         демон статуса иконки (supervisor/webui)
tools/                  голосовые утилиты (mic_stream, voice_bridge, tts, asr_test, count_test, check_esp32)
data/models/            локальная small-модель Vosk (в git не входит)
02_firmware/            прошивка ESP32-S3 (ESP-IDF): display/audio/ui/proto/cobs
   scripts/             0_install_idf_tools.sh, 1_build.sh, 2_flash.sh
03_gui-i2s_audio/       окно визуализации звука I2S с лог-анализатора :8096 (FastAPI)
supervisor/             HTTP-супервизор :8095 (UART/сборка/прошивка ESP-IDF)
0_supervisor_stop.sh    остановить супервизор
1_supervisor_start.sh   запустить супервизор
2_webui_start.sh        запустить GUI на :8078
3_webui_stop.sh         остановить GUI
requirements.txt        Python-зависимости проекта
.venv/                  локальное окружение Python (в git не входит)
.espressif/             локальный тулчейн ESP-IDF (в git не входит)
.cache/                 кэш managed-компонентов (в git не входит)
```

## Текущее состояние (2026-12-24)

- **ESP32-S3** — :8078, ES8311, rate 24000, notch on, volume 60, gain x32;
  ассистент остановлен.
- **Maket** (новая STM32) — :8077, `stm32_макет`, прошивка `es8311_adc`;
  ES-профиль PGA30/ADC24, volume 10, gain x32; ассистент остановлен.
- **NanoVna** (старая STM32) — :8079, UID `002E…`; та же прошивка;
  INMP441 на PB4; ES8311/NS4150B пока не перенесены, поэтому аудиовыхода нет;
  ассистент остановлен.
- Обе STM32 используют текущий проект 42 и общий `stm32_webui`; старый проект
  `31_Dsh_ili9341_stm32f411` оставлен как legacy. Сборка STM32 по умолчанию —
  `es8311_adc`.
- На дисплеях после последнего теста — «ГОТОВО».
- Подробный отчёт по микрофонам и текущему состоянию:
  [docs/stm32/37_mic_measurements_report.md](docs/stm32/37_mic_measurements_report.md).

## Быстрый старт (хост-часть)

```bash
cd es3c28p-voice-assistant
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./2_webui_start.sh                 # http://127.0.0.1:8078
# или вручную: .venv/bin/python webui/app.py --port 8078
```

GUI адаптирован под ESP32-проект: смотрит в `02_firmware`, конфиг
`02_firmware/main/app_config.h`, супервизор `http://127.0.0.1:8095` и модель
`data/models/vosk-model-small-ru-0.22`.
Наш супервизор теперь один на обе платы: `:8095` управляет и ESP32,
и STM32. Второго экземпляра и старого супервизора из проекта 31 больше нет.
Запуск:

```bash
./1_supervisor_start.sh
./2_webui_start.sh        # http://127.0.0.1:8078
```

STM32-webui (`http://127.0.0.1:8077/`) смотрит в тот же супервизор
`:8095`. Маршруты, которые использует STM32-веб, перенесены в наш
супервизор; сборка/прошивка STM32 пока отключена (не нужна).

## Запуск из Dock

```bash
./scripts/sh/9_install_launcher.sh
```

Устанавливает ярлык **ES3C28P Ассистент** в `~/.local/share/applications`,
закрепляет его в GNOME Dock и добавляет autostart для демона статуса.
Клик по иконке:

- поднимает supervisor `:8095` и открывает его окно `http://127.0.0.1:8095/`;
- опрашивает платы (`CMD:id`, для старой STM32 — fallback по `CMD:micseq`)
  и открывает только окна найденных плат:
  - ESP32 — `http://127.0.0.1:8078/`;
  - STM32 — `http://127.0.0.1:8077/`.
- Для STM32 поднимает его webui `:8077`; он смотрит в тот же supervisor
  `:8095`.
- Автоматически выбирает определённый порт платы в каждом webui.

Окно супервизора показывает для ESP32 и STM32 статус сервисов
(supervisor/webui), плату, порт и кнопки «Запустить сервис»,
«Остановить», «Открыть окно». Вверху окна есть кнопки «Остановить
супервизор» (только текущий :8095) и «Закрыть окна плат» — она просит
страницы плат закрыть свои вкладки через `window.close()`.

На иконке две точки: слева supervisor, справа окна плат. Зелёная — сервис
работает, серая — не запущен, жёлтая — не запущен/ошибка. Демон проверяет
состояние каждые 2 секунды. Окна браузера остаются окнами Firefox; наша
иконка — закреплённый лаунчер.

## Прошивка ESP32

```bash
cd 02_firmware
./scripts/0_install_idf_tools.sh   # один раз, если нет xtensa-esp32s3
./scripts/1_build.sh
# из обычного терминала пользователя (нужен /dev):
./scripts/2_flash.sh
```

Сборка текущей версии: `es3c28p_voice_assistant.bin`, ~681 КБ, свободно 84 %
раздела приложения. Подробности, пины и состояние переноса — в
[02_firmware/README.md](02_firmware/README.md).

## Проверка после прошивки

```bash
.venv/bin/python tools/check_esp32.py
# или только звук:
.venv/bin/python tools/mic_stream.py --sec 5 --gain 5 --out data/mic/esp32.wav
.venv/bin/python tools/voice_bridge.py --file data/mic/esp32.wav
```

`check_esp32.py` сам находит ESP32 по `by-id`, проверяет `CMD:micseq` и
`CMD:mic`, снимает поток 16 740 Гц, сохраняет WAV и распознаёт его
small-моделью Vosk. Нужен запущенный супервизор на `:8095`.

Проверено на живой плате: `CMD:micseq`/`CMD:mic` отвечают, поток
16 740 Гц идёт, GUI на `:8078` подключается к ESP32. GUI по-прежнему
без изменений: вкладки конфигурации/исходников ещё смотрят на старый
STM32-путь `ILI9341_stm32f411_LVGL`.

### Управление GUI и супервизором по HTTP

```bash
# запустить / остановить / перезапустить GUI
curl -s -X POST http://127.0.0.1:8095/api/webui/start
curl -s -X POST http://127.0.0.1:8095/api/webui/stop
curl -s -X POST http://127.0.0.1:8095/api/webui/restart

# перезапустить сам супервизор (в фоне, через 1 с)
curl -s -X POST http://127.0.0.1:8095/api/restart
```

Перед прошивкой GUI нужно остановить, а супервизор перезапустить (он держит
фоновый читатель UART). После `webui/stop` и `restart` можно сразу звать
`/api/flash`.

## Протокол

Сохраняется существующий протокол STM32-проекта:

- текстовые команды `CMD:...` по USB CDC (плюс двоичные COBS-кадры `0x01`/`0x02`...);
- поток с микрофона — строки `M` + 4 hex на отсчёт + CRLF, частота 16 740 Гц;
- локальная small-модель Vosk используется на ПК.

Подробности протокола и прошивки — в [02_firmware/README.md](02_firmware/README.md).

## Правила работы

- документация и отчёты — на русском;
- отчёты с таблицами — plain text (`.txt`);
- после каждой правки обновляется `CHANGELOG.md` и делается коммит;
- сгенерированное и тяжёлое (`.venv`, модели, логи, сборка) в git не попадает.

## Автозапуск ассистента

Флаги в `data/window_settings.default.json`:

- `auto_assistant_on_open` (по умолчанию `true`) — запускать ассистента
  с LLM при открытии окна webui, если найдена ESP32;
- `greet_on_llm_start` (по умолчанию `true`) — проигрывать приветствие;
- `greeting_phrase` — id сохранённой фразы из `data/phrases/phrases.json`
  (например `hello`) или имя файла из `data/phrases`/`data/audio`.

Пользовательские значения пишутся в `data/window_settings.json`;
доступные id фраз: `hello`, `ready`, `listening`, `thanks`, `error`,
`ok_thanks_please`.

## Потоки распознавания

Основной и командный (по слову «команда») потоки: см. [docs/08_two_stream_command_mode.md](docs/08_two_stream_command_mode.md).


## Версии плат и несколько плат

`CMD:info` возвращает `board`, `hw`, `fw`, `uid`. Супервизор показывает
версию/UID в таблице и по `POST /api/board/info`, окно платы — по кнопке
«ℹ Версия платы». Сейчас одно окно на тип платы умеет выбирать один из
нескольких портов; варианты одновременной работы описаны в `TODO.md`.


## Схемы

В `kicad/` перенесены два варианта схем на STM32F411:
`blackpill_f411_ili9341` (INMP441) и
`blackpill_f411_ili9341_es8311` (ES8311 + NS4150B). Сборка и проверка — через
`build.sh` в каждой папке; окружение KiCad — `tools/kicad_env.sh`.
Схемы ESP32-S3 ES3C28P будут добавлены позже.


## STM32: Maket и NanoVna

Обе STM32 работают на одном текущем коде и одном `stm32_webui`, но имеют
разные окна по UID:

| Плата | UID | Окно | Заголовок |
|---|---|---|---|
| Maket (новая) | `002B…` | :8077 | `stm32_макет` |
| NanoVna (старая) | `002E…` | :8079 | `NanoVna` |

Супервизор узнаёт NanoVna по UID, а не по порядку портов, поэтому старая
плата не попадёт в основное окно, даже если новая не подключена. Сервис
называется `stm32_old`; управление:
`POST /api/services/stm32_old/{start,stop,restart}`. После переноса
ES8311/NS4150B на NanoVna пропадёт только ограничение по аудиовыходу;
прошивка и webui уже общие.

## Идентификация двух STM32

В `CMD:info` STM32 есть `name`, `hw`, `uid`. У обеих плат сейчас одна
прошивка `es8311_adc`, поэтому `name` одинаковый (`stm32f411_maket-board`);
различие — UID (`002B…` Maket / `002E…` NanoVna) и окно. Старый проект
`31_Dsh_ili9341_stm32f411` — legacy и для рабочих плат не используется.
Имя записей содержит плату: `asr_ring_…_stm_NanoVna` / `_stm_Maket` /
`_esp`, а WAV микрофона — `mic_…_stm_NanoVna` / `_stm_Maket` / `_esp`.



## Лог-анализатор

В карточке супервизора `:8095` **Лог-анализатор** есть кнопки управления
сервисом визуализации звука I2S (`03_gui-i2s_audio`, FastAPI, `:8096`):
**▶ Запустить I2S-сервис**, **■ Остановить**, **↻ Перезапустить**,
**↗ Открыть окно :8096**. API: `GET /api/i2s_audio/status`,
`POST /api/i2s_audio/{start|stop|restart}`.

Сервис снимает короткий `.sr` с Saleae Logic16 через супервизор
(`POST /api/logic/capture_saleae`), сам декодирует I2S (BCLK/WS/SD) и
показывает осциллограмму, спектр, метрики и WAV. В окне есть **живой захват
без ограничения по времени** — кнопки **▶ Живой захват** / **■ Стоп**
(`POST /api/live/start`, `POST /api/live/stop`): цикл коротких захватов идёт
до остановки, в шапке — таймер сессии и число чанков. По **■ Стоп** чанки
складываются в один WAV (`data/audio/session_*.wav`), и окно автоматически
открывает запись целиком: по ней работают выбор ширины окна и ползунок
прокрутки. Разрывы между чанками показываются пунктиром на осциллограмме и
серой полосой под ней (`разрывов: N (X с)`). Размер чанка выбирается в GUI
(«размер чанка», 50 мс…20 с) и в `config.yaml` (`analyzer.duration_s`).
Старые записи/чанки/raw чистятся циклическим буфером по `logs.{keep,days,max_mb,
raw_keep,chunk_keep}`. Кнопки **💾 WAV** и **💾 raw** сохраняют выбранный
участок в `data/saved/` (вне ротации): WAV — lossless из исходных отсчётов
(без gain/remove_dc), raw `.sr` — с обрезкой по окну и сохранением частоты
захвата. Кнопка **📋** рядом с WAV копирует путь к `data/saved/`. Лимит точек
предпросмотра (`ui.latest_points: 50000`, `ui.session_points: 500000`) —
только график; сохранение читает полные файлы.
У осциллограммы есть **❄ пауза/▶ продолжить** (заморозка только
графика), **выделение мышью** участка для приближения (колесо — зум,
двойной клик / `⤢ весь` — сброс), а также выбор ширины окна просмотра (мс)
и ползунок его горизонтальной прокрутки. Чекбокс **«сырые I2S»** и клик по
графику ставят маркер: вместо спектра показываются уровни BCLK/WS/SD/
ES8311 ADC/SD_TX на частоте захвата вокруг выбранного кадра с навигацией
◀/▶ и ±кадры. В селекторе «линия данных» доступны `sd` (INMP441),
`es8311_adc` (D6) и `sd_tx` (D9); WAV-график показывает одну выбранную
линию, raw-панель — все настроенные.
При `ui.raw_values: true` рядом появляется чекбокс **«значения»**: строка
I2S-кадров hex/dec с подсветкой выбранного, копированием строки/значения.
Подробности, API и находки по сигналам — в
[README сервиса](03_gui-i2s_audio/README.md).
Линии анализатора выбираются в `03_gui-i2s_audio/config.yaml`:

```yaml
analyzer:
  signals:
    bclk: 4     # PB3  I2S3_BCLK
    ws: 5       # PA15 I2S3_WS
    sd: 8        # PB4  INMP441 SD (микрофон)
    es8311_adc: 6 # D6  ES8311 ADC DO (микрофон ES8311), можно null
    sd_tx: 9     # PB5  ES8311 DI (динамик/тон), можно null
  input: sd      # sd | sd_tx | es8311_adc
```

Ручной запуск окна: `03_gui-i2s_audio/scripts/1_start_app.sh`
(остановка — `0_stop_app.sh`). Подробности —
[03_gui-i2s_audio/README.md](03_gui-i2s_audio/README.md).

Родное GUI лог-анализатора sigrok (PulseView) остаётся: кнопка
**«Открыть PulseView»** в той же карточке. Скрипт ручного запуска:

```bash
./scripts/sh/start_pulseview.sh
# или
pulseview -d saleae-logic16
```

Важно: захват через `capture_saleae` останавливает PulseView (прибор один).


### Диагностика PulseView

Для проверки сигналов через API супервизора:

```bash
# тон на макетной (порт платы может быть другим)
curl -X POST http://127.0.0.1:8095/api/uart/write -H 'Content-Type: application/json' \
  -d '{"port":"/dev/ttyACM0","baud":115200,"text":"CMD:tone on 1000 2\n"}'

# снять .sr через Saleae
curl -X POST http://127.0.0.1:8095/api/logic/capture_saleae -H 'Content-Type: application/json' \
  -d '{"rate":8000000,"samples":4000,"channels":"4,5,9"}'

# открыть файл в PulseView
curl -X POST http://127.0.0.1:8095/api/logic/gui/open -H 'Content-Type: application/json' \
  -d '{"file":"data/logic/i2s_YYYYMMDD_HHMMSS.sr"}'

# скриншот рабочего стола (Flameshot fallback)
curl -X POST http://127.0.0.1:8095/api/screenshot -H 'Content-Type: application/json' \
  -d '{"path":"data/screenshots/pulseview_i2s.png"}'
```

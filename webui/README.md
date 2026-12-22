# Веб-интерфейс платы

Тёмная тема в духе lichess.org: коричнево-чёрный фон, зелёный акцент.

## Запуск

```bash
cd /home/ypc/projects/42_esp32s3_board/es3c28p-voice-assistant
./2_webui_start.sh          # поднимет на http://127.0.0.1:8078
./3_webui_stop.sh           # остановить
```

Зависимости уже стоят в `.venv` проекта. Если venv пересоздаётся:

```bash
python3 -m venv .venv
.venv/bin/pip install -r webui/requirements.txt
```

## Как устроено

Приложение не работает с железом напрямую — оно **проксирует** запросы к
супервизору (`127.0.0.1:8095`), у которого уже есть доступ к портам, ESP-IDF и
сборке/прошивке. На время прошивки супервизор сам отпускает фоновый UART-tap
и блокирует новые запросы к порту, поэтому GUI может оставаться открытым.

```
браузер  →  FastAPI :8078  →  супервизор :8095  →  плата / ESP-IDF / esptool
```

## Вкладки

| Вкладка | Что делает |
|---|---|
| **Команды** | ввод `CMD:...` или текста в окно хоста, быстрые кнопки режимов, лог платы |
| **Картинка** | галерея `photos/`, предпросмотр, отправка кадра, плейлист, загрузка файла |
| **Конфиг** | флаги из `02_firmware/main/app_config.h` (интерфейс, режим картинки, старт из меню) и сборка ESP-IDF |
| **Снимок** | кадр с веб-камеры (если есть) и сводка ресурсов |
| **О плате** | краткая справка по ESP32-S3/ES3C28P и протокол |

## Связь с платой и порт

В шапке три индикатора:

* **связь** — зелёный «есть» с задержкой в миллисекундах или красный «нет».
  Проверка честная: в порт уходит бинарный PING (кадр `00 02 01 00`), плата
  отвечает кадром с опкодом `0x81`. Опрос раз в 8 секунд.
* **порт** — выпадающий список: пункт «авто» плюс все найденные
  `/dev/ttyACM*` и `/dev/ttyUSB*`.
* **интерфейс** — что выбрано в прошивке (`APP_IFACE`).

Переподключение платы: список портов обновляется каждые 6 секунд. Если
выбранный вручную порт исчез (плата подключилась как другое устройство),
выбор сбрасывается на «авто» и берётся доступный — интерфейс не зависает
на мёртвом порту, а индикатор связи краснеет до появления устройства.

В шапке: состояние супервизора, найденный порт, активный интерфейс, кнопки
«Сброс» и «Собрать и прошить».

## API приложения

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/api/state` | супервизор, порты, конфиг, счётчики |
| GET | `/api/link` | есть ли связь с платой: бинарный PING, замер отклика |
| POST | `/api/port` | `{device}` — выбрать порт вручную, `"auto"` — вернуть авто |
| POST | `/api/cmd` | `{text}` — команда на плату |
| POST | `/api/log` | `{from}` — забрать лог с смещения |
| GET | `/api/images` | картинки в `photos/` и `data/camera` |
| GET | `/api/preview?path=` | отдать картинку (миниатюры, предпросмотр) |
| POST | `/api/image/send` | `{path\|test, chunk}` — кадр на экран |
| POST | `/api/image/play` | `{images[], rounds}` — серия кадров |
| POST | `/api/image/upload` | загрузка файла в `photos/uploads/` |
| GET | `/api/config` | значения флагов `config.h` |
| POST | `/api/config` | `{name, value}` — изменить флаг |
| POST | `/api/build` | сборка прошивки |
| POST | `/api/flash` | сборка + прошивка + сброс |
| POST | `/api/reset` | сброс ESP32 (`/api/esp/reset`) |
| GET | `/api/speaker/phrases` | список TTS-фраз |
| POST | `/api/speaker/play` | `{id}` — проиграть фразу на плате |
| POST | `/api/speaker/stop` | остановить воспроизведение |
| GET/POST | `/api/audio/settings` | rate/notch/volume на лету |
| POST | `/api/snapshot` | снимок с камеры |

## Распознавание: локально или на ops

На вкладке **«Ассистент»** и во вкладке **«Конфиг» → «Хост-настройки»** есть
выбор:

- `local` — Vosk загружается на этом ПК, модели из `data/models/`;
- `ops` — локальный оркестратор отправляет PCM на сервер
  `192.168.31.53:18080` (`/session`, `/feed`, `/end`), там Vosk small.
  Адрес можно переопределить переменной окружения `OPS_ASR_URL`.

Режим хранится в `data/asr_settings.json`. В режиме `ops` локальная модель
не загружается; при смене режима во время работы ассистент останавливается.
Сервер на ops: `01_ai_assistant/asr_server.py` и
`tools/ops_asr_server.py` в этом репозитории.

## Текстовый чат DeepSeek

Вкладка **«Чат»** отправляет текст в модель `deepseek-flash` (OpenAI-compatible
Chat Completions). Ключ лежит в `.secrets/llm.env` (тот же DeepSeek-ключ,
что в Lichess-проекте). Роль и стиль — в
`data/prompts/voice_assistant.yaml`, параметры — в
`data/llm_settings.default.json` (текущие — `data/llm_settings.json`).

- `GET /api/llm/state` — модель, история, счётчики токенов;
- `POST /api/llm/chat` — `{text}` → ответ и `usage`;
- `POST /api/llm/clear` — очистить историю.

Токены пишутся в `data/llm_usage.jsonl` (не в git). Пока это только текст;
микрофон/ASR/TTS к чату не подключены.

## Синтез голоса

На вкладке **«Спикер»** есть выбор движка TTS:

- **Piper (локально)** — ONNX Runtime, голос `ru_RU-irina-medium`, без сети;
- **Yandex SpeechKit (облако)** — синтез по API;
- **Silero (локально)** — v5_ru, голос `xenia`, 48 кГц; запускается через
  отдельное окружение `.venv-silero`.

Фразы и кнопка «Хорошо, спасибо, пожалуйста» синтезируются выбранным
движком на лету и отправляются в спикер. Если синтез не сработал, играет
готовый WAV из `data/phrases/`.

Чекбокс **«брать готовые фразы из data/tts»** переключает режим:

- включён — берётся WAV из `data/tts/<движок>/<голос>/`;
- выключен — фраза синтезируется выбранным движком на лету.

Дефолты (движок и состояние чекбокса) лежат в отслеживаемом файле
`data/speaker_settings.default.json`; текущий выбор — в игнорируемом
`data/speaker_settings.json`.

Piper ставится локально:

```bash
.venv/bin/pip install piper-tts
.venv/bin/python - <<'PY'
from huggingface_hub import hf_hub_download
base = "ru/ru_RU/irina/medium/ru_RU-irina-medium"
for ext in (".onnx", ".onnx.json"):
    hf_hub_download("rhasspy/piper-voices", base + ext,
                    local_dir="data/models/tts/piper")
PY
```

Голос должен лежать в `data/models/tts/piper/ru_RU-irina-medium.onnx`
(рядом `.onnx.json`). Сам голос в git не входит — каталог `data/models/`
игнорируется.

Silero (отдельное окружение, Python 3.12):

```bash
/usr/bin/python3.12 -m venv .venv-silero
.venv-silero/bin/pip install -r requirements-silero.txt
TORCH_HOME="$PWD/data/models/tts/silero" .venv-silero/bin/python tools/silero_say.py \
  --text "Привет" --out data/tmp/silero.wav
```

Модель `v5_ru` и репозиторий Silero кешируются в `data/models/tts/silero/`
(в git не входят).

## Ограничения

* Менять из веба можно только флаги из списка `CFG_EDITABLE`
  (`APP_IFACE`, `ENABLE_IMAGE_MODE`, `ENABLE_UI_MENU`) — остальные правятся
  вручную в `02_firmware/main/app_config.h`.
* Сборка и прошивка идут через супервизор, поэтому он должен быть запущен.
  Во время прошивки UART-опросы временно получают ошибку — это нормально.
* Порт для команд выбирается автоматически: сначала `/dev/ttyACM*`, затем
  `/dev/ttyUSB*`.


## ES8311 (только STM32-вариант)

- `GET /api/es/regs` — прочитать PGA/ADC/регистры ES8311;
- `GET /api/es/reg?reg=0x1C` — прочитать один регистр;
- `POST /api/es/pga {pga:0..10}` — PGA 0…30 дБ (3 дБ/шаг);
- `POST /api/es/adc {adc:0..7}` — ADC_SCALE 0…42 дБ (6 дБ/шаг);
- `POST /api/es/reg {reg,value}` — записать регистр 0…0xFF;
- `POST /api/es/gain {gain:0..6}` — цифровое усиление x1…x64 сразу на плату.

GUI: вкладка **ES8311** показывается, если `CMD:info` вернул `hw=...ES8311...`.


## Потоковое аудио STM32

STM32 (VARIANT=es8311) принимает тот же протокол, что и ESP32:
`AUDIO_BEGIN (0x07) → AUDIO_DATA (0x08) → AUDIO_END (0x09)`, PCM s16le
mono 16 кГц. Для STM32 host использует маленькие пачки (512 сэмплов) из-за
кольца 1024 сэмпла. Работают `/api/speaker/play`, `/api/speaker/tone`,
приветствие и ответы LLM.


## Громкость ответов

`GET/POST /api/assistant/volume {percent:0..100}` — общая громкость
TTS/приветствия/ответов LLM и host-тона; по умолчанию **33%** (в 3 раза
тише). В GUI регулятор находится на вкладке **Ассистент**.

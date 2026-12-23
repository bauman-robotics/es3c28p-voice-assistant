# supervisor — HTTP-доступ к ESP32 и сборке

Локальный сервис на `127.0.0.1:8095` (порт можно изменить через `SUP_PORT`).
Сделан по образцу супервизора проекта 31. Один процесс на `:8095`
обслуживает ESP32 и STM32: ESP32 собирается/прошивается через ESP-IDF,
STM32 работает через UART/ST-Link; веб-интерфейсы плат — отдельные окна
(`:8078` и `:8077`). Старый `supervisor.py` из проекта 31 больше не нужен.

## Запуск

```bash
cd es3c28p-voice-assistant
./1_supervisor_start.sh       # :8095, pidfile и лог
./0_supervisor_stop.sh
```

Скрипты проверяют поле `project` в `/api/status`: чужой супервизор на порту
не останавливается. Окно супервизора на `:8095` управляет обоими профилями.

Второй экземпляр не нужен. STM32-webui (`31_Dsh_ili9341_stm32f411/webui`)
смотрит в тот же `:8095`. Сборка/прошивка STM32 отключена; маршруты
UART, ST-Link, изображений, камеры и отладки доступны.

## Окно супервизора

`http://127.0.0.1:8095/` — страница с двумя карточками:

- **ESP32-S3** — статус supervisor/webui и кнопки «Запустить сервис»,
  «Остановить», «Открыть окно» (`:8078`);
- **STM32F411** — webui `:8077` (смотрит в тот же `:8095`), те же кнопки;
  «Остановить» останавливает только webui, не сам супервизор.

Статус сервисов — `GET /api/services`, управление —
`POST /api/services/{esp32|stm32}/{start|stop|restart}`.
Идентификация портов — `GET /api/boards` (`CMD:id`, для старой STM32
fallback `CMD:micseq`). Порты в webui выбираются автоматически по плате.

Кнопки страницы:

- **Копировать путь к проекту** — кладёт путь из `/api/status` в буфер обмена;
- **Остановить супервизор** — `POST /api/shutdown` (один процесс :8095);
- **Закрыть окна плат** — `POST /api/windows/close`: супервизор передаёт
  сигнал `POST /api/window/close` в webui :8078 и :8077; страницы раз в
  секунду проверяют `/api/window/close` и вызывают `window.close()`.
  Сигнал живёт 5 секунд.

## API

Совместим с API, который ожидает `webui`:

- `GET /api/ping`, `/api/status`, `/api/ports`;
- `POST /api/uart/write`, `/api/uart/pull`, `/api/uart/capture`;
- `POST /api/build` → `02_firmware/scripts/1_build.sh`;
- `POST /api/flash` → сборка (если `build=true`) + `02_firmware/scripts/2_flash.sh`;
- `/api/img/*` — COBS-картинки (как в STM32-проекте);
- `/api/shutdown`.

Профили:

- `BOARD=esp32` (по умолчанию) — ESP-IDF, esptool, `/api/esp/reset`;
- Сборка/прошивка направляются в профиль по полю `board` в теле запроса:
  ESP32-окно передаёт `esp32`, STM32-окно — `stm32`; для STM32 `/api/build`
  и `/api/flash` возвращают «отключено».

Для `/dev/ttyACM*` baud не входит в ключ фонового читателя: повторное
обращение с другим baud не создаёт второго читателя и не делит поток.
Локальный ESP-IDF тулчейн: `.espressif/`, кэш компонентов — `.cache/component_manager/`.


### Маршруты для работы с аудио

- `POST /api/stm32/mic/record {ms,gain}` — запись микрофона STM32 через webui :8077;
- `POST /api/stm32/mic/latest` — скопировать последнюю запись STM32 в `data/stm32_mic/`;
- `POST /api/stm32/mic/fetch {name}` — скопировать конкретную запись в workspace;
- `GET /api/audio/files` — список файлов `data/audio` через webui ESP32;
- `POST /api/audio/play {name}` — проиграть выбранный файл через ESP32.

- `GET /api/audio/player` — состояние плеера;
- `POST /api/audio/player/{play,pause,resume,stop}` — управление;
- `POST /api/audio/player/seek {position}` — перемотка в секундах.

- `POST /api/assistant/voice_test/stop` — остановить фоновый тест голосов.

### Визуализация звука I2S (окно :8096)

В карточке **Лог-анализатор** страницы супервизора есть кнопки управления
сервисом `03_gui-i2s_audio` (FastAPI):

- `GET /api/i2s_audio/status` — работает ли окно, pid, порт, url;
- `POST /api/i2s_audio/{start|stop|restart}` — запуск/остановка/перезапуск
  (скрипты с role `i2s-audio-start` / `i2s-audio-stop`);
- окно: `http://127.0.0.1:8096/` (порт меняется `I2S_AUDIO_PORT`).

Сервис снимает `.sr` через `POST /api/logic/capture_saleae`, декодирует
I2S (BCLK/WS/SD) и показывает осциллограмму, спектр, метрики и WAV.
В окне :8096 есть живой захват без ограничения по времени — кнопки
**▶ Живой захват** / **■ Стоп** (`POST /api/live/start`, `/api/live/stop`);
по «Стоп» сессия сохраняется в один `session_*.wav` и открывается в окне
для навигации (`GET /api/session/latest`); реальные разрывы между чанками
показаны пунктиром и серой полосой (`gaps`). Размер чанка — «размер чанка»
в GUI или `analyzer.duration_s` в конфиге (50 мс…20 с; 20 с при 8 МГц —
тяжёлый `.sr`). Старые записи/чанки/raw чистятся циклическим буфером
`logs.*`; кнопки **💾 WAV** / **💾 raw** сохраняют выбранное в `data/saved/`
вне ротации (WAV lossless, raw обрезается по окну с сохранением samplerate). Есть также заморозка графика
(**❄ пауза**) и приближение выделенного мышью участка осциллограммы
(колесо — зум, двойной клик — весь), выбор ширины окна просмотра (мс) и
ползунок горизонтальной прокрутки окна.
Захват Saleae Logic16 теперь идёт в бинарный поток на `/dev/shm` и только
потом упаковывается в `.sr`: при 8–16 МГц `sigrok-cli` с прямым srzip-выводом
обрывал 2-секундные захваты (`Device only sent … samples`). Входные линии
и частота в `.sr` сохраняются; проверены 2 с и 20 с при 8 МГц.

Линии анализатора выбираются в `03_gui-i2s_audio/config.yaml`:

```yaml
analyzer:
  signals:
    bclk: 4     # PB3
    ws: 5       # PA15
    sd: 8       # PB4 INMP441
    sd_tx: 9    # PB5 ES8311 DI
```

Подробности — [03_gui-i2s_audio/README.md](../03_gui-i2s_audio/README.md).

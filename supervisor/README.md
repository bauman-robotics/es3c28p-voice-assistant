# supervisor — HTTP-доступ к ESP32 и сборке

Локальный сервис на `127.0.0.1:8095` (порт можно изменить через `SUP_PORT`).
Сделан по образцу супервизора проекта 31. Собирает и прошивает **ESP-IDF**
в профиле ESP32; второй экземпляр (`SUP_BOARD=stm32`) работает с STM32-платой
через UART/ST-Link и веб-интерфейс проекта 31. Старый `supervisor.py` из
проекта 31 больше не нужен.

## Запуск

```bash
cd es3c28p-voice-assistant
./1_supervisor_start.sh       # :8095, pidfile и лог
./0_supervisor_stop.sh
```

Скрипты проверяют поле `project` в `/api/status`: чужой супервизор на порту
не останавливается. Окно супервизора на `:8095` управляет обоими профилями.

Профиль STM32 запускается как второй экземпляр этого же кода:

```bash
SUP_BOARD=stm32 SUP_INSTANCE=stm32 SUP_PORT=8096 .venv/bin/python supervisor/supervisor.py
```

Обычно его поднимает кнопка/лаунчер через `POST /api/services/stm32/start`.
STM32-webui (`31_Dsh_ili9341_stm32f411/webui`) смотрит на него через
`STM32_SUP_URL=http://127.0.0.1:8096`. Сборка/прошивка STM32 в профиле
пока отключена; маршруты UART, ST-Link, изображений, камеры и отладки
доступны. Для ESP32 по-прежнему нужен `:8095`.

## Окно супервизора

`http://127.0.0.1:8095/` — страница с двумя карточками:

- **ESP32-S3** — статус supervisor/webui и кнопки «Запустить сервис»,
  «Остановить», «Открыть окно» (`:8078`);
- **STM32F411** — отдельный supervisor `:8096` и webui `:8077`,
  те же кнопки.

Статус сервисов — `GET /api/services`, управление —
`POST /api/services/{esp32|stm32}/{start|stop|restart}`.
Идентификация портов — `GET /api/boards` (`CMD:id`, для старой STM32
fallback `CMD:micseq`). Порты в webui выбираются автоматически по плате.

Кнопки страницы:

- **Остановить супервизор** — `POST /api/shutdown` (только этот процесс :8095;
  STM32-супервизор :8096 останавливается своей карточкой);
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
- `BOARD=stm32` — старый проект 31 как firmware-каталог, ST-Link/UART,
  без `/api/build` и `/api/flash` (они возвращают «отключено»).

Для `/dev/ttyACM*` baud не входит в ключ фонового читателя: повторное
обращение с другим baud не создаёт второго читателя и не делит поток.
Локальный ESP-IDF тулчейн: `.espressif/`, кэш компонентов — `.cache/component_manager/`.

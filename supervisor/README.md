# supervisor — HTTP-доступ к ESP32 и сборке

Локальный сервис на `127.0.0.1:8095` (порт можно изменить через `SUP_PORT`).
Сделан по образцу супервизора проекта 31, но собирает и прошивает **ESP-IDF**,
а не STM32.

## Запуск

```bash
cd es3c28p-voice-assistant
./1_supervisor_start.sh       # :8095, pidfile и лог
./0_supervisor_stop.sh
```

Скрипты проверяют поле `project` в `/api/status`: если на порту работает
супервизор другого проекта (например, старый STM32-супервизор), новый
не запустится и ничего чужого не остановит. Остановите старый его скриптом.

Для GUI из этого репозитория нужен именно `:8095`: адрес пока зашит в
`webui/app.py` (GUI перенесён без изменений).

## API

Совместим с API, который ожидает `webui`:

- `GET /api/ping`, `/api/status`, `/api/ports`;
- `POST /api/uart/write`, `/api/uart/pull`, `/api/uart/capture`;
- `POST /api/build` → `02_firmware/scripts/1_build.sh`;
- `POST /api/flash` → сборка (если `build=true`) + `02_firmware/scripts/2_flash.sh`;
- `/api/img/*` — COBS-картинки (как в STM32-проекте);
- `/api/shutdown`.

Отличия от STM32-супервизора:

- ST-Link не используется, его маршруты оставлены для совместимости;
- для `/dev/ttyACM*` baud не входит в ключ фонового читателя: повторное
  обращение с другим baud больше не создаёт второго читателя и не делит поток;
- локальный тулчейн: `.espressif/`, кэш компонентов — `.cache/component_manager/`.

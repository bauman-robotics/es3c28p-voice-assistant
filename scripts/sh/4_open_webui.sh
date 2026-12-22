#!/usr/bin/env bash
# role: launcher
# Открыть окно супервизора и окна плат, которые реально подключены.
#   ./scripts/sh/4_open_webui.sh
#   ./scripts/sh/4_open_webui.sh --no-browser
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
SUP_PORT="${SUP_PORT:-8095}"
WEBUI_PORT="${WEBUI_PORT:-8078}"
STM32_WEBUI_PORT="${STM32_WEBUI_PORT:-8077}"
SUP_URL="http://127.0.0.1:$SUP_PORT"
WEBUI_URL="http://127.0.0.1:$WEBUI_PORT"
STM32_WEBUI_URL="http://127.0.0.1:$STM32_WEBUI_PORT"
PY="$ROOT/.venv/bin/python"
APP_DIR="$HOME/.local/share/es3c28p-assistant"
NO_BROWSER=0
[ "${1:-}" = "--no-browser" ] && NO_BROWSER=1

notify() {
  command -v notify-send >/dev/null 2>&1 && \
    notify-send -a "ES3C28P Ассистент" -i "$APP_DIR/voice-assistant-dark-error.svg" "$1" || true
}
fail() { echo "ошибка: $1" >&2; notify "$1"; exit 1; }
alive() { curl -sf --max-time 2 "$1" >/dev/null 2>&1; }
wait_url() {
  local url="$1" i
  for i in $(seq 1 75); do
    alive "$url" && return 0
    sleep 0.2
  done
  return 1
}

# 1. Наш супервизор ESP32 (:8095). Чужой проект на порту не трогаем.
if alive "$SUP_URL/api/ping"; then
  proj=""
  if [ -x "$PY" ]; then
    proj="$(curl -sf --max-time 3 "$SUP_URL/api/status" | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get("project",""))' 2>/dev/null || true)"
  fi
  if [ -n "$proj" ] && [ "$proj" != "$ROOT" ]; then
    fail "порт $SUP_PORT занят другим проектом: $proj"
  fi
else
  "$ROOT/1_supervisor_start.sh" || fail "не удалось запустить supervisor"
fi

# Окно супервизора показываем сразу, не дожидаясь платы.
if [ "$NO_BROWSER" = 0 ]; then
  command -v xdg-open >/dev/null 2>&1 || fail "нет xdg-open"
  xdg-open "$SUP_URL/" >/dev/null 2>&1 || fail "не удалось открыть окно супервизора"
  sleep 0.3
fi

# 2. Определить, какие платы реально подключены (CMD:id / CMD:micseq).
#    Даём USB до ~60 с: плата может определиться уже после запуска супервизора
#    и окна ассистента иначе не откроются (STM32 legacy особенно).
ESP_DEV=""
STM_DEV=""
for _attempt in $(seq 1 120); do
  ESP_DEV=""
  STM_DEV=""
  BOARDS_RAW="$("$PY" "$ROOT/scripts/python/board_ports.py" "$SUP_URL" 2>/dev/null)" \
    || BOARDS_RAW=""
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    set -- $line
    [ "$1" = "esp32" ] && ESP_DEV="${2:-}"
    [ "$1" = "stm32" ] && STM_DEV="${2:-}"
  done <<< "$BOARDS_RAW"
  if [ -n "$ESP_DEV" ] || [ -n "$STM_DEV" ]; then break; fi
  sleep 0.5
done

# 3. ESP32 webui :8078 — только если ESP32 подключена.
if [ -n "$ESP_DEV" ]; then
  if ! alive "$WEBUI_URL/api/state"; then
    "$ROOT/2_webui_start.sh" || fail "не удалось запустить ESP32 webui"
  fi
  wait_url "$WEBUI_URL/api/state" || fail "ESP32 webui не поднялся"
  curl -sf --max-time 5 -X POST "$WEBUI_URL/api/port" \
    -H 'Content-Type: application/json' \
    -d "{\"device\":\"$ESP_DEV\"}" >/dev/null || fail "не удалось выбрать ESP32-порт $ESP_DEV"
fi

# 4. STM32: webui :8077, который смотрит в тот же наш супервизор :8095.
#    Отдельного supervisor :8096 больше нет.
if [ -n "$STM_DEV" ]; then
  curl -sf --max-time 90 -X POST "$SUP_URL/api/services/stm32/start" \
    -H 'Content-Type: application/json' -d '{}' >/dev/null \
    || fail "не удалось запустить STM32-сервис"
  wait_url "$STM32_WEBUI_URL/api/state" || fail "STM32 webui не поднялся"
  curl -sf --max-time 5 -X POST "$STM32_WEBUI_URL/api/port" \
    -H 'Content-Type: application/json' \
    -d "{\"device\":\"$STM_DEV\"}" >/dev/null || fail "не удалось выбрать STM32-порт $STM_DEV"
fi

# 5. Окно супервизора + окна подключённых плат.
if [ "$NO_BROWSER" = 0 ]; then
  if [ -n "$ESP_DEV" ]; then
    xdg-open "$WEBUI_URL/" >/dev/null 2>&1 || fail "не удалось открыть окно ESP32"
    sleep 0.2
  fi
  if [ -n "$STM_DEV" ]; then
    xdg-open "$STM32_WEBUI_URL/" >/dev/null 2>&1 || fail "не удалось открыть окно STM32"
  fi
fi

echo "супервизор: $SUP_URL/"
if [ -n "$ESP_DEV" ]; then echo "ESP32:      $WEBUI_URL/  порт $ESP_DEV"; fi
if [ -n "$STM_DEV" ]; then echo "STM32:      $STM32_WEBUI_URL/  порт $STM_DEV  supervisor $SUP_URL"; fi
if [ -z "$ESP_DEV" ] && [ -z "$STM_DEV" ]; then echo "платы не найдены: открыто только окно супервизора"; fi

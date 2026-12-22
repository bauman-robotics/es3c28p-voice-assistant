#!/usr/bin/env bash
# Локальный STM32 webui проекта 42 (порт 8077). Запускается супервизором.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY="${PYTHON:-python3}"
PORT="${STM32_WEBUI_PORT:-8077}"
INSTANCE="${STM32_WEBUI_INSTANCE:-main}"
if [[ "$INSTANCE" == "main" ]]; then
  LOG="$HERE/logs/webui.log"
  PID="$HERE/run/webui.pid"
else
  LOG="$HERE/logs/webui-$INSTANCE.log"
  PID="$HERE/run/webui-$INSTANCE.pid"
fi
mkdir -p "$HERE/logs" "$HERE/run"
if [[ -f "$PID" ]] && kill -0 "$(cat "$PID")" 2>/dev/null; then
  echo "уже запущен, pid $(cat "$PID")"; exit 0
fi
# Окно одно на обе платы: общий webui/app.py, профиль STM32 через BOARD.
TITLE="${STM32_WEBUI_TITLE:-}"
if [[ -z "$TITLE" ]]; then
  if [[ "$INSTANCE" == "main" ]]; then TITLE="stm32_макет"; else TITLE="stm32_старая"; fi
fi
nohup env BOARD=stm32 STM32_SUP_URL="${STM32_SUP_URL:-http://127.0.0.1:8095}" \
  STM32_PROJECT="${STM32_PROJECT:-/home/ypc/projects/31_Dsh_ili9341_stm32f411}" \
  STM32_WEBUI_TITLE="$TITLE" \
  "$PY" "$ROOT/webui/app.py" --port "$PORT" >> "$LOG" 2>&1 &
echo $! > "$PID"
sleep 2
if kill -0 "$(cat "$PID")" 2>/dev/null; then
  echo "веб-интерфейс STM32: http://127.0.0.1:$PORT (pid $(cat "$PID"))"
else
  echo "STM32 webui не стартовал, лог $LOG"; tail -30 "$LOG"; exit 1
fi

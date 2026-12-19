#!/usr/bin/env bash
# role: webui-start
# Запуск перенесённого веб-интерфейса (FastAPI + uvicorn).
# По умолчанию 127.0.0.1:8078, чтобы не конфликтовать со старым GUI :8077.
#   ./2_webui_start.sh
#   WEBUI_PORT=8079 ./2_webui_start.sh
set -euo pipefail

case "${1:-}" in
-h|--help)
  sed -n '2,6p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 0
  ;;
esac

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${PYTHON:-$HERE/.venv/bin/python}"
[ -x "$PY" ] || { echo "нет $HERE/.venv/bin/python" >&2; exit 1; }
PORT="${WEBUI_PORT:-8078}"
LOG="$HERE/webui/logs/webui.log"
PID="$HERE/webui/run/webui.pid"
mkdir -p "$HERE/webui/logs" "$HERE/webui/run"

if curl -sf --max-time 2 "http://127.0.0.1:$PORT/api/state" >/dev/null 2>&1; then
  echo "уже запущен на :$PORT"
  exit 0
fi
if [[ -f "$PID" ]] && kill -0 "$(cat "$PID")" 2>/dev/null; then
  echo "уже запущен, pid $(cat "$PID")"
  exit 0
fi
nohup "$PY" "$HERE/webui/app.py" --port "$PORT" >>"$LOG" 2>&1 &
echo $! >"$PID"
sleep 2
if kill -0 "$(cat "$PID")" 2>/dev/null; then
  echo "веб-интерфейс: http://127.0.0.1:$PORT  (pid $(cat "$PID"))"
  echo "супервизор в GUI: http://127.0.0.1:8095 (задаётся в webui/app.py)"
else
  echo "не стартовал, смотрите $LOG" >&2
  tail -20 "$LOG" >&2
  exit 1
fi

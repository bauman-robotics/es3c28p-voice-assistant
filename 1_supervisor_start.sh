#!/usr/bin/env bash
# role: supervisor-start
# Поднять супервизор проекта es3c28p-voice-assistant (по умолчанию :8095).
# Если порт занят другим проектом — не убивает его, а сообщает об этом.
#   ./1_supervisor_start.sh              # :8095
#   SUP_PORT=8096 ./1_supervisor_start.sh
set -euo pipefail

case "${1:-}" in
-h|--help)
  sed -n '2,6p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 0
  ;;
esac

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${SUP_PORT:-8095}"
URL="http://127.0.0.1:$PORT"
PY="${PYTHON:-$HERE/.venv/bin/python}"
[ -x "$PY" ] || { echo "нет $HERE/.venv/bin/python; установите: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2; exit 1; }
LOG="$HERE/supervisor/logs/supervisor.log"
PIDFILE="$HERE/supervisor/run/supervisor.pid"
mkdir -p "$HERE/supervisor/logs" "$HERE/supervisor/run" "$HERE/supervisor/data/debug"

alive() { curl -sf --max-time 1 "$URL/api/ping" >/dev/null 2>&1; }
if alive; then
  proj="$(curl -sf --max-time 3 "$URL/api/status" | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get("project",""))' 2>/dev/null || true)"
  if [ "$proj" != "$HERE" ]; then
    echo "порт $PORT занят другим проектом: ${proj:-?}" >&2
    echo "остановите его его скриптом; этот супервизор не убивает чужие сервисы" >&2
    exit 1
  fi
  SUP_PORT="$PORT" "$HERE/0_supervisor_stop.sh" >/dev/null
fi
rm -f "$PIDFILE"

"$PY" -c 'import serial' >/dev/null 2>&1 || { echo "нет pyserial в $PY" >&2; exit 1; }

: >>"$LOG"
echo "--- $(date -Is) старт ---" >>"$LOG"
nohup "$PY" "$HERE/supervisor/supervisor.py" --port "$PORT" >>"$LOG" 2>&1 &
pid=$!
echo "$pid" >"$PIDFILE"

for _ in $(seq 1 75); do
  if alive; then break; fi
  if ! kill -0 "$pid" 2>/dev/null; then
    echo "супервизор упал при старте, лог:" >&2
    tail -20 "$LOG" >&2
    rm -f "$PIDFILE"
    exit 1
  fi
  sleep 0.2
done
if ! alive; then
  echo "не дождались $URL, лог:" >&2
  tail -20 "$LOG" >&2
  exit 1
fi

echo "супервизор: $URL  (pid $(cat "$PIDFILE"))"
echo "проект:     $HERE"
echo "лог:        $LOG"
echo "порт платы: выберите /dev/ttyACM*; в списке должны быть оба устройства"

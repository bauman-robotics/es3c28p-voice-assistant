#!/usr/bin/env bash
# role: supervisor-stop
# Остановить супервизор проекта es3c28p-voice-assistant (по умолчанию :8095).
# На порту проверяется project из /api/status; чужой супервизор не трогается.
#   ./0_supervisor_stop.sh              # :8095
#   SUP_PORT=8096 ./0_supervisor_stop.sh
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
[ -x "$PY" ] || PY=python3

alive() { curl -sf --max-time 1 "$URL/api/ping" >/dev/null 2>&1; }
if ! alive; then
  echo "супервизор на $URL не запущен"
  rm -f "$HERE/supervisor/run/supervisor.pid"
  exit 0
fi

proj="$(curl -sf --max-time 3 "$URL/api/status" | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get("project",""))' 2>/dev/null || true)"
if [ "$proj" != "$HERE" ]; then
  echo "на $URL работает другой проект: ${proj:-?} — не трогаю" >&2
  echo "остановите его его скриптом или задайте SUP_PORT" >&2
  exit 1
fi

pid="$(curl -sf --max-time 2 "$URL/api/ping" | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get("pid",""))' 2>/dev/null || true)"
echo "останавливаю супервизор pid=${pid:-?} ($URL)"
if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
  kill -TERM "$pid" 2>/dev/null || true
  for _ in $(seq 1 150); do alive || break; sleep 0.1; done
fi
if alive; then
  curl -sf --max-time 3 -X POST "$URL/api/shutdown" >/dev/null 2>&1 || true
  for _ in $(seq 1 150); do alive || break; sleep 0.1; done
fi
if alive && [ -n "$pid" ]; then
  kill -KILL "$pid" 2>/dev/null || true
  sleep 0.2
fi
rm -f "$HERE/supervisor/run/supervisor.pid"
if alive; then echo "не удалось остановить $URL" >&2; exit 1; fi
echo "остановлен"

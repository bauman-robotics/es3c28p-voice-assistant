#!/usr/bin/env bash
# role: webui-stop
# Остановить веб-интерфейс проекта (по умолчанию :8078).
# Ищет процесс по pidfile, а если pidfile потерян — по слушающему TCP-порту
# (lsof/fuser). Это важно, когда GUI запущен не через этот скрипт.
#   ./3_webui_stop.sh
#   WEBUI_PORT=8079 ./3_webui_stop.sh
set -euo pipefail
case "${1:-}" in
-h|--help)
  sed -n '2,6p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 0
  ;;
esac
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${WEBUI_PORT:-8078}"
PIDFILE="$HERE/webui/run/webui.pid"

pids=""
if [[ -f "$PIDFILE" ]]; then
  pid="$(cat "$PIDFILE" 2>/dev/null || true)"
  if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
    pids="$pid"
  fi
fi
if [[ -z "$pids" ]] && command -v lsof >/dev/null 2>&1; then
  pids="$(lsof -t -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null || true)"
fi
if [[ -z "$pids" ]] && command -v fuser >/dev/null 2>&1; then
  pids="$(fuser -n tcp "$PORT" 2>/dev/null || true)"
fi

if [[ -z "$pids" ]]; then
  echo "веб-интерфейс на :$PORT не запущен"
  rm -f "$PIDFILE"
  exit 0
fi

for pid in $pids; do
  kill "$pid" 2>/dev/null || true
done
for _ in $(seq 1 20); do
  alive=0
  for pid in $pids; do
    if kill -0 "$pid" 2>/dev/null; then alive=1; fi
  done
  [[ "$alive" == 0 ]] && break
  sleep 0.1
done
for pid in $pids; do
  if kill -0 "$pid" 2>/dev/null; then kill -KILL "$pid" 2>/dev/null || true; fi
done
rm -f "$PIDFILE"
echo "веб-интерфейс на :$PORT остановлен (pid $(echo "$pids" | tr '\n' ' '))"

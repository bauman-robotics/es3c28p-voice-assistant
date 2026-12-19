#!/usr/bin/env bash
# role: webui-stop
# Остановить веб-интерфейс, запущенный 2_webui_start.sh.
set -euo pipefail
case "${1:-}" in
-h|--help)
  sed -n '2,3p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 0
  ;;
esac
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID="$HERE/webui/run/webui.pid"
if [[ -f "$PID" ]] && kill -0 "$(cat "$PID")" 2>/dev/null; then
  kill "$(cat "$PID")" && echo "веб-интерфейс остановлен"
else
  echo "веб-интерфейс не запущен"
fi
rm -f "$PID"

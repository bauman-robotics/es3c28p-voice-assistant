#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTANCE="${STM32_WEBUI_INSTANCE:-main}"
if [[ "$INSTANCE" == "main" ]]; then
  PID="$HERE/run/webui.pid"
else
  PID="$HERE/run/webui-$INSTANCE.pid"
fi
if [[ -f "$PID" ]] && kill -0 "$(cat "$PID")" 2>/dev/null; then
  kill "$(cat "$PID")" || true
  echo "остановлен"
else
  echo "не запущен"
fi
rm -f "$PID"

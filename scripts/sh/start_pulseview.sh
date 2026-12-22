#!/usr/bin/env bash
# Запустить родное GUI лог-анализатора PulseView (sigrok) на рабочем столе.
#   ./scripts/sh/start_pulseview.sh
#   PULSEVIEW_DRIVER=saleae-logic16 ./scripts/sh/start_pulseview.sh
set -euo pipefail
if ! command -v pulseview >/dev/null 2>&1; then
  echo "pulseview не установлен (sudo apt install pulseview)" >&2
  exit 1
fi
if pgrep -x pulseview >/dev/null 2>&1; then
  echo "PulseView уже запущен"
  exit 0
fi
export DISPLAY="${DISPLAY:-:0}"
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
DRIVER="${PULSEVIEW_DRIVER:-saleae-logic16}"
nohup pulseview -d "$DRIVER" "$@" >/tmp/pulseview.log 2>&1 &
echo $! >/tmp/pulseview.pid
echo "PulseView запущен (pid $(cat /tmp/pulseview.pid), драйвер $DRIVER)"

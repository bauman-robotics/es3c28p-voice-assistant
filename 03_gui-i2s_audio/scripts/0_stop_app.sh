#!/usr/bin/env bash
# role: i2s-audio-stop   (по этой метке супервизор и старт находят скрипт)
# Остановка окна визуализации звука I2S (03_gui-i2s_audio/app.py).
#
#   scripts/0_stop_app.sh              — остановить на :8096
#   scripts/0_stop_app.sh --port 8096  — другой порт
#   scripts/0_stop_app.sh --check      — только показать, кто слушает порт
#
# Порядок: POST /api/shutdown -> TERM -> KILL -> проверка, что порт свободен.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HERE="$(cd "$SCRIPT_DIR/.." && pwd)"
APP="$HERE/app.py"
PIDFILE="$HERE/run/i2s_audio.pid"
PORT="${I2S_AUDIO_PORT:-8096}"
MODE="stop"

while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="${2:?нужен номер порта}"; shift 2 ;;
    --check|--status) MODE="check"; shift ;;
    -h|--help) sed -n '2,8p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "неизвестный аргумент: $1" >&2; exit 2 ;;
  esac
done

ok()   { printf '  \033[32m[ ok ]\033[0m %s\n' "$*"; }
err()  { printf '  \033[31m[FAIL]\033[0m %s\n' "$*"; }

alive() { curl -sf --max-time 1 "http://127.0.0.1:$PORT/api/status" >/dev/null 2>&1; }

# pid из pidfile (если это действительно наш app.py)
pidfile_pid() {
  local pid
  [ -f "$PIDFILE" ] || return 0
  pid="$(cat "$PIDFILE" 2>/dev/null || true)"
  [ -n "$pid" ] || return 0
  kill -0 "$pid" 2>/dev/null || return 0
  if tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -q "$APP"; then
    echo "$pid"
  fi
}

# найти python-процессы именно этого app.py с нашим --port (или без --port = 8096)
app_pids() {
  local d pid arg has_port
  for d in /proc/[0-9]*; do
    pid="${d#/proc/}"
    [ -r "$d/cmdline" ] || continue
    local -a args=()
    mapfile -d '' -t args < "$d/cmdline" 2>/dev/null || continue
    [ ${#args[@]} -ge 2 ] || continue
    case "${args[0]}" in
      *python*) ;;
      *) continue ;;
    esac
    has_port=0
    for arg in "${args[@]}"; do
      case "$arg" in
        "$APP") has_port=1 ;;
      esac
    done
    [ "$has_port" = 1 ] || continue
    has_port=0
    for ((i=0; i<${#args[@]}; i++)); do
      if [ "${args[$i]}" = "--port" ] && [ "${args[$((i+1))]:-}" = "$PORT" ]; then
        has_port=1
      fi
      if [ "${args[$i]}" = "--port=$PORT" ]; then has_port=1; fi
    done
    # без --port приложение слушает 8096
    if [ "$has_port" = 0 ] && [ "$PORT" = "8096" ]; then
      local explicit=0
      for arg in "${args[@]}"; do
        case "$arg" in --port|--port=*) explicit=1 ;; esac
      done
      [ "$explicit" = 0 ] && has_port=1
    fi
    [ "$has_port" = 1 ] && echo "$pid"
  done | sort -u
}

echo "== окно I2S: порт $PORT =="

if [ "$MODE" = "check" ]; then
  if alive; then ok "работает: http://127.0.0.1:$PORT"; else echo "  остановлено"; fi
  pids="$(app_pids)"
  [ -n "$pids" ] && echo "  pid: $(echo "$pids" | tr '\n' ' ')"
  exit 0
fi

if ! alive && [ -z "$(pidfile_pid)" ] && [ -z "$(app_pids)" ]; then
  ok "не запущен — останавливать нечего"
  rm -f "$PIDFILE"
  exit 0
fi

if alive; then
  curl -sf --max-time 2 -X POST "http://127.0.0.1:$PORT/api/shutdown" \
    -H 'Content-Type: application/json' -d '{}' >/dev/null 2>&1 || true
  for _ in $(seq 1 30); do alive || break; sleep 0.1; done
fi

pids="$(app_pids)"
[ -n "$(pidfile_pid)" ] && pids="$pids $(pidfile_pid)"
for pid in $(echo "$pids" | tr ' ' '\n' | sort -u); do
  [ -n "$pid" ] || continue
  kill -0 "$pid" 2>/dev/null || continue
  kill -TERM "$pid" 2>/dev/null || true
  for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.1; done
  if kill -0 "$pid" 2>/dev/null; then
    kill -KILL "$pid" 2>/dev/null || true
  fi
done
rm -f "$PIDFILE"

if alive; then err "не удалось остановить http://127.0.0.1:$PORT"; exit 1; fi
ok "остановлен"

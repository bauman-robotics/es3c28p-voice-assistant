#!/usr/bin/env bash
# role: i2s-audio-start   (по этой метке супервизор и остановка находят скрипт)
# Запуск окна визуализации звука I2S (03_gui-i2s_audio/app.py).
#
#   scripts/1_start_app.sh              — поднять в фоне (старый экземпляр перезапустится)
#   scripts/1_start_app.sh --fg         — запустить в текущем терминале (Ctrl+C — стоп)
#   scripts/1_start_app.sh --port 8096  — другой порт
#   scripts/1_start_app.sh --keep       — если уже запущен, ничего не делать
#   scripts/1_start_app.sh --check      — только проверки, ничего не запускать
#
# Лог: logs/i2s_audio.log, pid: run/i2s_audio.pid. Остановка: скрипт роли i2s-audio-stop.
set -uo pipefail

case "${1:-}" in
  -h|--help)
    sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HERE="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"

if [ -n "${GUI_PY:-}" ]; then
  PY="$GUI_PY"
elif [ -x "$ROOT/.venv/bin/python" ]; then
  PY="$ROOT/.venv/bin/python"
elif [ -x "$HERE/.venv/bin/python" ]; then
  PY="$HERE/.venv/bin/python"
else
  PY="python3"
fi

APP="$HERE/app.py"
CONF="${I2S_AUDIO_CONFIG:-$HERE/config.yaml}"
LOGDIR="$HERE/logs"
LOG="$LOGDIR/i2s_audio.log"
PIDFILE="$HERE/run/i2s_audio.pid"
PORT="${I2S_AUDIO_PORT:-8096}"
SUP_URL="${SUP_URL:-http://127.0.0.1:8095}"
MODE="bg"
KEEP=0

while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="${2:?нужен номер порта}"; shift 2 ;;
    --fg|--foreground) MODE="fg"; shift ;;
    --bg|--background) MODE="bg"; shift ;;
    --keep) KEEP=1; shift ;;
    --check|--check-only) MODE="check"; shift ;;
    -h|--help) sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "неизвестный аргумент: $1" >&2; exit 2 ;;
  esac
done

ok()   { printf '  \033[32m[ ok ]\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m[ !! ]\033[0m %s\n' "$*"; }
err()  { printf '  \033[31m[FAIL]\033[0m %s\n' "$*"; }

alive() { curl -sf --max-time 1 "http://127.0.0.1:$PORT/api/status" >/dev/null 2>&1; }

PROBLEMS=0
echo "== проверка окружения =="
[ -x "$PY" ] && ok "python: $PY" || { err "нет $PY (создайте venv: python3 -m venv .venv)"; PROBLEMS=$((PROBLEMS+1)); }
[ -f "$APP" ] && ok "приложение: $APP" || { err "нет $APP"; PROBLEMS=$((PROBLEMS+1)); }
[ -f "$CONF" ] && ok "конфиг: $CONF" || warn "нет $CONF — будут значения по умолчанию"

if [ -x "$PY" ]; then
  missing="$("$PY" - <<'PYEOF' 2>/dev/null
mods = []
for name in ("fastapi", "uvicorn", "yaml", "numpy"):
    try:
        __import__(name)
    except Exception:
        mods.append(name)
print(" ".join(mods))
PYEOF
)"
  if [ -n "$missing" ]; then
    err "нет модулей: $missing (pip install -r requirements.txt)"
    PROBLEMS=$((PROBLEMS+1))
  else
    ok "зависимости на месте (fastapi, uvicorn, yaml, numpy)"
  fi
fi

if curl -sf --max-time 2 "$SUP_URL/api/ping" >/dev/null 2>&1; then
  ok "супервизор отвечает: $SUP_URL"
else
  warn "супервизор $SUP_URL не отвечает — захват не будет работать"
  warn "поднимите: ./1_supervisor_start.sh в терминале пользователя"
fi

echo "== итог: проблем $PROBLEMS =="
[ "$MODE" = "check" ] && exit $([ "$PROBLEMS" -eq 0 ] && echo 0 || echo 1)
[ "$PROBLEMS" -eq 0 ] || { err "исправьте замечания"; exit 1; }

mkdir -p "$LOGDIR" "$HERE/run" "$HERE/data/audio"

if alive; then
  if [ "$KEEP" = "1" ]; then
    ok "уже работает на :$PORT — http://127.0.0.1:$PORT"
    exit 0
  fi
  echo "== на :$PORT уже работает — перезапускаю =="
  stop_sh="$(grep -l '^# role: i2s-audio-stop' "$SCRIPT_DIR"/*.sh 2>/dev/null | head -1)"
  if [ -n "$stop_sh" ]; then
    I2S_AUDIO_PORT="$PORT" "$stop_sh" --port "$PORT" 2>/dev/null | sed 's/^/   /'
  fi
  for _ in $(seq 1 50); do alive || break; sleep 0.1; done
  if alive; then
    err "порт $PORT всё ещё занят — остановите вручную"
    exit 1
  fi
fi

export I2S_AUDIO_PORT="$PORT"
export SUP_URL="$SUP_URL"
export I2S_AUDIO_CONFIG="$CONF"

if [ "$MODE" = "fg" ]; then
  echo "==> запуск в текущем терминале (Ctrl+C — остановка)"
  exec "$PY" "$APP" --port "$PORT" --config "$CONF"
fi

: >>"$LOG"
echo "--- $(date -Is) старт :$PORT ---" >>"$LOG"
nohup "$PY" "$APP" --port "$PORT" --config "$CONF" >>"$LOG" 2>&1 &
pid=$!
echo "$pid" >"$PIDFILE"

for _ in $(seq 1 75); do
  if alive; then break; fi
  if ! kill -0 "$pid" 2>/dev/null; then
    err "сервис упал при старте, лог:"
    tail -20 "$LOG" | sed 's/^/   /'
    rm -f "$PIDFILE"
    exit 1
  fi
  sleep 0.2
done
if ! alive; then
  err "не дождались http://127.0.0.1:$PORT, лог:"
  tail -20 "$LOG" | sed 's/^/   /'
  exit 1
fi

echo "-- сервис --"
echo "  http://127.0.0.1:$PORT  (pid $pid)"
echo "  лог:        $LOG"
echo "  конфиг:     $CONF"
echo "-- окружение --"
echo "  супервизор: $SUP_URL"
echo "  захват:     POST $SUP_URL/api/logic/capture_saleae (Saleae Logic16)"

#!/usr/bin/env bash
# role: launcher
# Поднять supervisor + webui (только если их нет) и открыть вкладку браузера.
#   ./scripts/sh/4_open_webui.sh
#   ./scripts/sh/4_open_webui.sh --no-browser
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
SUP_PORT="${SUP_PORT:-8095}"
WEBUI_PORT="${WEBUI_PORT:-8078}"
SUP_URL="http://127.0.0.1:$SUP_PORT"
WEBUI_URL="http://127.0.0.1:$WEBUI_PORT"
PY="$ROOT/.venv/bin/python"
APP_DIR="$HOME/.local/share/es3c28p-assistant"
NO_BROWSER=0
[ "${1:-}" = "--no-browser" ] && NO_BROWSER=1

notify() {
  command -v notify-send >/dev/null 2>&1 && \
    notify-send -a "ES3C28P Ассистент" -i "$APP_DIR/voice-assistant-dark-error.svg" "$1" || true
}

fail() {
  echo "ошибка: $1" >&2
  notify "$1"
  exit 1
}

alive() { curl -sf --max-time 2 "$1" >/dev/null 2>&1; }

# 1. supervisor — если жив, проверяем, что это наш проект; иначе запускаем.
if alive "$SUP_URL/api/ping"; then
  proj=""
  if [ -x "$PY" ]; then
    proj="$(curl -sf --max-time 3 "$SUP_URL/api/status" | "$PY" -c 'import json,sys; print(json.load(sys.stdin).get("project",""))' 2>/dev/null || true)"
  fi
  if [ -n "$proj" ] && [ "$proj" != "$ROOT" ]; then
    fail "порт $SUP_PORT занят другим проектом: $proj"
  fi
else
  "$ROOT/1_supervisor_start.sh" || fail "не удалось запустить supervisor"
fi

# 2. webui — 2_webui_start.sh идемпотентен и не перезапускает живой сервис.
if ! alive "$WEBUI_URL/api/state"; then
  "$ROOT/2_webui_start.sh" || fail "не удалось запустить webui"
fi

# 3. дождаться готовности API веб-интерфейса.
ok=0
for _ in $(seq 1 75); do
  if alive "$WEBUI_URL/api/state"; then ok=1; break; fi
  sleep 0.2
done
[ "$ok" = 1 ] || fail "webui не поднялся на $WEBUI_URL"

# 4. вкладка браузера (Firefox через xdg-open).
if [ "$NO_BROWSER" = 0 ]; then
  command -v xdg-open >/dev/null 2>&1 || fail "нет xdg-open"
  xdg-open "$WEBUI_URL/" >/dev/null 2>&1 || fail "не удалось открыть браузер"
fi
echo "готово: $SUP_URL  $WEBUI_URL"

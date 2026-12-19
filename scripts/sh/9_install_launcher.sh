#!/usr/bin/env bash
# Установить иконку-лаунчер ES3C28P в Dock GNOME и autostart индикатора.
# Иконка открывает supervisor + webui и вкладку Firefox с http://127.0.0.1:8078/.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "$SCRIPT_DIR/../.." && pwd)"
APP_DIR="$HOME/.local/share/es3c28p-assistant"
APPS_DIR="$HOME/.local/share/applications"
AUTOSTART_DIR="$HOME/.config/autostart"
APP_ID="es3c28p-assistant.desktop"

mkdir -p "$APP_DIR" "$APPS_DIR" "$AUTOSTART_DIR"

# Останавливаем старый экземпляр только нашего daemon.
pkill -f "$APP_DIR/webui-icon-daemon.py" 2>/dev/null || true

install -m 644 "$PROJECT_DIR"/assets/icons/voice-assistant-dark*.svg "$APP_DIR/"
install -m 755 "$PROJECT_DIR/scripts/python/webui-icon-daemon.py" "$APP_DIR/webui-icon-daemon.py"

cat > "$APPS_DIR/$APP_ID" <<DESK
[Desktop Entry]
Type=Application
Name=ES3C28P Ассистент
Comment=Запустить supervisor, webui и открыть вкладку браузера
Exec=$PROJECT_DIR/scripts/sh/4_open_webui.sh
Icon=$APP_DIR/voice-assistant-dark.svg
Terminal=false
Categories=AudioVideo;Utility;
StartupNotify=true
DESK
chmod 644 "$APPS_DIR/$APP_ID"
update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true

cat > "$AUTOSTART_DIR/es3c28p-icon.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=ES3C28P status icon
Exec=/usr/bin/python3 $APP_DIR/webui-icon-daemon.py
NoDisplay=true
X-GNOME-Autostart-enabled=true
DESK
chmod 644 "$AUTOSTART_DIR/es3c28p-icon.desktop"

/usr/bin/python3 "$APP_DIR/webui-icon-daemon.py" --once >/dev/null 2>&1 || true
setsid /usr/bin/python3 "$APP_DIR/webui-icon-daemon.py" >/dev/null 2>&1 < /dev/null &

# Закрепить ярлык в левой панели GNOME (Ubuntu Dock).
python3 - "$APP_ID" <<'PY'
import ast
import subprocess
import sys

app = sys.argv[1]
try:
    out = subprocess.check_output(
        ["gsettings", "get", "org.gnome.shell", "favorite-apps"],
        text=True, stderr=subprocess.DEVNULL).strip()
    favs = ast.literal_eval(out)
    if not isinstance(favs, list):
        favs = []
except Exception:
    favs = []

if app not in favs:
    favs.append(app)
    subprocess.run(["gsettings", "set", "org.gnome.shell", "favorite-apps",
                    str(favs)], check=False)
    print("добавлено в Dock:", app)
else:
    print("уже в Dock:", app)
PY

echo "установлено: $APPS_DIR/$APP_ID"
echo "иконки:     $APP_DIR/voice-assistant-dark*.svg"
echo "запуск:     $PROJECT_DIR/scripts/sh/4_open_webui.sh"

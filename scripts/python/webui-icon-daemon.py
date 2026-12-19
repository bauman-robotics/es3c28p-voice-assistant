#!/usr/bin/env python3
"""Обновляет иконку .desktop по состоянию supervisor и webui.

Иконка содержит две точки: supervisor (слева) и webui/окно (справа):
  зелёная — сервис работает, серая — не запущен, жёлтая — не запущен/ошибка.
"""
from __future__ import annotations

import argparse
import fcntl
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

APP_DIR = Path.home() / ".local/share/es3c28p-assistant"
DESKTOP = Path.home() / ".local/share/applications/es3c28p-assistant.desktop"
LOCK = APP_DIR / ".icon-daemon.lock"
SUP_URL = "http://127.0.0.1:8095/api/ping"
WEB_URLS = (
    "http://127.0.0.1:8078/api/state",  # ESP32 webui
    "http://127.0.0.1:8077/api/state",  # STM32 webui
)

STATES = {
    "on": ("voice-assistant-dark-on.svg",
           "супервизор: работает · окна плат: работают"),
    "webui-off": ("voice-assistant-dark-webui-off.svg",
                  "супервизор: работает · окна плат: не запущены"),
    "supervisor-off": ("voice-assistant-dark-supervisor-off.svg",
                       "супервизор: не запущен · окно: работает"),
    "off": ("voice-assistant-dark-off.svg",
            "супервизор: не запущен · окно: не запущено"),
    "error": ("voice-assistant-dark-error.svg",
              "ошибка проверки сервисов"),
}


def probe(url: str) -> str:
    try:
        with urllib.request.urlopen(url, timeout=2):
            return "ok"
    except urllib.error.HTTPError:
        return "error"
    except (urllib.error.URLError, TimeoutError, OSError):
        return "down"
    except Exception:                                # noqa: BLE001
        return "error"


def _probe_web() -> str:
    res = [probe(u) for u in WEB_URLS]
    if "ok" in res:
        return "ok"
    return "error" if "error" in res else "down"


def read_state() -> str:
    sup, web = probe(SUP_URL), _probe_web()
    if sup == "ok" and web == "ok":
        return "on"
    if sup == "ok" and web == "down":
        return "webui-off"
    if sup == "down" and web == "ok":
        return "supervisor-off"
    if sup == "down" and web == "down":
        return "off"
    return "error"


def set_icon(state: str) -> None:
    icon, comment = STATES.get(state, STATES["error"])
    try:
        text = DESKTOP.read_text(encoding="utf-8")
    except OSError:
        return
    new = re.sub(r"^Icon=.*$", f"Icon={APP_DIR / icon}", text, flags=re.M)
    new = re.sub(r"^Comment=.*$", f"Comment={comment}", new, flags=re.M)
    if "Comment=" not in new:
        new = new.rstrip() + f"\nComment={comment}\n"
    # Не перезаписываем .desktop каждые 2 секунды: иначе GNOME Dock
    # перечитывает ярлык и иконка мигает. Пишем только при смене состояния.
    if new != text:
        DESKTOP.write_text(new, encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()
    APP_DIR.mkdir(parents=True, exist_ok=True)
    if a.once:
        st = read_state()
        set_icon(st)
        print(st)
        return 0
    lock_fh = open(LOCK, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0
    while True:
        try:
            set_icon(read_state())
        except Exception:                            # noqa: BLE001
            pass
        time.sleep(2)


if __name__ == "__main__":
    sys.exit(main())

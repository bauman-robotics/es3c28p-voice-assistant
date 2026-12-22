#!/usr/bin/env python3
"""Напечатать платы: esp32 / stm32 (макет) / stm32_old (старая).

Старая плата определяется по USB-серийнику 002E001A...; макетная —
002B004D... (иначе любой stm32 без метки old остаётся основным).
"""
from __future__ import annotations

import json
import sys
import urllib.request

base = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8095").rstrip("/")
try:
    with urllib.request.urlopen(base + "/api/boards", timeout=15) as r:
        data = json.load(r)
except Exception as e:                               # noqa: BLE001
    print(f"ошибка запроса {base}/api/boards: {e}", file=sys.stderr)
    sys.exit(1)
OLD_STM_SERIAL = "002E001A3535511836323431"
for p in data.get("ports", []):
    board = p.get("board")
    dev = p.get("device")
    if board == "stm32":
        serial = str(p.get("usb_serial") or "")
        board = "stm32_old" if serial == OLD_STM_SERIAL else "stm32"
    if board in ("esp32", "stm32", "stm32_old") and dev:
        print(board, dev)

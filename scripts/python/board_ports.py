#!/usr/bin/env python3
"""Напечатать определённые платы: `esp32 /dev/ttyACM0` / `stm32 /dev/ttyACM1`."""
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
for p in data.get("ports", []):
    board = p.get("board")
    dev = p.get("device")
    if board in ("esp32", "stm32") and dev:
        print(board, dev)

#!/usr/bin/env python3
"""Захват со второй платы (STM32) с синхронным запуском спикера ESP32.

Пример:
  .venv/bin/python tools/capture_speaker.py \
      --url http://127.0.0.1:8078/api/speaker/play --json '{"id":"hello"}' \
      --sec 8 --out data/compare/stm_voice_hello.wav

Запуск триггера происходит после первого кадра M... от STM32, поэтому
запись не зависит от задержки настройки потока.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_esp32 as ck


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sup", default="http://127.0.0.1:8095")
    ap.add_argument("--port", default="/dev/ttyACM1", help="STM32 (вторая плата)")
    ap.add_argument("--baud", type=int, default=512000)
    ap.add_argument("--sec", type=float, default=8.0)
    ap.add_argument("--gain", type=int, default=5)
    ap.add_argument("--url", required=True, help="URL триггера, например .../api/speaker/play")
    ap.add_argument("--json", default="{}", help="JSON тела POST")
    ap.add_argument("--out", required=True)
    ap.add_argument("--vosk", action="store_true")
    a = ap.parse_args()

    sup, port, baud = a.sup, a.port, a.baud
    ck.command(sup, port, baud, f"CMD:micgain {a.gain}", "усиление", 3.0)
    ck.command(sup, port, baud, "CMD:micrun", "такт", 3.0)
    m = ck.mark(sup, port, baud)
    ck.send(sup, port, baud, "CMD:micstream 1\n")

    samples: list[int] = []
    pend = ""
    t0 = time.time()
    started = False
    trig: dict = {}

    def trigger():
        try:
            body = json.loads(a.json) if a.json else None
            data = None if body is None else json.dumps(body).encode()
            req = urllib.request.Request(
                a.url, data=data,
                headers={"Content-Type": "application/json"},
                method="POST" if body is not None else "GET")
            with urllib.request.urlopen(req, timeout=120) as r:
                trig["text"] = r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            trig["error"] = repr(e)

    try:
        while time.time() - t0 < a.sec:
            r = ck.pull(sup, port, baud, m)
            m = r.get("to", m)
            chunk = pend + (r.get("text") or "").replace("\r", "")
            *lines, pend = chunk.split("\n")
            for ln in lines:
                mm = ck.LINE_RE.match(ln.strip())
                if not mm:
                    continue
                if not started:
                    started = True
                    threading.Thread(target=trigger, daemon=True).start()
                hx = mm.group(1)
                for i in range(0, len(hx), 4):
                    v = int(hx[i:i + 4], 16)
                    samples.append(v - 0x10000 if v & 0x8000 else v)
            time.sleep(0.005)
    finally:
        ck.send(sup, port, baud, "CMD:micstream 0\nCMD:micstop\n")
        time.sleep(0.2)

    x = np.asarray(samples, dtype=np.int16)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(ck.BOARD_RATE)
        w.writeframes(x.tobytes())
    print(f"[capture] {len(x)} отсч. = {len(x) / ck.BOARD_RATE:.2f} с, "
          f"триггер={'да' if started else 'НЕТ'}")
    if trig:
        print("[trigger]", trig.get("text") or trig.get("error"))
    if a.vosk:
        model = ck.DEFAULT_MODEL
        x16 = ck.resample(x, ck.BOARD_RATE, ck.VOSK_RATE)
        print("[vosk]", ck.recognise(x16, model) or "(ничего не распознано)")
    return 0 if started else 2


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Запись звука с микрофона платы в WAV (для озвучки видео).

Камера звук не пишет, а показать работу микрофона нужно — поэтому берём поток
платы (``CMD:micstream 1``: строки ``M`` + 4 hex-цифры на сэмпл) и собираем из
него WAV 16 кГц моно.

Запуск:
    python tools/mic_record.py --seconds 10 --out data/video/audio_scene.wav
    python tools/mic_record.py --seconds 10 --gain 5        # x32

Требуется супервизор (127.0.0.1:8095) и плата /dev/ttyACM0.
"""

import argparse
import json
import re
import struct
import sys
import time
import urllib.request
import wave
from pathlib import Path

SUP = "http://127.0.0.1:8095"
PORT = "/dev/ttyACM0"
BAUD = 512000
RATE = 16000

LINE_RE = re.compile(r"^M([0-9A-Fa-f]+)$")


def post(path: str, body: dict | None = None, timeout: float = 30.0) -> dict:
    r = urllib.request.Request(SUP + path, data=json.dumps(body or {}).encode(),
                               headers={"Content-Type": "application/json"},
                               method="POST")
    return json.loads(urllib.request.urlopen(r, timeout=timeout).read().decode())


def cmd(text: str) -> dict:
    return post("/api/uart/write", {"port": PORT, "baud": BAUD, "text": text + "\n"})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--out", required=True)
    ap.add_argument("--gain", type=int, default=5, help="усиление 0..6 (x1..x64)")
    ap.add_argument("--keep-stream", action="store_true",
                    help="не выключать поток после записи")
    args = ap.parse_args()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    cmd(f"CMD:micgain {args.gain}")
    cmd("CMD:micrun")
    mark = post("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": 10 ** 9})["to"]
    cmd("CMD:micstream 1")
    t0 = time.time()

    pcm = bytearray()
    tail = ""
    lines = 0
    while time.time() - t0 < args.seconds:
        try:
            r = post("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": mark}, timeout=15)
        except Exception:  # noqa: BLE001
            time.sleep(0.05)
            continue
        mark = r.get("to", mark)
        text = tail + (r.get("text") or "")
        tail = ""
        if text and not text.endswith(("\n", "\r")):
            cut = max(text.rfind("\n"), text.rfind("\r"))
            if cut >= 0:
                tail, text = text[cut + 1:], text[:cut + 1]
        for line in text.splitlines():
            m = LINE_RE.match(line.strip())
            if not m:
                continue
            h = m.group(1)
            for i in range(0, len(h) - 3, 4):
                v = int(h[i:i + 4], 16)
                if v >= 0x8000:
                    v -= 0x10000
                pcm += struct.pack("<h", v)
            lines += 1

    if not args.keep_stream:
        cmd("CMD:micstream 0")
        cmd("CMD:micstop")

    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(pcm))

    samples = len(pcm) // 2
    print(f"[mic] строк {lines}, сэмплов {samples} ({samples / RATE:.2f} с при {RATE} Гц)"
          f" → {out} ({out.stat().st_size // 1024} КБ)")
    return 0 if samples else 1


if __name__ == "__main__":
    sys.exit(main())

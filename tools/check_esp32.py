#!/usr/bin/env python3
"""Проверка ESP32-протокола через супервизор: связь, микрофон, поток, Vosk.

Запуск (после прошивки и запуска нового супервизора на :8095):
    .venv/bin/python tools/check_esp32.py
    .venv/bin/python tools/check_esp32.py --sec 5 --port /dev/ttyACM0
    .venv/bin/python tools/check_esp32.py --no-vosk

Что проверяет:
  * супервизор отвечает;
  * порт ESP32 находится по /dev/serial/by-id/*Espressif*;
  * плата отвечает на CMD:micseq и CMD:mic;
  * поток M+hex идёт с ожидаемой частотой 16 740 Гц;
  * по возможности распознаёт записанное small-моделью Vosk.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = ROOT / "data" / "models" / "vosk-model-small-ru-0.22"
OUT_WAV = ROOT / "data" / "mic" / "esp32_check.wav"
BOARD_RATE = 16740
VOSK_RATE = 16000
LINE_RE = re.compile(r"^M((?:[0-9A-Fa-f]{4})+)$")


def http(sup: str, path: str, body: dict | None = None, timeout: float = 30.0):
    url = sup.rstrip("/") + path
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def auto_port(sup: str) -> str:
    ports = http(sup, "/api/ports").get("ports", [])
    for p in ports:
        if any("Espressif" in str(x) for x in p.get("by_id", [])):
            return p["device"]
    for p in ports:
        if str(p.get("device", "")).startswith("/dev/ttyACM"):
            return p["device"]
    raise SystemExit("ESP32-порт не найден (нет /dev/ttyACM* с Espressif USB JTAG)")


def mark(sup: str, port: str, baud: int) -> int:
    return http(sup, "/api/uart/pull",
                {"port": port, "baud": baud, "from": 10 ** 9})["to"]


def send(sup: str, port: str, baud: int, text: str) -> None:
    http(sup, "/api/uart/write", {"port": port, "baud": baud, "text": text})


def pull(sup: str, port: str, baud: int, frm: int) -> dict:
    return http(sup, "/api/uart/pull", {"port": port, "baud": baud, "from": frm},
                timeout=30)


def command(sup: str, port: str, baud: int, cmd: str, needle: str,
            timeout: float = 4.0) -> str:
    m = mark(sup, port, baud)
    send(sup, port, baud, cmd + "\n")
    buf = ""
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = pull(sup, port, baud, m)
        m = r.get("to", m)
        buf += r.get("text") or ""
        if needle in buf:
            return buf
        time.sleep(0.05)
    return buf


def capture(sup: str, port: str, baud: int, sec: float, gain: int):
    command(sup, port, baud, f"CMD:micgain {gain}", "усиление", 3.0)
    command(sup, port, baud, "CMD:micrun", "такт", 3.0)
    m = mark(sup, port, baud)
    send(sup, port, baud, "CMD:micstream 1\n")
    samples: list[int] = []
    pend = ""
    t0 = time.time()
    while time.time() - t0 < sec:
        r = pull(sup, port, baud, m)
        m = r.get("to", m)
        chunk = pend + (r.get("text") or "").replace("\r", "")
        *lines, pend = chunk.split("\n")
        for ln in lines:
            mm = LINE_RE.match(ln.strip())
            if not mm:
                continue
            hx = mm.group(1)
            for i in range(0, len(hx), 4):
                v = int(hx[i:i + 4], 16)
                samples.append(v - 0x10000 if v & 0x8000 else v)
        time.sleep(0.01)
    send(sup, port, baud, "CMD:micstream 0\nCMD:micstop\n")
    time.sleep(0.2)
    return np.asarray(samples, dtype=np.int16)


def resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    n = max(1, int(round(len(x) * dst / src)))
    xi = np.arange(n) * (src / dst)
    i0 = np.floor(xi).astype(np.int64)
    i1 = np.minimum(i0 + 1, len(x) - 1)
    i0 = np.minimum(i0, len(x) - 1)
    frac = xi - i0
    return (x[i0] * (1.0 - frac) + x[i1] * frac).astype(np.int16)


def recognise(x: np.ndarray, model_path: Path) -> str:
    import vosk
    vosk.SetLogLevel(-1)
    model = vosk.Model(str(model_path))
    rec = vosk.KaldiRecognizer(model, VOSK_RATE)
    text = ""
    for i in range(0, len(x), 4000):
        if rec.AcceptWaveform(x[i:i + 4000].tobytes()):
            text += " " + json.loads(rec.Result()).get("text", "")
    text += " " + json.loads(rec.FinalResult()).get("text", "")
    return " ".join(text.split())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sup", default="http://127.0.0.1:8095")
    ap.add_argument("--port", default="auto", help="auto или /dev/ttyACMx")
    ap.add_argument("--baud", type=int, default=512000)
    ap.add_argument("--sec", type=float, default=4.0)
    ap.add_argument("--gain", type=int, default=5)
    ap.add_argument("--model", default=str(DEFAULT_MODEL))
    ap.add_argument("--no-vosk", action="store_true")
    a = ap.parse_args()

    sup = a.sup
    try:
        ping = http(sup, "/api/ping", timeout=3)
        print(f"[1] супервизор: ok (pid={ping.get('pid')})")
    except Exception as e:
        print(f"[1] супервизор недоступен: {e}", file=sys.stderr)
        return 1

    port = auto_port(sup) if a.port == "auto" else a.port
    print(f"[2] порт ESP32: {port}")

    seq = command(sup, port, a.baud, "CMD:micseq", "переполнение буфера", 4.0)
    print("[3] CMD:micseq:", seq.strip().splitlines()[-1][-180:] if seq.strip() else "(нет ответа)")

    level = command(sup, port, a.baud, "CMD:mic", "пик=", 4.0)
    print("[4] CMD:mic:", level.strip().splitlines()[-1][-180:] if level.strip() else "(нет ответа)")

    x = capture(sup, port, a.baud, a.sec, a.gain)
    dur = len(x) / BOARD_RATE
    if len(x):
        peak = int(np.abs(x.astype(np.int32)).max())
        rms = float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))
        print(f"[5] поток: {len(x)} отсч. = {dur:.2f} с, пик={peak}, rms={rms:.1f}")
        out = OUT_WAV
        out.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(BOARD_RATE)
            w.writeframes(x.tobytes())
        print(f"    wav: {out}")
    else:
        print("[5] поток: ПУСТО — проверьте CMD:micrun/micstream и порт")
        return 2

    if not a.no_vosk:
        model = Path(a.model)
        if not model.is_dir():
            print(f"[6] Vosk: модель не найдена: {model}")
        else:
            x16 = resample(x, BOARD_RATE, VOSK_RATE)
            text = recognise(x16, model)
            print(f"[6] Vosk: {text or '(ничего не распознано)'}")

    ok = len(x) >= int(a.sec * BOARD_RATE * 0.5)
    print("[итог]", "OK" if ok else "поток короче ожидаемого")
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())

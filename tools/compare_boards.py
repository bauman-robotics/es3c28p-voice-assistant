#!/usr/bin/env python3
"""Записать один и тот же синус с ESP32 и STM32 и сравнить уровни.

Запуск:
    .venv/bin/python tools/compare_boards.py
    .venv/bin/python tools/compare_boards.py --freq 1000 --sec 5 --gain 5

Скрипт генерирует синус, проигрывает его через звуковую карту ПК (paplay),
по очереди снимает поток с ESP32 (/dev/ttyACM0) и STM32 (/dev/ttyACM1) и
складывает файлы в data/compare/:
    esp_raw.wav, stm_raw.wav   — сырые записи (для сравнения уровней)
    esp.wav, stm.wav           — те же записи с общим усилением для прослушивания
    report.txt                 — таблица уровней и частот
"""
from __future__ import annotations

import argparse
import json
import math
import re
import struct
import subprocess
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "compare"
BOARD_RATE = 16740
LINE_RE = re.compile(r"^M((?:[0-9A-Fa-f]{4})+)$")


def http(sup: str, path: str, body: dict | None = None, timeout: float = 30.0):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(sup.rstrip("/") + path, data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def find_port(sup: str, needle: str, fallback: str) -> str:
    for p in http(sup, "/api/ports").get("ports", []):
        if any(needle in str(x) for x in p.get("by_id", [])):
            return p["device"]
    return fallback


def mark(sup: str, port: str, baud: int) -> int:
    return http(sup, "/api/uart/pull", {"port": port, "baud": baud, "from": 10 ** 9})["to"]


def send(sup: str, port: str, baud: int, text: str) -> None:
    http(sup, "/api/uart/write", {"port": port, "baud": baud, "text": text})


def command(sup: str, port: str, baud: int, cmd: str, timeout: float = 4.0) -> str:
    m = mark(sup, port, baud)
    send(sup, port, baud, cmd + "\n")
    t0 = time.time()
    buf = ""
    while time.time() - t0 < timeout:
        r = http(sup, "/api/uart/pull", {"port": port, "baud": baud, "from": m})
        m = r.get("to", m)
        buf += r.get("text") or ""
        if "\n" in buf:
            return buf
        time.sleep(0.05)
    return buf


def setup_board(sup: str, port: str, baud: int, gain: int) -> None:
    """Настроить микрофон до старта тона (без включения потока)."""
    command(sup, port, baud, f"CMD:micgain {gain}")
    command(sup, port, baud, "CMD:micrun")


def capture(sup: str, port: str, baud: int, sec: float, gain: int) -> np.ndarray:
    # Микрофон уже настроен setup_board(); здесь только включаем поток.
    m = mark(sup, port, baud)
    send(sup, port, baud, "CMD:micstream 1\n")
    samples: list[int] = []
    pend = ""
    t0 = time.time()
    while time.time() - t0 < sec:
        r = http(sup, "/api/uart/pull", {"port": port, "baud": baud, "from": m})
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


def write_wav(path: Path, x: np.ndarray, fs: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes(x.astype(np.int16).tobytes())


def stats(x: np.ndarray) -> dict:
    x = x.astype(np.float64)
    if len(x) == 0:
        return {"n": 0, "sec": 0.0, "peak": 0, "peak_dbfs": -90.0,
                "rms": 0.0, "rms_dbfs": -90.0, "freq": 0.0}
    ac = x - x.mean()
    rms = float(np.sqrt(np.mean(ac * ac)))
    peak = int(np.abs(x).max())
    Y = np.abs(np.fft.rfft(ac * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1.0 / BOARD_RATE)
    band = f >= 60.0
    dom = float(f[band][int(np.argmax(Y[band]))]) if np.any(band) else 0.0
    return {"n": len(x), "sec": len(x) / BOARD_RATE, "peak": peak,
            "peak_dbfs": round(20 * math.log10(max(peak, 1) / 32768), 1),
            "rms": round(rms, 1),
            "rms_dbfs": round(20 * math.log10(max(rms, 1e-9) / 32768), 1),
            "freq": round(dom, 1)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sup", default="http://127.0.0.1:8095")
    ap.add_argument("--port-esp", default="auto")
    ap.add_argument("--port-stm", default="auto")
    ap.add_argument("--baud", type=int, default=512000)
    ap.add_argument("--sec", type=float, default=5.0)
    ap.add_argument("--gain", type=int, default=5)
    ap.add_argument("--freq", type=float, default=1000.0)
    ap.add_argument("--amp", type=float, default=0.35)
    ap.add_argument("--volume", type=int, default=40000, help="громкость paplay, 0..65536")
    ap.add_argument("--no-play", action="store_true")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--esp-name", default="esp")
    ap.add_argument("--stm-name", default="stm")
    a = ap.parse_args()

    esp = find_port(a.sup, "Espressif", "/dev/ttyACM0") if a.port_esp == "auto" else a.port_esp
    stm = find_port(a.sup, "STM32F411", "/dev/ttyACM1") if a.port_stm == "auto" else a.port_stm
    print("ESP32:", esp, " STM32:", stm)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tone = out / f"sine_{int(a.freq)}Hz.wav"
    fs_tone = 48000
    n_tone = int(fs_tone * (a.sec * 2 + 4))
    with wave.open(str(tone), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(fs_tone)
        frames = bytearray()
        for i in range(n_tone):
            frames += struct.pack("<h", int(a.amp * 32767 * math.sin(2 * math.pi * a.freq * i / fs_tone)))
        w.writeframes(frames)

    # Сначала настраиваем обе платы, потом включаем тон и потоки.
    setup_board(a.sup, esp, a.baud, a.gain)
    setup_board(a.sup, stm, a.baud, a.gain)

    proc = None
    if not a.no_play:
        proc = subprocess.Popen(["paplay", f"--volume={a.volume}", str(tone)])
        time.sleep(0.7)

    x_esp = capture(a.sup, esp, a.baud, a.sec, a.gain)
    x_stm = capture(a.sup, stm, a.baud, a.sec, a.gain)
    if proc is not None:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            pass

    raw_esp = out / f"{a.esp_name}_raw.wav"
    raw_stm = out / f"{a.stm_name}_raw.wav"
    write_wav(raw_esp, x_esp, BOARD_RATE)
    write_wav(raw_stm, x_stm, BOARD_RATE)

    se, ss = stats(x_esp), stats(x_stm)
    # Общее усиление для прослушивания, чтобы сохранить разницу уровней.
    max_peak = max(se["peak"], ss["peak"], 1)
    boost = min(16.0, max(1.0, 30000.0 / max_peak))
    write_wav(out / f"{a.esp_name}.wav", np.clip(x_esp.astype(np.float64) * boost, -32768, 32767).astype(np.int16), BOARD_RATE)
    write_wav(out / f"{a.stm_name}.wav", np.clip(x_stm.astype(np.float64) * boost, -32768, 32767).astype(np.int16), BOARD_RATE)

    lines = [
        "Сравнение записей ESP32 и STM32 (один синус через звуковую карту)",
        f"частота тона: {a.freq:.1f} Гц, длительность: {a.sec:.1f} с, gain: {a.gain}",
        f"общее усиление для прослушивания: x{boost:.2f} (сырые файлы *_raw.wav)",
        "",
        "плата   файл         n       сек   пик   dBFS    RMS   dBFS   частота",
        f"ESP32   {raw_esp.name:<12} {se['n']:6d} {se['sec']:6.2f} {se['peak']:5d} {se['peak_dbfs']:6.1f} {se['rms']:6.1f} {se['rms_dbfs']:6.1f} {se['freq']:7.1f}",
        f"STM32   {raw_stm.name:<12} {ss['n']:6d} {ss['sec']:6.2f} {ss['peak']:5d} {ss['peak_dbfs']:6.1f} {ss['rms']:6.1f} {ss['rms_dbfs']:6.1f} {ss['freq']:7.1f}",
        "",
        f"разница RMS (ESP32 - STM32): {se['rms'] - ss['rms']:.1f} ({20 * math.log10(max(se['rms'], 1e-9) / max(ss['rms'], 1e-9)):.1f} дБ)",
    ]
    (out / f"report_{a.esp_name}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

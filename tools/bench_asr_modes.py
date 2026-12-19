#!/usr/bin/env python3
"""Сравнение скорости Vosk на локальной машине и на ops (HTTP).

Вход — WAV с микрофона второй платы (16 740 Гц), записанные при
воспроизведении фраз спикером ESP32. Одинаковый PCM (после ресемплинга
16 кГц и обрезки хвостовой тишины) подаётся в локальный Vosk и в
HTTP-сессию ops. Для ops время включает сеть и HTTP.
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import time
import wave
from pathlib import Path

import httpx
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
LOCAL_MODEL = ROOT / "data" / "models" / "vosk-model-small-ru-0.22"
OPS_URL = "http://192.168.31.53:18080"


def read_and_prep(path: Path) -> tuple[np.ndarray, float]:
    with wave.open(str(path), "rb") as w:
        fs = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32)
    # 16740 -> 16000 (линейная интерполяция), как в Assistant
    if fs != 16000:
        n = int(round(len(x) * 16000 / fs))
        xi = np.arange(n) * (fs / 16000.0)
        i0 = np.floor(xi).astype(np.int64)
        i1 = np.minimum(i0 + 1, len(x) - 1)
        i0 = np.minimum(i0, len(x) - 1)
        f = xi - i0
        x = x[i0] * (1 - f) + x[i1] * f
        fs = 16000
    # обрезаем по активной речи + 0.8 с хвоста (нужно Vosk для финала)
    frame = int(fs * 0.02)
    nfr = len(x) // frame
    if nfr:
        r = np.sqrt(np.mean(x[:nfr * frame].reshape(nfr, frame) ** 2, axis=1))
        thr = max(25.0, float(r.max()) * 0.08)
        active = np.where(r > thr)[0]
        if len(active):
            a = max(0, int(active[0] * frame - 0.1 * fs))
            b = min(len(x), int((active[-1] + 1) * frame + 0.8 * fs))
            x = x[a:b]
    return np.clip(x, -32768, 32767).astype(np.int16), fs


def local_vosk(model, x: np.ndarray) -> tuple[str, float]:
    import vosk
    rec = vosk.KaldiRecognizer(model, 16000)
    t0 = time.perf_counter()
    out = []
    for i in range(0, len(x), 4096):
        if rec.AcceptWaveform(x[i:i + 4096].tobytes()):
            out.append(json.loads(rec.Result()).get("text", ""))
    out.append(json.loads(rec.FinalResult()).get("text", ""))
    dt = time.perf_counter() - t0
    return " ".join(" ".join(out).split()), dt


def ops_vosk(client: httpx.Client, x: np.ndarray) -> tuple[str, float, list[float]]:
    t0 = time.perf_counter()
    r = client.post("/session"); r.raise_for_status()
    sid = r.json()["id"]
    finals = []
    times = []
    for i in range(0, len(x), 4096):
        t = time.perf_counter()
        r = client.post("/feed", params={"id": sid}, content=x[i:i + 4096].tobytes(),
                        headers={"Content-Type": "application/octet-stream"})
        times.append(time.perf_counter() - t)
        r.raise_for_status()
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(data.get("error"))
        if data.get("final"):
            finals.append(data["final"])
    r = client.post("/end", params={"id": sid}); r.raise_for_status()
    end = r.json()
    if end.get("text"):
        finals.append(end["text"])
    dt = time.perf_counter() - t0
    return " ".join(finals).strip(), dt, times


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wavs", nargs="+", required=True)
    ap.add_argument("--ops", default=OPS_URL)
    ap.add_argument("--save-trim", default="", help="каталог для 16k WAV после обрезки")
    ap.add_argument("--no-local", action="store_true")
    ap.add_argument("--no-ops", action="store_true")
    a = ap.parse_args()

    model = None
    if not a.no_local:
        import vosk
        vosk.SetLogLevel(-1)
        t0 = time.perf_counter()
        model = vosk.Model(str(LOCAL_MODEL))
        print(f"local_load_s={time.perf_counter() - t0:.2f}")

    client = None if a.no_ops else httpx.Client(base_url=a.ops, timeout=30.0)
    if client:
        h = client.get("/health").json()
        print(f"ops_health={h}")

    rows = []
    for p in a.wavs:
        path = Path(p)
        x, fs = read_and_prep(path)
        dur = len(x) / 16000.0
        if a.save_trim:
            out = Path(a.save_trim); out.mkdir(parents=True, exist_ok=True)
            with wave.open(str(out / (path.stem + "_16k.wav")), "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
                w.writeframes(x.tobytes())
        row = {"file": path.name, "dur_s": round(dur, 3), "samples": len(x)}
        if model is not None:
            text, dt = local_vosk(model, x)
            row.update(local_s=round(dt, 3), local_rtf=round(dt / dur, 3),
                       local_text=text)
        if client is not None:
            text, dt, times = ops_vosk(client, x)
            row.update(ops_http_s=round(dt, 3), ops_rtf=round(dt / dur, 3),
                       ops_text=text,
                       ops_feed_avg_ms=round(1000 * sum(times) / len(times), 1) if times else 0,
                       ops_feed_max_ms=round(1000 * max(times), 1) if times else 0)
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False))
    if client:
        client.close()
    print("\n--- summary")
    for k in ("local_s", "local_rtf", "ops_http_s", "ops_rtf"):
        vals = [r[k] for r in rows if k in r]
        if vals:
            print(f"{k}: avg={sum(vals)/len(vals):.3f} min={min(vals):.3f} max={max(vals):.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

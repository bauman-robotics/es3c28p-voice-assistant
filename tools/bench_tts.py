#!/usr/bin/env python3
"""Замер скорости синтеза фраз Piper/Silero (как в GUI: CLI на фразу)."""
from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PHRASES = ROOT / "data" / "phrases" / "phrases.json"
PIPER_BIN = ROOT / ".venv" / "bin" / "piper"
PIPER_VOICE = ROOT / "data" / "models" / "tts" / "piper" / "ru_RU-irina-medium.onnx"
SILERO_PY = ROOT / ".venv-silero" / "bin" / "python"
SILERO_SCRIPT = ROOT / "tools" / "silero_say.py"


def synth(engine: str, text: str) -> tuple[float, float, int]:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        out = Path(tf.name)
    try:
        if engine == "piper":
            cmd = [str(PIPER_BIN), "-m", str(PIPER_VOICE), "-f", str(out)]
            inp = text
        elif engine == "silero":
            cmd = [str(SILERO_PY), str(SILERO_SCRIPT), "--text", text,
                   "--out", str(out)]
            inp = None
        else:
            raise ValueError(engine)
        t0 = time.perf_counter()
        p = subprocess.run(cmd, input=inp, text=True, capture_output=True,
                           timeout=180)
        dt = time.perf_counter() - t0
        if p.returncode != 0:
            raise RuntimeError((p.stderr or p.stdout or "ошибка")[-500:])
        with wave.open(str(out), "rb") as w:
            rate = w.getframerate()
            dur = w.getnframes() / float(rate)
        return dt, dur, rate
    finally:
        try:
            out.unlink()
        except OSError:
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", nargs="+", default=["piper", "silero"],
                    choices=["piper", "silero"])
    ap.add_argument("--repeat", type=int, default=1)
    a = ap.parse_args()
    items = json.loads(PHRASES.read_text(encoding="utf-8"))
    for engine in a.engines:
        rows = []
        for item in items:
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            times = []
            dur = rate = 0.0
            for _ in range(a.repeat):
                t, d, r = synth(engine, text)
                times.append(t); dur, rate = d, r
            dt = sorted(times)[len(times) // 2] if a.repeat > 1 else times[0]
            rows.append({"file": item.get("file"), "time_s": round(dt, 3),
                         "audio_s": round(dur, 3), "rate": rate,
                         "rtf": round(dt / dur, 3) if dur else 0})
            print(json.dumps({"engine": engine, **rows[-1]}, ensure_ascii=False),
                  flush=True)
        total = sum(r["time_s"] for r in rows)
        audio = sum(r["audio_s"] for r in rows)
        print(json.dumps({"engine": engine, "summary": True,
                          "phrases": len(rows), "total_s": round(total, 3),
                          "avg_s": round(total / max(1, len(rows)), 3),
                          "audio_s": round(audio, 3),
                          "rtf": round(total / audio, 3) if audio else 0},
                         ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

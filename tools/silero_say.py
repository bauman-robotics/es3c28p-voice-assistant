#!/usr/bin/env python3
"""Один вызов Silero TTS (v5_ru) в WAV. Запускается из .venv-silero."""
from __future__ import annotations

import argparse
import os
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("TORCH_HOME", str(ROOT / "data" / "models" / "tts" / "silero"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--text", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--voice", default="xenia")
    ap.add_argument("--rate", type=int, default=48000)
    ap.add_argument("--threads", type=int, default=8)
    a = ap.parse_args()
    import torch
    torch.set_num_threads(max(1, a.threads))
    model, _ = torch.hub.load(
        repo_or_dir="snakers4/silero-models", model="silero_tts",
        language="ru", speaker="v5_ru", trust_repo=True)
    audio = model.apply_tts(text=a.text, speaker=a.voice, sample_rate=a.rate)
    x = np.asarray(audio, dtype=np.float32)
    y = (np.clip(x, -1.0, 1.0) * 32767.0).astype("<i2")
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(a.rate)
        w.writeframes(y.tobytes())
    print(f"silero {a.voice} {len(y)/a.rate:.2f}s {a.rate}Hz -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

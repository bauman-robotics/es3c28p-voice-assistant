#!/usr/bin/env python3
"""Бенчмарк одной ASR-модели (Vosk или faster-whisper) на наборе WAV 16 кГц."""
from __future__ import annotations

import argparse
import json
import resource
import sys
import time
import wave
from pathlib import Path

import numpy as np


def read_wav(path: Path, rate: int = 16000) -> np.ndarray:
    with wave.open(str(path), "rb") as w:
        src = w.getframerate()
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise SystemExit(f"нужен 16-бит моно WAV: {path}")
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32)
    if src != rate:
        n = max(1, int(round(len(x) * rate / src)))
        xi = np.arange(n) * (src / rate)
        i0 = np.floor(xi).astype(np.int64)
        i1 = np.minimum(i0 + 1, len(x) - 1)
        i0 = np.minimum(i0, len(x) - 1)
        f = xi - i0
        x = x[i0] * (1 - f) + x[i1] * f
    return np.clip(x, -32768, 32767).astype(np.int16)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", choices=["vosk", "whisper"], required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--wavs", nargs="+", required=True)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--label", default="")
    a = ap.parse_args()
    model_path = Path(a.model)
    if not model_path.exists():
        raise SystemExit(f"модель не найдена: {model_path}")
    t0 = time.perf_counter()
    if a.kind == "vosk":
        import vosk
        vosk.SetLogLevel(-1)
        model = vosk.Model(str(model_path))
    else:
        from faster_whisper import WhisperModel
        model = WhisperModel(str(model_path), device="cpu", compute_type="int8",
                             cpu_threads=a.threads)
    load_s = time.perf_counter() - t0
    print(json.dumps({"label": a.label, "kind": a.kind, "model": str(model_path),
                      "load_s": round(load_s, 3)}, ensure_ascii=False), flush=True)

    total_audio = 0.0
    total_time = 0.0
    for wp in a.wavs:
        audio = read_wav(Path(wp))
        dur = len(audio) / 16000.0
        t0 = time.perf_counter()
        if a.kind == "vosk":
            rec = vosk.KaldiRecognizer(model, 16000)
            out = []
            for i in range(0, len(audio), 4096):
                if rec.AcceptWaveform(audio[i:i + 4096].tobytes()):
                    out.append(json.loads(rec.Result()).get("text", ""))
            out.append(json.loads(rec.FinalResult()).get("text", ""))
            text = " ".join(" ".join(out).split())
        else:
            segments, _info = model.transcribe(audio.astype(np.float32) / 32768.0,
                                               language="ru", beam_size=5,
                                               vad_filter=False)
            text = " ".join(s.text.strip() for s in segments)
        dt = time.perf_counter() - t0
        total_audio += dur
        total_time += dt
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
        print(json.dumps({"file": Path(wp).name, "dur_s": round(dur, 3),
                          "sec": round(dt, 3), "rtf": round(dt / dur, 3),
                          "rss_mb": round(rss), "text": text},
                         ensure_ascii=False), flush=True)
    print(json.dumps({"label": a.label, "files": len(a.wavs),
                      "audio_s": round(total_audio, 3),
                      "total_s": round(total_time, 3),
                      "avg_s": round(total_time / max(1, len(a.wavs)), 3),
                      "rtf": round(total_time / total_audio, 3)},
                     ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

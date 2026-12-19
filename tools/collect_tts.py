#!/usr/bin/env python3
"""Собрать фразы из data/phrases/phrases.json разными TTS-движками.

Результат:
  data/tts/piper/irina/<file>.wav   (22 050 Гц)
  data/tts/yandex/alena/<file>.wav  (16 000 Гц)
  data/tts/manifest.json

Пример:
  .venv/bin/python tools/collect_tts.py
  .venv/bin/python tools/collect_tts.py --engines piper
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "webui"))
from tts import synthesize  # noqa: E402

PHRASES = ROOT / "data" / "phrases" / "phrases.json"
OUT = ROOT / "data" / "tts"
VOICES = {"piper": "irina", "yandex": "alena", "silero": "xenia"}


def write_wav(path: Path, x, rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(x.astype("<i2").tobytes())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", nargs="+", default=["piper", "yandex", "silero"],
                    choices=list(VOICES))
    a = ap.parse_args()
    items = json.loads(PHRASES.read_text(encoding="utf-8"))
    manifest = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"),
                "engines": {}}
    if (OUT / "manifest.json").is_file():
        try:
            old = json.loads((OUT / "manifest.json").read_text(encoding="utf-8"))
            manifest["engines"] = old.get("engines", {})
        except Exception:                                # noqa: BLE001
            pass
    for engine in a.engines:
        voice = VOICES[engine]
        outdir = OUT / engine / voice
        entries = []
        for item in items:
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            name = str(item.get("file") or f"{item['id']}.wav")
            path = outdir / Path(name).name
            x, rate = synthesize(engine, text)
            write_wav(path, x, rate)
            entry = {"id": item.get("id"), "label": item.get("label"),
                     "text": text, "file": str(path.relative_to(OUT)),
                     "rate": rate, "samples": int(len(x)),
                     "sec": round(len(x) / rate, 2)}
            entries.append(entry)
            print(f"[{engine}] {item.get('id')}: {entry['sec']} с, "
                  f"{rate} Гц -> {path.relative_to(ROOT)}", flush=True)
        manifest["engines"][engine] = {"voice": voice, "files": entries}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[done] {OUT.relative_to(ROOT)}/manifest.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

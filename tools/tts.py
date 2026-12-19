#!/usr/bin/env python3
"""Синтез русской речи (Yandex SpeechKit) в WAV — для проверки ассистента.

Ключи берутся из tts/.secrets/tts.env (в git не попадает) или из окружения:
  YANDEX_API_KEY, YANDEX_FOLDER_ID

Примеры:
  python tools/tts.py --text "покажи часы" --out data/tmp/tts_clock.wav
  python tools/tts.py --text "раз два три" --out data/tmp/tts_count.wav --voice oksana
"""

import argparse
import os
import sys
import urllib.parse
import urllib.request
import wave
from pathlib import Path

PROJ = Path(__file__).resolve().parent.parent
ENV = PROJ / "tts" / ".secrets" / "tts.env"
URL = "https://tts.api.cloud.yandex.net/speech/v1/tts:synthesize"


def load_env() -> dict:
    vals = {}
    if ENV.is_file():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("YANDEX_API_KEY", "YANDEX_FOLDER_ID"):
        if os.environ.get(k):
            vals[k] = os.environ[k]
    return vals


def synth(text: str, voice: str = "alena", rate: int = 16000) -> bytes:
    """Вернуть PCM s16le mono."""
    env = load_env()
    key = env.get("YANDEX_API_KEY")
    folder = env.get("YANDEX_FOLDER_ID")
    if not key or not folder:
        raise SystemExit("нет YANDEX_API_KEY / YANDEX_FOLDER_ID в tts/.secrets/tts.env")

    data = urllib.parse.urlencode({
        "text": text,
        "lang": "ru-RU",
        "voice": voice,
        "format": "lpcm",
        "sampleRateHertz": str(rate),
        "folderId": folder,
    }).encode()
    req = urllib.request.Request(URL, data=data, method="POST",
                                 headers={"Authorization": f"Api-Key {key}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--text", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--voice", default="alena",
                    help="alena, oksana, jane, omazh, zahar, ermil (ru)")
    ap.add_argument("--rate", type=int, default=16000)
    args = ap.parse_args()

    pcm = synth(args.text, args.voice, args.rate)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(args.rate)
        w.writeframes(pcm)
    print(f"[tts] «{args.text}» → {out} ({len(pcm) / 2 / args.rate:.2f} с, "
          f"{args.rate} Гц, {len(pcm)} байт)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

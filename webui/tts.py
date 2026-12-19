"""TTS для спикера: локальный Piper и облачный Yandex SpeechKit.

Обе функции возвращают (PCM s16le mono int16, sample_rate).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import wave
from pathlib import Path

import numpy as np

PROJ = Path(__file__).resolve().parent.parent
PIPER_VOICE = PROJ / "data" / "models" / "tts" / "piper" / "ru_RU-irina-medium.onnx"
YANDEX_ENV = PROJ / "tts" / ".secrets" / "tts.env"
YANDEX_URL = "https://tts.api.cloud.yandex.net/speech/v1/tts:synthesize"
YANDEX_VOICE = "alena"
YANDEX_RATE = 16000
SILERO_PY = PROJ / ".venv-silero" / "bin" / "python"
SILERO_SCRIPT = PROJ / "tools" / "silero_say.py"
SILERO_VOICE = "xenia"
ENGINES = ("piper", "yandex", "silero")


def _piper_bin() -> str:
    local = Path(sys.executable).with_name("piper")
    if local.is_file():
        return str(local)
    found = shutil.which("piper")
    if found:
        return found
    raise RuntimeError("piper не установлен (pip install piper-tts)")


def _load_yandex_env() -> dict:
    vals = {}
    if YANDEX_ENV.is_file():
        for line in YANDEX_ENV.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("YANDEX_API_KEY", "YANDEX_FOLDER_ID"):
        if os.environ.get(k):
            vals[k] = os.environ[k]
    return vals


def synth_piper(text: str) -> tuple[np.ndarray, int]:
    text = text.strip()
    if not text:
        raise RuntimeError("пустой текст для Piper")
    if not PIPER_VOICE.is_file():
        raise RuntimeError(f"нет голоса Piper: {PIPER_VOICE}")
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        out = Path(tf.name)
    try:
        p = subprocess.run(
            [_piper_bin(), "-m", str(PIPER_VOICE), "-f", str(out)],
            input=text, text=True, capture_output=True, timeout=30)
        if p.returncode != 0:
            raise RuntimeError("piper: " + (p.stderr or p.stdout or "ошибка")[-300:])
        with wave.open(str(out), "rb") as w:
            rate = w.getframerate()
            ch = w.getnchannels()
            if w.getsampwidth() != 2:
                raise RuntimeError("piper: не 16-битный WAV")
            raw = w.readframes(w.getnframes())
        x = np.frombuffer(raw, dtype="<i2")
        if ch > 1:
            x = x.reshape(-1, ch).mean(axis=1).astype(np.int16)
        return x.astype(np.int16), int(rate)
    finally:
        try:
            out.unlink()
        except OSError:
            pass


def synth_silero(text: str) -> tuple[np.ndarray, int]:
    text = text.strip()
    if not text:
        raise RuntimeError("пустой текст для Silero")
    if not SILERO_PY.is_file() or not SILERO_SCRIPT.is_file():
        raise RuntimeError("нет .venv-silero или tools/silero_say.py")
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        out = Path(tf.name)
    try:
        p = subprocess.run(
            [str(SILERO_PY), str(SILERO_SCRIPT), "--text", text,
             "--out", str(out), "--voice", SILERO_VOICE],
            capture_output=True, text=True, timeout=120)
        if p.returncode != 0:
            raise RuntimeError("silero: " + (p.stderr or p.stdout or "ошибка")[-300:])
        with wave.open(str(out), "rb") as w:
            rate = w.getframerate()
            if w.getsampwidth() != 2:
                raise RuntimeError("silero: не 16-битный WAV")
            raw = w.readframes(w.getnframes())
        return np.frombuffer(raw, dtype="<i2").astype(np.int16), int(rate)
    finally:
        try:
            out.unlink()
        except OSError:
            pass


def synth_yandex(text: str, voice: str = YANDEX_VOICE,
                 rate: int = YANDEX_RATE) -> tuple[np.ndarray, int]:
    text = text.strip()
    if not text:
        raise RuntimeError("пустой текст для Yandex")
    env = _load_yandex_env()
    key = env.get("YANDEX_API_KEY")
    folder = env.get("YANDEX_FOLDER_ID")
    if not key or not folder:
        raise RuntimeError("нет YANDEX_API_KEY / YANDEX_FOLDER_ID")
    data = urllib.parse.urlencode({
        "text": text, "lang": "ru-RU", "voice": voice,
        "format": "lpcm", "sampleRateHertz": str(rate), "folderId": folder,
    }).encode()
    req = urllib.request.Request(
        YANDEX_URL, data=data, method="POST",
        headers={"Authorization": f"Api-Key {key}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
    x = np.frombuffer(raw, dtype="<i2").astype(np.int16)
    return x, rate


def synthesize(engine: str, text: str) -> tuple[np.ndarray, int]:
    if engine == "piper":
        return synth_piper(text)
    if engine == "yandex":
        return synth_yandex(text)
    if engine == "silero":
        return synth_silero(text)
    raise RuntimeError(f"неизвестный TTS-движок: {engine}")

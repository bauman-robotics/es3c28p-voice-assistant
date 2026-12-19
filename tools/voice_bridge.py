#!/usr/bin/env python3
"""Мост «плата → Vosk»: поток с микрофона INMP441 распознаётся на ПК.

Зачем: плата отдаёт 16-битные отсчёты потоком по USB (CDC), а тяжёлое
распознавание делает ПК. Здесь мы забираем поток, приводим частоту к 16 кГц
(Vosk ждёт ровно 16000) и отдаём в распознаватель.

Режимы:
  --file voice.wav   распознать готовый WAV (для проверки цепочки)
  без --file         слушать плату вживую (поток CMD:micstream)

Примеры:
  python tools/voice_bridge.py --file data/mic/pair/voice_stream.wav
  python tools/voice_bridge.py --sec 10 --gain 5
"""

import argparse
import json
import re
import sys
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np

BOARD_RATE = 16740          # измеренная частота I2S на плате (WS)
VOSK_RATE = 16000           # что ждёт модель
SUP = "http://127.0.0.1:8095"
PORT = "/dev/ttyACM0"
BAUD = 512000

LINE_RE = re.compile(r"^M((?:[0-9A-Fa-f]{4})+)$")

PROJ = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = PROJ / "data" / "models" / "vosk-model-small-ru-0.22"


def sup(path, body):
    req = urllib.request.Request(SUP + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    return json.loads(urllib.request.urlopen(req, timeout=60).read().decode())


def resample(x, src_rate, dst_rate):
    """Линейная интерполяция: 16740 → 16000."""
    if src_rate == dst_rate or len(x) == 0:
        return x
    n_out = int(round(len(x) * dst_rate / src_rate))
    xi = np.arange(n_out) * (src_rate / dst_rate)
    i0 = np.floor(xi).astype(np.int64)
    i1 = np.minimum(i0 + 1, len(x) - 1)
    frac = xi - i0
    return (x[i0] * (1.0 - frac) + x[i1] * frac).astype(np.int16)


def recognise(model_path, chunks):
    """Отдать отсчёты (16 кГц, int16) в Vosk, печатать результат."""
    import vosk
    vosk.SetLogLevel(-1)
    model = vosk.Model(str(model_path))
    rec = vosk.KaldiRecognizer(model, VOSK_RATE)
    rec.SetWords(False)

    text_all = []
    for chunk in chunks:
        if rec.AcceptWaveform(chunk.tobytes()):
            res = json.loads(rec.Result())
            if res.get("text"):
                text_all.append(res["text"])
                print(f"\r[VOSK] {res['text']}", flush=True)
        else:
            part = json.loads(rec.PartialResult()).get("partial", "")
            if part:
                print(f"\r[VOSK] … {part}", end="", flush=True)
    res = json.loads(rec.FinalResult())
    if res.get("text"):
        text_all.append(res["text"])
    print()
    return " ".join(text_all).strip()


# Голосовые команды → команды платы. Фразы сравниваются по вхождению слов,
# потому что Vosk может вернуть «включи часы» или «открой часы».
VOICE_CMDS = [
    (("часы", "время", "часов"),                 "CMD:clock"),
    (("аудио", "звук", "микрофон", "осцилл"),    "CMD:audio"),
    (("меню", "выбор режима", "домой"),          "CMD:menu"),
    (("куб", "кубик"),                           "CMD:cube"),
    (("клавиатура", "клавиши"),                  "CMD:keyboard"),
    (("демо", "демонстрация"),                   "CMD:demo"),
    (("картинка", "изображение"),                "CMD:img"),
    (("стоп", "остановись", "выход"),            "CMD:menu"),
]


def run_voice_cmd(text):
    """Найти в распознанной фразе команду плате и отправить её."""
    low = text.lower()
    for words, cmd in VOICE_CMDS:
        for w in words:
            if w in low:
                sup("/api/uart/write", {"port": PORT, "baud": BAUD,
                                        "text": cmd + "\n"})
                print(f"[команда] «{w}» → {cmd}")
                return cmd
    return None


def sink_from_board(seconds, gain, sink):
    """Отдавать звук платы в виртуальный вход (pacat), чтобы им мог пользоваться
    любой плеер/ассистент как обычным микрофоном."""
    import subprocess
    sup("/api/uart/write", {"port": PORT, "baud": BAUD,
                            "text": f"CMD:micrun\nCMD:micgain {gain}\nCMD:micstream 1\n"})
    pacat = subprocess.Popen(
        ["pacat", "--playback", "--rate=%d" % VOSK_RATE, "--channels=1",
         "--format=s16le", "--device=%s" % sink],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True)
    print(f"[мост] звук платы → {sink} (слушать: {sink}.monitor)")

    pend = ""
    buf = []
    mark = sup("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": 10 ** 9})["to"]
    t0 = time.time()
    delivered = 0
    try:
        while seconds <= 0 or time.time() - t0 < seconds:
            r = sup("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": mark})
            mark = r["to"]
            chunk = pend + (r.get("text") or "").replace("\r", "")
            *lines, pend = chunk.split("\n")
            for ln in lines:
                m = LINE_RE.match(ln.strip())
                if not m:
                    continue
                hx = m.group(1)
                for i in range(0, len(hx), 4):
                    v = int(hx[i:i + 4], 16)
                    buf.append(v - 0x10000 if v & 0x8000 else v)
            if len(buf) >= 4096:
                x = resample(np.array(buf[:4096], dtype=np.int16), BOARD_RATE, VOSK_RATE)
                del buf[:4096]
                try:
                    pacat.stdin.write(x.tobytes())
                    pacat.stdin.flush()
                    delivered += len(x)
                except BrokenPipeError:
                    break
            time.sleep(0.005)
    except KeyboardInterrupt:
        pass
    finally:
        sup("/api/uart/write", {"port": PORT, "baud": BAUD, "text": "CMD:micstream 0\n"})
        try:
            pacat.stdin.close()
        except Exception:
            pass
        pacat.terminate()
    print(f"[мост] отдано {delivered / VOSK_RATE:.1f} с звука")


def stream_from_board(seconds, gain):
    """Собрать отсчёты с платы через поток CMD:micstream."""
    sup("/api/uart/write", {"port": PORT, "baud": BAUD,
                            "text": f"CMD:micrun\nCMD:micgain {gain}\nCMD:micstream 1\n"})
    samples = []
    pend = ""
    want = int(BOARD_RATE * seconds)
    mark = sup("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": 10 ** 9})["to"]
    t0 = time.time()
    try:
        while len(samples) < want and time.time() - t0 < seconds + 15:
            r = sup("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": mark})
            mark = r["to"]
            chunk = pend + (r.get("text") or "").replace("\r", "")
            *lines, pend = chunk.split("\n")
            for ln in lines:
                m = LINE_RE.match(ln.strip())
                if not m:
                    continue
                hx = m.group(1)
                for i in range(0, len(hx), 4):
                    v = int(hx[i:i + 4], 16)
                    samples.append(v - 0x10000 if v & 0x8000 else v)
            time.sleep(0.005)
    finally:
        sup("/api/uart/write", {"port": PORT, "baud": BAUD, "text": "CMD:micstream 0\n"})
    return np.array(samples[:want], dtype=np.int16)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", help="WAV для распознавания вместо платы")
    ap.add_argument("--sec", type=float, default=6.0, help="сколько слушать плату")
    ap.add_argument("--gain", type=int, default=5, help="усиление платы 0..6 (5 = x32)")
    ap.add_argument("--model", default=str(DEFAULT_MODEL))
    ap.add_argument("--chunk", type=int, default=4000, help="отсчётов в блоке")
    ap.add_argument("--sink", help="отдавать звук платы в виртуальный вход "
                                   "(например dsh_mic), не распознавать")
    ap.add_argument("--exec", action="store_true",
                    help="выполнять голосовые команды (переключать экраны платы)")
    args = ap.parse_args()

    if args.sink:
        sink_from_board(args.sec, args.gain, args.sink)
        return 0

    if args.file:
        w = wave.open(args.file)
        rate = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        print(f"[файл] {args.file}: {len(x)} отсчётов, {rate} Гц")
    else:
        print(f"[плата] слушаю {args.sec:.0f} с, усиление x{1 << args.gain}")
        x = stream_from_board(args.sec, args.gain)
        rate = BOARD_RATE
        print(f"[плата] принято {len(x)} отсчётов ({len(x) / rate:.2f} с)")
        if len(x):
            print(f"[плата] уровень: пик={np.abs(x).max()} rms={int(x.std())} "
                  f"(если rms < 20 — говорите ближе/громче)")

    x16 = resample(x, rate, VOSK_RATE)
    print(f"[подготовка] {rate} → {VOSK_RATE} Гц: {len(x16)} отсчётов "
          f"({len(x16) / VOSK_RATE:.2f} с)")

    chunks = [x16[i:i + args.chunk] for i in range(0, len(x16), args.chunk)]
    t0 = time.time()
    text = recognise(args.model, chunks)
    print(f"[итог] «{text}»  (распознавание {time.time() - t0:.1f} с)")
    if args.exec and text:
        if not run_voice_cmd(text):
            print("[команда] подходящей команды платы нет")


if __name__ == "__main__":
    sys.exit(main())

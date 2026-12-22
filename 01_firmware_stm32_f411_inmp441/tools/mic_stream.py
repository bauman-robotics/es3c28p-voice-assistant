#!/usr/bin/env python3
"""Непрерывный поток с I2S-микрофона платы: сборка WAV и спектр.

Плата отдаёт готовые половины DMA-буфера строками "M" + 4 hex на отсчёт.
Здесь они собираются в один непрерывный поток (без пауз между командами),
пишутся в WAV и разбираются по спектру.

    .venv/bin/python tools/mic_stream.py --sec 3 --gain 0 \
        --out data/mic/stream.wav

Что печатаем:
  * сколько строк/отсчётов пришло и с какой скоростью (ожидание ~16740/с);
  * пропуски (по счётчикам micseq и по расхождению времени и числа отсчётов);
  * пик, rms, клиппинг, постоянное смещение;
  * спектр: главный пик (для тона 500 Гц должен быть один пик на 500 Гц),
    энергию на 500 Гц и на Найквисте (8370 Гц — там ничего быть не должно).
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

SUP = "http://127.0.0.1:8095"
PORT = "/dev/ttyACM0"
BAUD = 512000
FS = 16740.0          # WS, измерено платой при I2SPR DIV=7
LINE_RE = re.compile(r"^M((?:[0-9A-Fa-f]{4})+)$")


def post(path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        SUP + path, data=json.dumps(body or {}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def send(text: str) -> None:
    post("/api/uart/write", {"port": PORT, "baud": BAUD, "text": text})


def mark() -> int:
    return post("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": 10**9})["to"]


def command(cmd: str, pattern: str, timeout: float = 6.0) -> str:
    """Послать команду и вернуть первую строку, подходящую под pattern."""
    base = mark()
    send(cmd + "\n")
    t0 = time.time()
    buf = ""
    while time.time() - t0 < timeout:
        time.sleep(0.05)
        r = post("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": base})
        base = r["to"]
        buf += r["text"]
        m = re.search(pattern, buf)
        if m:
            return m.group(0)
    return ""


def seq() -> dict:
    # ждём строку целиком: обрезанная даёт ложные «скачки» счётчиков
    line = command("CMD:micseq", r"\[MIC\] seq:[^\r\n]*переполнение буфера=\S+")
    d = {}
    for key in ("HT", "TC", "отправлено", "пропущено", "фаза", "усиление"):
        m = re.search(key + r"=(\d+)", line)
        if m:
            d[key] = int(m.group(1))
    d["raw"] = line
    return d


def record(sec: float, gain: int) -> tuple[list[int], dict]:
    command(f"CMD:micgain {gain}", r"\[MIC\] (усиление|ослабление)[^\r\n]*")
    command("CMD:micrun", r"\[MIC\][^\r\n]*")
    command("CMD:micstream 1", r"\[MIC\] поток[^\r\n]*")
    print("плата: поток включён")

    before = seq()
    samples: list[int] = []
    stalled = {"bytes": 0, "sup_dropped": 0, "skipped": 0, "perf": 0}
    lines = 0
    counts: dict[int, int] = {}
    bad = 0

    base = mark()
    pend = ""                      # хвост строки, разрезанной границей pull
    t0 = time.time()
    while time.time() - t0 < sec:
        r = post("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": base})
        base = r["to"]
        if not r["text"]:
            time.sleep(0.01)
            continue
        stalled["bytes"] += r["bytes"]
        stalled["sup_dropped"] += r["dropped"]
        chunk = pend + r["text"].replace("\r", "")
        *complete, pend = chunk.split("\n")
        for ln in complete:
            ln = ln.strip()
            if not ln:
                continue
            if ln[0] != "M":
                if ln.startswith("[PERF]") or ln.startswith("[CDC]"):
                    stalled["perf"] += 1
                else:
                    stalled["skipped"] += 1
                continue
            m = LINE_RE.match(ln)
            if not m:
                bad += 1
                continue
            hexs = m.group(1)
            n = len(hexs) // 4
            counts[n] = counts.get(n, 0) + 1
            lines += 1
            for i in range(n):
                v = int(hexs[i * 4:(i + 1) * 4], 16)
                samples.append(v - 65536 if v > 32767 else v)
    elapsed = time.time() - t0
    # хвост: часть данных ещё лежит в кольцевом буфере супервизора
    t1 = time.time()
    while time.time() - t1 < 0.25:
        time.sleep(0.02)
        r = post("/api/uart/pull", {"port": PORT, "baud": BAUD, "from": base})
        base = r["to"]
        chunk = pend + r["text"].replace("\r", "")
        *complete, pend = chunk.split("\n")
        for ln in complete:
            ln = ln.strip()
            m = LINE_RE.match(ln) if ln.startswith("M") else None
            if not m:
                continue
            hexs = m.group(1)
            nl = len(hexs) // 4
            counts[nl] = counts.get(nl, 0) + 1
            lines += 1
            for i in range(nl):
                v = int(hexs[i * 4:(i + 1) * 4], 16)
                samples.append(v - 65536 if v > 32767 else v)
    elapsed = time.time() - t0
    after = seq()
    command("CMD:micstream 0", r"\[MIC\] поток[^\r\n]*")

    stats = {"lines": lines, "bad": bad, "elapsed": elapsed, "stalled": stalled,
             "before": before, "after": after, "counts": counts,
             "expected_samples": elapsed * FS}
    return samples, stats


def spectrum(x: np.ndarray, fs: float, label: str, tone: float = 0.0) -> None:
    if len(x) < 4096:
        print("мало данных для спектра")
        return
    x = x - x.mean()
    win = np.hanning(len(x))
    spec = np.abs(np.fft.rfft(x * win))
    freqs = np.fft.rfftfreq(len(x), 1.0 / fs)
    spec[0] = 0.0
    total = np.sum(spec ** 2) or 1.0

    peak_i = int(np.argmax(spec))
    print(f"\n[{label}] отсчётов={len(x)} ({len(x)/fs*1000:.0f} мс), "
          f"пик={np.max(np.abs(x)):.0f}, rms={np.sqrt(np.mean(x**2)):.1f}, "
          f"смещение={x.mean():+.1f}")
    print(f"[{label}] главный пик: {freqs[peak_i]:.1f} Гц "
          f"({spec[peak_i]**2/total*100:.1f}% энергии)")

    for f0, name in ((500.0, "500 Гц"), (FS / 2, "Найквист")):
        idx = np.argmin(np.abs(freqs - f0))
        band = spec[max(0, idx - 2):idx + 3]
        share = np.sum(band ** 2) / total * 100
        print(f"[{label}] {name}: {share:.2f}% энергии")

    top = np.argsort(spec)[-5:][::-1]
    print(f"[{label}] топ-5: " + ", ".join(f"{freqs[i]:.0f} Гц" for i in top))

    if tone > 0:
        # уровень тона относительно локального фона: так тон видно даже тогда,
        # когда в спектре доминирует наводка
        m = (freqs > tone * 0.6) & (freqs < tone * 1.6) & ~((freqs > tone * 0.98) & (freqs < tone * 1.02))
        bg = np.median(spec[m]) or 1.0
        j = int(np.argmin(np.abs(freqs - tone)))
        print(f"[{label}] тон {tone:.0f} Гц: {freqs[j]:.1f} Гц, "
              f"{spec[j] ** 2 / total * 100:.2f}% энергии, {spec[j] / bg:.1f}x над локальным фоном")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sec", type=float, default=3.0)
    ap.add_argument("--gain", type=int, default=0)
    ap.add_argument("--out", default="")
    ap.add_argument("--tone", type=float, default=0.0,
                    help="частота поданного тона, Гц (для оценки сигнал/фон)")
    args = ap.parse_args()

    samples, st = record(args.sec, args.gain)
    n = len(samples)
    if n == 0:
        print("данных нет: ни одной строки 'M'. Смотреть CMD:micseq на плате.")
        sys.exit(1)

    print(f"\nстрок={st['lines']} битых={st['bad']} за {st['elapsed']:.2f} с")
    print(f"отсчётов={n}, ожидание={st['expected_samples']:.0f} "
          f"({(n/st['expected_samples']-1)*100:+.1f} %)")
    print(f"размеров строк: {st['counts']}")
    print(f"байт принято={st['stalled']['bytes']}, потеряно в супервизоре="
          f"{st['stalled']['sup_dropped']}, служебных строк={st['stalled']['perf']}, "
          f"непонятных строк={st['stalled']['skipped']}")
    b, a = st["before"], st["after"]
    print(f"плата: HT +{a.get('HT',0)-b.get('HT',0)}, TC +{a.get('TC',0)-b.get('TC',0)}, "
          f"отправлено +{a.get('отправлено',0)-b.get('отправлено',0)}, "
          f"пропущено +{a.get('пропущено',0)-b.get('пропущено',0)}, "
          f"фаза={a.get('фаза')}, усиление={a.get('усиление')}")

    x = np.asarray(samples, dtype=np.float64)
    clip = int(np.sum(np.abs(x) >= 32760))
    print(f"клиппинг: {clip} отсчётов ({clip/n*100:.2f} %)")

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(round(FS)))
            w.writeframes(np.asarray(samples, dtype="<i2").tobytes())
        print(f"записано: {out}")

    spectrum(x, FS, "весь поток", args.tone)
    if n >= 16384:
        spectrum(x[:16384], FS, "первые 1 с", args.tone)


if __name__ == "__main__":
    main()

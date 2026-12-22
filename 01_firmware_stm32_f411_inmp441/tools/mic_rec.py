#!/usr/bin/env python3
"""Выгрузка отсчётов с I2S-микрофона на ПК.

Плата отдаёт сэмплы hex-строками "Dxxxx" по CDC, скрипт собирает их,
пишет WAV и показывает, что в сигнале на самом деле.

    ./tools/mic_rec.py --sup http://127.0.0.1:8095 --port /dev/ttyACM0 \
                       --ms 2000 --gain 0 --out data/mic/tone.wav

Что проверяем:
  * доминирующую частоту (для тона 1 кГц должна быть ~1000 Гц при 16.7 кГц);
  * уровень пика в dBFS и процент клиппинга;
  * постоянное смещение;
  * гармоники — по ним видно, не «грязный» ли сигнал.

Важно: частота дискретизации у нас не круглая (WS ≈ 16 740 Гц, потому что
делитель подбирался замером под реальную частоту ядра I2S). В WAV пишется
именно она, иначе тон 1 кГц окажется сдвинутым.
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

SAMPLE_RATE_DEFAULT = 16740  # WS, измерено платой при DIV=7


def sup_post(base: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body or {}).encode()
    req = urllib.request.Request(
        base + path, data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def pull(base: str, port: str, baud: int, mark: int | None = None) -> tuple[str, int]:
    body = {"port": port, "baud": baud}
    if mark is not None:
        body["from"] = mark
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        base + "/api/uart/pull", data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=120) as r:
        out = json.load(r)
    return out.get("text") or "", int(out.get("to") or 0)


def write(base: str, port: str, baud: int, text: str) -> None:
    sup_post(base + "/api/uart/write", {"port": port, "baud": baud, "text": text})


def cmd(base: str, port: str, baud: int, text: str, wait: float = 0.8) -> str:
    _, mark = pull(base, port, baud)
    write(base, port, baud, text + "\n")
    time.sleep(wait)
    out, _ = pull(base, port, baud, mark)
    return out


def capture(base: str, port: str, baud: int, ms: int, gain: int) -> list[int]:
    cmd(base, port, baud, "\n", 0.3)
    cmd(base, port, baud, "CMD:micrun", 0.6)
    cmd(base, port, baud, f"CMD:micgain {gain}", 0.4)

    _, mark = pull(base, port, baud)
    write(base, port, baud, f"CMD:micrec {ms}\n")

    samples: list[int] = []
    deadline = time.time() + ms / 1000.0 + 15.0
    done = False
    while time.time() < deadline and not done:
        text, mark = pull(base, port, baud, mark)
        for m in re.finditer(r"D([0-9A-Fa-f]{4})", text):
            raw = int(m.group(1), 16)
            samples.append(raw - 0x10000 if raw & 0x8000 else raw)
        if "запись окончена" in text:
            done = True
        time.sleep(0.05)
    return samples


def analyze(samples: list[int], fs: int, out: Path) -> None:
    import numpy as np

    x = np.asarray(samples, dtype=np.int16)
    if x.size < 64:
        print(f"! получено всего {x.size} сэмплов — запись не удалась")
        return

    xf = x.astype(np.float64)
    mean = float(xf.mean())
    ac = xf - mean
    peak = float(np.abs(ac).max()) or 1.0
    rms = float(np.sqrt((ac ** 2).mean()))
    clipped = int((np.abs(xf) >= 32760).sum())

    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(fs)
        w.writeframes(x.tobytes())

    n = x.size
    win = np.hanning(n)
    spec = np.abs(np.fft.rfft(ac * win))
    freqs = np.fft.rfftfreq(n, 1.0 / fs)
    k = int(spec.argmax())
    f0 = float(freqs[k])
    # гармоники: ищем пики около 2f0 и 3f0
    def band_power(f: float, frac: float = 0.03) -> float:
        lo, hi = f * (1 - frac), f * (1 + frac)
        mask = (freqs >= lo) & (freqs <= hi)
        return float(spec[mask].max()) if mask.any() else 0.0

    p1 = float(spec[k]) or 1.0
    p2 = band_power(2 * f0) if 2 * f0 < fs / 2 else 0.0
    p3 = band_power(3 * f0) if 3 * f0 < fs / 2 else 0.0

    print(f"файл          : {out}  ({n} сэмплов, {n / fs:.2f} с, {fs} Гц)")
    print(f"пик           : {peak:.0f} ({20 * np.log10(peak / 32768):+.1f} dBFS)")
    print(f"AC rms        : {rms:.0f} ({20 * np.log10(max(rms, 1) / 32768):+.1f} dBFS)")
    print(f"смещение      : {mean:+.0f}")
    print(f"клиппинг      : {clipped} сэмплов ({100 * clipped / n:.1f} %)")
    print(f"основная частота: {f0:.1f} Гц")
    if p1:
        print(f"2-я гармоника : {20 * np.log10(max(p2 / p1, 1e-9)):+.1f} дБ от основной")
        print(f"3-я гармоника : {20 * np.log10(max(p3 / p1, 1e-9)):+.1f} дБ от основной")

    # картинка: осциллограмма + спектр
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 6))
        t = np.arange(n) / fs
        ax1.plot(t, ac, linewidth=0.6)
        ax1.set_xlabel("время, с")
        ax1.set_ylabel("отсчёт")
        ax1.set_title(f"Микрофон: {n} сэмплов, {fs} Гц")
        ax1.grid(alpha=0.3)

        ax2.plot(freqs[: len(freqs) // 8], spec[: len(freqs) // 8], linewidth=0.7)
        ax2.axvline(f0, color="g", linestyle="--", linewidth=0.8, label=f"{f0:.0f} Гц")
        ax2.set_xlabel("частота, Гц")
        ax2.set_ylabel("амплитуда")
        ax2.set_title("Спектр")
        ax2.legend()
        ax2.grid(alpha=0.3)

        png = out.with_suffix(".png")
        fig.tight_layout()
        fig.savefig(png, dpi=110)
        print(f"график        : {png}")
    except Exception as e:  # matplotlib не обязателен
        print(f"(график не построен: {e})")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sup", default="http://127.0.0.1:8095", help="адрес супервизора")
    ap.add_argument("--port", default="/dev/ttyACM0", help="порт CDC")
    ap.add_argument("--baud", type=int, default=512000)
    ap.add_argument("--ms", type=int, default=2000, help="длительность, мс")
    ap.add_argument("--gain", type=int, default=0, help="усиление 0..6 (x1..x64)")
    ap.add_argument("--fs", type=int, default=SAMPLE_RATE_DEFAULT, help="частота дискретизации")
    ap.add_argument("--out", default="data/mic/record.wav")
    args = ap.parse_args()

    print(f"пишу {args.ms} мс, усиление x{1 << args.gain}...")
    samples = capture(args.sup, args.port, args.baud, args.ms, args.gain)
    print(f"получено {len(samples)} сэмплов")
    analyze(samples, args.fs, Path(args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())

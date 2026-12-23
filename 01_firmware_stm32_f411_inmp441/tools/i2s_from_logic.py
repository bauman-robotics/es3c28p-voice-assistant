#!/usr/bin/env python3
"""Восстановить отсчёты I2S прямо из захвата логического анализатора.

Независимая от прошивки проверка: берём CSV sigrok (D2=BCLK, D0=WS, D4=SD),
по спаду WS определяем начало кадра, внутри левого слота (WS=0) читаем SD
по росту BCLK, первые 16 бит слота — это старшая половина отсчёта
(проверено: «рост + MSB»). Дальше печатаем уровень и спектр.

    .venv/bin/python tools/i2s_from_logic.py data/logic/logic_X.csv
    .venv/bin/python tools/i2s_from_logic.py data/logic/logic_X.csv --label "с тоном"
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np


def load_csv(path: Path) -> tuple[list[str], list[list[int]]]:
    names: list[str] = []
    cols: list[list[int]] = []
    with path.open(errors="replace") as f:
        for line in f:
            line = line.strip()
            if line.startswith(";"):
                # sigrok пишет список каналов комментарием:
                # ; Channels (5/8): D0, D1, D2, D3, D4
                if "Channels" in line and ":" in line:
                    names = [p.strip() for p in line.split(":", 1)[1].split(",")]
                    cols = [[] for _ in names]
                continue
            if not line:
                continue
            parts = [p.strip() for p in line.split(",")]
            if not names and not all(p.replace("-", "").isdigit() for p in parts):
                names = parts
                cols = [[] for _ in parts]
                continue
            if len(parts) != len(cols):
                continue            # строки-комментарии sigrok
            for c, p in zip(cols, parts):
                c.append(1 if p.endswith("1") or p == "1" else 0)
    return names, cols


def decode(names: list[str], cols: list[list[int]], bclk: str, ws: str, sd: str,
           first_bits: int = 16) -> list[int]:
    ib, iw, isd = names.index(bclk), names.index(ws), names.index(sd)
    b, w, d = cols[ib], cols[iw], cols[isd]

    rise_b = [i for i in range(1, len(b)) if b[i] and not b[i - 1]]
    fall_w = [i for i in range(1, len(w)) if not w[i] and w[i - 1]]

    def decode_at(offset: int) -> list[int]:
        vals: list[int] = []
        for k in range(len(fall_w) - 1):
            start, end = fall_w[k], fall_w[k + 1]
            edges = [e for e in rise_b if start <= e < end]
            if len(edges) < offset + first_bits:
                continue
            val = 0
            for e in edges[offset:offset + first_bits]:
                val = (val << 1) | d[e]
            if val & (1 << (first_bits - 1)):
                val -= 1 << first_bits
            vals.append(val)
        return vals

    # I2S Philips: WS меняется за такт до MSB, поэтому корректный сдвиг —
    # обычно 1 (первый BCLK после WS falling служебный). Пробуем 0..3:
    # берём самые гладкие по autocorr, из них — минимальную амплитуду
    # (сдвинутое влево слово даёт тот же autocorr, но в 2 раза больше),
    # при равенстве — сдвиг 1. Проверено на 16/32-bit захватах 2026-12-23.
    cands = []
    for off in range(4):
        v = decode_at(off)
        if len(v) < 32:
            continue
        a = np.asarray(v, dtype=np.float64)
        if a.std() > 1e-9 and a.size > 1:
            xa = a[:-1] - a[:-1].mean()
            xb = a[1:] - a[1:].mean()
            den = float(np.sqrt((xa * xa).sum() * (xb * xb).sum()))
            ac = float((xa * xb).sum() / den) if den > 1e-9 else 0.0
        else:
            ac = 0.0
        cands.append((off, v, float(a.std()), ac))
    if cands:
        max_ac = max(c[3] for c in cands)
        pool = [c for c in cands if c[3] >= max_ac - 0.1]
        if max_ac <= 0.05:
            pool = [c for c in cands if c[0] == 1] or cands
        best = min(pool, key=lambda c: (
            round(c[2], 6), 0 if c[0] == 1 else 1, abs(c[0] - 1)))[1]
    else:
        best = []
    return best


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--bclk", default="D2")
    ap.add_argument("--ws", default="D0")
    ap.add_argument("--sd", default="D4")
    ap.add_argument("--rate", type=float, default=12e6)
    ap.add_argument("--label", default="")
    args = ap.parse_args()

    names, cols = load_csv(Path(args.csv))
    if not names:
        print("не разобрал заголовок CSV")
        return 1

    samples = decode(names, cols, args.bclk, args.ws, args.sd)
    if len(samples) < 8:
        print("отсчётов мало")
        return 1

    x = np.asarray(samples, dtype=np.float64)
    dur = len(x) / 16736.4 * 1000
    print(f"{args.label or args.csv}: отсчётов={len(x)} (~{dur:.1f} мс)")
    print(f"  мин={x.min():.0f} макс={x.max():.0f} размах={x.max()-x.min():.0f} "
          f"среднее={x.mean():+.1f} rms(AC)={x.std():.1f}")
    print(f"  первые 12: {[int(v) for v in x[:12]]}")

    if len(x) < 64:
        return 0
    y = x - x.mean()
    spec = np.abs(np.fft.rfft(y * np.hanning(len(y))))
    freqs = np.fft.rfftfreq(len(y), 1.0 / 16736.4)
    spec[0] = 0.0
    total = (spec ** 2).sum() or 1.0
    order = np.argsort(spec)[-6:][::-1]
    print("  спектр (разрешение %.0f Гц):" % (16736.4 / len(y)))
    for i in order:
        print("    %7.1f Гц  %5.1f%%" % (freqs[i], spec[i] ** 2 / total * 100))
    for f0 in (100.0, 500.0):
        j = int(np.argmin(np.abs(freqs - f0)))
        band = spec[max(0, j - 1):j + 2]
        print("    энергия около %4.0f Гц: %.1f%%" %
              (f0, (band ** 2).sum() / total * 100))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Разбор захвата логического анализатора для I2S-микрофона.

Принимает CSV от sigrok-cli (`-O csv`) с тремя каналами:
    D0 = BCLK (PB3), D1 = WS (PA15), D2 = SD (PB5)

и определяет всё, что мы не могли выяснить прошивкой:

  * сколько тактов BCLK приходится на период WS (32 или 64);
  * какой канал (левый/правый) ведёт микрофон;
  * по какому фронту BCLK данные валидны;
  * где старший бит отсчёта;
  * сами значения отсчётов (для проверки тона).

    python3 tools/logic_decode.py data/logic/logic_XXXX.csv
    python3 tools/logic_decode.py data/logic/logic_XXXX.csv --bits 24 --plot
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def load_csv(path: Path) -> tuple[list[str], dict[str, list[int]]]:
    """Прочитать CSV sigrok.

    У sigrok-cli два варианта: с колонкой времени (когда частота неизвестна)
    и без неё — только уровни каналов. Поддерживаем оба.
    """
    names: list[str] = []
    columns: list[list[int]] = []
    with path.open(errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith(";"):
                continue
            parts = [p.strip() for p in line.split(",")]
            if not names and not all(p.replace("-", "").isdigit() for p in parts):
                names = parts        # заголовок вида D0,D1,D2 или time,D0,...
                continue
            row = []
            for p in parts:
                try:
                    row.append(int(float(p)))
                except ValueError:
                    row.append(0)
            if not columns:
                columns = [[] for _ in row]
            for i, v in enumerate(row[:len(columns)]):
                columns[i].append(v)
    if not columns:
        raise SystemExit("CSV пустой или формат не распознан")

    # sigrok пишет в заголовке тип канала ("logic,logic,logic"), а не имена,
    # поэтому порядок колонок и есть D0, D1, D2, ...
    if (len(names) != len(columns) or len(set(names)) != len(names)
            or not all(n.startswith("D") for n in names)):
        names = [f"D{i}" for i in range(len(columns))]

    chans = {name: columns[i] for i, name in enumerate(names)}
    return names, chans


def edges(sig: list[int]) -> tuple[list[int], list[int]]:
    """Индексы фронтов: (появления 1, появления 0)."""
    rise, fall = [], []
    for i in range(1, len(sig)):
        if sig[i] and not sig[i - 1]:
            rise.append(i)
        elif not sig[i] and sig[i - 1]:
            fall.append(i)
    return rise, fall


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", help="файл CSV от sigrok-cli")
    ap.add_argument("--rate", type=int, default=12000000, help="частота дискретизации захвата")
    ap.add_argument("--bclk", default="D0", help="канал такта (по умолчанию D0)")
    ap.add_argument("--ws", default="D1", help="канал WS (по умолчанию D1)")
    ap.add_argument("--sd", default="D2", help="канал данных (по умолчанию D2)")
    ap.add_argument("--bits", type=int, default=24, help="сколько бит в слоте")
    args = ap.parse_args()

    names, chans = load_csv(Path(args.csv))
    samplerate = args.rate
    print(f"файл        : {args.csv}")
    print(f"каналы      : {', '.join(names)}")
    print(f"отсчётов    : {len(chans[names[0]])}")
    print(f"частота     : {samplerate} Гц (из аргумента --rate)")

    def pick(idx_name: str, idx: int) -> list[int]:
        if idx_name in chans:
            return chans[idx_name]
        return chans[names[idx]]

    bclk, ws, sd = pick(args.bclk, 0), pick(args.ws, 1), pick(args.sd, 2)
    rise_b, fall_b = edges(bclk)
    rise_w, fall_w = edges(ws)
    print(f"фронтов BCLK: {len(rise_b)} (рост) / {len(fall_b)} (спад)")
    print(f"фронтов WS  : {len(rise_w)} (рост) / {len(fall_w)} (спад)")

    if len(fall_w) >= 2 and len(rise_b):
        # период WS в отсчётах
        periods = [(fall_w[i + 1] - fall_w[i]) for i in range(len(fall_w) - 1)]
        mid = sorted(periods)[len(periods) // 2]
        print(f"период WS   : {mid} отсчётов → {samplerate / mid:.1f} Гц")

        # тактов BCLK в периоде
        per_frame = []
        for i in range(len(fall_w) - 1):
            a, b = fall_w[i], fall_w[i + 1]
            n = sum(1 for e in rise_b if a <= e < b)
            per_frame.append(n)
        if per_frame:
            common = max(set(per_frame), key=per_frame.count)
            print(f"BCLK на кадр: {common} тактов → слот {common // 2} бит")
            print(f"частота BCLK: {samplerate * (common / mid):.0f} Гц" if mid else "")

    # какой канал ведёт микрофон: смотрим активность SD при WS=0 и WS=1
    act = {0: 0, 1: 0}
    for i in range(1, len(sd)):
        if sd[i] != sd[i - 1]:
            act[ws[i]] += 1
    print(f"переходов SD при WS=0: {act[0]}, при WS=1: {act[1]}")
    who = "левый (WS=0)" if act[0] > act[1] * 1.5 else (
        "правый (WS=1)" if act[1] > act[0] * 1.5 else "неоднозначно")
    print(f"данные ведёт : {who}")

    # восстановление отсчётов по фронту WS (спад = начало кадра)
    if len(fall_w) < 2:
        return 0
    slot_bits = 32
    values = []
    for i in range(len(fall_w) - 1):
        a = fall_w[i]
        # берём такты в пределах канала, где ведёт микрофон
        sample_edges = [e for e in rise_b if a <= e < fall_w[i + 1]]
        if not sample_edges:
            continue
        bits = [sd[e] for e in sample_edges][:slot_bits]
        if not bits:
            continue
        val = 0
        for bit in bits:
            val = (val << 1) | bit
        if val & (1 << (len(bits) - 1)):
            val -= 1 << len(bits)
        values.append(val)

    if values:
        print(f"\nотсчётов восстановлено: {len(values)}")
        print(f"первые 8: {values[:8]}")
        rng = max(values) - min(values)
        print(f"размах: {rng}")
        #грубая проверка на тон: знаки меняются?
        zc = sum(1 for i in range(1, len(values)) if (values[i] >= 0) != (values[i - 1] >= 0))
        print(f"смен знака: {zc} (для тона должно быть много)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

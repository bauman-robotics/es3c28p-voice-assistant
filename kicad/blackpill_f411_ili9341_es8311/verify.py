#!/usr/bin/env python3
"""Проверка схемы по netlist: сверяет её с таблицей NETS из gen.py.

Запуск:  python3 verify.py
Требует, чтобы уже были сделаны
  kicad_cli sch export netlist ... -o out/blackpill_f411_ili9341.net
  kicad_cli sch erc ... -o out/erc.rpt
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gen  # noqa: E402  (таблицы NETS/U1_LEFT/U1_RIGHT/J1_PINS/J2_PINS)

NETLIST = os.path.join(HERE, "out", gen.PROJECT + ".net")
ERC = os.path.join(HERE, "out", "erc.rpt")


def parse_netlist(path):
    src = open(path, encoding="utf-8").read()
    nets = {}
    for chunk in re.split(r"\n    \(net ", src[src.index("(nets"):])[1:]:
        name = re.search(r'\(name "([^"]*)"\)', chunk).group(1).lstrip("/")
        nodes = set(re.findall(r'\(node \(ref "([^"]+)"\) \(pin "([^"]+)"\)', chunk))
        nets[name] = nodes
    return nets


def pin_name(ref, num):
    """Человеческое имя пина для отчёта."""
    if ref == "U1":
        i = int(num) - 1
        return gen.U1_LEFT[i] if i < 20 else gen.U1_RIGHT[i - 20]
    if ref == "J1":
        return gen.J1_PINS[int(num) - 1][0]
    if ref == "J2":
        return gen.J2_PINS[int(num) - 1][0]
    return "pin" + num


def main():
    nets = parse_netlist(NETLIST)
    where = {}          # (ref, pin) -> имя цепи
    for name, nodes in nets.items():
        for node in nodes:
            where[node] = name

    errors = []
    for net, members in gen.NETS:
        for ref, num in members:
            got = where.get((ref, num))
            if got is None:
                errors.append("пин %s.%s (%s) вообще не попал ни в одну цепь"
                              % (ref, num, pin_name(ref, num)))
            elif got != net:
                errors.append("%s.%s (%s) в цепи '%s', а должно быть в '%s'"
                              % (ref, num, pin_name(ref, num), got, net))
        # все пины цепи должны быть в одной цепи между собой
        seen = {where.get(m) for m in members}
        if len(seen) > 1:
            errors.append("цепь '%s' разорвана: пины разошлись по %s" % (net, seen))

    # лишние пины в цепях (кроме power-символов) — признак случайного замыкания
    expected = {(ref, num) for _, members in gen.NETS for ref, num in members}
    for name, nodes in nets.items():
        if name.startswith(("unconnected-", "Net-(")):
            continue          # одиночные пины и автогенерённые имена — норма
        extra = nodes - expected - {(r, p) for r, p in nodes if r.startswith("#")}
        if extra:
            errors.append("в цепи '%s' лишние пины: %s"
                          % (name, sorted("%s.%s" % (r, p) for r, p in extra)))

    # факты из распиновки, которые легко проверить
    must_share = [
        # дисплей — SPI1, нумерация выводов модуля MSP2807
        ("SPI1_SCK", [("U1", "30"), ("J1", "7")]),
        ("SPI1_MOSI", [("U1", "32"), ("J1", "6")]),
        ("SPI1_MISO", [("U1", "31"), ("J1", "9")]),
        ("LCD_CS", [("U1", "33"), ("J1", "3")]),
        ("LCD_BL", [("U1", "23"), ("J1", "8")]),
        # тач — отдельная SPI2
        ("TOUCH_SCK", [("U1", "35"), ("J1", "10")]),
        ("TOUCH_MOSI", [("U1", "4"), ("J1", "12")]),
        ("TOUCH_MISO", [("U1", "3"), ("J1", "13")]),
        ("TOUCH_CS", [("U1", "2"), ("J1", "11")]),
        ("TOUCH_IRQ", [("U1", "17"), ("J1", "14")]),
        # кодек ES8311: I2S3 + I2C1 + /SD + питание
        ("I2S3_MCLK", [("U1", "5"), ("J2", "6")]),    # PA8
        ("I2S3_BCLK", [("U1", "11"), ("J2", "7")]),   # PB3
        ("I2S3_WS", [("U1", "10"), ("J2", "9")]),     # PA15
        ("I2S3_DIN", [("U1", "13"), ("J2", "10")]),   # PB5 -> DI
        ("I2S3_DOUT", [("U1", "12"), ("J2", "8")]),   # PB4 <- DO
        ("I2C1_SCL", [("U1", "14"), ("J2", "5")]),    # PB6
        ("I2C1_SDA", [("U1", "15"), ("J2", "4")]),    # PB7
        ("AMP_SD", [("U1", "1"), ("J2", "3")]),       # PB12
        ("+5V", [("U1", "18"), ("U1", "40"), ("J2", "1")]),
        ("+3V3", [("U1", "20"), ("U1", "38"), ("J1", "1")]),
        ("GND", [("J1", "2"), ("J2", "2")]),
    ]
    for net, pins in must_share:
        for p in pins:
            if where.get(p) != net:
                errors.append("ожидалось %s в цепи '%s', а он в '%s'"
                              % (".".join(p), net, where.get(p)))

    # шины не должны пересекаться: у тача и дисплея разные SCK/MOSI/MISO
    for a, b in (("SPI1_SCK", "TOUCH_SCK"), ("SPI1_MOSI", "TOUCH_MOSI"),
                 ("SPI1_MISO", "TOUCH_MISO")):
        na, nb = nets.get(a, set()), nets.get(b, set())
        if na & nb:
            errors.append("шины %s и %s пересекаются по пинам %s" % (a, b, na & nb))

    single = [n for n, nodes in nets.items()
              if not n.startswith(("unconnected-", "Net-("))
              and len([x for x in nodes if not x[0].startswith("#")]) == 1]
    if single:
        errors.append("однопиновые цепи: %s" % single)

    # ERC
    erc_errors = 0
    if os.path.exists(ERC):
        m = re.search(r"Errors (\d+)", open(ERC, encoding="utf-8").read())
        erc_errors = int(m.group(1)) if m else 0
        if erc_errors:
            errors.append("ERC: %d ошибок (см. %s)" % (erc_errors, ERC))

    print("цепей в netlist: %d, пинов: %d" % (len(nets), len(where)))
    for net, members in gen.NETS:
        left = " / ".join("%s.%s(%s)" % (r, n, pin_name(r, n)) for r, n in members)
        print("  %-11s %s" % (net, left))
    if errors:
        print("\nОШИБКИ (%d):" % len(errors))
        for e in errors:
            print(" -", e)
        return 1
    print("\nOK: netlist совпадает с распиновкой, ERC без ошибок")
    return 0


if __name__ == "__main__":
    sys.exit(main())

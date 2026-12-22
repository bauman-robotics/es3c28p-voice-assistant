#!/usr/bin/env python3
"""Генератор схемы (вариант 2): Blackpill F411 + MSP2807 + ES8311/NS4150B.

Источник истины — таблицы NETS/U1_*/*_PINS ниже. Из них генерируются:
  * blackpill_f411_ili9341_es8311.kicad_sch  — схема
  * blackpill_f411_ili9341_es8311.kicad_sym  — локальная библиотека символов
  * sym-lib-table / fp-lib-table     — таблицы библиотек проекта
  * README.md                        — таблицы соединений
Поэтому схема и документация не могут разойтись.

Запуск:  ./gen.py        (нужен source ../../tools/kicad_env.sh)
"""
import os
import re
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = "blackpill_f411_ili9341_es8311"
SYMDIR = os.environ.get(
    "KICAD9_SYMBOL_DIR",
    "/home/ypc/projects/20_Dsh_sandbox__kicad/work/root/usr/share/kicad/symbols",
)
TPLDIR = os.environ.get(
    "KICAD9_TEMPLATE_DIR",
    "/home/ypc/projects/20_Dsh_sandbox__kicad/work/root/usr/share/kicad/template",
)

# ---------------------------------------------------------------- S-expr утилиты


def block_end(s, i):
    """Индекс за закрывающей скобкой блока, начинающегося в s[i] == '('."""
    depth = 0
    in_str = False
    j = i
    while j < len(s):
        c = s[j]
        if in_str:
            if c == "\\":
                j += 2
                continue
            if c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    raise ValueError("unbalanced s-expr at %d" % i)


def lib_symbol(name):
    """Достаёт top-level (symbol "name" ...) из .kicad_sym."""
    src = open(os.path.join(SYMDIR, name.split(":")[0] + ".kicad_sym"), encoding="utf-8").read()
    short = name.split(":")[1]
    i = src.find('\n\t(symbol "%s"' % short)
    if i < 0:
        raise SystemExit("symbol %s not found" % name)
    i += 1
    j = block_end(src, i)
    block = src[i:j]
    # внешнему символу даём имя с ником библиотеки
    block = block.replace('(symbol "%s"' % short, '(symbol "%s"' % name, 1)
    return block


def pins_of(block):
    """Список пинов: [{num, name, x, y, angle, length, etype}]."""
    out = []
    for m in re.finditer(r"\(pin\s", block):
        i = m.start()
        j = block_end(block, i)
        p = block[i:j]
        at = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\)", p)
        ln = re.search(r"\(length\s+([\d.]+)\)", p)
        nm = re.search(r'\(name\s+"([^"]*)"', p)
        nu = re.search(r'\(number\s+"([^"]*)"', p)
        et = re.search(r"\(pin\s+(\w+)\s+(\w+)", p)
        if not (at and nu):
            continue
        out.append(
            dict(
                num=nu.group(1),
                name=nm.group(1) if nm else "",
                x=float(at.group(1)),
                y=float(at.group(2)),
                angle=float(at.group(3)),
                length=float(ln.group(1)) if ln else 2.54,
                etype=et.group(1) if et else "passive",
                shape=et.group(2) if et else "line",
            )
        )
    return out


# ---------------------------------------------------------------- описание символов

PITCH = 2.54
PIN_LEN = 5.08

# Левый ряд Blackpill (сверху вниз), WeAct V2.0 (2x20)
U1_LEFT = ["PB12", "PB13", "PB14", "PB15", "PA8", "PA9", "PA10", "PA11", "PA12",
           "PA15", "PB3", "PB4", "PB5", "PB6", "PB7", "PB8", "PB9", "5V", "GND", "3V3"]
# Правый ряд
U1_RIGHT = ["GND", "PC13", "PC14", "PC15", "PA0", "PA1", "PA2", "PA3", "PA4",
            "PA5", "PA6", "PA7", "PB0", "PB1", "PB10", "PB11", "NRST", "3V3", "GND", "5V"]

POWER_PINS = {"3V3", "GND", "5V"}

# Пины разъёмов — passive: это контакты модулей, а не выходы микросхем.
# Иначе ERC справедливо ругается на два Output на одной шине (MISO и T_DO).
J1_PINS = [  # ILI9341 + XPT2046, 14-контактный модуль
    ("VCC", "power_in"), ("GND", "power_in"), ("CS", "passive"), ("RESET", "passive"),
    ("DC", "passive"), ("MOSI", "passive"), ("SCK", "passive"), ("LED", "passive"),
    ("MISO", "passive"), ("T_CLK", "passive"), ("T_CS", "passive"), ("T_DIN", "passive"),
    ("T_DO", "passive"), ("T_IRQ", "passive"),
]
# WeAct ES8311 + NS4150B (моно-кодек), 10 контактов — порядок как на модуле
# (VCC GND SD SDA SCL MC BCK DO WS DI), см. Hardware/...SchDoc.pdf в репозитории
# модуля.
J2_PINS = [
    ("VCC", "power_in"), ("GND", "power_in"), ("SD", "passive"), ("SDA", "passive"),
    ("SCL", "passive"), ("MC", "passive"), ("BCK", "passive"), ("DO", "passive"),
    ("WS", "passive"), ("DI", "passive"),
]

# Соединения: (имя цепи, [(ref, номер пина), ...])
NETS = [
    # --- аудиокодек ES8311: I2S3 + I2C1 + управление усилителем ---
    ("I2S3_MCLK", [("U1", "5"), ("J2", "6")]),      # PA8  -> MC  (MCO1)
    ("I2S3_BCLK", [("U1", "11"), ("J2", "7")]),     # PB3  -> BCK
    ("I2S3_WS", [("U1", "10"), ("J2", "9")]),       # PA15 -> WS
    ("I2S3_DIN", [("U1", "13"), ("J2", "10")]),     # PB5  -> DI  (данные в кодек)
    ("I2S3_DOUT", [("U1", "12"), ("J2", "8")]),     # PB4  -> DO  (данные из кодека)
    ("I2C1_SCL", [("U1", "14"), ("J2", "5")]),      # PB6  -> SCL
    ("I2C1_SDA", [("U1", "15"), ("J2", "4")]),      # PB7  -> SDA
    ("AMP_SD", [("U1", "1"), ("J2", "3")]),         # PB12 -> SD  (включение NS4150B)
    # --- дисплей ILI9341, SPI1 ---
    ("SPI1_SCK", [("U1", "30"), ("J1", "7")]),      # PA5  -> J1 pin7 SCK
    ("SPI1_MOSI", [("U1", "32"), ("J1", "6")]),     # PA7  -> J1 pin6 MOSI
    ("SPI1_MISO", [("U1", "31"), ("J1", "9")]),     # PA6  -> J1 pin9 MISO (ПО не использует)
    ("LCD_CS", [("U1", "33"), ("J1", "3")]),        # PB0  -> J1 pin3 CS
    ("LCD_DC", [("U1", "29"), ("J1", "5")]),        # PA4  -> J1 pin5 DC/RS
    ("LCD_RST", [("U1", "34"), ("J1", "4")]),       # PB1  -> J1 pin4 RESET
    ("LCD_BL", [("U1", "23"), ("J1", "8")]),        # PC14 -> J1 pin8 LED (подсветка)
    # --- тач XPT2046, ОТДЕЛЬНАЯ шина SPI2 ---
    ("TOUCH_SCK", [("U1", "35"), ("J1", "10")]),    # PB10 -> J1 pin10 T_CLK
    ("TOUCH_MOSI", [("U1", "4"), ("J1", "12")]),    # PB15 -> J1 pin12 T_DIN
    ("TOUCH_MISO", [("U1", "3"), ("J1", "13")]),    # PB14 -> J1 pin13 T_DO
    ("TOUCH_CS", [("U1", "2"), ("J1", "11")]),      # PB13 -> J1 pin11 T_CS
    ("TOUCH_IRQ", [("U1", "17"), ("J1", "14")]),    # PB9  -> J1 pin14 T_IRQ
    # --- питание ---
    ("+3V3", [("U1", "20"), ("U1", "38"), ("J1", "1"), ("C1", "1"), ("C2", "1")]),
    ("+5V", [("U1", "18"), ("U1", "40"), ("J2", "1"), ("C3", "1"), ("C4", "1")]),
    ("GND", [("U1", "19"), ("U1", "21"), ("U1", "39"), ("J1", "2"), ("J2", "2"),
             ("C1", "2"), ("C2", "2"), ("C3", "2"), ("C4", "2")]),
]

NOTES = [
    (20, 105, "U1 — Blackpill STM32F411CEU6 (WeAct V2.0).\n"
              "Пины 1..20 — левый ряд сверху вниз, 21..40 — правый ряд.\n"
              "Крестик на ножке = no-connect (в этой сборке нога свободна)."),
    (20, 186, "USB (PA11/PA12) выведен на разъём самой Blackpill:\n"
              "внешних цепей нет, ноги помечены no-connect."),
    (150, 62, "J1 — модуль MSP2807 (2.8\" ILI9341 + тач XPT2046), 14 контактов.\n"
              "Нумерация выводов 1..14 — как на самом модуле (info/00_pinouts.md).\n"
              "ВНИМАНИЕ: тач сидит на ОТДЕЛЬНОЙ шине SPI2, а не на SPI1 дисплея."),
    (150, 132, "PC13 — светодиод состояния на самой плате Blackpill\n"
               "(резистор к +3.3 В), горит при низком уровне.\n"
               "Подсветка дисплея — PC14, активный высокий (BACK_LIGHT)."),
    (150, 168, "J2 — WeAct ES8311 + NS4150B: моно-кодек, I2C + I2S, усилитель 4Ω 2.8 Вт.\n"
               "Выводы 1..10 как на модуле: VCC GND SD SDA SCL MC BCK DO WS DI.\n"
               "На модуле свои: микрофон 4 мм, LDO 3.3 В, подтяжки I2C, колодка O+/O-,\n"
               "переключатель CE (адрес 0x18 при CE=0)."),
    (150, 230, "MCLK — с PA8 (MCO1) либо из BCLK (бит MCLK_SEL в кодеке), тогда PA8 свободен.\n"
               "SD (pin 3) включает усилитель NS4150B, управление с PB12.\n"
               "Вход кодека — DI (PB5), выход — DO (PB4)."),
    (288, 140, "Две шины питания: +3V3 — дисплей (C1/C2), +5V — кодек и усилитель (C3/C4).\n"
               "Модуль ES8311 сам делает 3.3 В из VCC; от 5 В NS4150B громче.\n"
               "PWR_FLAG — только для ERC, в железе их нет."),
    (330, 100, "SPI1 (дисплей): PA5 SCK / PA7 MOSI / PA6 MISO / PB0 CS.\n"
               "Передача только на дисплей; MISO (PA6) настроен, но не читается.\n"
               "SPI2 (тач): PB10 SCK / PB15 MOSI / PB14 MISO / PB13 CS."),
]


def make_symbol(name, ref, value, pins, half_width, body_half_h, desc="", indent=4,
                full_name=None):
    """Строит текст символа. pins: [(num, name, side, y, etype)].

    name      — короткое имя (его носят вложенные блоки <name>_0_1/<name>_1_1);
    full_name — имя в заголовке: в схеме обязано совпадать с lib_id (с ником).
    """
    pad = " " * indent
    p1 = " " * (indent + 2)
    p2 = " " * (indent + 4)
    p3 = " " * (indent + 6)
    L = []
    L.append('%s(symbol "%s" (pin_names (offset 1.016)) (exclude_from_sim no) '
             '(in_bom yes) (on_board yes)' % (pad, full_name or name))
    L.append('%s(property "Reference" "%s" (at 0 %.3f 0) '
             '(effects (font (size 1.27 1.27))))' % (p1, ref, body_half_h + 3.81))
    L.append('%s(property "Value" "%s" (at 0 %.3f 0) '
             '(effects (font (size 1.27 1.27))))' % (p1, value, -body_half_h - 3.81))
    L.append('%s(property "Footprint" "" (at 0 0 0) '
             '(effects (font (size 1.27 1.27)) (hide yes)))' % p1)
    L.append('%s(property "Datasheet" "~" (at 0 0 0) '
             '(effects (font (size 1.27 1.27)) (hide yes)))' % p1)
    L.append('%s(property "Description" "%s" (at 0 0 0) '
             '(effects (font (size 1.27 1.27)) (hide yes)))' % (p1, desc))
    L.append('%s(symbol "%s_0_1"' % (p1, name))
    L.append('%s(rectangle (start %.3f %.3f) (end %.3f %.3f) '
             '(stroke (width 0.254) (type default)) (fill (type background)))'
             % (p2, -half_width, body_half_h, half_width, -body_half_h))
    L.append('%s)' % p1)
    L.append('%s(symbol "%s_1_1"' % (p1, name))
    for num, pname, side, y, etype in pins:
        if side == "left":
            x, ang = -half_width - PIN_LEN, 0
        else:
            x, ang = half_width + PIN_LEN, 180
        L.append('%s(pin %s line (at %.3f %.3f %d) (length %.3f)'
                 % (p2, etype, x, y, ang, PIN_LEN))
        L.append('%s(name "%s" (effects (font (size 1.27 1.27))))' % (p3, pname))
        L.append('%s(number "%s" (effects (font (size 1.27 1.27))))' % (p3, num))
        L.append('%s)' % p2)
    L.append('%s)' % p1)
    L.append('%s)' % pad)
    return "\n".join(L)


def build_custom_symbols(indent=4, prefix=""):
    syms = {}

    # --- Blackpill: два ряда по 20 ---
    n = 20
    top = (n - 1) * PITCH / 2          # 24.13
    body_h = top + PITCH * 1.5         # 27.94
    pins = []
    for i, pname in enumerate(U1_LEFT):
        etype = "power_in" if pname in POWER_PINS else "bidirectional"
        if pname == "NRST":
            etype = "input"
        pins.append((str(i + 1), pname, "left", top - i * PITCH, etype))
    for i, pname in enumerate(U1_RIGHT):
        etype = "power_in" if pname in POWER_PINS else "bidirectional"
        if pname == "NRST":
            etype = "input"
        pins.append((str(21 + i), pname, "right", top - i * PITCH, etype))
    syms["Blackpill_F411CE"] = make_symbol(
        "Blackpill_F411CE", "U", "Blackpill_F411CE", pins, 12.7, body_h,
        desc="Модуль WeAct Blackpill STM32F411CEU6, 2x20 пинов", indent=indent,
        full_name=prefix + "Blackpill_F411CE")

    # --- ES8311: 10 пинов слева ---
    m = len(J2_PINS)
    top2 = (m - 1) * PITCH / 2
    pins = [(str(i + 1), pn, "left", top2 - i * PITCH, et)
            for i, (pn, et) in enumerate(J2_PINS)]
    syms["ES8311_Module"] = make_symbol(
        "ES8311_Module", "J", "ES8311", pins, 10.16, top2 + PITCH * 1.5,
        desc="WeAct ES8311 + NS4150B: моно-кодек I2C+I2S с усилителем 4Ω 2.8 Вт",
        indent=indent, full_name=prefix + "ES8311_Module")

    # --- ILI9341 + XPT2046: 14 пинов слева ---
    k = len(J1_PINS)
    top3 = (k - 1) * PITCH / 2
    pins = [(str(i + 1), pn, "left", top3 - i * PITCH, et)
            for i, (pn, et) in enumerate(J1_PINS)]
    syms["ILI9341_Touch_Module"] = make_symbol(
        "ILI9341_Touch_Module", "J", "ILI9341 + XPT2046", pins, 12.7,
        top3 + PITCH * 1.5,
        desc="Модуль MSP2807: TFT ILI9341 320x240 + тач XPT2046, 14 контактов", indent=indent,
        full_name=prefix + "ILI9341_Touch_Module")
    return syms


# ---------------------------------------------------------------- схема


def u():
    return str(uuid.uuid4())


def inst_block(lib_id, ref, value, x, y, pins, ref_y, val_y, fp=""):
    b = []
    b.append('  (symbol (lib_id "%s") (at %.3f %.3f 0) (unit 1)' % (lib_id, x, y))
    b.append('    (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)')
    b.append('    (uuid "%s")' % u())
    b.append('    (property "Reference" "%s" (at %.3f %.3f 0) '
             '(effects (font (size 1.27 1.27))))' % (ref, x, ref_y))
    b.append('    (property "Value" "%s" (at %.3f %.3f 0) '
             '(effects (font (size 1.27 1.27))))' % (value, x, val_y))
    b.append('    (property "Footprint" "%s" (at %.3f %.3f 0) '
             '(effects (font (size 1.27 1.27)) (hide yes)))' % (fp, x, y))
    b.append('    (property "Datasheet" "~" (at %.3f %.3f 0) '
             '(effects (font (size 1.27 1.27)) (hide yes)))' % (x, y))
    for p in pins:
        b.append('    (pin "%s" (uuid "%s"))' % (p, u()))
    b.append('    (instances (project "%s" (path "/%s" (reference "%s") (unit 1))))'
             % (PROJECT, ROOT_UUID, ref))
    b.append('  )')
    return "\n".join(b)


ROOT_UUID = u()


def main():
    # --- расстановка: всё на сетке 1.27 мм, иначе ERC ругается на off-grid ---
    U1_X, U1_Y = 96.52, 149.86
    J1_X, J1_Y = 236.22, 105.41
    J2_X, J2_Y = 236.22, 210.82
    C1_X, C2_X, FLG_X, PWR_X, C_Y, C_Y2 = 288.29, 295.91, 303.53, 311.15, 163.83, 190.5

    u1_top = (len(U1_LEFT) - 1) * PITCH / 2          # 24.13
    j1_top = (len(J1_PINS) - 1) * PITCH / 2          # 16.51
    j2_top = (len(J2_PINS) - 1) * PITCH / 2          # 6.35

    pin_sheet = {}   # (ref, num) -> (x, y, outward, name)
    for ref, x0, y0, hw, top, left, right in (
            ("U1", U1_X, U1_Y, 12.7, u1_top, U1_LEFT, U1_RIGHT),
            ("J1", J1_X, J1_Y, 12.7, j1_top, [p for p, _ in J1_PINS], []),
            ("J2", J2_X, J2_Y, 10.16, j2_top, [p for p, _ in J2_PINS], [])):
        for i, nm in enumerate(left):
            pin_sheet[(ref, str(i + 1))] = (x0 - hw - PIN_LEN,
                                            y0 - (top - i * PITCH), -1, nm)
        for i, nm in enumerate(right):
            pin_sheet[(ref, str(21 + i))] = (x0 + hw + PIN_LEN,
                                             y0 - (top - i * PITCH), +1, nm)
    for ref, x0, y0 in (("C1", C1_X, C_Y), ("C2", C2_X, C_Y),
                        ("C3", C1_X, C_Y2), ("C4", C2_X, C_Y2)):
        pin_sheet[(ref, "1")] = (x0, y0 - 3.81, 0, "~")
        pin_sheet[(ref, "2")] = (x0, y0 + 3.81, 0, "~")

    parts = []
    parts.append(inst_block(PROJECT + ":Blackpill_F411CE", "U1", "Blackpill_F411CE",
                            U1_X, U1_Y, [str(i) for i in range(1, 41)],
                            U1_Y - 31.75, U1_Y - 28.71,
                            "Connector_PinHeader_2.54mm:PinHeader_2x20_P2.54mm_Vertical"))
    parts.append(inst_block(PROJECT + ":ILI9341_Touch_Module", "J1", "MSP2807",
                            J1_X, J1_Y, [str(i) for i in range(1, 15)],
                            J1_Y - 22.86, J1_Y - 19.82,
                            "Connector_PinHeader_2.54mm:PinHeader_1x14_P2.54mm_Vertical"))
    parts.append(inst_block(PROJECT + ":ES8311_Module", "J2", "ES8311",
                            J2_X, J2_Y, [str(i) for i in range(1, 11)],
                            J2_Y - 17.78, J2_Y - 14.74,
                            "Connector_PinHeader_2.54mm:PinHeader_1x10_P2.54mm_Vertical"))
    for ref, x0, y0, val, fp in (
            ("C1", C1_X, C_Y, "100n", "Capacitor_SMD:C_0603_1608Metric"),
            ("C2", C2_X, C_Y, "10u", "Capacitor_SMD:C_0805_2012Metric"),
            ("C3", C1_X, C_Y2, "10u", "Capacitor_SMD:C_0805_2012Metric"),
            ("C4", C2_X, C_Y2, "100n", "Capacitor_SMD:C_0603_1608Metric")):
        parts.append(inst_block("Device:C", ref, val, x0, y0, ["1", "2"],
                                y0 - 8.89, y0 + 7.62, fp))

    # --- провода, метки, no-connect ---
    wires, labels, ncs, junctions = [], [], [], []
    stub = 5.08
    used = set()
    for net, members in NETS:
        for ref, num in members:
            used.add((ref, num))
            x, y, out, _ = pin_sheet[(ref, num)]
            if out == 0:
                continue
            xe = x + out * stub
            wires.append((x, y, xe, y))
            labels.append((net, xe, y, "right" if out < 0 else "left"))

    for num in range(1, 41):
        if ("U1", str(num)) not in used:
            x, y, _, _ = pin_sheet[("U1", str(num))]
            ncs.append((x, y))
    for ref, cnt in (("J1", 14), ("J2", 6)):
        for num in range(1, cnt + 1):
            if (ref, str(num)) not in used:
                x, y, _, _ = pin_sheet[(ref, str(num))]
                ncs.append((x, y))

    # --- шины питания: +3V3 (дисплей) и +5V (кодек + усилитель) ---
    # ВАЖНО: пины ставим только в КОНЦЫ проводов. Пин, попавший в середину
    # провода, в KiCad 9 обрывает связь с дальним концом (проверено на ERC),
    # поэтому шина — цепочка отрезков «пин → пин».
    rails = [
        dict(y=C_Y, sym="power:+3V3", refs=("#PWR01", "#PWR02", "#FLG01", "#FLG02")),
        # на GND второй PWR_FLAG не нужен: сеть GND общая (ERC: power output x2)
        dict(y=C_Y2, sym="power:+5V", refs=("#PWR03", "#PWR04", "#FLG03", None)),
    ]
    for rail in rails:
        y_vcc = rail["y"] - 3.81
        y_gnd = rail["y"] + 3.81
        for y in (y_vcc, y_gnd):
            wires.append((C1_X, y, C2_X, y))
            wires.append((C2_X, y, FLG_X, y))
            wires.append((FLG_X, y, PWR_X, y))
            junctions += [(C2_X, y), (FLG_X, y)]

    def power_symbol(lib_id, ref, value, x, y, rot, vy, hide_value=False):
        return ('  (symbol (lib_id "%s") (at %.3f %.3f %d) (unit 1)\n'
                '    (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no)\n'
                '    (uuid "%s")\n'
                '    (property "Reference" "%s" (at %.3f %.3f 0) '
                '(effects (font (size 1.27 1.27)) (hide yes)))\n'
                '    (property "Value" "%s" (at %.3f %.3f 0) '
                '(effects (font (size 1.27 1.27))%s))\n'
                '    (property "Footprint" "" (at %.3f %.3f 0) '
                '(effects (font (size 1.27 1.27)) (hide yes)))\n'
                '    (property "Datasheet" "" (at %.3f %.3f 0) '
                '(effects (font (size 1.27 1.27)) (hide yes)))\n'
                '    (pin "1" (uuid "%s"))\n'
                '    (instances (project "%s" (path "/%s" (reference "%s") (unit 1))))\n'
                '  )' % (lib_id, x, y, rot, u(), ref, x, y, value, x, vy,
                         " (hide yes)" if hide_value else "",
                         x, y, x, y, u(), PROJECT, ROOT_UUID, ref))

    for rail in rails:
        y_vcc = rail["y"] - 3.81
        y_gnd = rail["y"] + 3.81
        pwr_ref, gnd_ref, flg_vcc, flg_gnd = rail["refs"]
        name = rail["sym"].split(":")[1]
        parts.append(power_symbol(rail["sym"], pwr_ref, name, PWR_X, y_vcc, 0, y_vcc - 5.08))
        parts.append(power_symbol("power:GND", gnd_ref, "GND", PWR_X, y_gnd, 0, y_gnd + 3.81))
        parts.append(power_symbol("power:PWR_FLAG", flg_vcc, "PWR_FLAG", FLG_X, y_vcc, 0,
                                  y_vcc + 2.54, hide_value=True))
        if flg_gnd:
            parts.append(power_symbol("power:PWR_FLAG", flg_gnd, "PWR_FLAG", FLG_X, y_gnd, 180,
                                      y_gnd - 2.54, hide_value=True))

    wires_s = "\n".join(
        '  (wire (pts (xy %.3f %.3f) (xy %.3f %.3f)) (stroke (width 0) (type default)) (uuid "%s"))'
        % (x1, y1, x2, y2, u()) for x1, y1, x2, y2 in wires)
    labels_s = "\n".join(
        '  (label "%s" (at %.3f %.3f 0) (effects (font (size 1.27 1.27)) (justify %s)) (uuid "%s"))'
        % (net, x, y, just, u()) for net, x, y, just in labels)
    ncs_s = "\n".join(
        '  (no_connect (at %.3f %.3f) (uuid "%s"))' % (x, y, u()) for x, y in ncs)
    junc_s = "\n".join(
        '  (junction (at %.3f %.3f) (diameter 0) (color 0 0 0 0) (uuid "%s"))'
        % (x, y, u()) for x, y in junctions)
    notes_s = "\n".join(
        '  (text "%s" (exclude_from_sim no) (at %.3f %.3f 0) '
        '(effects (font (size 1.27 1.27)) (justify left)) (uuid "%s"))'
        % (t.replace("\\", "\\\\").replace('"', '\\"')
            .replace("\n", "\\n").replace("\t", "\\t"), x, y, u())
        for x, y, t in NOTES)

    custom = build_custom_symbols(indent=4, prefix=PROJECT + ":")
    libs = [custom["Blackpill_F411CE"],
            custom["ILI9341_Touch_Module"],
            custom["ES8311_Module"],
            "    " + lib_symbol("Device:C"),
            "    " + lib_symbol("power:+3V3"),
            "    " + lib_symbol("power:+5V"),
            "    " + lib_symbol("power:GND"),
            "    " + lib_symbol("power:PWR_FLAG")]
    libs_s = "\n".join(libs)

    sch = f'''(kicad_sch
  (version 20250114)
  (generator "eeschema")
  (generator_version "9.0")
  (uuid "{ROOT_UUID}")
  (paper "A3")
  (title_block
    (title "Blackpill F411 + MSP2807 + ES8311/NS4150B (вариант 2)")
    (date "{__import__('datetime').date.today().isoformat()}")
    (rev "0.1")
    (comment 1 "Вариант 2: ES8311 вместо INMP441. Дисплей/тач как в варианте 1")
    (comment 2 "Источники: info/45_pinout.md, info/00_pinouts.md, WeAct ES8311MonoAudioCodecModule")
  )
  (lib_symbols
{libs_s}
  )
{chr(10).join(parts)}
{notes_s}
{wires_s}
{labels_s}
{junc_s}
{ncs_s}
  (sheet_instances
    (path "/" (page "1"))
  )
  (embedded_fonts no)
)
'''
    out_sch = os.path.join(HERE, PROJECT + ".kicad_sch")
    open(out_sch, "w", encoding="utf-8").write(sch)
    print("wrote", out_sch)

    # --- локальная библиотека символов (для переиспользования в GUI) ---
    custom2 = build_custom_symbols(indent=2)
    symlib = ("(kicad_symbol_lib\n"
              "\t(version 20241209)\n"
              "\t(generator \"blackpill_gen\")\n"
              "\t(generator_version \"9.0\")\n")
    symlib += "\n".join(custom2[k] for k in
                        ["Blackpill_F411CE", "ILI9341_Touch_Module", "ES8311_Module"])
    symlib += "\n)\n"
    open(os.path.join(HERE, PROJECT + ".kicad_sym"), "w", encoding="utf-8").write(symlib)

    # --- проект: без .kicad_pro KiCad не читает проектные sym-lib-table,
    #     и ERC ругается «library not included» ---
    pro = {
        "meta": {"filename": PROJECT + ".kicad_pro", "version": 3},
        "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "schematic": {"legacy_lib_dir": "", "legacy_lib_list": []},
        "sheets": [[ROOT_UUID, ""]],
        "text_variables": {},
    }
    import json
    open(os.path.join(HERE, PROJECT + ".kicad_pro"), "w", encoding="utf-8").write(
        json.dumps(pro, indent=2, ensure_ascii=False) + "\n")

    # --- таблицы библиотек ---
    for name, suffix in (("sym-lib-table", "kicad_sym"), ("fp-lib-table", "pretty")):
        tpl = os.path.join(TPLDIR, name)
        body = open(tpl, encoding="utf-8").read().rstrip()
        extra = ('  (lib (name "%s")(type "KiCad")(uri "${KIPRJMOD}/%s.%s")'
                 '(options "")(descr "Символы этого проекта"))\n'
                 % (PROJECT, PROJECT, suffix)) if name == "sym-lib-table" else ""
        open(os.path.join(HERE, name), "w", encoding="utf-8").write(
            body[:-1].rstrip() + "\n" + extra + ")\n")

    write_readme()
    print("done")


def write_readme():
    kinds = {"U1": "Blackpill", "J1": "Дисплей+тач", "J2": "Микрофон",
             "C1": "Конденсатор", "C2": "Конденсатор"}
    rows = []
    for net, members in NETS:
        cells = []
        for ref, num in members:
            if ref == "U1":
                idx = int(num) - 1
                pname = U1_LEFT[idx] if idx < 20 else U1_RIGHT[idx - 20]
                cells.append("U1.%s" % pname)
            elif ref == "J1":
                cells.append("J1.%s" % J1_PINS[int(num) - 1][0])
            elif ref == "J2":
                cells.append("J2.%s" % J2_PINS[int(num) - 1][0])
            else:
                cells.append("%s.%s" % (ref, num))
        rows.append("| `%s` | %s |" % (net, " — ".join(cells)))

    md = f"""# Схема (вариант 2): Blackpill F411 + MSP2807 + ES8311/NS4150B

Второй вариант аудиотракта: вместо микрофона INMP441 — модуль
**WeAct ES8311MonoAudioCodecModule** (ES8311 + NS4150B, моно-кодек I2C+I2S
с усилителем 4Ω 2.8 Вт). Дисплей и тач — как в первом варианте
(`../blackpill_f411_ili9341`), его схема не менялась.

Файл схемы: `{PROJECT}.kicad_sch` (KiCad 9, лист A3).

## Сборка и проверки

```bash
cd {os.path.relpath(HERE, os.path.join(HERE, '..', '..'))}
./build.sh          # генерация -> ERC -> netlist/PDF/SVG -> сверка
```

## Что на схеме

| Поз. | Что | Символ | Корпус |
|---|---|---|---|
| U1 | Blackpill STM32F411CEU6 (WeAct V2.0, 2×20) | `Blackpill_F411CE` | PinHeader_2x20 |
| J1 | Модуль MSP2807: ILI9341 320×240 + тач XPT2046 | `ILI9341_Touch_Module` | PinHeader_1x14 |
| J2 | WeAct ES8311 + NS4150B (моно-кодек + усилитель) | `ES8311_Module` | PinHeader_1x10 |
| C1, C2 | Развязка +3V3 (100n, 10u) | `Device:C` | C_0603 / C_0805 |
| C3, C4 | Развязка +5V (10u, 100n) | `Device:C` | C_0805 / C_0603 |

Свободные ноги U1: PA0…PA3, PA9, PA10, PB8, PB11, PC15, NRST
(USB PA11/PA12 — на разъёме Blackpill).

## Соединения

| Цепь | Кто с кем |
|---|---|
{chr(10).join(rows)}

## Замечания по модулю ES8311

- **Две шины данных.** I2S3: MCLK = PA8 (MCO1), BCLK = PB3, WS = PA15,
  DI (вход кодека) = PB5, DO (выход АЦП кодека) = PB4.
  Управление — I2C1: SCL = PB6, SDA = PB7.
- **Адрес I2C 0x18** (CE = 0). Переключатель CE (S1) на модуле переключает
  адрес; подтяжки SDA/SCL 2 кОм уже на модуле.
- **MCLK.** ES8311 берёт MCLK с вывода MC; на Blackpill нет I2S3_MCK (PC7),
  поэтому PA8 (MCO1) — единственный удобный источник. Альтернатива:
  бит `MCLK_SEL` в регистре кодека = 1 — тактирование от BCLK, тогда
  PA8 свободен и провод MC можно не разводить.
- **/SD (pin 3)** управляет усилителем NS4150B (через R3 33k от CTRL),
  заведён на PB12. Высокий уровень = усилитель включён.
- **Питание:** модуль заведён на +5V (Blackpill pin 18 и 40). Внутри модуля
  свой LDO ME6231A33M3 делает 3.3 В для ES8311, а NS4150B питается прямо
  от VCC — от 5 В громче. От 3.3 В тоже заработает, но тише.
- **Динамик и микрофон** — на самом модуле: электротный микрофон 4 мм и
  колодка O+/O- под 4Ω динамик; на схеме внешних деталей нет.
- Дисплей/тач: SPI1 (PA5/PA7/PA6, CS PB0, DC PA4, RESET PB1, подсветка PC14)
  и отдельная SPI2 на тач (PB10/PB15/PB14, CS PB13, IRQ PB9).

## Про допущения

- Порядок выводов J2 (1…10): VCC, GND, SD, SDA, SCL, MC, BCK, DO, WS, DI —
  как на самом модуле (Schematics из репозитория WeAct + шелкография).
- Порядок рядов Blackpill и нумерация J1 — как в варианте 1 (WeAct V2.0,
  MSP2807).
- Назначение MCLK = PA8, /SD = PB12, I2C1 = PB6/PB7, I2S3 = PB3/PA15/PB4/PB5 —
  выбор этот, а не из прошивки: у варианта с ES8311 драйвера в проекте пока
  нет. Меняется в таблице `NETS` в `gen.py`.
"""
    open(os.path.join(HERE, "README.md"), "w", encoding="utf-8").write(md)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Отправка картинки на плату по бинарному протоколу с COBS-кадрированием.

Кадр:   0x00 <COBS(payload)> 0x00
payload: [opcode][данные]

Опкоды: 0x02 IMG_BEGIN (u16 w, u16 h), 0x03 IMG_DATA (RGB565 LE), 0x04 IMG_END,
        0x01 PING.

Примеры:
    python3 tools/img_send.py --test 320x240
    python3 tools/img_send.py photo.jpg --port /dev/ttyACM0
    python3 tools/img_send.py logo.png --max 200x150 --chunk 1024
"""

from __future__ import annotations

import argparse
import sys
import time

OP_PING = 0x01
OP_IMG_BEGIN = 0x02
OP_IMG_DATA = 0x03
OP_IMG_END = 0x04

PANEL_W, PANEL_H = 320, 240


def cobs_encode(data: bytes) -> bytes:
    out = bytearray()
    idx = 0
    code = 1
    code_pos = 0
    out.append(0)
    for b in data:
        if b == 0:
            out[code_pos] = code
            code_pos = len(out)
            out.append(0)
            code = 1
        else:
            out.append(b)
            code += 1
            if code == 0xFF:
                out[code_pos] = code
                code_pos = len(out)
                out.append(0)
                code = 1
    out[code_pos] = code
    return bytes(out)


def frame(payload: bytes) -> bytes:
    """0x00 + COBS + 0x00 — ведущий ноль запускает кадр на устройстве."""
    return b"\x00" + cobs_encode(payload) + b"\x00"


def rgb565(img) -> bytes:
    """PIL.Image -> RGB565 little-endian (как ждёт LVGL)."""
    out = bytearray()
    for r, g, b in img.convert("RGB").getdata():
        v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
        out.append(v & 0xFF)
        out.append(v >> 8)
    return bytes(out)


def make_test(w: int, h: int) -> bytes:
    """Цветной узор: градиенты + рамка, чтобы сразу видеть, что всё на месте."""
    out = bytearray()
    for y in range(h):
        for x in range(w):
            r = int(255 * x / max(1, w - 1))
            g = int(255 * y / max(1, h - 1))
            b = 255 if (x // 16 + y // 16) % 2 else 0
            if x < 2 or y < 2 or x >= w - 2 or y >= h - 2:
                r, g, b = 255, 255, 255
            v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
            out.append(v & 0xFF)
            out.append(v >> 8)
    return bytes(out)


def load_image(path: str, size: tuple[int, int]) -> tuple[bytes, int, int]:
    from PIL import Image

    img = Image.open(path).convert("RGB")
    w, h = size
    # вписать в размер экрана с сохранением пропорций и центрировать
    scale = min(w / img.width, h / img.height)
    nw, nh = max(1, int(img.width * scale)), max(1, int(img.height * scale))
    img = img.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGB", (w, h), (0, 0, 0))
    canvas.paste(img, ((w - nw) // 2, (h - nh) // 2))
    return rgb565(canvas), w, h


def main() -> int:
    ap = argparse.ArgumentParser(description="картинка на STM32 по COBS")
    ap.add_argument("image", nargs="?", help="файл картинки (png/jpg)")
    ap.add_argument("--test", metavar="WxH", help="сгенерировать узор, например 320x240")
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--baud", type=int, default=115200, help="для CDC не важен")
    ap.add_argument("--chunk", type=int, default=1024, help="байт в одном IMG_DATA")
    ap.add_argument("--max", metavar="WxH", default="320x240", help="предел размера")
    ap.add_argument("--no-ping", action="store_true", help="не проверять канал")
    args = ap.parse_args()

    mw, mh = (int(v) for v in args.max.lower().split("x"))
    mw, mh = min(mw, PANEL_W), min(mh, PANEL_H)

    if args.test:
        w, h = (int(v) for v in args.test.lower().split("x"))
        w, h = min(w, PANEL_W), min(h, PANEL_H)
        data = make_test(w, h)
        print(f"узор {w}x{h}, {len(data)} Б")
    elif args.image:
        data, w, h = load_image(args.image, (mw, mh))
        print(f"{args.image} -> {w}x{h}, {len(data)} Б")
    else:
        ap.error("нужен файл картинки или --test WxH")

    try:
        import serial
    except ImportError:
        print("нет pyserial: pip install pyserial", file=sys.stderr)
        return 2

    try:
        ser = serial.Serial(args.port, args.baud, timeout=1, write_timeout=5)
    except Exception as e:  # noqa: BLE001
        print(f"не открыть {args.port}: {e}", file=sys.stderr)
        return 2

    ser.dtr = True
    time.sleep(0.3)          # дать устройству увидеть DTR
    ser.reset_input_buffer()

    if not args.no_ping:
        ser.write(frame(bytes([OP_PING])))
        ser.flush()
        time.sleep(0.1)
        if not ser.read(64):
            print("нет ответа на PING — проверьте порт и прошивку", file=sys.stderr)
            ser.close()
            return 3
        print("канал отвечает")

    t0 = time.time()
    ser.write(frame(bytes([OP_IMG_BEGIN, w & 0xFF, w >> 8, h & 0xFF, h >> 8])))
    sent = 0
    for i in range(0, len(data), args.chunk):
        piece = data[i:i + args.chunk]
        ser.write(frame(bytes([OP_IMG_DATA]) + piece))
        sent += len(piece)
        print(f"\r  {sent}/{len(data)} Б", end="", flush=True)
    ser.write(frame(bytes([OP_IMG_END])))
    ser.flush()
    dt = time.time() - t0

    print(f"\nотправлено {sent} Б за {dt:.2f} с — {sent / dt / 1024:.0f} КБ/с")
    ser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

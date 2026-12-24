#!/usr/bin/env python3
"""Супервизор проекта es3c28p-voice-assistant (ESP32-S3 ES3C28P).

Делает привилегированные операции, недоступные агенту в песочнице:
чтение/запись USB Serial/JTAG (CDC), сборка и прошивка ESP-IDF, приём потока
микрофона и картинок. Совместим по API с веб-интерфейсом, перенесённым из
STM32-проекта.

Устроен по образцу supervisor.py проекта 31: стандартная библиотека + pyserial.

Запуск:
    python3 supervisor/supervisor.py                 # http://127.0.0.1:8095
    python3 supervisor/supervisor.py --port 8096
    ./supervisor_start.sh                            # то же + pidfile и лог
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import socket
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile
import zlib
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
import urllib.request

HERE = Path(__file__).resolve().parent          # <проект>/supervisor
PROJ = HERE.parent                              # корень проекта
BOARD = (os.environ.get("SUP_BOARD") or "esp32").strip().lower()
INSTANCE = (os.environ.get("SUP_INSTANCE") or
            ("stm32" if BOARD == "stm32" else "")).strip()
DATA = HERE / "data" / INSTANCE if INSTANCE else HERE / "data"
DEBUG = DATA / "debug"                          # дампы и бинарники для прошивки
LOGS = HERE / "logs" / INSTANCE if INSTANCE else HERE / "logs"
AUDIT = LOGS / "audit.log"
SUP_LOG = LOGS / "supervisor.log"
PIDFILE = HERE / "run" / (f"supervisor-{INSTANCE}.pid" if INSTANCE else "supervisor.pid")

STM32_PROJECT = Path(os.environ.get(
    "STM32_PROJECT", "/home/ypc/projects/31_Dsh_ili9341_stm32f411"))
# Вторую STM32 (NanoVna) узнаём по UID, а не по порядку портов:
# иначе при одной подключённой старой плате она попадает в основное окно.
STM32_OLD_SERIAL = "002E001A3535511836323431"
STM32_NEW_SERIAL = "002B004D3535511836323431"
STM32_WEBUI_DIR = PROJ / "stm32_webui"
STM32_WEBUI_PORT = int(os.environ.get("STM32_WEBUI_PORT", "8077"))
STM32_WEBUI2_PORT = int(os.environ.get("STM32_WEBUI2_PORT", "8079"))
ESP32_WEBUI_PORT = int(os.environ.get("ESP32_WEBUI_PORT", "8078"))
PULSEVIEW_START = PROJ / "scripts" / "sh" / "start_pulseview.sh"
# Окно визуализации звука с шины I2S (03_gui-i2s_audio, FastAPI).
I2S_AUDIO_DIR = PROJ / "03_gui-i2s_audio"
I2S_AUDIO_PORT = int(os.environ.get("I2S_AUDIO_PORT", "8096"))
SCREENSHOT_DIR = PROJ / "data" / "screenshots"
SIGROK_FIRMWARE_DIR = Path(
    "/home/ypc/projects/36_I2c_T_sensor/i2c-t-sensor/00_supervisor/tools/sigrok-firmware")
STM32_MIC_DIR = STM32_PROJECT / "data" / "mic"
REMOTE_MIC_DIR = PROJ / "data" / "stm32_mic"

# Профиль платы: для ESP32 доступны IDF-сборка/прошивка, для STM32 пока
# только UART/ST-Link/окно (сборка и прошивка STM32 отключены).
if BOARD == "stm32":
    # Локальная копия STM32-прошивки (раньше жила в проекте 31).
    FW_DIR = PROJ / "01_firmware_stm32_f411_inmp441"
    FW_BIN = FW_DIR / "build" / "LGVL_STM32F411.bin"
    FW_ELF = FW_DIR / "build" / "LGVL_STM32F411.elf"
else:
    FW_DIR = PROJ / "02_firmware"
    FW_BIN = FW_DIR / "build" / "es3c28p_voice_assistant.bin"
    FW_ELF = FW_DIR / "build" / "es3c28p_voice_assistant.elf"
IDF_PATH = Path(os.environ.get("IDF_PATH", Path.home() / "esp" / "esp-idf"))
IDF_TOOLS = PROJ / ".espressif"
IDF_CACHE = PROJ / ".cache" / "component_manager"

FLASH_BASE = "0x08000000"
FLASH_SIZE = "0x80000"                          # 512 KiB у STM32F411CE
DEF_BAUD = 512000

NAME_RE = re.compile(r"[A-Za-z0-9_.-]{1,60}")
ADDR_RE = re.compile(r"0x[0-9A-Fa-f]+")
SERIAL_RE = re.compile(r"[0-9A-Fa-f]{6,32}")
DEV_RE = re.compile(r"/dev/(?:ttyUSB|ttyACM)\d+")

# USB-реле LCUS-4 / CH340: отдельный последовательный порт, не путать с платами.
RELAY_DEFAULTS = PROJ / "data" / "relay4.default.json"
RELAY_CFG = PROJ / "data" / "relay4.json"
RELAY_STATE = PROJ / "data" / "relay4_state.json"
RELAY_LOCK = threading.Lock()
_relay_ser = None
_relay_ser_key = None

STLINK_LOCK = threading.Lock()                   # один st-flash за раз
UART_LOCK = threading.Lock()
_IDENTIFY_LOCK = threading.Lock()
UART_SUSPENDED = threading.Event()               # идёт прошивка/сброс: порт не трогать
PROBE_TTL = 5.0
_probe_cache: tuple[float, dict] = (0.0, {})
START_TS = time.time()
ARGS: argparse.Namespace | None = None


# --------------------------------------------------------------------------- #
# журнал
# --------------------------------------------------------------------------- #
def log_event(action: str, ok: bool, detail: str = "", remote: str = "") -> None:
    """Строка JSONL в logs/audit.log — журнал привилегированных операций."""
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        rec = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "action": action,
            "ok": bool(ok),
            "remote": remote,
            "detail": (detail or "")[-2000:],
        }
        with AUDIT.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# ST-Link
# --------------------------------------------------------------------------- #
def _st(args: list[str], timeout: int = 300) -> dict:
    cmd = ["st-flash", *args]
    t0 = time.time()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return {"ok": False, "cmd": " ".join(cmd),
                "detail": "st-flash не найден (apt install stlink-tools)", "sec": 0.0}
    except subprocess.TimeoutExpired:
        return {"ok": False, "cmd": " ".join(cmd), "detail": "таймаут", "sec": timeout}
    return {"ok": r.returncode == 0, "cmd": " ".join(cmd),
            "detail": ((r.stdout or "") + (r.stderr or ""))[-3000:],
            "sec": round(time.time() - t0, 2)}


def _probe_raw() -> dict:
    try:
        r = subprocess.run(["st-info", "--probe"], capture_output=True, text=True, timeout=20)
        txt = ((r.stdout or "") + (r.stderr or "")).strip()
        found = "Found 0 stlink" not in txt
        info = {}
        for line in txt.splitlines():
            m = re.match(r"\s*(version|serial|flash|sram|chipid|dev-type|pagesize)\s*:\s*(\S+)", line)
            if m:
                info[m.group(1)] = m.group(2)
        return {"ok": bool(found), "found": found, "info": info, "detail": txt[-1500:]}
    except FileNotFoundError:
        return {"ok": False, "found": False, "info": {},
                "detail": "st-info не найден (apt install stlink-tools)"}
    except Exception as e:
        return {"ok": False, "found": False, "info": {}, "detail": f"{e}"}


def probe(force: bool = False) -> dict:
    """С кэшем на PROBE_TTL секунд: status зовётся часто, а probe не бесплатный."""
    global _probe_cache
    ts, val = _probe_cache
    if not force and val and (time.time() - ts) < PROBE_TTL:
        return val
    val = _probe_raw()
    _probe_cache = (time.time(), val)
    return val


def _serial_args(body: dict) -> list[str]:
    s = str(body.get("serial") or "")
    return ["--serial", s] if s else []


def _safe_name(name: str, default: str) -> str:
    name = str(name or default)
    if not NAME_RE.fullmatch(name):
        raise ValueError(f"недопустимое имя файла: {name!r}")
    return name


def _crc(data: bytes) -> str:
    return f"{zlib.crc32(data) & 0xFFFFFFFF:08X}"


def stlink_probe(body: dict) -> dict:
    return probe(force=True)


def stlink_read(body: dict) -> dict:
    address = str(body.get("address") or FLASH_BASE)
    size = str(body.get("size") or FLASH_SIZE)
    if not ADDR_RE.fullmatch(address) or not ADDR_RE.fullmatch(size):
        return {"ok": False, "detail": "bad address/size (нужны строки вида 0x80000)"}
    name = _safe_name(body.get("name") or "dump.bin", "dump.bin")
    DEBUG.mkdir(parents=True, exist_ok=True)
    out = DEBUG / name
    with STLINK_LOCK:
        r = _st([*_serial_args(body), "read", str(out), address, size])
    log_event("stlink/read", r["ok"], r.get("cmd", ""))
    if r["ok"] and out.exists():
        data = out.read_bytes()
        r.update({"path": str(out), "size": len(data), "crc32": _crc(data),
                  "used": _used_len(data)})
    return r


def stlink_write(body: dict) -> dict:
    address = str(body.get("address") or FLASH_BASE)
    if not ADDR_RE.fullmatch(address):
        return {"ok": False, "detail": "bad address"}
    name = _safe_name(body.get("name") or "", "fw.bin")
    f = DEBUG / name
    if not f.exists():
        return {"ok": False, "detail": f"нет файла {f}"}
    # Опции для «застрявших» целей: connect under reset (нужен провод NRST)
    # и медленный SWD (--freq) помогают, когда probe видит чип, а запись —
    # нет («Failed to enter SWD mode»).
    opts: list[str] = []
    if body.get("connect_under_reset"):
        opts.append("--connect-under-reset")
    if body.get("hot_plug"):
        opts.append("--hot-plug")
    if body.get("freq"):
        opts.append(f"--freq={int(body['freq'])}")
    with STLINK_LOCK:
        r = _st([*_serial_args(body), *opts, "write", str(f), address])
    log_event("stlink/write", r["ok"], f"{name} -> {address}")
    r.update({"path": str(f), "size": f.stat().st_size})
    return r


def stlink_reset(body: dict) -> dict:
    with STLINK_LOCK:
        r = _st([*_serial_args(body), "reset"], timeout=60)
    log_event("stlink/reset", r["ok"], r.get("detail", "")[-200:])
    return r


def _used_len(data: bytes) -> int:
    end = len(data)
    while end > 0 and data[end - 1] in (0xFF, 0x00):
        end -= 1
    return end


# --------------------------------------------------------------------------- #
# порты и UART
# --------------------------------------------------------------------------- #
def _ports() -> list[dict]:
    import glob
    by_id: dict[str, list[str]] = {}
    for p in glob.glob("/dev/serial/by-id/*"):
        try:
            by_id.setdefault(os.path.realpath(p), []).append(p)
        except OSError:
            pass
    out = []
    for dev in sorted(glob.glob("/dev/ttyUSB*")) + sorted(glob.glob("/dev/ttyACM*")):
        real = os.path.realpath(dev)
        out.append({"device": dev, "by_id": by_id.get(real, []),
                    "exists": os.path.exists(dev)})
    return out


_writer_lock = threading.Lock()
_writer: dict = {"key": None, "ser": None}


def _get_writer(dev: str, baud: int):
    """Постоянный дескриптор на запись.

    Открывать/закрывать порт на каждый write нельзя: при переоткрытии
    PL2303 теряет часть байт (проверено — из 10 отдельных запросов доходило 5,
    при одном пакете — все 10).
    """
    import serial
    key = (dev, 0 if dev.startswith("/dev/ttyACM") else baud)
    with _writer_lock:
        ser = _writer["ser"]
        if ser is not None and _writer["key"] == key and getattr(ser, "is_open", False):
            return ser
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        ser = serial.Serial(dev, baud, bytesize=8, parity="N", stopbits=1, timeout=0.5)
        _writer["key"] = key
        _writer["ser"] = ser
        return ser


# --------------------------------------------------------------------------- #
# USB-реле LCUS-4 (CH340, 9600 8N1): отдельный супервизор не нужен
# --------------------------------------------------------------------------- #
def _relay_cfg() -> dict:
    out = {"port": "auto", "baud": 9600, "dtr": True, "rts": True,
           "warmup_ms": 150,
           "channels": ["Канал 1", "Канал 2", "Канал 3", "Канал 4"]}
    for path in (RELAY_DEFAULTS, RELAY_CFG):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                out.update(d)
        except Exception:
            continue
    try:
        out["baud"] = int(out.get("baud") or 9600)
        ch = list(out.get("channels") or [])
        out["channels"] = (ch + ["Канал 1", "Канал 2", "Канал 3", "Канал 4"])[:4]
    except Exception:
        pass
    return out


def _relay_ports() -> list[dict]:
    """CH340 (VID:PID 1a86:7523) и другие похожие USB-serial порты."""
    out = []
    try:
        from serial.tools import list_ports
        for p in list_ports.comports():
            desc = (p.description or "") + " " + (p.hwid or "")
            if ((p.vid, p.pid) == (0x1A86, 0x7523) or
                    "CH340" in desc.upper() or "CH34" in desc.upper()):
                out.append({"device": p.device, "description": p.description or "",
                            "hwid": p.hwid or ""})
    except Exception:
        pass
    return out


def _relay_active_port(cfg: dict | None = None) -> str:
    cfg = cfg or _relay_cfg()
    want = str(cfg.get("port") or "auto")
    cand = _relay_ports()
    if want and want != "auto":
        if os.path.exists(want):
            return want
        # сохранённый номер мог смениться после переподключения
        if cand:
            return cand[0]["device"]
        return ""
    return cand[0]["device"] if cand else ""


def _relay_state() -> list[bool | None]:
    try:
        d = json.loads(RELAY_STATE.read_text(encoding="utf-8"))
        st = d.get("state")
        if isinstance(st, list) and len(st) == 4:
            return [bool(x) if x is not None else None for x in st]
    except Exception:
        pass
    return [None, None, None, None]


def _relay_save_state(state: list[bool | None]) -> None:
    try:
        RELAY_STATE.parent.mkdir(parents=True, exist_ok=True)
        RELAY_STATE.write_text(json.dumps({"state": state}, ensure_ascii=False),
                               encoding="utf-8")
    except Exception:
        pass


def _relay_open(port: str, baud: int):
    global _relay_ser, _relay_ser_key
    import serial
    key = (port, baud)
    if _relay_ser is not None and _relay_ser_key == key and getattr(_relay_ser, "is_open", False):
        return _relay_ser
    if _relay_ser is not None:
        try:
            _relay_ser.close()
        except Exception:
            pass
    _relay_ser = serial.Serial(port, baud, bytesize=8, parity="N",
                              stopbits=1, timeout=0.05, write_timeout=1.0)
    # Часть плат просыпается по DTR/RTS; это же делает рабочий проект реле.
    cfg = _relay_cfg()
    try:
        _relay_ser.dtr = bool(cfg.get("dtr", True))
        _relay_ser.rts = bool(cfg.get("rts", True))
    except Exception:                                  # noqa: BLE001
        pass
    warm = int(cfg.get("warmup_ms") or 0)
    if warm > 0:
        time.sleep(warm / 1000.0)
    _relay_ser_key = key
    return _relay_ser


def _relay_send(ser, channel: int, state: int) -> None:
    # LCUS-4: A0 0N 01 A1+N / A0 0N 00 A0+N
    frame = bytes([0xA0, int(channel), int(state),
                   (0xA0 + int(channel) + int(state)) & 0xFF])
    ser.reset_input_buffer()
    n = ser.write(frame)
    if n != len(frame):
        raise RuntimeError(f"записано {n} из {len(frame)} байт")
    ser.flush()
    time.sleep(0.15)


def relay_cmd(channel: int, state: int) -> dict:
    if channel not in (1, 2, 3, 4) or state not in (0, 1):
        return {"ok": False, "detail": "канал 1..4, состояние 0/1"}
    cfg = _relay_cfg()
    port = _relay_active_port(cfg)
    if not port:
        return {"ok": False, "detail": "USB-реле CH340 не найдено"}
    with RELAY_LOCK:
        try:
            ser = _relay_open(port, cfg["baud"])
            # Другой открыватель порта (например, опрос плат CMD:id на 512000)
            # мог изменить termios. Перед кадром снова включаем 9600.
            ser.baudrate = cfg["baud"]
            _relay_send(ser, channel, state)
        except Exception as e:
            global _relay_ser, _relay_ser_key
            _relay_ser = None
            _relay_ser_key = None
            return {"ok": False, "detail": f"реле {port}: {e}"}
        st = _relay_state()
        st[channel - 1] = bool(state)
        _relay_save_state(st)
    log_event("relay4", True, f"CH{channel}={'ON' if state else 'OFF'}")
    return {"ok": True, "port": port, "baud": cfg["baud"], "channel": channel,
            "state": st, "silent": True, "verified": False,
            "detail": "команда отправлена; плата LCUS-4 не отвечает на FF"}


def relay_status() -> dict:
    cfg = _relay_cfg()
    port = _relay_active_port(cfg)
    return {"ok": True, "port": port, "baud": cfg["baud"],
            "channels": cfg["channels"], "state": _relay_state(),
            "silent": True, "verified": False,
            "detail": ("нет USB-реле CH340" if not port else
                       "статус из кэша; LCUS-4 не отвечает на FF")}


def relay_all(state: int) -> dict:
    if state not in (0, 1):
        return {"ok": False, "detail": "state 0/1"}
    for ch in (1, 2, 3, 4):
        r = relay_cmd(ch, state)
        if not r.get("ok"):
            return r
    return {**relay_status(), "ok": True, "all": bool(state)}


def relay_connect(port: str) -> dict:
    if not port or not DEV_RE.fullmatch(str(port)):
        return {"ok": False, "detail": "нужен /dev/ttyUSB*"}
    if not os.path.exists(port):
        return {"ok": False, "detail": f"нет {port}"}
    global _relay_ser, _relay_ser_key
    with RELAY_LOCK:
        try:
            if _relay_ser is not None:
                _relay_ser.close()
        except Exception:
            pass
        _relay_ser = None
        _relay_ser_key = None
        cfg = _relay_cfg()
        try:
            RELAY_CFG.write_text(json.dumps({**cfg, "port": port}, ensure_ascii=False,
                                          indent=1), encoding="utf-8")
        except Exception:
            pass
    return {"ok": True, "port": port, "baud": cfg["baud"]}


def uart_write(body: dict) -> dict:
    """Записать байты в последовательный порт (ответ устройства в UART)."""
    if UART_SUSPENDED.is_set():
        return {"ok": False, "detail": "идёт прошивка/сброс платы — UART временно занят"}
    dev = str(body.get("port") or "")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}
    baud = int(body.get("baud") or DEF_BAUD)
    # payload: либо "text" (utf-8 строка), либо "hex" (сырые байты, для бинарного
    # протокола COBS: JSON не переносит нулевые байты)
    if body.get("hex") is not None:
        try:
            data = bytes.fromhex(str(body["hex"]))
        except ValueError:
            return {"ok": False, "detail": "hex должен быть чётной длины"}
    else:
        text = body.get("text")
        if text is None:
            return {"ok": False, "detail": "нужно поле text или hex"}
        data = str(text).encode("utf-8")

    try:
        import serial
    except ImportError:
        return {"ok": False, "detail": "нет pyserial"}

    try:
        ser = _get_writer(dev, baud)
        with _writer_lock:
            n = ser.write(data)
            ser.flush()
    except (serial.SerialException, OSError) as e:
        _writer["ser"] = None
        return {"ok": False, "detail": f"не записать в {dev}: {e}"}

    log_event("uart/write", True, f"{dev} {n} байт")
    return {"ok": True, "port": dev, "baud": baud, "bytes": n,
            "text": data.decode("utf-8", errors="replace")}



def board_info(body: dict) -> dict:
    """Спросить у платы CMD:info и вернуть её HW/FW/UID.

    Команда безопасна и во время работы ассистента: читаем общий UART-tap
    от отметки, не забирая и не сбрасывая поток у других клиентов.
    """
    if UART_SUSPENDED.is_set():
        return {"ok": False, "detail": "идёт прошивка/сброс платы — UART временно занят"}
    dev = str(body.get("port") or "")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}
    baud = int(body.get("baud") or DEF_BAUD)
    tap = uart_tap(dev, baud)
    mark = tap.mark()
    w = uart_write({"port": dev, "baud": baud, "text": "CMD:info\n"})
    if not w.get("ok"):
        return {"ok": False, "detail": w.get("detail") or "не записать CMD:info"}
    deadline = time.time() + 3.0
    text = ""
    while time.time() < deadline:
        since = tap.since(mark)
        text = (since.get("data") or b"").decode("utf-8", "replace")
        m = re.search(r"INFO:(\{[^\r\n]*\})", text)
        if m:
            try:
                info = json.loads(m.group(1))
            except Exception:                          # noqa: BLE001
                info = None
            if info:
                return {"ok": True, "port": dev, "info": info}
        time.sleep(0.05)
    return {"ok": False, "port": dev,
            "detail": "плата не ответила на CMD:info (старая прошивка?)",
            "text": text[-2000:]}


# --------------------------------------------------------------------------- #
# фоновый читатель UART: копит всё, что пришло, чтобы ничего не терялось
# --------------------------------------------------------------------------- #
class UartTap(threading.Thread):
    """Постоянно читает порт и держит последние UART_TAP_MAX байт.

    Смещения абсолютные: pull(from) отдаёт всё, что пришло начиная с from,
    поэтому сообщение не теряется, даже если никто не слушал.
    """

    def __init__(self, dev: str, baud: int):
        super().__init__(daemon=True)
        self.dev = dev
        self.baud = baud
        self.buf = bytearray()
        self.base = 0          # абсолютное смещение первого байта в buf
        self.total = 0         # сколько всего прочитано
        self.error = ""
        self.lock = threading.Lock()
        self._stop = False

    def run(self) -> None:
        import serial
        while not self._stop:
            try:
                ser = serial.Serial(self.dev, self.baud, bytesize=8, parity="N",
                                    stopbits=1, timeout=0.2)
            except (serial.SerialException, OSError) as e:
                self.error = str(e)
                time.sleep(1.0)
                continue
            self.error = ""
            try:
                while not self._stop:
                    # 1024, а не 4096: при потоке 67 КБ/с пачка 4096 — это 61 мс,
                    # и клиент, опрашивающий раз в 20 мс, видит 65% пустых
                    # ответов (а клиенты, компенсирующие это тишиной, пишут
                    # файл длиннее реального). 1024 — это ~15 мс.
                    chunk = ser.read(1024)
                    if not chunk:
                        continue
                    with self.lock:
                        self.buf += chunk
                        self.total += len(chunk)
                        if len(self.buf) > UART_TAP_MAX:
                            drop = len(self.buf) - UART_TAP_MAX
                            del self.buf[:drop]
                            self.base += drop
            except Exception as e:
                self.error = str(e)
            finally:
                try:
                    ser.close()
                except Exception:
                    pass
            time.sleep(0.5)

    def stop(self) -> None:
        self._stop = True

    def mark(self) -> int:
        with self.lock:
            return self.total

    def since(self, start: int) -> dict:
        with self.lock:
            if start < self.base:
                dropped = self.base - start
                start = self.base
            else:
                dropped = 0
            data = bytes(self.buf[start - self.base:])
            end = self.total
        return {"from": start, "to": end, "dropped": dropped, "data": data}


# Кольцо UART-лога. Аудиопоток идёт ~84 КБ/с, поэтому 64 КБ хватало лишь на
# 0.76 с: при любой задержке опроса данные выпадали целыми кусками (в тесте
# счёта между числами приходило 0.2 с вместо 1.5). 1 МБ ≈ 12 с запаса.
UART_TAP_MAX = 1024 * 1024
_taps: dict[tuple[str, int], UartTap] = {}
_taps_lock = threading.Lock()


def uart_tap(dev: str, baud: int) -> UartTap:
    # Для USB CDC скорость не важна. Ключ только по устройству, иначе
    # обращение с другим baud создаёт ВТОРОГО читателя и поток делится.
    key = (dev, 0 if dev.startswith("/dev/ttyACM") else baud)
    with _taps_lock:
        t = _taps.get(key)
        if t is None or not t.is_alive():
            t = UartTap(dev, baud)
            t.start()
            _taps[key] = t
        return t


def uart_release_all() -> None:
    """Закрыть всех фоновых читателей и writer перед esptool/сбросом."""
    with _taps_lock:
        taps = list(_taps.values())
        _taps.clear()
    for t in taps:
        t.stop()
    for t in taps:
        t.join(timeout=2.0)
    with _writer_lock:
        ser = _writer.get("ser")
        _writer["ser"] = None
        _writer["key"] = None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass


def uart_pull(body: dict) -> dict:
    """Забрать всё, что пришло в порт с указанного смещения."""
    if UART_SUSPENDED.is_set():
        return {"ok": False, "detail": "идёт прошивка/сброс платы — UART временно занят"}
    dev = str(body.get("port") or "")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}
    baud = int(body.get("baud") or DEF_BAUD)
    tap = uart_tap(dev, baud)
    frm = body.get("from")
    # без from отдаём весь накопленный буфер (сколько помещается, 64 КБ)
    start = tap.base if frm is None else int(frm)
    r = tap.since(start)
    text = r["data"].decode("utf-8", errors="replace")
    return {"ok": True, "port": dev, "baud": baud, "from": r["from"],
            "to": r["to"], "dropped": r["dropped"],
            "bytes": len(r["data"]), "text": text}


def uart_capture(body: dict) -> dict:
    """Снимок порта за интервал: тот же фоновый читатель, без потери данных."""
    if UART_SUSPENDED.is_set():
        return {"ok": False, "detail": "идёт прошивка/сброс платы — UART временно занят"}
    dev = str(body.get("port") or "")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт (нужен /dev/ttyUSB0 или /dev/ttyACM0)"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}
    sec = max(0.5, min(float(body.get("sec") or 5), 120.0))
    baud = int(body.get("baud") or DEF_BAUD)
    do_reset = bool(body.get("reset"))
    delay = float(body.get("delay") or 0.0)

    tap = uart_tap(dev, baud)
    start = tap.mark()
    reset_info = None
    if do_reset:
        reset_info = stlink_reset(body)
    if delay > 0:
        time.sleep(min(delay, 10.0))
    time.sleep(sec)

    r = tap.since(start)
    text = r["data"].decode("utf-8", errors="replace")
    res = {"ok": True, "port": dev, "baud": baud, "sec": sec,
           "bytes": len(r["data"]), "text": text,
           "from": r["from"], "to": r["to"], "dropped": r["dropped"],
           "reset": reset_info}
    if not r["data"]:
        res["hint"] = ("тишина: проверьте PA9->RX переходника, общий GND, "
                       "скорость 115200/512000 и что порт не занят")
    log_event("uart/capture", True, f"{dev} {len(r['data'])} байт")
    return res




# --------------------------------------------------------------------------- #
# идентификация платы по UART (CMD:id, fallback CMD:micseq)
# --------------------------------------------------------------------------- #
def _id_send_wait(dev: str, baud: int, cmd: str, timeout: float = 0.8) -> str:
    """Отправить CMD:<cmd> и вернуть текст, пришедший после отправки."""
    tap = uart_tap(dev, baud)
    mark = tap.mark()
    time.sleep(0.05)
    try:
        import serial
        ser = _get_writer(dev, baud)
        with _writer_lock:
            ser.write(("CMD:" + cmd + "\r\n").encode("utf-8"))
            ser.flush()
    except Exception as e:                            # noqa: BLE001
        return f"__WRITE_ERROR__{e}"
    deadline = time.time() + timeout
    text = ""
    while time.time() < deadline:
        r = tap.since(mark)
        text = r["data"].decode("utf-8", errors="replace")
        if "BOARD:" in text or (cmd == "micseq" and "[MIC]" in text):
            break
        time.sleep(0.05)
    return text


def identify_port(body: dict) -> dict:
    if UART_SUSPENDED.is_set():
        return {"ok": False, "detail": "идёт прошивка/сброс платы — UART временно занят"}
    dev = str(body.get("port") or "")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}
    baud = int(body.get("baud") or DEF_BAUD)
    text = _id_send_wait(dev, baud, "id")
    m = re.search(r"BOARD:([A-Za-z0-9_+.-]+)", text)
    board, legacy, ident = "unknown", False, ""
    if m:
        ident = m.group(1)
        if ident.upper().startswith("ESP32"):
            board = "esp32"
        elif ident.upper().startswith("STM32"):
            board = "stm32"
    else:
        text2 = _id_send_wait(dev, baud, "micseq")
        if "[MIC]" in text2:
            # Старая STM32-прошивка: BOARD:... не знает, но CMD:micseq отвечает.
            board, legacy, ident = "stm32", True, "stm32-legacy"
            text = text + "\n" + text2
    return {"ok": True, "port": dev, "baud": baud, "board": board,
            "legacy": legacy, "id": ident, "text": text[-2000:]}


def _byid_serial(p: dict) -> str:
    """Серийник STM32/ESP из /dev/serial/by-id (UID-подобный)."""
    for x in (p.get("by_id") or []):
        m = re.search(r"CDC_([0-9A-Fa-f]{16,32})-if", str(x))
        if m:
            return m.group(1)
    return ""


def _byid_board(p: dict) -> str:
    text = " ".join(str(x) for x in (p.get("by_id") or [])).lower()
    if "espressif" in text:
        return "esp32"
    if "stm32" in text or "stmicro" in text:
        return "stm32"
    return "unknown"


def identify_boards() -> dict:
    out = []
    relay_devs = {p["device"] for p in _relay_ports()}
    with _IDENTIFY_LOCK:
        for p in _ports():
            # USB-реле — не плата ассистента. Нельзя спрашивать его CMD:id:
            # _get_writer откроет ttyUSB на 512000 и собьёт 9600 у CH340.
            if p["device"] in relay_devs:
                out.append({**p, "board": "relay", "legacy": False,
                            "id": "relay4", "error": ""})
                continue
            # USB by-id — аппаратный признак класса платы. Если он уже
            # известен, не дёргаем порт CMD:id: при активном ассистенте
            # опрос может надолго заблокировать /api/boards (и окно STM32
            # остаётся без порта). Для ESP32/STM32 этого достаточно.
            byb = _byid_board(p)
            if byb != "unknown":
                out.append({**p, "board": byb, "legacy": False,
                            "id": f"by-id:{byb}",
                            "usb_serial": _byid_serial(p),
                            "error": ""})
                continue
            r = identify_port({"port": p["device"]})
            board = r.get("board", "unknown") if r.get("ok") else "unknown"
            legacy = bool(r.get("legacy")) if r.get("ok") else False
            ident = r.get("id", "") if r.get("ok") else ""
            error = r.get("detail", "") if not r.get("ok") else ""
            out.append({**p, "board": board, "legacy": legacy,
                        "id": ident, "error": error})
    return {"ok": True, "ports": out}


# --------------------------------------------------------------------------- #
# сборка и прошивка
# --------------------------------------------------------------------------- #
def _firmware_env() -> dict:
    env = os.environ.copy()
    env["IDF_PATH"] = str(IDF_PATH)
    env["IDF_TOOLS_PATH"] = str(IDF_TOOLS)
    env["IDF_COMPONENT_CACHE_PATH"] = str(IDF_CACHE)
    shims = Path.home() / "esp" / "shims"
    if shims.is_dir():
        env["PATH"] = f"{shims}:{env.get('PATH', '')}"
    return env


def build(body: dict) -> dict:
    """Собрать прошивку ESP-IDF через 02_firmware/scripts/1_build.sh."""
    if str(body.get("board") or "esp32").lower() == "stm32":
        return {"ok": False, "detail": "сборка/прошивка STM32 пока отключена"}
    script = FW_DIR / "scripts" / "1_build.sh"
    if not script.is_file():
        return {"ok": False, "detail": f"нет {script}"}
    t0 = time.time()
    try:
        r = subprocess.run([str(script)], cwd=str(FW_DIR), capture_output=True,
                           text=True, timeout=900, env=_firmware_env())
    except FileNotFoundError:
        return {"ok": False, "detail": "нет скрипта сборки"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": "сборка не уложилась в 900 с"}
    out = ((r.stdout or "") + (r.stderr or ""))
    res = {"ok": r.returncode == 0, "rc": r.returncode, "tool": "idf",
           "sec": round(time.time() - t0, 1), "log_tail": out[-4000:]}
    if FW_BIN.exists():
        data = FW_BIN.read_bytes()
        res.update({"bin": str(FW_BIN), "size": len(data), "crc32": _crc(data),
                    "mtime": datetime.fromtimestamp(FW_BIN.stat().st_mtime).isoformat(timespec="seconds")})
    log_event("build", res["ok"], f"rc={r.returncode} {res.get('size', 0)} байт")
    return res


def flash(body: dict) -> dict:
    """Собрать (build=true) и прошить через 02_firmware/scripts/2_flash.sh."""
    if str(body.get("board") or "esp32").lower() == "stm32":
        return {"ok": False, "detail": "сборка/прошивка STM32 пока отключена"}
    steps: list[dict] = []
    if body.get("build"):
        b = build(body)
        steps.append({"build": {k: b.get(k) for k in ("ok", "rc", "size", "crc32")}})
        if not b["ok"]:
            return {"ok": False, "detail": "сборка не удалась", "steps": steps}

    script = FW_DIR / "scripts" / "2_flash.sh"
    if not script.is_file():
        return {"ok": False, "detail": f"нет {script}", "steps": steps}
    env = _firmware_env()
    if body.get("port"):
        env["PORT"] = str(body["port"])
    t0 = time.time()
    # GUI/ассистент держат фоновый UART-tap; на время esptool его надо
    # отпустить, а новые запросы к UART — временно отклонять.
    UART_SUSPENDED.set()
    uart_release_all()
    try:
        try:
            r = subprocess.run([str(script)], cwd=str(FW_DIR), capture_output=True,
                               text=True, timeout=300, env=env)
        except FileNotFoundError:
            return {"ok": False, "detail": "нет скрипта прошивки", "steps": steps}
        except subprocess.TimeoutExpired:
            return {"ok": False, "detail": "прошивка не уложилась в 300 с", "steps": steps}
    finally:
        UART_SUSPENDED.clear()
    out = ((r.stdout or "") + (r.stderr or ""))
    ok = r.returncode == 0
    steps.append({"flash": {"ok": ok, "rc": r.returncode},
                  "detail": out[-1500:]})
    log_event("flash", ok, f"rc={r.returncode}")
    return {"ok": ok, "sec": round(time.time() - t0, 1),
            "steps": steps, "log_tail": out[-4000:]}


def esp_reset(body: dict) -> dict:
    """Сбросить ESP32-S3 в приложение (HardReset через USB Serial/JTAG)."""
    dev = str(body.get("port") or "")
    if not dev:
        ports = _ports()
        esp = [p["device"] for p in ports
               if any("Espressif" in x for x in p.get("by_id", []))]
        dev = esp[0] if esp else next((p["device"] for p in ports
                                       if p["device"].startswith("/dev/ttyACM")), "")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "не найден порт ESP32"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}
    UART_SUSPENDED.set()
    uart_release_all()
    try:
        import serial
        ser = serial.Serial(dev, DEF_BAUD, bytesize=8, parity="N", stopbits=1, timeout=0.2)
        try:
            ser.setDTR(False)
            ser.setRTS(True)
            time.sleep(0.2)
            ser.setRTS(False)
            time.sleep(0.2)
        finally:
            ser.close()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"сброс ESP32 не удался: {e}", "port": dev}
    finally:
        UART_SUSPENDED.clear()
    log_event("esp/reset", True, dev)
    return {"ok": True, "port": dev, "detail": "ESP32 сброшен (HardReset)"}


# --------------------------------------------------------------------------- #
# Управление GUI и перезапуск супервизора
# --------------------------------------------------------------------------- #
def _run_root_script(name: str, env: dict | None = None, timeout: int = 90) -> dict:
    script = PROJ / name
    if not script.is_file():
        return {"ok": False, "detail": f"нет {script}"}
    e = os.environ.copy()
    if env:
        e.update({k: str(v) for k, v in env.items()})
    try:
        r = subprocess.run(["bash", str(script)], cwd=str(PROJ), env=e,
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": f"{name}: таймаут {timeout} с"}
    except FileNotFoundError:
        return {"ok": False, "detail": f"нет bash или {name}"}
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    return {"ok": r.returncode == 0, "rc": r.returncode, "detail": out[-2000:]}


def webui_control(action: str, body: dict | None = None) -> dict:
    """start/stop/restart веб-интерфейса (скрипты 2_webui_start/3_webui_stop)."""
    if BOARD != "esp32":
        return {"ok": False, "detail": "webui_control отключён в профиле STM32"}
    body = body or {}
    port = body.get("port") or os.environ.get("WEBUI_PORT", "8078")
    env = {"WEBUI_PORT": str(port)}
    results: list[dict] = []
    if action in ("stop", "restart"):
        results.append({"stop": _run_root_script("3_webui_stop.sh", env, 60)})
    if action in ("start", "restart"):
        results.append({"start": _run_root_script("2_webui_start.sh", env, 90)})
    ok = all(x[next(iter(x))]["ok"] for x in results)
    log_event(f"webui/{action}", ok, f"port={port} {results}")
    return {"ok": ok, "action": action, "port": str(port), "steps": results}


def _board_device(board: str) -> str:
    for p in _ports():
        if _byid_board(p) != board:
            continue
        # Основная STM32 — новая плата; NanoVna (UID 002E…) идёт отдельно.
        if board == "stm32" and _byid_serial(p) == STM32_OLD_SERIAL:
            continue
        return p["device"]
    return ""


def _second_stm_device() -> str:
    """NanoVna: вторая STM32, узнаём по UID, а не по порядку портов."""
    for p in _ports():
        if _byid_board(p) == "stm32" and _byid_serial(p) == STM32_OLD_SERIAL:
            return p["device"]
    return ""


def _http_json(url: str, method: str = "GET", payload: dict | None = None,
               timeout: float = 2.0):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _service_get(url: str, timeout: float = 2.0) -> bool:
    try:
        _http_json(url, timeout=timeout)
        return True
    except Exception:                                # noqa: BLE001
        return False


def board_services_status() -> dict:
    esp_dev = _board_device("esp32")
    stm_dev = _board_device("stm32")
    esp_web = _service_get("http://127.0.0.1:8078/api/state")
    stm_web = _service_get(f"http://127.0.0.1:{STM32_WEBUI_PORT}/api/state")
    stm2_dev = _second_stm_device()
    stm2_web = _service_get(f"http://127.0.0.1:{STM32_WEBUI2_PORT}/api/state")
    return {
        "ok": True,
        "boards": {
            "esp32": {
                "present": bool(esp_dev), "device": esp_dev,
                "supervisor": True, "webui": esp_web,
                "running": esp_web, "url": "http://127.0.0.1:8078/",
            },
            "stm32": {
                "present": bool(stm_dev), "device": stm_dev,
                "supervisor": True, "webui": stm_web,
                "running": stm_web,
                "url": f"http://127.0.0.1:{STM32_WEBUI_PORT}/",
            },
            "stm32_old": {
                "present": bool(stm2_dev), "device": stm2_dev,
                "supervisor": True, "webui": stm2_web,
                "running": stm2_web,
                "url": f"http://127.0.0.1:{STM32_WEBUI2_PORT}/",
                "legacy": True,
            },
        },
    }


def stm32_mic_record(body: dict | None = None) -> dict:
    """Записать микрофон STM32 через его webui (запись идёт в проект 31).

    Нужен агенту, чтобы не обращаться к /dev и к каталогу вне workspace.
    """
    body = body or {}
    ms = int(body.get("ms") or 5000)
    try:
        r = _http_json(
            f"http://127.0.0.1:{STM32_WEBUI_PORT}/api/mic/record",
            "POST", {"ms": ms, "gain": int(body.get("gain") or 5)},
            timeout=max(30.0, ms / 1000.0 + 30.0))
    except Exception as e:                           # noqa: BLE001
        return {"ok": False, "detail": f"STM32 mic: {e}"}
    if r.get("ok"):
        log_event("stm32/mic/record", True, str(r.get("file") or ""))
    else:
        log_event("stm32/mic/record", False, str(r.get("detail") or "")[-300:])
    return r


def stm32_mic_fetch(body: dict | None = None) -> dict:
    """Скопировать запись STM32 из проекта 31 в data/stm32_mic проекта."""
    body = body or {}
    name = Path(str(body.get("name") or "")).name
    if not name or not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
        return {"ok": False, "detail": "недопустимое имя записи"}
    src = STM32_MIC_DIR / name
    if not src.is_file():
        return {"ok": False, "detail": f"нет записи {name}"}
    REMOTE_MIC_DIR.mkdir(parents=True, exist_ok=True)
    dst = REMOTE_MIC_DIR / name
    shutil.copy2(src, dst)
    log_event("stm32/mic/fetch", True, name)
    return {"ok": True, "name": name, "path": str(dst),
            "bytes": dst.stat().st_size}


def stm32_mic_latest(body: dict | None = None) -> dict:
    """Найти последнюю запись STM32 и скопировать её в workspace."""
    if not STM32_MIC_DIR.is_dir():
        return {"ok": False, "detail": "нет каталога записей STM32"}
    files = sorted((p for p in STM32_MIC_DIR.iterdir()
                    if p.is_file() and p.suffix.lower() == ".wav"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return {"ok": False, "detail": "записей нет"}
    return stm32_mic_fetch({"name": files[0].name})


def esp_audio_files() -> dict:
    """Список файлов data/audio через webui ESP32 (для агента)."""
    try:
        return _http_json(f"http://127.0.0.1:{ESP32_WEBUI_PORT}/api/audio/files",
                          "GET", timeout=15)
    except Exception as e:                           # noqa: BLE001
        return {"ok": False, "detail": f"ESP32 audio: {e}"}


def esp_audio_play(body: dict | None = None) -> dict:
    """Проиграть выбранный файл data/audio через ESP32."""
    body = body or {}
    try:
        r = _http_json(f"http://127.0.0.1:{ESP32_WEBUI_PORT}/api/audio/play",
                       "POST", {"name": str(body.get("name") or "")},
                       timeout=300)
    except Exception as e:                           # noqa: BLE001
        return {"ok": False, "detail": f"ESP32 audio: {e}"}
    log_event("audio/play", bool(r.get("ok")), str(body.get("name") or ""))
    return r


def esp_voice_test(action: str, body: dict | None = None) -> dict:
    """Прокси к фоновому тесту голосов в webui ESP32."""
    if action not in ("state", "start", "stop"):
        return {"ok": False, "detail": "неизвестное действие voice_test"}
    method = "GET" if action == "state" else "POST"
    payload = None if action == "state" else (body or {})
    try:
        return _http_json(f"http://127.0.0.1:{ESP32_WEBUI_PORT}/api/assistant/voice_test/{action}",
                          method, payload, timeout=30)
    except Exception as e:                           # noqa: BLE001
        return {"ok": False, "detail": f"ESP32 voice test: {e}"}


def esp_audio_player(action: str, body: dict | None = None) -> dict:
    """Прокси к плееру аудиофайлов в webui ESP32."""
    body = body or {}
    if action == "state":
        method, path, payload = "GET", "/api/audio/player", None
    elif action in ("play", "pause", "resume", "stop", "seek"):
        method, path, payload = "POST", f"/api/audio/player/{action}", body
    else:
        return {"ok": False, "detail": "неизвестное действие плеера"}
    try:
        return _http_json(f"http://127.0.0.1:{ESP32_WEBUI_PORT}{path}",
                          method, payload, timeout=30)
    except Exception as e:                           # noqa: BLE001
        return {"ok": False, "detail": f"ESP32 player: {e}"}


def close_board_windows() -> dict:
    """Попросить открытые webui плат закрыть свои вкладки (window.close())."""
    results = {}
    for key, port in (("esp32", 8078), ("stm32", 8077)):
        if not _service_get(f"http://127.0.0.1:{port}/api/state"):
            results[key] = {"ok": False, "detail": "webui не запущен"}
            continue
        try:
            results[key] = _http_json(
                f"http://127.0.0.1:{port}/api/window/close", "POST",
                {"sec": 5}, timeout=2)
            results[key]["ok"] = True
        except Exception as e:                       # noqa: BLE001
            results[key] = {"ok": False, "detail": str(e)}
    ok = any(r.get("ok") for r in results.values())
    log_event("windows/close", ok, str(results)[-500:])
    return {"ok": ok, "results": results}


def _run_stm32_script(name: str, env: dict | None = None,
                      timeout: int = 120) -> dict:
    # Сначала локальное окно проекта 42; старые скрипты — только fallback.
    local = STM32_WEBUI_DIR / name
    if local.is_file():
        script, cwd = local, PROJ
    else:
        script, cwd = STM32_PROJECT / name, STM32_PROJECT
    if not script.is_file():
        return {"ok": False, "detail": f"нет {script}"}
    e = os.environ.copy()
    if env:
        e.update({k: str(v) for k, v in env.items()})
    e.setdefault("STM32_PROJECT", str(STM32_PROJECT))
    try:
        r = subprocess.run(["bash", str(script)], cwd=str(cwd), env=e,
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": f"{name}: таймаут {timeout} с"}
    except Exception as e:                           # noqa: BLE001
        return {"ok": False, "detail": str(e)}
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    return {"ok": r.returncode == 0, "rc": r.returncode, "detail": out[-2000:]}


def _pulseview_running() -> bool:
    try:
        return subprocess.run(["pgrep", "-x", "pulseview"],
                              capture_output=True, timeout=3).returncode == 0
    except Exception:                                  # noqa: BLE001
        return False


def _pulseview_start() -> dict:
    if not PULSEVIEW_START.is_file():
        return {"ok": False, "detail": f"нет {PULSEVIEW_START}"}
    try:
        r = subprocess.run(["bash", str(PULSEVIEW_START)], capture_output=True,
                           text=True, timeout=20)
    except Exception as e:                             # noqa: BLE001
        return {"ok": False, "detail": str(e)}
    return {"ok": r.returncode == 0,
            "detail": ((r.stdout or "") + (r.stderr or "")).strip()[-500:]}


def _pulseview_stop() -> dict:
    try:
        subprocess.run(["pkill", "-x", "pulseview"], capture_output=True,
                       timeout=5)
    except Exception as e:                             # noqa: BLE001
        return {"ok": False, "detail": str(e)}
    for _ in range(20):
        if not _pulseview_running():
            break
        time.sleep(0.1)
    if _pulseview_running():
        try:
            subprocess.run(["pkill", "-9", "-x", "pulseview"],
                           capture_output=True, timeout=5)
        except Exception:                              # noqa: BLE001
            pass
        for _ in range(20):
            if not _pulseview_running():
                break
            time.sleep(0.1)
    return {"ok": not _pulseview_running(), "detail": "PulseView остановлен"}


def logic_native_gui(action: str) -> dict:
    if action == "start":
        return _pulseview_start()
    if action == "stop":
        return _pulseview_stop()
    if action == "status":
        return {"ok": True, "running": _pulseview_running()}
    return {"ok": False, "detail": "start|stop|status"}


def _role_script(directory: Path, role: str) -> Path | None:
    """Найти скрипт по строке '# role: <role>' (имя файла можно менять)."""
    try:
        for p in sorted(directory.glob("*.sh")):
            try:
                for line in p.read_text(encoding="utf-8", errors="replace").splitlines()[:5]:
                    if re.match(rf"^#\s*role:\s*{re.escape(role)}(?:\s|$)",
                                line.strip()):
                        return p
            except OSError:
                continue
    except OSError:
        pass
    return None


def _run_bash_script(script: Path, env: dict | None = None, timeout: int = 90,
                     args: list[str] | None = None) -> dict:
    if not script.is_file():
        return {"ok": False, "detail": f"нет скрипта {script}"}
    e = os.environ.copy()
    if env:
        e.update({k: str(v) for k, v in env.items()})
    try:
        r = subprocess.run(["bash", str(script), *(args or [])], cwd=str(PROJ),
                           env=e, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": f"{script.name}: таймаут {timeout} с"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": str(e)}
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    return {"ok": r.returncode == 0, "rc": r.returncode, "detail": out[-2000:]}


def i2s_audio_status() -> dict:
    """Статус окна визуализации I2S (:8096)."""
    url = f"http://127.0.0.1:{I2S_AUDIO_PORT}/"
    try:
        st = _http_json(url + "api/status", timeout=1.5)
        return {"ok": True, "running": True, "port": I2S_AUDIO_PORT, "url": url,
                "pid": st.get("pid"), "auto": st.get("auto"),
                "captures": st.get("count"),
                "detail": "сервис работает"}
    except Exception as e:  # noqa: BLE001
        return {"ok": True, "running": False, "port": I2S_AUDIO_PORT, "url": url,
                "detail": f"не запущен ({e})"}


def i2s_audio_control(action: str) -> dict:
    """start/stop/restart/status окна I2S (скрипты с role i2s-audio-*)."""
    if action == "status":
        return i2s_audio_status()
    if action not in ("start", "stop", "restart"):
        return {"ok": False, "detail": "start|stop|restart|status"}
    scripts = I2S_AUDIO_DIR / "scripts"
    env = {"I2S_AUDIO_PORT": str(I2S_AUDIO_PORT),
           "SUP_URL": f"http://127.0.0.1:{ARGS.port if ARGS else 8095}"}
    steps: list[dict] = []
    if action in ("stop", "restart"):
        stop = _role_script(scripts, "i2s-audio-stop")
        if stop:
            steps.append({"stop": _run_bash_script(stop, env, 60)})
        else:
            steps.append({"stop": {"ok": False,
                                   "detail": f"нет скрипта роли i2s-audio-stop в {scripts}"}})
    if action in ("start", "restart"):
        start = _role_script(scripts, "i2s-audio-start")
        if start:
            steps.append({"start": _run_bash_script(start, env, 90, ["--keep"])})
        else:
            steps.append({"start": {"ok": False,
                                    "detail": f"нет скрипта роли i2s-audio-start в {scripts}"}})
    ok = all(x[next(iter(x))].get("ok") for x in steps)
    log_event(f"i2s_audio/{action}", ok,
              " ".join(str(x) for x in steps)[-1000:])
    return {"ok": ok, "action": action, "port": I2S_AUDIO_PORT,
            "url": f"http://127.0.0.1:{I2S_AUDIO_PORT}/",
            "steps": steps, "service": i2s_audio_status()}


def logic_gui_open_file(body: dict) -> dict:
    """Открыть в PulseView сохранённый .sr/.vcd (без захвата с прибора)."""
    raw = str(body.get("file") or "").strip()
    if not raw:
        return {"ok": False, "detail": "нужен file"}
    path = Path(raw)
    if not path.is_absolute():
        path = PROJ / path
    if not path.is_file():
        return {"ok": False, "detail": f"нет файла {path}"}
    _pulseview_stop()
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    log = open("/tmp/pulseview.log", "ab", buffering=0)
    try:
        subprocess.Popen(["pulseview", "-i", str(path)], env=env,
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         start_new_session=True)
    except Exception as e:                             # noqa: BLE001
        return {"ok": False, "detail": str(e)}
    for _ in range(30):
        if _pulseview_running():
            return {"ok": True, "file": str(path)}
        time.sleep(0.1)
    return {"ok": False, "detail": "PulseView не стартовал"}


def _channels_list(channels: str) -> list[int]:
    out: list[int] = []
    for part in str(channels or "").split(","):
        tok = part.strip().split("=", 1)[0].strip()
        if not tok:
            continue
        if "-" in tok:
            try:
                a, b = (int(x) for x in tok.split("-", 1))
                out.extend(range(a, b + 1))
            except ValueError:
                pass
        else:
            try:
                out.append(int(tok))
            except ValueError:
                pass
    return out


def _binary_to_srzip(bin_path: Path, sr_path: Path, rate: int,
                     channels: list[int], unitsize: int = 2) -> int:
    """Упаковать бинарный поток sigrok в .sr (srzip) без потерь.

    Бинарный вывод sigrok-cli — те же слова логических каналов (unitsize
    байт/отсчёт), что пишутся в logic-1-N; metadata/version строим сами.
    """
    size = bin_path.stat().st_size
    n_samples = size // unitsize
    lines = [
        "[global]",
        "sigrok version=0.5.2",
        "",
        "[device 1]",
        "capturefile=logic-1",
        "total probes=16",
        f"samplerate={rate} Hz",
        "total analog=0",
    ]
    for c in channels:
        lines.append(f"probe{c + 1}={c}")
    lines += ["unitsize=2", ""]
    metadata = "\n".join(lines)
    chunk = 16 * 1024 * 1024
    with zipfile.ZipFile(sr_path, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=1) as zf:
        zf.writestr("version", "2")
        zf.writestr("metadata", metadata)
        with bin_path.open("rb") as f:
            idx = 1
            while True:
                b = f.read(chunk)
                if not b:
                    break
                zf.writestr(f"logic-1-{idx}", b)
                idx += 1
    return n_samples


def logic_capture_saleae(body: dict) -> dict:
    """Снять .sr через sigrok-cli с Saleae Logic16 (для проверки/сессии PulseView).

    Пишем sigrok в бинарный файл на /dev/shm: srzip-вывод на диске при
    8–16 МГц не успевает (sigrok-cli возвращает «Device only sent … samples»
    и обрывает захват раньше запрошенной длительности). После захвата
    бинарный поток упаковывается в .sr без потерь.
    """
    _pulseview_stop()
    rate = int(body.get("rate") or 8_000_000)
    samples = int(body.get("samples") or 4000)
    channels = str(body.get("channels") or "4,5,9")
    chans = _channels_list(channels)
    if not chans:
        return {"ok": False, "detail": "не заданы каналы"}
    LOGIC_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("i2s_%Y%m%d_%H%M%S")
    path = LOGIC_DIR / f"{stamp}.sr"
    n = 1
    while path.exists():                      # два захвата в одну секунду не затирают друг друга
        path = LOGIC_DIR / f"{stamp}_{n}.sr"
        n += 1
    env = os.environ.copy()
    if SIGROK_FIRMWARE_DIR.is_dir():
        env["SIGROK_FIRMWARE_DIR"] = str(SIGROK_FIRMWARE_DIR)
    tmp_dir = "/dev/shm" if os.path.isdir("/dev/shm") else str(LOGIC_DIR)
    fd, bin_name = tempfile.mkstemp(prefix="i2s_capture_", suffix=".bin",
                                    dir=tmp_dir)
    os.close(fd)
    bin_path = Path(bin_name)
    cmd = ["sigrok-cli", "-d", "saleae-logic16",
           "-c", f"samplerate={rate}", "-C", channels,
           "--samples", str(samples), "-O", "binary", "-o", str(bin_path)]
    try:
        # длинные окна (до 20 с) пишутся дольше: 60 с + само окно
        r = subprocess.run(cmd, capture_output=True, text=True, env=env,
                           timeout=max(60.0, samples / max(rate, 1) + 60.0))
        detail = ((r.stdout or "") + (r.stderr or "")).strip()[-1000:]
        actual = bin_path.stat().st_size // 2 if bin_path.is_file() else 0
        if r.returncode != 0 or actual <= 0:
            return {"ok": False, "detail": detail or "бинарный захват пуст",
                    "rc": r.returncode, "samples": actual,
                    "requested_samples": samples}
        n_samples = _binary_to_srzip(bin_path, path, rate, chans, unitsize=2)
        if n_samples <= 0:
            return {"ok": False, "detail": detail or "в бинарном захвате 0 отсчётов",
                    "rc": r.returncode, "samples": 0,
                    "requested_samples": samples}
        return {"ok": True, "file": str(path), "rc": r.returncode,
                "detail": detail, "samples": n_samples,
                "requested_samples": samples,
                "duration_s": n_samples / max(rate, 1)}
    except Exception as e:                             # noqa: BLE001
        return {"ok": False, "detail": str(e)}
    finally:
        try:
            bin_path.unlink(missing_ok=True)
        except OSError:
            pass


def host_screenshot(body: dict | None = None) -> dict:
    """Снимок рабочего стола (PulseView) через GNOME Shell Screenshot D-Bus."""
    body = body or {}
    name = time.strftime("screen_%Y%m%d_%H%M%S.png")
    path = Path(str(body.get("path") or (SCREENSHOT_DIR / name)))
    if not path.is_absolute():
        path = PROJ / path
    path = path.resolve()
    if PROJ not in path.parents:
        return {"ok": False, "detail": "путь должен быть внутри проекта"}
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    # GNOME Shell умеет снимать Wayland-экран через D-Bus.
    try:
        print_r = subprocess.run(
            ["gdbus", "call", "--session", "--dest", "org.gnome.Shell.Screenshot",
             "--object-path", "/org/gnome/Shell/Screenshot", "--method",
             "org.gnome.Shell.Screenshot.Screenshot", "true", "false", str(path)],
            capture_output=True, text=True, env=env, timeout=20)
    except Exception as e:                             # noqa: BLE001
        print_r = None
        err = str(e)
    else:
        err = ((print_r.stdout or "") + (print_r.stderr or "")).strip()
    if not path.is_file():
        # запасной вариант 1
        try:
            r2 = subprocess.run(["gnome-screenshot", "-f", str(path)],
                                capture_output=True, text=True, env=env, timeout=20)
            err += " | gnome-screenshot: " + ((r2.stdout or "") + (r2.stderr or "")).strip()
        except Exception as e:                         # noqa: BLE001
            err += " | gnome-screenshot: " + str(e)
    if not path.is_file():
        # запасной вариант 2: Flameshot умеет снимать GNOME/Wayland
        try:
            r3 = subprocess.run(["flameshot", "full", "-p", str(path)],
                                capture_output=True, text=True, env=env, timeout=30)
            err += " | flameshot: " + ((r3.stdout or "") + (r3.stderr or "")).strip()
        except Exception as e:                         # noqa: BLE001
            err += " | flameshot: " + str(e)
    return {"ok": path.is_file(), "file": str(path), "detail": err[-1000:]}



def _set_webui_port(webui_port: int, dev: str) -> bool:
    """Привязать окно к порту; webui может быть занят стартом ассистента."""
    for _ in range(20):
        try:
            r = _http_json(f"http://127.0.0.1:{webui_port}/api/port", "POST",
                           {"device": dev}, timeout=5)
            if r.get("port") == dev:
                return True
        except Exception:
            pass
        time.sleep(0.25)
    return False


def board_service_control(board: str, action: str) -> dict:
    if board not in ("esp32", "stm32", "stm32_old") or action not in ("start", "stop", "restart"):
        return {"ok": False, "detail": f"неизвестное действие: {board}/{action}"}
    if board == "stm32_old":
        dev = _second_stm_device()
        svc_key = "stm32_old"
        webui_port = STM32_WEBUI2_PORT
        instance = "old"
    else:
        dev = _board_device(board)
        svc_key = board
        webui_port = STM32_WEBUI_PORT if board == "stm32" else ESP32_WEBUI_PORT
        instance = ""
    if action == "restart":
        board_service_control(board, "stop")
        action = "start"
    if action == "start" and not dev:
        return {"ok": False, "detail": f"плата {svc_key} не найдена"}

    if board == "esp32":
        if action == "start":
            r = webui_control("start")
            if r.get("ok"):
                _http_json("http://127.0.0.1:8078/api/port", "POST",
                           {"device": dev}, timeout=5)
        else:
            r = webui_control("stop")
            for _ in range(30):
                st = board_services_status()["boards"]["esp32"]
                if not st["webui"]:
                    break
                time.sleep(0.1)
        log_event(f"service/esp32/{action}", bool(r.get("ok")), str(r)[-500:])
        return {**r, "board": "esp32", "action": action,
                "services": board_services_status()}

    # STM32: отдельные webui :8077 (основная) и :8079 (вторая/старая).
    if action == "start":
        if not _service_get(f"http://127.0.0.1:{webui_port}/api/state"):
            main_port = ARGS.port if ARGS else 8095
            env = {
                "STM32_SUP_URL": f"http://127.0.0.1:{main_port}",
                "STM32_PROJECT": str(STM32_PROJECT),
                "STM32_WEBUI_PORT": str(webui_port),
            }
            env["STM32_PORT"] = dev
            env["STM32_WEBUI_TITLE"] = "NanoVna" if instance else "stm32_макет"
            if instance:
                env["STM32_WEBUI_INSTANCE"] = instance
            r = _run_stm32_script("start.sh", env)
            if not r.get("ok"):
                log_event(f"service/{svc_key}/start", False, str(r)[-500:])
                return {"ok": False, "detail": "STM32 webui: " + str(r.get("detail")),
                        "board": svc_key, "action": action,
                        "services": board_services_status()}
        for _ in range(50):
            if _service_get(f"http://127.0.0.1:{webui_port}/api/state"):
                break
            time.sleep(0.2)
        ok = _set_webui_port(webui_port, dev)
        if not ok:
            log_event(f"service/{svc_key}/start", False,
                      f"webui {webui_port} не привязался к {dev}")
            return {"ok": False,
                    "detail": f"webui :{webui_port} не привязался к {dev}",
                    "board": svc_key, "action": action,
                    "services": board_services_status()}
    else:
        env = {}
        if instance:
            env["STM32_WEBUI_INSTANCE"] = instance
        r1 = _run_stm32_script("stop.sh", env)
        ok = bool(r1.get("ok"))
        for _ in range(30):
            st = board_services_status()["boards"][svc_key]
            if not st["webui"]:
                break
            time.sleep(0.1)
    log_event(f"service/{svc_key}/{action}", ok, f"webui={webui_port}")
    return {"ok": ok, "board": svc_key, "action": action,
            "services": board_services_status()}



_STOPPING = threading.Event()
_KEEP_SERVICES_ON_STOP = False


def _stop_child_services() -> dict:
    """Остановить всё, что запустил supervisor, перед его выходом.

    Сначала просим webui остановить ассистента/плеер (чтобы плата ушла из
    микрофонного режима), затем гасим webui-процессы, I2S-окно и PulseView.
    """
    results: dict = {}
    for port in (STM32_WEBUI_PORT, STM32_WEBUI2_PORT, ESP32_WEBUI_PORT):
        for path in ("/api/assistant/stop", "/api/audio/player/stop"):
            try:
                _http_json(f"http://127.0.0.1:{port}{path}", "POST", {},
                           timeout=1.0)
            except Exception:                       # noqa: BLE001
                pass
    for instance in ("main", "old"):
        try:
            results[f"webui_stm32_{instance}"] = _run_stm32_script(
                "stop.sh", {"STM32_WEBUI_INSTANCE": instance}, 30)
        except Exception as e:                       # noqa: BLE001
            results[f"webui_stm32_{instance}"] = {"ok": False, "detail": str(e)}
    try:
        results["webui_esp32"] = _run_root_script(
            "3_webui_stop.sh", {"WEBUI_PORT": str(ESP32_WEBUI_PORT)}, 60)
    except Exception as e:                           # noqa: BLE001
        results["webui_esp32"] = {"ok": False, "detail": str(e)}
    try:
        results["i2s_audio"] = i2s_audio_control("stop")
    except Exception as e:                           # noqa: BLE001
        results["i2s_audio"] = {"ok": False, "detail": str(e)}
    try:
        results["pulseview"] = _pulseview_stop()
    except Exception as e:                           # noqa: BLE001
        results["pulseview"] = {"ok": False, "detail": str(e)}
    try:
        uart_release_all()
    except Exception:                                # noqa: BLE001
        pass
    try:
        log_event("shutdown/services", True,
                  json.dumps(results, ensure_ascii=False)[-1500:])
    except Exception:                                # noqa: BLE001
        pass
    return results


def _shutdown_and_exit() -> None:
    if _STOPPING.is_set():
        return
    _STOPPING.set()
    if not _KEEP_SERVICES_ON_STOP:
        _stop_child_services()
    _cleanup()
    os._exit(0)


def restart_supervisor() -> dict:
    """В фоне перезапустить текущий супервизор через 1_supervisor_start.sh.

    Скрипт стартует в новой сессии, чтобы пережить SIGTERM текущему процессу;
    новый процесс наследует доступ к /dev (его запускает уже работающий
    супервизор, а не песочница агента).
    """
    if BOARD != "esp32":
        return {"ok": False, "detail": "перезапуск STM32-супервизора отключён"}
    script = PROJ / "1_supervisor_start.sh"
    if not script.is_file():
        return {"ok": False, "detail": f"нет {script}"}
    env = os.environ.copy()
    if ARGS is not None:
        env["SUP_PORT"] = str(ARGS.port)
    global _KEEP_SERVICES_ON_STOP
    try:
        subprocess.Popen(
            ["bash", "-c", 'sleep 1; exec bash "$1"', "_", str(script)],
            cwd=str(PROJ), env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": str(e)}
    # При перезапуске самого supervisor webui/ассистенты должны остаться
    # запущенными; новый supervisor продолжит ими управлять.
    _KEEP_SERVICES_ON_STOP = True
    log_event("restart", True, str(script))
    return {"ok": True, "detail": "перезапуск запущен (через 1 с)"}


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
def status() -> dict:
    b = None
    if FW_BIN.exists():
        data = FW_BIN.read_bytes()
        b = {"path": str(FW_BIN), "size": len(data), "crc32": _crc(data),
             "mtime": datetime.fromtimestamp(FW_BIN.stat().st_mtime).isoformat(timespec="seconds")}
    return {
        "supervisor": {"pid": os.getpid(), "port": ARGS.port if ARGS else None,
                       "uptime_s": round(time.time() - START_TS, 1),
                       "pidfile": str(PIDFILE)},
        "project": str(PROJ),
        "board": BOARD,
        "firmware_project": str(FW_DIR),
        "data": str(DATA),
        "audit": str(AUDIT),
        "stlink": (probe() if BOARD == "stm32" else
                   {"ok": False, "found": False, "info": {},
                    "detail": "ESP32-проект: ST-Link не используется"}),
        "ports": _ports(),
        "build": b,
        "toolchain": {"idf_path": str(IDF_PATH),
                      "tools_path": str(IDF_TOOLS),
                      "build_script": str(FW_DIR / "scripts" / "1_build.sh"),
                      "present": (IDF_PATH / "export.sh").is_file()},
    }




# --------------------------------------------------------------------------- #
# Отладка по SWD: свой клиент GDB-протокола поверх st-util
#
# gdb-multiarch в системе нет, но st-util (из stlink-tools) поднимает
# GDB-сервер на 4242. Протокол текстовый, поэтому клиент пишется на stdlib:
#   \x03        остановить ядро
#   c           продолжить
#   g           прочитать все регистры
#   m<addr>,<n> прочитать память
#   M<addr>,<n>:<hex> записать память
# --------------------------------------------------------------------------- #
GDB_PORT = 4242
STUTIL_LOG = LOGS / "st-util.log"

_gdb_lock = threading.Lock()
_gdb_sock = None
_stutil_proc = None


def _rsp_checksum(payload: str) -> str:
    return "%02x" % (sum(payload.encode()) & 0xFF)


class GdbRsp:
    """Минимальный клиент GDB RSP."""

    def __init__(self, host: str = "127.0.0.1", port: int = GDB_PORT, timeout: float = 5.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self.buf = b""

    def _recv_packet(self) -> str:
        # ищем $...<#><csum>
        while True:
            while b"#" not in self.buf or b"$" not in self.buf:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise IOError("соединение закрыто")
                self.buf += chunk
            start = self.buf.find(b"$")
            end = self.buf.find(b"#", start)
            if start < 0 or end < 0 or len(self.buf) < end + 3:
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise IOError("соединение закрыто")
                self.buf += chunk
                continue
            payload = self.buf[start + 1:end].decode("latin-1")
            self.buf = self.buf[end + 3:]
            self.sock.sendall(b"+")
            return payload

    def cmd(self, payload: str, ack: bool = True) -> str:
        msg = "$" + payload + "#" + _rsp_checksum(payload)
        self.sock.sendall(msg.encode())
        if not ack:
            return ""
        return self._recv_packet()

    def interrupt(self) -> str:
        self.sock.sendall(b"\x03")
        time.sleep(0.2)
        return self._recv_packet()

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def _stutil_running() -> bool:
    global _stutil_proc
    return _stutil_proc is not None and _stutil_proc.poll() is None


def debug_attach() -> dict:
    """Поднять st-util (если нужно) и подключиться к нему."""
    global _gdb_sock, _stutil_proc

    if _stutil_proc is None or _stutil_proc.poll() is not None:
        LOGS.mkdir(parents=True, exist_ok=True)
        logf = open(STUTIL_LOG, "ab")
        _stutil_proc = subprocess.Popen(
            ["st-util", "-p", str(GDB_PORT), "--no-reset"],
            stdout=logf, stderr=subprocess.STDOUT,
        )
        time.sleep(1.5)      # дать время открыть USB и занять порт

    if _gdb_sock is None:
        _gdb_sock = GdbRsp()

    # st-util останавливает ядро при подключении — фиксируем это
    return {"ok": True, "port": GDB_PORT,
            "stutil_pid": _stutil_proc.pid if _stutil_proc else None}


def debug_close() -> dict:
    global _gdb_sock, _stutil_proc
    if _gdb_sock:
        try:
            _gdb_sock.cmd("c")       # продолжить, чтобы плата не осталась стоять
        except Exception:
            pass
        _gdb_sock.close()
        _gdb_sock = None
    if _stutil_proc and _stutil_proc.poll() is None:
        _stutil_proc.terminate()
        try:
            _stutil_proc.wait(timeout=3)
        except Exception:
            _stutil_proc.kill()
    _stutil_proc = None
    return {"ok": True}


def _need_session() -> GdbRsp:
    if _gdb_sock is None:
        raise RuntimeError("нет сессии отладки: POST /api/debug/attach")
    return _gdb_sock


def debug_halt() -> dict:
    """Остановить ядро и прочитать PC — видно, где именно стоит."""
    with _gdb_lock:
        g = _need_session()
        try:
            g.interrupt()
        except Exception:
            pass
        regs = _read_regs(g)
    return {"ok": True, **regs}


def debug_resume() -> dict:
    with _gdb_lock:
        g = _need_session()
        g.cmd("c", ack=False)
    return {"ok": True, "state": "running"}


def _read_regs(g: GdbRsp) -> dict:
    """g: r0..r12, sp, lr, pc, xPSR — по 8 hex-символов."""
    raw = g.cmd("g")
    if raw.startswith("E"):
        return {"detail": f"gdb error {raw}"}
    words = [raw[i:i + 8] for i in range(0, min(len(raw), 8 * 16), 8)]
    # ARM хранит младшим байтом вперёд
    regs = [int(w[6:8] + w[4:6] + w[2:4] + w[0:2], 16) for w in words]
    names = [f"r{i}" for i in range(13)] + ["sp", "lr", "pc", "xpsr"]
    out = {n: f"0x{v:08X}" for n, v in zip(names, regs)}
    if len(regs) > 15:
        pc = regs[15]
        out["pc_symbol_hint"] = f"адрес 0x{pc:08X} (0x08000000 + {pc - 0x08000000})"
    return out


def debug_regs() -> dict:
    with _gdb_lock:
        return {"ok": True, **_read_regs(_need_session())}


def _parse_addr(v) -> int:
    if isinstance(v, int):
        return v
    s = str(v).strip()
    return int(s, 16) if s.lower().startswith("0x") else int(s, 0) if s.isdigit() else int(s, 16)


def debug_read(body: dict) -> dict:
    addr = _parse_addr(body.get("address", 0))
    size = int(body.get("size", 4))
    if size <= 0 or size > 4096:
        return {"ok": False, "detail": "size 1..4096"}
    with _gdb_lock:
        raw = _need_session().cmd(f"m{addr:x},{size:x}")
    if raw.startswith("E"):
        return {"ok": False, "detail": f"gdb error {raw}"}
    data = bytes.fromhex(raw)
    return {"ok": True, "address": f"0x{addr:08X}", "size": len(data),
            "hex": data.hex(), "words": [f"0x{int.from_bytes(data[i:i+4], 'little'):08X}"
                                         for i in range(0, len(data) - 3, 4)]}


def debug_write(body: dict) -> dict:
    addr = _parse_addr(body.get("address", 0))
    data = bytes.fromhex(str(body.get("hex", "")))
    if not data:
        return {"ok": False, "detail": "нужно поле hex"}
    with _gdb_lock:
        raw = _need_session().cmd(f"M{addr:x},{len(data):x}:{data.hex()}")
    return {"ok": raw.startswith("OK"), "written": len(data), "detail": raw[:40]}


def debug_faults() -> dict:
    """Регистры исключений SCB: CFSR, HFSR, MMFAR, BFAR, а также SHCSR."""
    addrs = {"cfsr": 0xE000ED28, "hfsr": 0xE000ED2C, "mmfar": 0xE000ED34,
             "bfar": 0xE000ED38, "shcsr": 0xE000ED24, "icsr": 0xE000ED04}
    out = {}
    with _gdb_lock:
        g = _need_session()
        for name, a in addrs.items():
            raw = g.cmd(f"m{a:x},4")
            if raw.startswith("E"):
                out[name] = None
            else:
                d = bytes.fromhex(raw)
                out[name] = f"0x{int.from_bytes(d, 'little'):08X}"
    return {"ok": True, **out}





# --------------------------------------------------------------------------- #
# Веб-камера: снимок кадра дисплея для визуальной проверки
#
# Нужна, чтобы видеть, что реально на экране (шрифты, цвета, картинка).
# Захват через ffmpeg/v4l2; первый кадр камеры часто тёмный, поэтому берём
# несколько кадров с -update 1 — в файле останется последний.
# --------------------------------------------------------------------------- #
CAM_DIR = PROJ / "data" / "camera"
VID_RE = re.compile(r"^/dev/video\d+$")


def _cam_devices() -> list:
    return sorted(glob.glob("/dev/video*"))


def camera_list() -> dict:
    devs = _cam_devices()
    return {
        "ok": True,
        "devices": devs,
        "ffmpeg": shutil.which("ffmpeg"),
        "dir": str(CAM_DIR),
        "hint": "POST /api/camera/grab {device?, size?, quality?, frames?}",
    }



# --------------------------------------------------------------------------- #
# логический анализатор (sigrok)
# --------------------------------------------------------------------------- #
LOGIC_DIR = PROJ / "data" / "logic"
# Портативный sigrok-cli из соседнего проекта (собран без установки):
#   tools/sigrok/run.sh -d fx2lafw ...
PORTABLE_SIGROK = Path("/home/ypc/projects/07_Manipulator_no_BLDC_motors/tools/sigrok/run.sh")


def _sigrok_cmd() -> list[str]:
    """Команда запуска sigrok: портативный, если есть, иначе системный."""
    if PORTABLE_SIGROK.is_file():
        return [str(PORTABLE_SIGROK)]
    system = shutil.which("sigrok-cli") or "/usr/bin/sigrok-cli"
    return [system]


SIGROK_CLI = str(PORTABLE_SIGROK) if PORTABLE_SIGROK.is_file() else (
    shutil.which("sigrok-cli") or "/usr/bin/sigrok-cli")


def _logic_usb_devices() -> list[dict]:
    devs = []
    try:
        out = subprocess.run(["lsusb"], capture_output=True, text=True,
                             timeout=10).stdout
    except Exception:                                  # noqa: BLE001
        return devs
    for line in out.splitlines():
        low = line.lower()
        if "saleae" in low or "21a9:" in low or "0925:3881" in low:
            name = "Saleae Logic16" if "logic16" in low else "Saleae Logic"
            devs.append({"device": name, "kind": "saleae", "line": line.strip()})
        elif "2a0e:" in low:
            devs.append({"device": "DSLogic", "kind": "dslogic", "line": line.strip()})
    return devs


def logic_presence() -> dict:
    """Быстрая проверка USB-присутствия лог-анализатора (без sigrok scan)."""
    devs = _logic_usb_devices()
    return {"ok": True, "present": bool(devs), "devices": devs,
            "detail": ", ".join(d["device"] for d in devs)}


def logic_scan(body: dict | None = None) -> dict:
    """Проверка портов/приборов: lsusb + sigrok-cli --scan."""
    pres = logic_presence()
    scan = ""
    if Path(SIGROK_CLI).is_file():
        try:
            r = subprocess.run(_sigrok_cmd() + ["--scan"], capture_output=True,
                               text=True, timeout=30)
            scan = ((r.stdout or "") + (r.stderr or "")).strip()[-2000:]
        except Exception as e:                         # noqa: BLE001
            scan = f"ошибка сканирования: {e}"
    else:
        scan = "sigrok-cli не найден"
    return {**pres, "scan": scan}


def logic_status() -> dict:
    """Что видно: наличие sigrok-cli, прошивки и самого анализатора."""
    fw = Path("/usr/share/sigrok-firmware")
    fw_ok = any(fw.glob("fx2lafw-*.fw")) if fw.is_dir() else False
    devs = []
    try:
        out = subprocess.run(["lsusb"], capture_output=True, text=True, timeout=10).stdout
        for line in out.splitlines():
            if "0925:3881" in line or "Saleae" in line:
                devs.append({"device": "Saleae Logic", "line": line.strip()})
            if "2a0e:" in line:
                devs.append({"device": "DSLogic", "line": line.strip()})
    except Exception:  # noqa: BLE001
        pass
    scanner = None
    if Path(SIGROK_CLI).is_file():
        try:
            r = subprocess.run(_sigrok_cmd() + ["--scan"], capture_output=True,
                               text=True, timeout=30)
            scanner = (r.stdout or r.stderr or "").strip()[:600]
        except Exception as e:  # noqa: BLE001
            scanner = f"ошибка сканирования: {e}"
    return {"ok": True,
            "sigrok_cli": Path(SIGROK_CLI).is_file(),
            "sigrok_cli_path": SIGROK_CLI,
            "portable": PORTABLE_SIGROK.is_file(),
            "firmware": fw_ok,
            "devices": devs,
            "scan": scanner,
            "hint": ("" if Path(SIGROK_CLI).is_file()
                     else "нужен sigrok-cli или портативный tools/sigrok/run.sh"),
            }


def logic_capture(body: dict) -> dict:
    """Снять цифровые каналы через sigrok-cli и сохранить CSV."""
    if not Path(SIGROK_CLI).is_file():
        return {"ok": False,
                "detail": "sigrok-cli не установлен (sudo apt install sigrok-cli)"}
    samplerate = str(body.get("samplerate") or "12m")
    samples = int(body.get("samples") or 200000)
    channels = str(body.get("channels") or "D0,D1,D2")
    timeout = float(body.get("timeout") or 60)

    LOGIC_DIR.mkdir(parents=True, exist_ok=True)
    name = time.strftime("logic_%Y%m%d_%H%M%S.csv")
    path = LOGIC_DIR / name
    cmd = _sigrok_cmd() + ["-d", "fx2lafw",
           "--config", f"samplerate={samplerate}",
           "--channels", channels,
           "-o", str(path), "-O", "csv", "--samples", str(samples)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": f"захват не уложился в {timeout:.0f} с"}
    if r.returncode != 0:
        return {"ok": False, "detail": (r.stderr or r.stdout or "sigrok-cli error")[-400:],
                "cmd": " ".join(cmd)}
    lines = 0
    if path.is_file():
        with path.open(errors="replace") as f:
            for _ in f:
                lines += 1
    return {"ok": True, "file": name, "path": str(path), "lines": lines,
            "samplerate": samplerate, "samples": samples, "channels": channels,
            "cmd": " ".join(cmd)}


def camera_grab(body: dict) -> dict:
    """Снять один кадр и сохранить в data/camera/*.jpg."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return {"ok": False, "detail": "нет ffmpeg"}

    dev = str(body.get("device") or "")
    if not dev:
        devs = _cam_devices()
        if not devs:
            return {"ok": False, "detail": "нет камер (/dev/video*)"}
        dev = devs[0]
    if not VID_RE.match(dev):
        return {"ok": False, "detail": "недопустимый device"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}

    size = str(body.get("size") or "")
    quality = int(body.get("quality") or 3)
    frames = int(body.get("frames") or 5)

    CAM_DIR.mkdir(parents=True, exist_ok=True)
    name = f"shot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg"
    path = CAM_DIR / name

    def run(with_size: bool):
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
               "-f", "v4l2"]
        if with_size and size:
            cmd += ["-video_size", size]
        cmd += ["-i", dev,
                "-frames:v", str(frames),
                "-update", "1",          # все кадры в один файл, останется последний
                "-q:v", str(quality),
                str(path)]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30)

    p = run(with_size=bool(size))
    if p.returncode != 0 or not path.exists():
        # камера могла не поддержать размер — пробуем нативный
        p = run(with_size=False)
    if p.returncode != 0 or not path.exists():
        return {"ok": False, "detail": (p.stderr or "ffmpeg не смог снять").strip()[:400]}

    return {
        "ok": True,
        "path": str(path),
        "file": name,
        "bytes": path.stat().st_size,
        "device": dev,
        "size": size or "native",
    }




# --------------------------------------------------------------------------- #
# Отправка картинки на плату: COBS-кадры прямо в порт
#
# Через /api/uart/write hex пришлось бы гнать 150 HTTP-запросов с удвоением
# объёма (hex), и это упирается в накладные JSON. Здесь супервизор сам читает
# файл, конвертирует в RGB565 и пишет кадры в порт — так измеряется реальная
# скорость канала.
# --------------------------------------------------------------------------- #
IMG_OP_PING = 0x01
IMG_OP_BEGIN = 0x02
IMG_OP_DATA = 0x03
IMG_OP_END = 0x04
IMG_DIRS = [FW_DIR / "photos", PROJ / "photos"]
IMG_DIR = IMG_DIRS[0]


def _cobs_encode(data: bytes) -> bytes:
    out = bytearray([0])
    code_pos, code = 0, 1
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


def _img_frame(payload: bytes) -> bytes:
    return b"\x00" + _cobs_encode(payload) + b"\x00"


def _rgb565(img, w: int, h: int) -> bytes:
    """Вписать картинку в w x h (с полями) и вернуть RGB565 little-endian."""
    from PIL import Image

    img = img.convert("RGB")
    scale = min(w / img.width, h / img.height)
    nw, nh = max(1, int(img.width * scale)), max(1, int(img.height * scale))
    img = img.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGB", (w, h), (0, 0, 0))
    canvas.paste(img, ((w - nw) // 2, (h - nh) // 2))
    out = bytearray()
    for r, g, b in canvas.getdata():
        v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
        out.append(v & 0xFF)
        out.append(v >> 8)
    return bytes(out)


def _test_pattern(w: int, h: int) -> bytes:
    out = bytearray()
    for y in range(h):
        for x in range(w):
            r = int(255 * x / max(1, w - 1))
            g = int(255 * y / max(1, h - 1))
            b = 255 if (x // 16 + y // 16) % 2 else 0
            if x < 2 or y < 2 or x >= w - 2 or y >= h - 2:
                r = g = b = 255
            v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
            out.append(v & 0xFF)
            out.append(v >> 8)
    return bytes(out)


def img_list() -> dict:
    files = []
    for d in (*IMG_DIRS, PROJ / "data" / "camera"):
        if d.is_dir():
            for f in sorted(d.iterdir()):
                if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp"):
                    files.append({"path": str(f), "bytes": f.stat().st_size})
    return {"ok": True, "dir": str(IMG_DIR), "files": files[:100]}


def img_send(body: dict) -> dict:
    """Прочитать картинку, сконвертировать и отправить COBS-кадрами."""
    dev = str(body.get("port") or "/dev/ttyACM0")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}

    maxw, maxh = 320, 240
    size = str(body.get("size") or "")
    if "x" in size:
        try:
            maxw, maxh = (int(v) for v in size.lower().split("x"))
        except ValueError:
            return {"ok": False, "detail": "size должен быть WxH"}
    maxw, maxh = min(maxw, 320), min(maxh, 240)
    chunk = max(64, min(int(body.get("chunk") or 1080), 1080))

    pattern = body.get("test")
    if pattern:
        if "x" in str(pattern):
            w, h = (int(v) for v in str(pattern).lower().split("x"))
        else:
            w, h = maxw, maxh
        w, h = min(w, 320), min(h, 240)
        data = _test_pattern(w, h)
        src = f"узор {w}x{h}"
    else:
        path = Path(str(body.get("path") or ""))
        if not path.is_absolute():
            # сначала ищем в каталогах с картинками, потом как есть
            for d in IMG_DIRS:
                cand = d / path
                if cand.exists():
                    path = cand
                    break
            else:
                path = IMG_DIR / path
        if not path.exists():
            return {"ok": False, "detail": f"нет файла {path}"}
        try:
            from PIL import Image
        except ImportError:
            return {"ok": False, "detail": "нет Pillow"}
        with Image.open(path) as im:
            # размер кадра: по картинке, но не больше экрана
            ratio = min(maxw / im.width, maxh / im.height)
            w, h = max(1, int(im.width * ratio)), max(1, int(im.height * ratio))
            data = _rgb565(im, w, h)
        src = f"{path.name} -> {w}x{h}"

    try:
        import serial
    except ImportError:
        return {"ok": False, "detail": "нет pyserial"}

    try:
        ser = serial.Serial(dev, 115200, timeout=1, write_timeout=10)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"не открыть {dev}: {e}"}

    try:
        ser.dtr = True
        time.sleep(0.2)
        ser.reset_input_buffer()

        t0 = time.time()
        ser.write(_img_frame(bytes([IMG_OP_BEGIN, w & 0xFF, w >> 8, h & 0xFF, h >> 8])))
        sent = 0
        for i in range(0, len(data), chunk):
            piece = data[i:i + chunk]
            ser.write(_img_frame(bytes([IMG_OP_DATA]) + piece))
            sent += len(piece)
        ser.write(_img_frame(bytes([IMG_OP_END])))
        ser.flush()
        dt = time.time() - t0
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"ошибка записи: {e}"}
    finally:
        try:
            ser.close()
        except Exception:
            pass

    return {
        "ok": True,
        "source": src,
        "size": f"{w}x{h}",
        "bytes": sent,
        "chunks": (sent + chunk - 1) // chunk,
        "sec": round(dt, 3),
        "kbps": round(sent / dt / 1024, 1) if dt > 0 else None,
    }




def img_play(body: dict) -> dict:
    """Показать серию картинок, держа порт открытым.

    Обычный /api/img/send на каждый кадр открывает порт, конвертирует картинку
    и закрывает — это ~0.26 с накладных на кадр. Здесь всё готовится заранее,
    порт открывается один раз, поэтому видно настоящую скорость чередования.
    """
    dev = str(body.get("port") or "/dev/ttyACM0")
    if not DEV_RE.fullmatch(dev):
        return {"ok": False, "detail": "недопустимый порт"}
    if not os.path.exists(dev):
        return {"ok": False, "detail": f"нет {dev}"}

    maxw, maxh = 320, 240
    size = str(body.get("size") or "")
    if "x" in size:
        try:
            maxw, maxh = (int(v) for v in size.lower().split("x"))
        except ValueError:
            return {"ok": False, "detail": "size должен быть WxH"}
    maxw, maxh = min(maxw, 320), min(maxh, 240)
    chunk = max(64, min(int(body.get("chunk") or 1080), 1080))
    gap = max(0, int(body.get("gap_ms") or 0)) / 1000.0
    rounds = max(1, min(int(body.get("rounds") or 1), 50))

    items = body.get("images") or []
    if isinstance(items, str):
        items = [items]
    if not items:
        return {"ok": False, "detail": "нужен список images"}
    if len(items) > 20:
        return {"ok": False, "detail": "не больше 20 картинок"}

    # готовим все кадры заранее
    prepared = []
    for it in items:
        spec = it if isinstance(it, dict) else {"path": str(it)}
        if spec.get("test"):
            t = str(spec["test"])
            w, h = (int(v) for v in t.lower().split("x")) if "x" in t else (maxw, maxh)
            w, h = min(w, maxw), min(h, maxh)
            data, label = _test_pattern(w, h), f"узор {w}x{h}"
        else:
            path = Path(str(spec.get("path") or ""))
            if not path.is_absolute():
                for d in IMG_DIRS:
                    if (d / path).exists():
                        path = d / path
                        break
            if not path.exists():
                return {"ok": False, "detail": f"нет файла {path}"}
            try:
                from PIL import Image
            except ImportError:
                return {"ok": False, "detail": "нет Pillow"}
            with Image.open(path) as im:
                ratio = min(maxw / im.width, maxh / im.height)
                w, h = max(1, int(im.width * ratio)), max(1, int(im.height * ratio))
                data = _rgb565(im, w, h)
            label = f"{path.name} {w}x{h}"
        prepared.append((label, w, h, data))

    frames_total = rounds * len(prepared)
    payload_total = sum(len(d) for _, _, _, d in prepared) * rounds

    try:
        import serial
    except ImportError:
        return {"ok": False, "detail": "нет pyserial"}
    try:
        ser = serial.Serial(dev, 115200, timeout=1, write_timeout=30)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"не открыть {dev}: {e}"}

    sent = 0
    try:
        ser.dtr = True
        time.sleep(0.2)
        ser.reset_input_buffer()
        t0 = time.time()
        for _ in range(rounds):
            for label, w, h, data in prepared:
                ser.write(_img_frame(bytes([IMG_OP_BEGIN, w & 0xFF, w >> 8,
                                            h & 0xFF, h >> 8])))
                for i in range(0, len(data), chunk):
                    ser.write(_img_frame(bytes([IMG_OP_DATA]) + data[i:i + chunk]))
                    sent += min(chunk, len(data) - i)
                ser.write(_img_frame(bytes([IMG_OP_END])))
                ser.flush()
                if gap:
                    time.sleep(gap)
        dt = time.time() - t0
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"ошибка записи: {e}"}
    finally:
        try:
            ser.close()
        except Exception:
            pass

    return {
        "ok": True,
        "frames": frames_total,
        "bytes": payload_total,
        "sec": round(dt, 3),
        "fps": round(frames_total / dt, 2) if dt > 0 else None,
        "ms_per_frame": round(dt / frames_total * 1000, 1) if frames_total else None,
        "kbps": round(payload_total / dt / 1024, 1) if dt > 0 else None,
    }


ROUTES = [
    ("GET", "/api/ping", "жив ли супервизор"),
    ("GET", "/api/status", "pid, ST-Link, порты, последняя сборка"),
    ("GET", "/api/stlink/probe", "найти программатор (st-info --probe)"),
    ("POST", "/api/stlink/read", "{address,size,name} -> data/debug/<name>"),
    ("POST", "/api/stlink/write", "{name,address} — файл из data/debug"),
    ("POST", "/api/stlink/reset", "{serial?} — сброс МК"),
    ("GET", "/api/camera/list", "камеры и наличие ffmpeg"),
    ("POST", "/api/camera/grab", "{device?,size?,quality?} -> кадр в data/camera"),
    ("GET", "/api/img/list", "картинки в photos/ и data/camera"),
    ("POST", "/api/img/send", "{path|test,size?,chunk?} -> COBS в порт"),
    ("POST", "/api/img/play", "{images[],rounds?,gap_ms?,chunk?} -> серия кадров"),
    ("POST", "/api/debug/attach", "поднять st-util и подключиться (SWD)"),
    ("POST", "/api/debug/halt", "остановить ядро и прочитать PC/SP/LR"),
    ("POST", "/api/debug/resume", "продолжить выполнение"),
    ("POST", "/api/debug/regs", "прочитать все регистры ядра"),
    ("POST", "/api/debug/faults", "CFSR/HFSR/MMFAR/BFAR — причины исключений"),
    ("POST", "/api/debug/read", "{address,size} — прочитать память"),
    ("POST", "/api/debug/write", "{address,hex} — записать память"),
    ("POST", "/api/debug/close", "закрыть сессию и погасить st-util"),
    ("GET", "/api/ports", "список /dev/ttyUSB* и /dev/ttyACM*"),
    ("POST", "/api/board/info", "{port} — CMD:info: board/hw/fw/uid"),
    ("GET", "/api/boards", "порты и идентификация плат (CMD:id / CMD:micseq)"),
    ("GET", "/api/services", "статус сервисов ESP32 и STM32"),
    ("POST", "/api/services/{board}/{action}", "start/stop/restart сервиса платы"),
    ("POST", "/api/windows/close", "попросить окна плат закрыться"),
    ("POST", "/api/uart/capture", "{port,sec,baud,reset,delay} — лог UART"),
    ("GET", "/api/logic/status", "логический анализатор: sigrok-cli, прошивка, устройства"),
    ("GET", "/api/logic/presence", "есть ли лог-анализатор на USB"),
    ("POST", "/api/logic/scan", "проверить порты/устройства: lsusb + sigrok --scan"),
    ("POST", "/api/logic/gui/{start,stop}", "родное GUI PulseView"),
    ("POST", "/api/logic/gui/open", "{file} — открыть .sr/.vcd в PulseView"),
    ("POST", "/api/logic/capture_saleae", "{rate,samples,channels} — .sr для PulseView (Saleae)"),
    ("GET", "/api/i2s_audio/status", "окно визуализации звука I2S :8096 — статус"),
    ("POST", "/api/i2s_audio/{start,stop,restart}", "управление окном визуализации звука I2S"),
    ("POST", "/api/screenshot", "{path?} — снимок экрана в data/screenshots"),
    ("POST", "/api/logic/capture", "{samplerate,samples,channels} — снять цифровые каналы в CSV"),
    ("POST", "/api/uart/write", "{port,text,baud} — записать байты в порт"),
    ("POST", "/api/stm32/mic/record", "{ms,gain} — записать микрофон STM32"),
    ("POST", "/api/stm32/mic/fetch", "{name} — скопировать запись STM32 в workspace"),
    ("POST", "/api/stm32/mic/latest", "скопировать последнюю запись STM32"),
    ("GET", "/api/audio/files", "список data/audio через webui ESP32"),
    ("POST", "/api/audio/play", "{name} — проиграть файл через ESP32"),
    ("GET", "/api/relay4/ports", "найти USB-реле CH340"),
    ("GET", "/api/relay4/status", "статус 4-канального реле"),
    ("POST", "/api/relay4/on|off|set|all", "управление каналами 1..4"),
    ("GET", "/api/assistant/voice_test/state", "состояние теста голосов"),
    ("POST", "/api/assistant/voice_test/{start,stop}", "запуск/остановка теста"),
    ("GET", "/api/audio/player", "состояние плеера"),
    ("POST", "/api/audio/player/{play,pause,resume,stop}", "управление плеером"),
    ("POST", "/api/audio/player/seek", "{position} — перемотка в секундах"),
    ("POST", "/api/uart/pull", "{port,baud,from} — забрать накопленное с смещения"),
    ("POST", "/api/build", "сборка ESP-IDF (02_firmware/scripts/1_build.sh)"),
    ("POST", "/api/flash", "{build,port?} — собрать и прошить ESP32 через USB"),
    ("POST", "/api/restart", "перезапустить супервизор (в фоне, через 1 с)"),
    ("POST", "/api/esp/reset", "{port?} — сбросить ESP32 в приложение"),
    ("POST", "/api/webui/start", "{port?} — запустить веб-интерфейс"),
    ("POST", "/api/webui/stop", "{port?} — остановить веб-интерфейс"),
    ("POST", "/api/webui/restart", "{port?} — перезапустить веб-интерфейс"),
    ("POST", "/api/shutdown", "остановить супервизор"),
]


class Handler(BaseHTTPRequestHandler):
    server_version = "ES3C28PSupervisor/1.0"
    protocol_version = "HTTP/1.1"

    # ---------------------------------------------------------------- helpers
    def _send(self, obj: dict, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, text: str) -> None:
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            raw = self.rfile.read(n)
            val = json.loads(raw.decode("utf-8") or "{}")
            return val if isinstance(val, dict) else {}
        except Exception:
            return {}

    def log_message(self, fmt: str, *args) -> None:   # тише в логе
        try:
            SUP_LOG.parent.mkdir(parents=True, exist_ok=True)
            with SUP_LOG.open("a", encoding="utf-8") as f:
                f.write(f"{datetime.now().isoformat(timespec='seconds')} "
                        f"{self.address_string()} {fmt % args}\n")
        except Exception:
            pass

    def _dispatch(self, method: str) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            if method == "GET" and path == "/":
                try:
                    self._send_html((HERE / "index.html").read_text(encoding="utf-8"))
                except OSError:
                    self._send({"name": "супервизор es3c28p-voice-assistant",
                                "project": str(PROJ), "pid": os.getpid(),
                                "routes": [f"{m} {p} — {d}" for m, p, d in ROUTES]})
            elif method == "GET" and path == "/api":
                self._send({"name": "супервизор es3c28p-voice-assistant",
                            "project": str(PROJ), "pid": os.getpid(),
                            "routes": [f"{m} {p} — {d}" for m, p, d in ROUTES]})
            elif method == "GET" and path == "/api/ping":
                self._send({"ok": True, "pid": os.getpid()})
            elif method == "GET" and path == "/api/status":
                self._send(status())
            elif method == "GET" and path == "/api/ports":
                self._send({"ok": True, "ports": _ports()})
            elif method == "GET" and path == "/api/boards":
                self._send(identify_boards())
            elif method == "GET" and path == "/api/services":
                self._send(board_services_status())
            elif method == "POST" and path == "/api/windows/close":
                self._send(close_board_windows())
            elif method == "GET" and path == "/api/stlink/probe":
                self._send(stlink_probe({}))
            elif method == "POST" and path == "/api/stlink/read":
                self._send(stlink_read(self._body()))
            elif method == "POST" and path == "/api/stlink/write":
                self._send(stlink_write(self._body()))
            elif method == "GET" and path == "/api/camera/list":
                self._send(camera_list())
            elif method == "GET" and path == "/api/img/list":
                self._send(img_list())
            elif method == "POST" and path == "/api/img/play":
                self._send(img_play(self._body()))
            elif method == "POST" and path == "/api/img/send":
                self._send(img_send(self._body()))
            elif method == "POST" and path == "/api/camera/grab":
                self._send(camera_grab(self._body()))
            elif method == "POST" and path == "/api/debug/attach":
                self._send(debug_attach())
            elif method == "POST" and path == "/api/debug/halt":
                self._send(debug_halt())
            elif method == "POST" and path == "/api/debug/resume":
                self._send(debug_resume())
            elif method == "POST" and path == "/api/debug/regs":
                self._send(debug_regs())
            elif method == "POST" and path == "/api/debug/faults":
                self._send(debug_faults())
            elif method == "POST" and path == "/api/debug/read":
                self._send(debug_read(self._body()))
            elif method == "POST" and path == "/api/debug/write":
                self._send(debug_write(self._body()))
            elif method == "POST" and path == "/api/debug/close":
                self._send(debug_close())
            elif method == "POST" and path == "/api/stlink/reset":
                self._send(stlink_reset(self._body()))
            elif method == "POST" and path == "/api/stm32/mic/record":
                self._send(stm32_mic_record(self._body()))
            elif method == "POST" and path == "/api/stm32/mic/fetch":
                self._send(stm32_mic_fetch(self._body()))
            elif method == "POST" and path == "/api/stm32/mic/latest":
                self._send(stm32_mic_latest(self._body()))
            elif method == "GET" and path == "/api/audio/player":
                self._send(esp_audio_player("state"))
            elif method == "GET" and path == "/api/assistant/voice_test/state":
                self._send(esp_voice_test("state"))
            elif method == "POST" and path.startswith("/api/assistant/voice_test/"):
                action = path.rsplit("/", 1)[-1]
                self._send(esp_voice_test(action, self._body()))
            elif method == "POST" and path.startswith("/api/audio/player/"):
                action = path.rsplit("/", 1)[-1]
                self._send(esp_audio_player(action, self._body()))
            elif method == "GET" and path == "/api/audio/files":
                self._send(esp_audio_files())
            elif method == "POST" and path == "/api/audio/play":
                self._send(esp_audio_play(self._body()))
            elif method == "GET" and path == "/api/relay4/ports":
                self._send({"ok": True, "ports": _relay_ports(),
                            "active": _relay_active_port()})
            elif method == "GET" and path == "/api/relay4/status":
                self._send(relay_status())
            elif method == "POST" and path == "/api/relay4/on":
                b = self._body()
                self._send(relay_cmd(int(b.get("channel") or 0), 1))
            elif method == "POST" and path == "/api/relay4/off":
                b = self._body()
                self._send(relay_cmd(int(b.get("channel") or 0), 0))
            elif method == "POST" and path == "/api/relay4/set":
                b = self._body()
                self._send(relay_cmd(int(b.get("channel") or 0),
                                      int(b.get("state") or 0)))
            elif method == "POST" and path == "/api/relay4/all":
                b = self._body()
                self._send(relay_all(int(b.get("state") or 0)))
            elif method == "POST" and path == "/api/relay4/connect":
                b = self._body()
                self._send(relay_connect(str(b.get("port") or "")))
            elif method == "POST" and path == "/api/uart/pull":
                self._send(uart_pull(self._body()))
            elif method == "POST" and path == "/api/uart/write":
                self._send(uart_write(self._body()))
            elif method == "POST" and path == "/api/board/info":
                self._send(board_info(self._body()))
            elif method == "POST" and path == "/api/uart/capture":
                self._send(uart_capture(self._body()))
            elif method == "GET" and path == "/api/logic/status":
                self._send(logic_status())
            elif method == "GET" and path == "/api/logic/presence":
                self._send(logic_presence())
            elif method == "POST" and path == "/api/logic/scan":
                self._send(logic_scan(self._body()))
            elif method == "POST" and path in ("/api/logic/gui/start", "/api/logic/gui/stop"):
                self._send(logic_native_gui(path.rsplit("/", 1)[-1]))
            elif method == "POST" and path == "/api/logic/gui/open":
                self._send(logic_gui_open_file(self._body()))
            elif method == "POST" and path == "/api/logic/capture_saleae":
                self._send(logic_capture_saleae(self._body()))
            elif method == "POST" and path == "/api/logic/capture":
                self._send(logic_capture(self._body()))
            elif method == "GET" and path in ("/api/i2s_audio/status", "/api/i2s_audio"):
                self._send(i2s_audio_status())
            elif method == "POST" and path in ("/api/i2s_audio/start", "/api/i2s_audio/stop",
                                               "/api/i2s_audio/restart"):
                self._send(i2s_audio_control(path.rsplit("/", 1)[-1]))
            elif method == "POST" and path == "/api/screenshot":
                self._send(host_screenshot(self._body()))
            elif method == "POST" and path == "/api/build":
                self._send(build(self._body()))
            elif method == "POST" and path == "/api/flash":
                self._send(flash(self._body()))
            elif method == "POST" and path == "/api/esp/reset":
                self._send(esp_reset(self._body()))
            elif method == "POST" and path == "/api/restart":
                self._send(restart_supervisor())
            elif method == "POST" and path.startswith("/api/services/"):
                parts = path.split("/")
                if len(parts) == 5 and parts[3] in ("esp32", "stm32", "stm32_old") and                         parts[4] in ("start", "stop", "restart"):
                    self._send(board_service_control(parts[3], parts[4]))
                else:
                    self._send({"ok": False, "detail": f"нет действия {path}"}, 404)
            elif method == "POST" and path == "/api/webui/start":
                self._send(webui_control("start", self._body()))
            elif method == "POST" and path == "/api/webui/stop":
                self._send(webui_control("stop", self._body()))
            elif method == "POST" and path == "/api/webui/restart":
                self._send(webui_control("restart", self._body()))
            elif method == "POST" and path == "/api/shutdown":
                log_event("shutdown", True, "по HTTP")
                self._send({"ok": True, "detail": "остановлен"})
                threading.Timer(0.3, _shutdown_and_exit).start()
            else:
                self._send({"ok": False, "detail": f"нет маршрута {method} {path}"}, 404)
        except ValueError as e:
            self._send({"ok": False, "detail": str(e)}, 400)
        except Exception as e:
            log_event("error", False, f"{method} {path}: {e}")
            self._send({"ok": False, "detail": f"{e}", "trace": traceback.format_exc()[-1500:]}, 500)

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")


def _cleanup() -> None:
    """Убрать pidfile: иначе скрипт остановки ругается на «живой» pid."""
    try:
        if PIDFILE.exists() and PIDFILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PIDFILE.unlink()
    except Exception:
        pass


def _on_term(signum, frame):
    _shutdown_and_exit()


def main() -> None:
    global ARGS
    ap = argparse.ArgumentParser(description="Супервизор es3c28p-voice-assistant")
    ap.add_argument("--port", type=int, default=int(os.environ.get("SUP_PORT", 8095)))
    ap.add_argument("--host", default="127.0.0.1")
    ARGS = ap.parse_args()

    for d in (DATA, DEBUG, LOGS, PIDFILE.parent):
        d.mkdir(parents=True, exist_ok=True)
    signal.signal(signal.SIGTERM, _on_term)
    try:
        PIDFILE.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass

    srv = ThreadingHTTPServer((ARGS.host, ARGS.port), Handler)
    idf_ok = (IDF_PATH / "export.sh").is_file()
    log_event("start", True, f"port={ARGS.port} idf={idf_ok}")
    print(f"супервизор: http://{ARGS.host}:{ARGS.port}  pid={os.getpid()}", flush=True)
    print(f"ESP-IDF: {IDF_PATH} ({'есть' if idf_ok else 'НЕТ'})", flush=True)
    print(f"UART-порты: {[p['device'] for p in _ports()] or 'нет'}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Веб-интерфейс платы ESP32-S3 ES3C28P + ILI9341 + LVGL.

Запуск:
    .venv/bin/python webui/app.py --port 8078
    затем открыть http://127.0.0.1:8078

Работа с железом не дублируется: приложение проксирует запросы к супервизору
(127.0.0.1:8095), у которого уже есть доступ к портам, ST-Link и сборке.
Так порт не открывают два процесса одновременно.

Эндпоинты приложения:
    GET  /                 страница
    GET  /api/state        состояние: супервизор, порты, конфиг, сборка
    POST /api/cmd          {text} — команда на плату (CMD:... или текст)
    POST /api/log          {from} — забрать лог с смещения
    GET  /api/images       картинки в photos/ и data/camera
    GET  /api/preview      ?path=... — отдать картинку (для миниатюр)
    POST /api/image/send   {path|test,size?,chunk?} — картинка на экран
    POST /api/image/play   {images[],rounds?} — серия кадров
    POST /api/image/upload файл -> photos/uploads/
    GET  /api/config       значения флагов из config.h
    POST /api/config       {name,value} — изменить флаг
    POST /api/build        сборка прошивки
    POST /api/flash        прошивка (build+verify+reset)
    POST /api/reset        сброс МК
    POST /api/snapshot     снимок с камеры (файл jpg)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import signal
import subprocess
import shutil
import struct
import time
import wave
import asyncio
import sys
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from tts import synthesize
from llm import DeepSeekChat, LLMError

HERE = Path(__file__).resolve().parent
PROJ = HERE.parent
# Одно окно проекта обслуживает две платы. Профиль задаётся окружением:
#   BOARD=esp32 (по умолчанию) — порт 8078; BOARD=stm32 — порт 8077.
BOARD = (os.environ.get("BOARD") or "esp32").strip().lower()
if BOARD not in ("esp32", "stm32"):
    BOARD = "esp32"
BOARD_LABEL = "ESP32-S3" if BOARD == "esp32" else "STM32F411"
WINDOW_TITLE = (os.environ.get("STM32_WEBUI_TITLE", "").strip()
                if BOARD == "stm32" else "")
if BOARD == "stm32" and not WINDOW_TITLE:
    WINDOW_TITLE = "Плата STM32F411 · LVGL 9"
STM32_ROOT = Path(os.environ.get(
    "STM32_PROJECT", "/home/ypc/projects/31_Dsh_ili9341_stm32f411"))
if BOARD == "stm32":
    # Прошивка/фото/камера/микрофон STM32 пока лежат в проекте платы; код окна
    # у нас общий. Когда появится аудиовыход, он автоматически получит те же
    # вкладки и API, что и ESP32.
    FW_DIR = STM32_ROOT / "ILI9341_stm32f411_LVGL"
    CONFIG_H = FW_DIR / "Core" / "Inc" / "config.h"
    PHOTOS = FW_DIR / "photos"
    UPLOADS = PHOTOS / "uploads"
    CAMERA = STM32_ROOT / "data" / "camera"
    MIC_DIR = STM32_ROOT / "data" / "mic"
    ASR_CFG = PROJ / "data" / "asr_settings.stm32.json"
    OUT_DIR = STM32_ROOT / "data" / "video"
    CFG_EDITABLE: dict[str, tuple[str, str, list[str] | None]] = {
        "APP_IFACE": ("Интерфейс", "enum", ["APP_IFACE_CDC", "APP_IFACE_UART", "APP_IFACE_NONE"]),
        "ENABLE_IMAGE_MODE": ("Режим картинки", "bool", None),
        "HOST_SCREEN_COMBINED": ("Текст и картинка в одном пункте", "bool", None),
        "ENABLE_UI_MENU": ("Старт из меню", "bool", None),
        "HOST_TEXT_DARK": ("Экран хоста: тёмный стиль", "bool", None),
        "KEYBOARD_DARK": ("Клавиатура: тёмный стиль", "bool", None),
    }
    CFG_SHOW = ["APP_IFACE", "ENABLE_IMAGE_MODE", "HOST_SCREEN_COMBINED",
                "ENABLE_UI_MENU", "HOST_TEXT_DARK", "KEYBOARD_DARK",
                "TOUCH_LONG_PRESS_MS", "TOUCH_CALIB_EXIT_IDLE_MS",
                "DEMO_CUBE_MS", "DEMO_KEYBOARD_MS", "UART_RX_DIAG"]
else:
    FW_DIR = PROJ / "02_firmware"
    CONFIG_H = FW_DIR / "main" / "app_config.h"
    PHOTOS = PROJ / "data" / "photos"
    UPLOADS = PHOTOS / "uploads"
    CAMERA = PROJ / "data" / "camera"
    MIC_DIR = PROJ / "data" / "mic"
    ASR_CFG = PROJ / "data" / "asr_settings.json"
    OUT_DIR = PROJ / "data" / "video"
    CFG_EDITABLE: dict[str, tuple[str, str, list[str] | None]] = {
        "APP_IFACE": ("Интерфейс", "enum", ["APP_IFACE_CDC"]),
        "AUDIO_IN_RATE": ("Частота I2S", "enum", ["16000", "24000"]),
        "MIC_HW_GAIN_DB": ("Усиление ES8311, дБ", "enum", ["0", "10", "20", "30", "40"]),
        "MIC_NOTCH_8K": ("Notch 8 кГц (только 24 кГц)", "bool", None),
        "ENABLE_IMAGE_MODE": ("Режим картинки", "bool", None),
        "ENABLE_UI_MENU": ("Старт из меню", "bool", None),
    }
    CFG_SHOW = ["APP_IFACE", "AUDIO_IN_RATE", "MIC_HW_GAIN_DB", "MIC_NOTCH_8K",
                "ENABLE_IMAGE_MODE", "HOST_SCREEN_COMBINED",
                "ENABLE_UI_MENU", "HOST_TEXT_DARK", "KEYBOARD_DARK",
                "TOUCH_LONG_PRESS_MS", "TOUCH_CALIB_EXIT_IDLE_MS",
                "DEMO_CUBE_MS", "DEMO_KEYBOARD_MS", "UART_RX_DIAG"]
PHOTOS.mkdir(parents=True, exist_ok=True)
ASSISTANT_MODEL = PROJ / "data" / "models" / "vosk-model-small-ru-0.22"
PHRASES_DIR = PROJ / "data" / "phrases"
PHRASES_JSON = PHRASES_DIR / "phrases.json"
AUDIO_DIR = PROJ / "data" / "audio"
AUDIO_DIR.mkdir(parents=True, exist_ok=True)
AUDIO_EXT = {".wav", ".mp3", ".ogg", ".opus", ".flac", ".m4a", ".aac"}
MAX_AUDIO_BYTES = 2 * 1024 * 1024 * 1024
SPEAKER_CFG = PROJ / "data" / "speaker_settings.json"
SPEAKER_DEFAULTS = PROJ / "data" / "speaker_settings.default.json"
WINDOW_CFG = PROJ / "data" / "window_settings.json"
WINDOW_DEFAULTS = PROJ / "data" / "window_settings.default.json"
SPEAKER_ENGINES = ("piper", "yandex", "silero")
PLAYBACK_VOLUME_CFG = PROJ / "data" / "playback_volume.json"
PLAYBACK_VOLUME_DEFAULT = 0.33


def _load_playback_volume() -> float:
    try:
        d = json.loads(PLAYBACK_VOLUME_CFG.read_text(encoding="utf-8"))
        v = float(d.get("percent", PLAYBACK_VOLUME_DEFAULT * 100)) / 100.0
        return max(0.0, min(1.0, v))
    except Exception:
        return PLAYBACK_VOLUME_DEFAULT


_playback_volume = _load_playback_volume()


def _apply_playback_volume(x):
    """Умножить PCM на громкость ответов (по умолчанию 1/3).

    STM32: громкость живёт в master-регистре прошивки (сохраняется в
    flash кнопкой «Сохранить на плату»), поэтому host-масштаб здесь не
    применяем — иначе громкость перемножалась бы дважды.
    """
    if BOARD == "stm32":
        return x
    if _playback_volume >= 0.999:
        return x
    import numpy as np
    return np.clip(x.astype(np.float32) * float(_playback_volume),
                   -32768, 32767).astype("<i2")
TTS_DIR = PROJ / "data" / "tts"
TTS_VOICES = {"piper": "irina", "yandex": "alena", "silero": "xenia"}
SPEAKER_LOCK = asyncio.Lock()
_board_rate: int | None = None
_MIC_LINE = re.compile(r"^M((?:[0-9A-Fa-f]{4})+)$")

# Частота дискретизации микрофона: не 16000, а измеренная. Делитель I2S
# подбирался замером под фактическую частоту ядра (15 МГц вместо расчётных
# 38.4), поэтому WS = 16 740 Гц. Записать WAV как 16 кГц — тон 1 кГц уедет.
MIC_FS = 16740

SUP = "http://127.0.0.1:8095"          # супервизор с доступом к железу
_MAYBE_CLOSE_UNTIL = 0.0               # окно платы закрывается по сигналу supervisor
BAUD = 512000

app = FastAPI(title=f"{BOARD_LABEL} — веб-интерфейс")


@app.middleware("http")
async def _no_cache_api(request, call_next):
    """GET /api/state и другие ответы не должны кэшироваться браузером:
    иначе окно после подключения платы продолжает показывать «порта нет»."""
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response

# картинки README ссылаются относительными путями (photos/menu.jpg)
if PHOTOS.is_dir():
    app.mount("/photos", StaticFiles(directory=str(PHOTOS)), name="photos")


# --------------------------------------------------------------------------- #
# общее
# --------------------------------------------------------------------------- #
async def sup(method: str, path: str, payload: dict | None = None,
              timeout: float = 120.0) -> dict:
    """Запрос к супервизору. Ошибки превращаем в понятный текст."""
    url = SUP + path
    try:
        async with httpx.AsyncClient(timeout=timeout) as cl:
            r = await cl.request(method, url, json=payload)
    except httpx.ConnectError:
        raise HTTPException(503, "супервизор не запущен (127.0.0.1:8095)")
    except httpx.TimeoutException:
        raise HTTPException(504, f"супервизор не ответил за {timeout:.0f} с")
    try:
        return r.json()
    except Exception:  # noqa: BLE001
        return {"ok": r.is_success, "detail": r.text[:400]}


# выбранный пользователем порт; None — автоматический выбор
_port_override: str | None = os.environ.get("STM32_PORT") or None
_port_disabled = False


async def list_ports() -> list[str]:
    """Порты только своей платы (BOARD): при двух STM32 и ESP их не смешиваем."""
    st = await sup("GET", "/api/boards", timeout=10)
    return [p["device"] for p in st.get("ports", [])
            if p.get("board") == BOARD and p.get("device")]


async def pick_port() -> str | None:
    """Порт своей платы (BOARD), а не первый попавшийся ACM.

    При двух подключённых платах нельзя брать общий список портов: окно
    STM32 могло захватить ESP32. Источник истины — /api/boards супервизора.
    """
    global _port_override
    if _port_disabled:
        return None
    devs = []
    try:
        b = await sup("GET", "/api/boards", timeout=10)
        devs = [str(p["device"]) for p in b.get("ports", [])
                if p.get("board") == BOARD and p.get("device")]
    except Exception:                                  # noqa: BLE001
        devs = []
    if _port_override:
        # Закреплённый порт не сбрасываем при кратком отключении платы:
        # иначе окно молча перехватит первую плату при переподключении.
        if _port_override in devs:
            return _port_override
        return None
    return devs[0] if devs else None


async def _probe_once(port: str) -> dict:
    """Один PING-обмен с платой; без побочных действий."""
    # Only ask for the current offset: without "from" supervisor returns the
    # whole 1 MB tap buffer, which periodically stalls the UART reader/USB TX.
    started = await sup("POST", "/api/uart/pull",
                        {"port": port, "baud": BAUD, "from": 10 ** 9},
                        timeout=15)
    mark = started.get("to", 0)
    t0 = time.monotonic()
    frame = bytes([0x00, 0x02, 0x01, 0x00]).hex()
    w = await sup("POST", "/api/uart/write",
                  {"port": port, "baud": BAUD, "hex": frame}, timeout=15)
    if not w.get("ok"):
        return {"ok": False, "port": port, "detail": w.get("detail") or "запись не удалась"}

    for _ in range(12):                      # ждём до ~1.2 с
        await asyncio.sleep(0.1)
        r = await sup("POST", "/api/uart/pull",
                      {"port": port, "baud": BAUD, "from": mark}, timeout=15)
        text = r.get("text") or ""
        # ответ PING содержит 0x81 (opcode|0x80), приветствие — строку [CDC]
        if "\x02" in text or "[CDC]" in text or (r.get("bytes") or 0) > 0:
            return {"ok": True, "port": port,
                    "rtt_ms": round((time.monotonic() - t0) * 1000, 1),
                    "reply": "PING ok"}
    return {"ok": False, "port": port, "detail": "плата не ответила за 1.2 с"}


async def probe_link(port: str) -> dict:
    """Проверить связь; при залипании USB CDC TX переоткрыть UART хоста.

    Долгий поток оставляет у STM32 tx_busy=1: команда PING уходит, но
    USB IN не завершается. Переоткрытие порта/DTR (тот же путь, что
    uart_release_all + setDTR) сбрасывает tx_busy без сброса МК. Делаем
    это один раз при таймауте и повторяем PING, чтобы окно не показывало
    ложное «плата не ответила» навсегда.
    """
    r = await _probe_once(port)
    if r.get("ok") or BOARD != "stm32":
        return r
    try:
        # Supervisor closes tap/writer and re-opens the CDC with DTR/RTS;
        # on STM32 this executes CDC_Control_FS -> tx_busy=0, cdc_ready=1.
        rec = await sup("POST", "/api/esp/reset", {"port": port}, timeout=15)
    except Exception as e:                           # noqa: BLE001
        rec = {"ok": False, "detail": str(e)}
    if not rec.get("ok"):
        return r
    await asyncio.sleep(0.3)
    r2 = await _probe_once(port)
    if r2.get("ok"):
        r2["recovered"] = True
        return r2
    return r2



# --------------------------------------------------------------------------- #
# конфиг: читаем и меняем #define в config.h
# --------------------------------------------------------------------------- #
MODELS_DIR = PROJ / "data" / "models"
RING_DEBUG_DIR = PROJ / "data" / "debug"  # снимок циклического ASR-буфера
RING_SAVE_DIR = PROJ / "data" / "recordings"  # сохранённые вручную ASR-записи

RE_DEFINE = r"(#define\s+{name}\s+)(\S+)"


def read_config() -> dict[str, Any]:
    if not CONFIG_H.exists():
        return {}
    text = CONFIG_H.read_text(encoding="utf-8", errors="replace")
    out: dict[str, Any] = {}
    for name in set(CFG_SHOW) | set(CFG_EDITABLE):
        m = re.search(RE_DEFINE.format(name=re.escape(name)), text)
        if m:
            out[name] = m.group(2).strip()
    return out


def write_config(name: str, value: str) -> None:
    if name not in CFG_EDITABLE:
        raise HTTPException(400, f"менять {name} из веба нельзя")
    _, kind, options = CFG_EDITABLE[name]
    if kind == "bool" and value not in ("0", "1"):
        raise HTTPException(400, "для флага допустимо 0 или 1")
    if kind == "enum" and options and value not in options:
        raise HTTPException(400, f"допустимо: {', '.join(options)}")
    text = CONFIG_H.read_text(encoding="utf-8")
    new, n = re.subn(RE_DEFINE.format(name=re.escape(name)), rf"\g<1>{value}", text, count=1)
    if n == 0:
        raise HTTPException(404, f"в config.h нет {name}")
    CONFIG_H.write_text(new, encoding="utf-8")


# --------------------------------------------------------------------------- #
# модели запросов
# --------------------------------------------------------------------------- #
class CmdBody(BaseModel):
    text: str
    as_cobs: bool = False      # отправить бинарным кадром (опкод 0x06)


class LogBody(BaseModel):
    frm: int = 0


class ImageBody(BaseModel):
    path: str | None = None
    test: str | None = None
    size: str | None = None
    chunk: int = 1080


class PlayBody(BaseModel):
    images: list[str]
    rounds: int = 1
    chunk: int = 1080


class MicRecBody(BaseModel):
    ms: int = 3000      # по умолчанию 3 с (в GUI выбор 3..30 с шагом 3)
    gain: int = 5        # x32 суммарно (ES8311 +30 дБ и software shift 0)


class MicLevelBody(BaseModel):
    gain: int | None = None


class AudioBody(BaseModel):
    rate: int | None = None
    notch: bool | None = None
    volume: int | None = None
    save: bool = False


class SpeakerPlayBody(BaseModel):
    id: str
    engine: str | None = None
    use_prebuilt: bool | None = None


class SpeakerEngineBody(BaseModel):
    engine: str | None = None
    use_prebuilt: bool | None = None


class PlaybackVolumeBody(BaseModel):
    percent: int
    save: bool = False


class SpeakerToneBody(BaseModel):
    freq: float = 1000.0
    sec: float = 2.0
    amp: float = 0.35


class CfgBody(BaseModel):
    name: str
    value: str


class WindowCloseBody(BaseModel):
    sec: float = 5.0


@app.get("/api/window/close")
async def api_window_close_get() -> dict:
    return {"close": time.time() < _MAYBE_CLOSE_UNTIL}


@app.post("/api/window/close")
async def api_window_close_set(body: WindowCloseBody | None = None) -> dict:
    global _MAYBE_CLOSE_UNTIL
    sec = float(body.sec if body else 5.0)
    _MAYBE_CLOSE_UNTIL = time.time() + max(0.5, min(sec, 30.0))
    return {"ok": True, "close": True, "for_sec": sec}


@app.get("/api/state")
async def api_state() -> dict:
    ports: list[str] = []
    try:
        ports = await list_ports()
    except HTTPException as e:
        return {"ok": False, "supervisor": False, "detail": str(e.detail),
                "ports": [], "config": read_config()}
    try:
        cur = await pick_port()
    except HTTPException:
        cur = None
    port_serial = ""
    try:
        b = await sup("GET", "/api/boards", timeout=10)
        for p in b.get("ports", []):
            if p.get("device") == cur:
                port_serial = str(p.get("usb_serial") or p.get("id") or "")
                break
    except Exception:
        pass
    return {
        "ok": True,
        "supervisor": True,
        "board": BOARD,
        "board_label": BOARD_LABEL,
        "ports": ports,
        "port": cur,
        "port_manual": _port_override,
        "port_disabled": _port_disabled,
        "port_serial": port_serial,
        "cdc": any(p.startswith("/dev/ttyACM") for p in ports),
        "config": read_config(),
        "editable": {k: {"label": v[0], "kind": v[1], "options": v[2]}
                     for k, v in CFG_EDITABLE.items()},
        "images": len(list(PHOTOS.glob("*.jpg")) + list(PHOTOS.glob("*.png"))),
        "mic_dir": str(MIC_DIR.resolve()),
        "audio_dir": str(AUDIO_DIR.resolve()),
        "audio_files": len([p for p in AUDIO_DIR.iterdir()
                            if p.is_file() and p.suffix.lower() in AUDIO_EXT]),
    }


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    html = (HERE / "static" / "index.html").read_text(encoding="utf-8")
    if BOARD == "stm32":
        html = html.replace("<title>Плата ESP32-S3 · ES3C28P · LVGL</title>",
                            f"<title>{WINDOW_TITLE}</title>")
        html = html.replace(
            "<h1>Плата <span>ESP32-S3</span> · ES3C28P · LVGL 9</h1>",
            f"<h1>{WINDOW_TITLE}</h1>")
    else:
        # Кнопка сохранения во flash относится к STM32; на ESP её не показываем.
        for bid in ("asr-vol-save", "spk-vol-save"):
            html = html.replace(f'id="{bid}"', f'id="{bid}" style="display:none"')
    # без запрета кэша браузер после обновления интерфейса показывает старую
    # страницу и «новых вкладок не видно»
    return HTMLResponse(html, headers={
        "Cache-Control": "no-store, must-revalidate",
        "Pragma": "no-cache",
        "Expires": "0",
    })


# --------------------------------------------------------------------------- #
# команды и лог
# --------------------------------------------------------------------------- #
class PortBody(BaseModel):
    device: str = "auto"


@app.post("/api/port")
async def api_port(body: PortBody) -> dict:
    """Выбрать порт вручную; device="auto" — вернуть автоматический выбор."""
    global _port_override, _port_disabled
    _port_disabled = False
    if body.device in ("disconnect", "none", "off"):
        _port_override = None
        _port_disabled = True
        return {"ok": True, "port": None, "manual": None, "disabled": True}
    if body.device == "auto":
        _port_override = None
        return {"ok": True, "port": await pick_port(), "manual": None}
    devs = await list_ports()
    if body.device not in devs:
        raise HTTPException(404, f"порта {body.device} нет среди {devs or 'пусто'}")
    _port_override = body.device
    await _sync_assistant_port()
    return {"ok": True, "port": _port_override, "manual": _port_override}


@app.post("/api/port/disconnect")
async def api_port_disconnect() -> dict:
    """Отключить выбранный порт в webui (USB и супервизор не трогаем)."""
    global _port_override, _port_disabled
    _port_override = None
    _port_disabled = True
    if _asst is not None and _asst.running:
        await _asst.stop()
    return {"ok": True, "port": None, "disabled": True}


@app.get("/api/link")
async def api_link() -> dict:
    """Есть ли связь с платой (по ответу на команду)."""
    port = await pick_port()
    if not port:
        return {"ok": False, "detail": "порт отключён" if _port_disabled
                else "нет порта: подключите плату"}
    return await probe_link(port)


def cobs_encode(data: bytes) -> bytes:
    """COBS: убирает нули, чтобы 0x00 был однозначным разделителем кадров."""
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


def cmd_frame(text: str) -> bytes:
    """Кадр бинарной команды: 0x00 + COBS([0x06][текст]) + 0x00."""
    t = text.strip()
    for pref in ("CMD:", "cmd:"):
        if t.startswith(pref):
            t = t[4:].strip()
            break
    return b"\x00" + cobs_encode(bytes([0x06]) + t.encode("utf-8")) + b"\x00"


@app.get("/api/board/info")
async def api_board_info() -> dict:
    """Версия платы и прошивки для выбранного порта (CMD:info)."""
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта: подключите плату")
    try:
        return await sup("POST", "/api/board/info", {"port": port}, timeout=6)
    except HTTPException as e:
        return {"ok": False, "detail": str(e.detail), "port": port}


@app.post("/api/cmd")
async def api_cmd(body: CmdBody) -> dict:
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта: подключите USB платы или UART-переходник")
    if body.as_cobs:
        frame = cmd_frame(body.text)
        r = await sup("POST", "/api/uart/write",
                      {"port": port, "baud": BAUD, "hex": frame.hex()}, timeout=30)
        return {"ok": r.get("ok", False), "port": port, "bytes": r.get("bytes"),
                "detail": r.get("detail"), "as_cobs": True,
                "frame": frame.hex(), "text": body.text.strip()}
    r = await sup("POST", "/api/uart/write",
                  {"port": port, "baud": BAUD, "text": body.text + "\n"}, timeout=30)
    return {"ok": r.get("ok", False), "port": port, "bytes": r.get("bytes"),
            "detail": r.get("detail"), "as_cobs": False, "text": body.text.strip()}


@app.post("/api/log")
async def api_log(body: LogBody) -> dict:
    port = await pick_port()
    if not port:
        return {"ok": False, "detail": "нет порта"}
    r = await sup("POST", "/api/uart/pull",
                  {"port": port, "baud": BAUD, "from": body.frm}, timeout=30)
    return {"ok": r.get("ok", False), "text": r.get("text") or "",
            "to": r.get("to", body.frm)}


# --------------------------------------------------------------------------- #
# картинки
# --------------------------------------------------------------------------- #
@app.get("/api/images")
async def api_images() -> dict:
    out = []
    for d in (PHOTOS, CAMERA):
        if d.is_dir():
            for f in sorted(d.iterdir()):
                if f.suffix.lower() in (".jpg", ".jpeg", ".png"):
                    out.append({"path": f.name, "full": str(f),
                                "bytes": f.stat().st_size,
                                "src": "photos" if d == PHOTOS else "camera"})
    # Загруженные через интерфейс файлы лежат в data/photos/uploads; их тоже
    # нужно показывать в галерее, иначе после загрузки картинка не выбирается.
    if UPLOADS.is_dir():
        for f in sorted(UPLOADS.iterdir()):
            if f.suffix.lower() in (".jpg", ".jpeg", ".png"):
                out.append({"path": f"uploads/{f.name}", "full": str(f),
                            "bytes": f.stat().st_size, "src": "photos"})
    return {"ok": True, "images": out}


@app.get("/api/preview")
async def api_preview(path: str) -> Response:
    name = Path(path).name
    for d in (PHOTOS, CAMERA, UPLOADS):
        f = d / name
        if f.exists():
            return FileResponse(f, media_type="image/jpeg")
    raise HTTPException(404, "нет такой картинки")


@app.post("/api/image/send")
async def api_image_send(body: ImageBody) -> dict:
    if not body.path and not body.test:
        raise HTTPException(400, "нужен path или test")
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта")
    payload: dict[str, Any] = {"port": port, "chunk": body.chunk}
    if body.test:
        payload["test"] = body.test
    else:
        # ищем файл среди photos/ и data/camera
        name = Path(str(body.path)).name
        for d in (PHOTOS, CAMERA, UPLOADS):
            if (d / name).exists():
                payload["path"] = str(d / name)
                break
        else:
            raise HTTPException(404, f"нет файла {name}")
    if body.size:
        payload["size"] = body.size
    return await sup("POST", "/api/img/send", payload, timeout=180)


@app.post("/api/image/play")
async def api_image_play(body: PlayBody) -> dict:
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта")
    paths = []
    for p in body.images:
        name = Path(p).name
        for d in (PHOTOS, CAMERA, UPLOADS):
            if (d / name).exists():
                paths.append(str(d / name))
                break
        else:
            raise HTTPException(404, f"нет файла {name}")
    return await sup("POST", "/api/img/play",
                     {"port": port, "images": paths, "rounds": body.rounds,
                      "chunk": body.chunk}, timeout=300)


@app.post("/api/image/upload")
async def api_image_upload(file: UploadFile = File(...)) -> dict:
    UPLOADS.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^\w.\-]+", "_", Path(file.filename or "upload.jpg").name)
    dst = UPLOADS / name
    with dst.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"ok": True, "path": dst.name, "bytes": dst.stat().st_size}


# --------------------------------------------------------------------------- #
# громкость звуковой карты хоста (для вопросов голосового теста)
# --------------------------------------------------------------------------- #
HOST_VOLUME_MAX = 300


def _host_audio_state() -> dict:
    """Текущая громкость default sink PulseAudio/PipeWire через pactl."""
    if not shutil.which("pactl"):
        return {"ok": False, "detail": "pactl не найден"}
    try:
        sink = subprocess.run(["pactl", "get-default-sink"], capture_output=True,
                              text=True, timeout=3)
        vol = subprocess.run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"],
                             capture_output=True, text=True, timeout=3)
        mute = subprocess.run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"],
                              capture_output=True, text=True, timeout=3)
    except Exception as e:                           # noqa: BLE001
        return {"ok": False, "detail": f"pactl: {e}"}
    if vol.returncode != 0:
        return {"ok": False, "detail": (vol.stderr or "pactl volume").strip()[-200:]}
    m = re.search(r"/\s*(\d+)%", vol.stdout or "")
    if not m:
        return {"ok": False, "detail": "не удалось разобрать громкость"}
    return {"ok": True, "sink": (sink.stdout or "").strip(),
            "volume": int(m.group(1)),
            "muted": "yes" in (mute.stdout or "").lower(),
            "max": HOST_VOLUME_MAX}


def _host_audio_set(percent: int) -> dict:
    pct = max(0, min(HOST_VOLUME_MAX, int(percent)))
    if not shutil.which("pactl"):
        return {"ok": False, "detail": "pactl не найден"}
    try:
        subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"],
                       capture_output=True, timeout=3)
        r = subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{pct}%"],
                           capture_output=True, text=True, timeout=3)
    except Exception as e:                           # noqa: BLE001
        return {"ok": False, "detail": f"pactl: {e}"}
    if r.returncode != 0:
        return {"ok": False, "detail": (r.stderr or "pactl set").strip()[-200:]}
    return _host_audio_state()


class HostVolumeBody(BaseModel):
    volume: int


@app.get("/api/host-audio")
async def api_host_audio() -> dict:
    return await asyncio.to_thread(_host_audio_state)


@app.post("/api/host-audio/volume")
async def api_host_audio_volume(body: HostVolumeBody) -> dict:
    return await asyncio.to_thread(_host_audio_set, body.volume)


# --------------------------------------------------------------------------- #
# конфиг, сборка, прошивка
# --------------------------------------------------------------------------- #

# --------------------------------------------------------------------------- #
# микрофон
# --------------------------------------------------------------------------- #

async def _uart_mark(port: str) -> int:
    # from=1e9 returns only the current offset, not the whole 1 MB history.
    r = await sup("POST", "/api/uart/pull",
                  {"port": port, "baud": BAUD, "from": 10 ** 9}, timeout=20)
    return int(r.get("to") or 0)


async def _uart_wait(port: str, mark: int, needle: str, timeout: float = 4.0) -> tuple[str, int]:
    """Писать команду и ждать в потоке нужную подстроку.

    Ответы платы идут через буфер CDC с задержкой до пары секунд, поэтому
    «отправил и сразу читаю» не работает: ждём именно по тексту.
    """
    text = ""
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = await sup("POST", "/api/uart/pull",
                      {"port": port, "baud": BAUD, "from": mark}, timeout=20)
        text += r.get("text") or ""
        mark = int(r.get("to") or mark)
        if needle in text:
            break
        await asyncio.sleep(0.15)
    return text, mark


async def mic_send(port: str, text: str, needle: str, timeout: float = 4.0) -> str:
    mark = await _uart_mark(port)
    await sup("POST", "/api/uart/write",
              {"port": port, "baud": BAUD, "text": text + "\n"}, timeout=20)
    out, _ = await _uart_wait(port, mark, needle, timeout)
    return out


async def _es_cmd(port: str, text: str, needle: str = "ES8311:", timeout: float = 4.0) -> str:
    """Отправить ES-команду и вернуть текст ответа до маркера ES8311:."""
    return await mic_send(port, text, needle, timeout=timeout)


def _es_parse_json(text: str) -> dict | None:
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("ES8311:"):
            try:
                return json.loads(line[7:])
            except Exception:
                return None
    return None


class EsPgaBody(BaseModel):
    pga: int


class EsAdcBody(BaseModel):
    adc: int


class EsRegBody(BaseModel):
    reg: int
    value: int


class EsGainBody(BaseModel):
    gain: int


class EsToneBody(BaseModel):
    on: bool | None = None
    freq: int = 1000
    vol: int | None = None


def _parse_mic_line(text: str) -> dict | None:
    """Разобрать строку CMD:mic: пик, dBFS, AC rms, размах."""
    m = re.search(r"пик=(\d+) \((-?[\d.]+) dBFS\) \| AC rms=([\d.]+) \| размах=(\d+)",
                  text)
    if not m:
        return None
    return {"peak": int(m.group(1)), "dbfs": float(m.group(2)),
            "rms": float(m.group(3)), "span": int(m.group(4))}


@app.post("/api/mic/level")
async def api_mic_level(body: MicLevelBody) -> dict:
    """Один замер уровня (CMD:mic). Для индикатора в интерфейсе."""
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта")
    if body.gain is not None:
        await mic_send(port, f"CMD:micgain {body.gain}", "усиление", timeout=3.0)
    # Если такт не идёт, DR пуст и уровня не будет — включаем и ждём подтверждения
    await mic_send(port, "CMD:micrun", "такт", timeout=4.0)
    # плата иногда склеивает приветствие с командой при переоткрытии порта —
    # поэтому две попытки
    text = await mic_send(port, "CMD:mic", "пик=", timeout=4.0)
    lvl = _parse_mic_line(text)
    if not lvl:
        text += await mic_send(port, "CMD:mic", "пик=", timeout=4.0)
        lvl = _parse_mic_line(text)
    if not lvl:
        return {"ok": False, "detail": "плата не ответила на CMD:mic",
                "text": text[-200:]}
    return {"ok": True, **lvl}


async def _audio_params(port: str) -> dict:
    text = await mic_send(port, "CMD:audioparams", "[AUDIO]", timeout=4.0)
    m = re.search(r"rate=(\d+)\s+notch=([01])(?:\s+vol=(\d+))?", text)
    if not m:
        return {"ok": False, "detail": "плата не ответила на CMD:audioparams",
                "text": text[-200:]}
    rate = int(m.group(1))
    vol = int(m.group(3)) if m.group(3) is not None else 70
    global _board_rate
    _board_rate = rate
    return {"ok": True, "rate": rate, "notch": bool(int(m.group(2))),
            "volume": vol, "notch_possible": rate > 16000}


@app.get("/api/audio/settings")
async def api_audio_settings() -> dict:
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта")
    return await _audio_params(port)


@app.post("/api/audio/settings")
async def api_audio_set(body: AudioBody) -> dict:
    """Сменить частоту I2S и/или notch на плате на лету (runtime)."""
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта")
    if body.rate is not None:
        await mic_send(port, f"CMD:audiorate {int(body.rate)}", "[AUDIO]", timeout=5.0)
    if body.notch is not None:
        await mic_send(port, f"CMD:audionotch {1 if body.notch else 0}", "[AUDIO]", timeout=5.0)
    if body.volume is not None:
        text = f"CMD:audiovol {int(body.volume)}"
        if body.save:
            text += " save"
        await mic_send(port, text, "[AUDIO]", timeout=15.0)
    return await _audio_params(port)


async def _stm32_audio_volume_get() -> int:
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта STM32")
    p = await _audio_params(port)
    if not p.get("ok"):
        raise HTTPException(502, p.get("detail") or "плата не ответила на CMD:audio")
    return int(p.get("volume", 100))


async def _stm32_audio_volume_set(percent: int, save: bool = False) -> dict:
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта STM32")
    text = f"CMD:audiovol {int(percent)}"
    if save:
        text += " save"
    reply = await mic_send(port, text, "[AUDIO]", timeout=15.0)
    p = await _audio_params(port)
    return {"ok": True, "percent": int(p.get("volume", percent)),
            "saved": bool(save and "saved=1" in reply), "detail": reply[-200:]}


# --------------------------------------------------------------------------- #
# спикер: фразы TTS и бинарный протокол AUDIO_BEGIN/DATA/END
# --------------------------------------------------------------------------- #
def _audio_frame(payload: bytes) -> bytes:
    return b"\x00" + cobs_encode(payload) + b"\x00"


def _read_phrases() -> list[dict]:
    if not PHRASES_JSON.is_file():
        return []
    try:
        data = json.loads(PHRASES_JSON.read_text(encoding="utf-8"))
        return [x for x in data if isinstance(x, dict) and x.get("id") and x.get("file")]
    except Exception:
        return []


def _speaker_settings() -> dict:
    # Дефолты лежат в отслеживаемом конфиге, текущий выбор — в игнорируемом.
    base = {"engine": "piper", "use_prebuilt": True}
    for path in (SPEAKER_DEFAULTS, SPEAKER_CFG):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except Exception:                            # noqa: BLE001
            continue
        e = str(d.get("engine", base["engine"]))
        if e in SPEAKER_ENGINES:
            base["engine"] = e
        if "use_prebuilt" in d:
            base["use_prebuilt"] = bool(d.get("use_prebuilt"))
    return base


def _save_speaker_settings(engine: str, use_prebuilt: bool) -> None:
    SPEAKER_CFG.parent.mkdir(parents=True, exist_ok=True)
    SPEAKER_CFG.write_text(json.dumps(
        {"engine": engine, "use_prebuilt": bool(use_prebuilt)},
        ensure_ascii=False, indent=1), encoding="utf-8")


def _prebuilt_path(engine: str, filename: str) -> Path:
    voice = TTS_VOICES.get(engine)
    if not voice:
        return Path("/nonexistent")
    return TTS_DIR / engine / voice / Path(filename).name


def _load_wav(path: Path) -> tuple["np.ndarray", int]:
    import numpy as np
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise HTTPException(400, "фраза должна быть 16-битным WAV")
        src_rate = w.getframerate()
        ch = w.getnchannels()
        raw = w.readframes(w.getnframes())
    x = np.frombuffer(raw, dtype="<i2")
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1).astype(np.int16)
    return x, src_rate


async def _send_audio(port: str, pcm: bytes, rate: int) -> None:
    """Отправить PCM s16le mono на плату кадрами COBS.

    Формат: 0x07 AUDIO_BEGIN (u32 rate, u16 ch, u16 bits),
    0x08 AUDIO_DATA (s16le), 0x09 AUDIO_END.
    """
    # Прошивка принимает PCM в кольцевой буфер и отдельная задача пишет
    # его в I2S. Отправляем пачками по 4 кадра (4 КБ), чтобы не делать
    # HTTP-вызов на каждый 1 КБ, но и не переполнять USB RX-буфер.
    # Первые 4 пачки отправляем без паузы (prebuffer), затем выдерживаем
    # реальное время звучания с учётом времени самого HTTP-вызова.
    begin = _audio_frame(bytes([0x07]) + struct.pack("<IHH", int(rate), 1, 16))
    r = await sup("POST", "/api/uart/write",
                  {"port": port, "baud": BAUD, "hex": begin.hex()}, timeout=30)
    if not r.get("ok", False):
        raise HTTPException(502, r.get("detail") or "ошибка записи в порт")
    # STM32: кольцо 4096 × 16 бит (245 мс). Пачка 4096 байт = 2048
    # отсчётов, prebuffer=1 заполняет ring двумя пачками. ESP32 — 4096.
    is_stm = (BOARD == "stm32")
    chunk_bytes = 4096
    chunks = [pcm[i:i + chunk_bytes] for i in range(0, len(pcm), chunk_bytes)]
    # STM32: prebuffer=1 — две пачки по 2048 заполняют кольцо 4096.
    prebuffer = 1 if is_stm else 7
    for idx, chunk in enumerate(chunks):
        frames = []
        for j in range(0, len(chunk), 1024):
            frames.append(_audio_frame(bytes([0x08]) + chunk[j:j + 1024]))
        t0 = time.monotonic()
        r = await sup("POST", "/api/uart/write",
                      {"port": port, "baud": BAUD,
                       "hex": b"".join(frames).hex()}, timeout=30)
        if not r.get("ok", False):
            raise HTTPException(502, r.get("detail") or "ошибка записи в порт")
        elapsed = time.monotonic() - t0
        if idx >= prebuffer:
            # Для STM32 держим темп 1.0: кольцо уже заполнено первой пачкой;
            # для ESP32 оставлен прежний запас 0.98.
            pace = 1.0 if is_stm else 0.98
            await asyncio.sleep(max(0.0, (len(chunk) / 2.0) / rate * pace - elapsed))
    end = _audio_frame(bytes([0x09]))
    r = await sup("POST", "/api/uart/write",
                  {"port": port, "baud": BAUD, "hex": end.hex()}, timeout=30)
    if not r.get("ok", False):
        raise HTTPException(502, r.get("detail") or "ошибка записи в порт")
    # Кольцевой буфер платы (16 384 отсчёта) может доигрывать ещё до
    # ~0,7–1,2 с после последнего кадра. Не начинаем следующий синтез и не
    # шлём CMD:audioparams, пока он не доиграет: иначе команда попадает в
    # занятый приёмник и теряется.
    await asyncio.sleep(16384.0 / max(1, int(rate)) + 0.15)


@app.get("/api/speaker/phrases")
async def api_speaker_phrases() -> dict:
    out = []
    for item in _read_phrases():
        p = PHRASES_DIR / Path(str(item["file"])).name
        if p.is_file():
            out.append({"id": str(item["id"]), "label": str(item.get("label") or item["id"]),
                        "file": p.name, "bytes": p.stat().st_size})
    return {"ok": True, "phrases": out}


async def _play_samples(port: str, x, src_rate: int, phrase_id: str,
                        engine: str, source: str) -> dict:
    global _board_rate
    board_rate = _board_rate
    if board_rate is None:
        params = await _audio_params(port)
        if not params.get("ok"):
            return params
        board_rate = int(params["rate"])
    if src_rate != board_rate:
        from assistant import resample
        x = resample(x, src_rate, board_rate)
    x = _apply_playback_volume(x)
    await _send_audio(port, x.astype("<i2").tobytes(), board_rate)
    return {"ok": True, "id": phrase_id, "engine": engine, "source": source,
            "rate": board_rate, "samples": len(x),
            "sec": round(len(x) / board_rate, 2)}


@app.get("/api/audio/files")
async def api_audio_files() -> dict:
    """Файлы в data/audio для выбора и воспроизведения на ESP32."""
    files = []
    if AUDIO_DIR.is_dir():
        for p in sorted(AUDIO_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if not p.is_file() or p.suffix.lower() not in AUDIO_EXT:
                continue
            st = p.stat()
            files.append({"name": p.name, "bytes": st.st_size,
                          "mtime": round(st.st_mtime, 3)})
    return {"ok": True, "dir": str(AUDIO_DIR), "files": files}


@app.post("/api/audio/upload")
async def api_audio_upload(file: UploadFile = File(...)) -> dict:
    """Загрузить WAV/MP3/OGG/FLAC в data/audio. Имя сохраняется, при
    совпадении добавляется _2, _3..."""
    raw_name = Path(file.filename or "audio.wav").name
    ext = Path(raw_name).suffix.lower()
    if ext not in AUDIO_EXT:
        raise HTTPException(400, "поддерживаются: " + ", ".join(sorted(AUDIO_EXT)))
    stem = re.sub(r"[^\w.\-]+", "_", Path(raw_name).stem).strip("._") or "audio"
    name = stem + ext
    n = 2
    while (AUDIO_DIR / name).exists():
        name = f"{stem}_{n}{ext}"
        n += 1
    dst = AUDIO_DIR / name
    total = 0
    with dst.open("wb") as f:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_AUDIO_BYTES:
                f.close()
                dst.unlink(missing_ok=True)
                raise HTTPException(413, "файл больше 2 ГБ")
            f.write(chunk)
    if total == 0:
        dst.unlink(missing_ok=True)
        raise HTTPException(400, "пустой файл")
    return {"ok": True, "name": name, "bytes": total}


def _decode_audio_file(path: Path):
    """Декодировать файл в PCM s16le mono. WAV читаем сами, остальное — ffmpeg."""
    if path.suffix.lower() == ".wav":
        try:
            return _load_wav(path)
        except Exception:
            pass
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HTTPException(400, "для не-WAV файлов нужен ffmpeg")
    import numpy as np
    r = subprocess.run(
        [ffmpeg, "-nostdin", "-v", "error", "-i", str(path),
         "-ac", "1", "-ar", "24000", "-f", "s16le", "pipe:1"],
        capture_output=True, timeout=180)
    if r.returncode != 0 or not r.stdout:
        err = (r.stderr or b"").decode("utf-8", "replace")[-300:]
        raise HTTPException(400, "не удалось декодировать аудио: " + (err or "ошибка"))
    x = np.frombuffer(r.stdout, dtype="<i2").astype(np.int16)
    return x, 24000


AUDIO_PROGRESS = PROJ / "data" / "audio_progress.json"


def _load_progress() -> dict:
    try:
        d = json.loads(AUDIO_PROGRESS.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:                                # noqa: BLE001
        return {}


def _save_progress(name: str, position: float) -> None:
    if not name:
        return
    d = _load_progress()
    if position <= 0.05:
        d.pop(name, None)
    else:
        d[name] = round(float(position), 2)
    try:
        AUDIO_PROGRESS.parent.mkdir(parents=True, exist_ok=True)
        AUDIO_PROGRESS.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                                  encoding="utf-8")
    except Exception:                                # noqa: BLE001
        pass


def _audio_duration(path: Path) -> float:
    """Длительность файла через ffprobe (WAV — запасной вариант через wave)."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            r = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(path)],
                capture_output=True, text=True, timeout=20)
            if r.returncode == 0:
                for line in reversed((r.stdout or "").splitlines()):
                    try:
                        v = float(line.strip())
                        if v > 0:
                            return v
                    except ValueError:
                        continue
        except Exception:                            # noqa: BLE001
            pass
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as w:
                return w.getnframes() / float(w.getframerate())
        except Exception:                            # noqa: BLE001
            pass
    raise HTTPException(400, "не удалось определить длительность аудио")


def _ffmpeg_argv(path: Path, rate: int, start_s: float = 0.0) -> list[str]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HTTPException(400, "для воспроизведения нужен ffmpeg")
    cmd = [ffmpeg, "-nostdin", "-v", "error"]
    if start_s > 0.01:
        cmd += ["-ss", f"{start_s:.3f}"]
    cmd += ["-i", str(path), "-vn", "-ac", "1", "-ar", str(int(rate)),
            "-f", "s16le", "pipe:1"]
    return cmd


class AudioPlayer:
    """Потоковый плеер файла на ESP32.

    Декодирование идёт порциями из stdin/pipe ffmpeg, без загрузки всего
    PCM в память хоста. Позиция и pause/seek/stop управляются host-плеером;
    SPEAKER_LOCK держится на всю сессию.
    """

    def __init__(self, base_dir: Path | None = None) -> None:
        self._dir = Path(base_dir) if base_dir is not None else AUDIO_DIR
        self.name = ""
        self.port = ""
        self._path: Path | None = None
        self._rate = 24000
        self.duration = 0.0
        self._sent = 0
        self.playing = False
        self.paused = False
        self.error = ""
        self._task: asyncio.Task | None = None
        self._gen = 0
        self._stop = False
        self._seek_samples: int | None = None
        self._proc = None

    def state(self) -> dict:
        pos = (self._sent / self._rate) if self._rate else 0.0
        return {
            "ok": True, "name": self.name,
            "playing": bool(self.playing), "paused": bool(self.paused),
            "position": round(max(0.0, min(self.duration, pos)), 3),
            "duration": round(self.duration, 3),
            "error": self.error,
        }

    async def _begin(self, rate: int) -> None:
        frame = _audio_frame(bytes([0x07]) + struct.pack("<IHH", int(rate), 1, 16))
        r = await sup("POST", "/api/uart/write",
                      {"port": self.port, "baud": BAUD, "hex": frame.hex()},
                      timeout=30)
        if not r.get("ok", False):
            raise RuntimeError(r.get("detail") or "AUDIO_BEGIN не записан")

    async def _stop_audio(self) -> None:
        frame = _audio_frame(bytes([0x0A]))
        try:
            await sup("POST", "/api/uart/write",
                      {"port": self.port, "baud": BAUD, "hex": frame.hex()},
                      timeout=30)
        except Exception:                            # noqa: BLE001
            pass

    async def _end_audio(self) -> None:
        frame = _audio_frame(bytes([0x09]))
        r = await sup("POST", "/api/uart/write",
                      {"port": self.port, "baud": BAUD, "hex": frame.hex()},
                      timeout=30)
        if not r.get("ok", False):
            raise RuntimeError(r.get("detail") or "AUDIO_END не записан")

    async def _kill_decoder(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None or proc.returncode is not None:
            return
        try:
            proc.terminate()
        except Exception:                            # noqa: BLE001
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=1.0)
        except Exception:                            # noqa: BLE001
            try:
                proc.kill()
            except Exception:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=1.0)
            except Exception:
                pass

    async def _cancel_current(self) -> None:
        if self._task and not self._task.done():
            self._stop = True
            self.paused = False
            try:
                await asyncio.wait_for(asyncio.shield(self._task), timeout=3.0)
            except Exception:                        # noqa: BLE001
                pass
        await self._kill_decoder()

    async def play(self, name: str, restart: bool = False) -> dict:
        path = self._dir / Path(name).name
        if not path.is_file():
            raise HTTPException(404, "аудиофайл не найден")
        await self._cancel_current()
        port = await pick_port()
        if not port:
            raise HTTPException(409, "нет порта ESP32")
        params = await _audio_params(port)
        if not params.get("ok"):
            raise HTTPException(502, params.get("detail") or "нет параметров платы")
        rate = int(params["rate"])
        duration = await asyncio.to_thread(_audio_duration, path)
        start = 0.0
        if not restart:
            saved = float(_load_progress().get(path.name, 0) or 0)
            if 0.05 < saved < duration - 0.5:
                start = saved
        self.name = path.name
        self.port = port
        self._path = path
        self._rate = rate
        self.duration = duration
        self._sent = int(start * rate)
        self._stop = False
        self._seek_samples = None
        self.paused = False
        self.playing = True
        self.error = ""
        _save_progress(self.name, start)
        self._gen += 1
        gen = self._gen
        self._task = asyncio.create_task(self._run(gen))
        return self.state()

    def pause(self) -> dict:
        if self._task and not self._task.done():
            self.paused = True
            _save_progress(self.name, self._sent / float(self._rate))
        return self.state()

    def resume(self) -> dict:
        if self._task and not self._task.done():
            self.paused = False
        return self.state()

    async def stop(self) -> dict:
        _save_progress(self.name, self._sent / float(self._rate))
        self._stop = True
        self.paused = False
        if self._task and self._task.done():
            self._task = None
        if not self._task:
            try:
                port = await pick_port()
                if port:
                    self.port = port
                    await self._stop_audio()
            except Exception:                        # noqa: BLE001
                pass
            self.playing = False
        return self.state()

    def seek(self, position: float) -> dict:
        if self._path is None:
            return self.state()
        pos = max(0.0, min(self.duration, float(position)))
        if self._task and not self._task.done():
            self._seek_samples = int(pos * self._rate)
        else:
            self._sent = int(pos * self._rate)
        _save_progress(self.name, pos)
        return self.state()

    async def _run(self, gen: int) -> None:
        import numpy as np
        proc = None
        finished = False
        try:
            async with SPEAKER_LOCK:
                if gen != self._gen or self._stop:
                    return
                if not self._path:
                    raise RuntimeError("нет трека")
                start_s = self._sent / float(self._rate)
                proc = await asyncio.create_subprocess_exec(
                    *_ffmpeg_argv(self._path, self._rate, start_s),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL)
                self._proc = proc
                await self._begin(self._rate)
                idx = 0
                # STM32: кольцо 4096 сэмплов; пачка 2048, prebuffer=1
                # (две пачки заполняют ring), темп 1.0.
                is_stm = (BOARD == "stm32")
                prebuffer = 1 if is_stm else 7
                chunk_samples = 2048
                last_save = time.monotonic()
                while True:
                    if gen != self._gen or self._stop:
                        await self._stop_audio()
                        return
                    if self._seek_samples is not None:
                        target = max(0, min(int(self.duration * self._rate),
                                            int(self._seek_samples)))
                        self._seek_samples = None
                        await self._kill_decoder()
                        self._sent = target
                        await self._stop_audio()
                        proc = await asyncio.create_subprocess_exec(
                            *_ffmpeg_argv(self._path, self._rate,
                                          target / float(self._rate)),
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.DEVNULL)
                        self._proc = proc
                        await self._begin(self._rate)
                        idx = 0
                        _save_progress(self.name, target / float(self._rate))
                        continue
                    if self.paused:
                        await asyncio.sleep(0.05)
                        continue
                    raw = await proc.stdout.read(chunk_samples * 2)
                    if not raw:
                        break
                    n = len(raw) // 2
                    if n <= 0:
                        continue
                    samples = np.frombuffer(raw[:n * 2], dtype="<i2")
                    # Для STM32 громкость ответов (assistant) — единый регулятор:
                    # файловый плеер тоже должен масштабироваться на хосте,
                    # иначе слайдер «Громкость» его не меняет.
                    if BOARD == "stm32":
                        samples = _apply_playback_volume(samples)
                    frames = []
                    for j in range(0, n, 512):
                        frames.append(_audio_frame(
                            bytes([0x08]) + samples[j:j + 512].tobytes()))
                    t0 = time.monotonic()
                    r = await sup("POST", "/api/uart/write",
                                  {"port": self.port, "baud": BAUD,
                                   "hex": b"".join(frames).hex()}, timeout=30)
                    if not r.get("ok", False):
                        raise RuntimeError(r.get("detail") or "AUDIO_DATA не записан")
                    self._sent += n
                    elapsed = time.monotonic() - t0
                    if idx >= prebuffer:
                        pace = 1.0 if is_stm else 0.98
                        await asyncio.sleep(max(
                            0.0, (n / float(self._rate)) * pace - elapsed))
                    idx += 1
                    if time.monotonic() - last_save > 2.0:
                        _save_progress(self.name, self._sent / float(self._rate))
                        last_save = time.monotonic()
                await self._end_audio()
                await asyncio.sleep(16384.0 / max(1, self._rate) + 0.15)
                finished = True
        except asyncio.CancelledError:
            try:
                await self._stop_audio()
            except Exception:
                pass
            raise
        except Exception as e:                       # noqa: BLE001
            self.error = str(e)
            try:
                await self._stop_audio()
            except Exception:
                pass
        finally:
            await self._kill_decoder()
            if gen == self._gen:
                stopped = self._stop
                self.playing = False
                self.paused = False
                self._task = None
                self._stop = False
                self._seek_samples = None
                if finished and not self.error:
                    _save_progress(self.name, 0)
                    self._sent = int(self.duration * self._rate)
                elif not self.error:
                    _save_progress(self.name, self._sent / float(self._rate))


_audio_player = AudioPlayer()
_ring_player = AudioPlayer(base_dir=RING_DEBUG_DIR)


class AudioPlayBody(BaseModel):
    name: str
    restart: bool = False


@app.post("/api/audio/play")
async def api_audio_play(body: AudioPlayBody) -> dict:
    """Проиграть выбранный файл из data/audio через динамик ESP32."""
    name = Path(body.name or "").name
    path = AUDIO_DIR / name
    if not name or not path.is_file():
        raise HTTPException(404, "аудиофайл не найден")
    if path.resolve().parent != AUDIO_DIR.resolve():
        raise HTTPException(400, "недопустимый путь")
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта ESP32")
    x, src_rate = await asyncio.to_thread(_decode_audio_file, path)
    if len(x) == 0:
        raise HTTPException(400, "пустое аудио")
    async with SPEAKER_LOCK:
        return await _play_samples(port, x, src_rate, path.name,
                                   "file", "audio-file")


class AudioSeekBody(BaseModel):
    position: float


@app.get("/api/audio/player")
async def api_audio_player_state() -> dict:
    return _audio_player.state()


@app.post("/api/audio/player/play")
async def api_audio_player_play(body: AudioPlayBody) -> dict:
    return await _audio_player.play(body.name, restart=body.restart)


@app.post("/api/audio/player/pause")
async def api_audio_player_pause() -> dict:
    return _audio_player.pause()


@app.post("/api/audio/player/resume")
async def api_audio_player_resume() -> dict:
    return _audio_player.resume()


@app.post("/api/audio/player/stop")
async def api_audio_player_stop() -> dict:
    return await _audio_player.stop()


@app.post("/api/audio/player/seek")
async def api_audio_player_seek(body: AudioSeekBody) -> dict:
    return _audio_player.seek(body.position)


@app.get("/api/speaker/settings")
async def api_speaker_settings() -> dict:
    st = _speaker_settings()
    return {"ok": True, **st, "engines": list(SPEAKER_ENGINES)}


@app.post("/api/speaker/settings")
async def api_speaker_settings_set(body: SpeakerEngineBody) -> dict:
    st = _speaker_settings()
    if body.engine is not None:
        engine = body.engine.strip().lower()
        if engine not in SPEAKER_ENGINES:
            raise HTTPException(400, "engine: piper, yandex или silero")
        st["engine"] = engine
    if body.use_prebuilt is not None:
        st["use_prebuilt"] = bool(body.use_prebuilt)
    _save_speaker_settings(st["engine"], st["use_prebuilt"])
    return {"ok": True, **st}


@app.post("/api/speaker/play")
async def api_speaker_play(body: SpeakerPlayBody) -> dict:
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта")
    async with SPEAKER_LOCK:
        return await _speaker_play_locked(port, body.id, body.engine,
                                          body.use_prebuilt)


async def _speaker_play_locked(port: str, phrase_id: str,
                               req_engine: str | None = None,
                               req_prebuilt: bool | None = None) -> dict:
    item = next((x for x in _read_phrases() if str(x.get("id")) == phrase_id), None)
    if not item:
        raise HTTPException(404, "фраза не найдена")
    st = _speaker_settings()
    engine = (req_engine or st["engine"]).strip().lower()
    if engine not in SPEAKER_ENGINES:
        raise HTTPException(400, "engine: piper, yandex или silero")
    use_prebuilt = st["use_prebuilt"] if req_prebuilt is None else bool(req_prebuilt)
    text = str(item.get("text") or "").strip()
    p = PHRASES_DIR / Path(str(item["file"])).name
    if use_prebuilt:
        pre = _prebuilt_path(engine, str(item["file"]))
        if pre.is_file():
            x, src_rate = _load_wav(pre)
            return await _play_samples(port, x, src_rate, phrase_id, engine,
                                       "prebuilt")
    if text:
        try:
            x, src_rate = await asyncio.to_thread(synthesize, engine, text)
            return await _play_samples(port, x, src_rate, phrase_id, engine, "tts")
        except Exception as e:                       # noqa: BLE001
            # Готовый WAV (Yandex) — страховка, если Piper/сеть недоступны.
            if p.is_file():
                x, src_rate = _load_wav(p)
                return await _play_samples(port, x, src_rate, phrase_id,
                                           "yandex-file", f"fallback: {str(e)[:160]}")
            raise HTTPException(502, f"TTS {engine}: {e}")
    if not p.is_file():
        raise HTTPException(404, "нет файла фразы")
    x, src_rate = _load_wav(p)
    return await _play_samples(port, x, src_rate, phrase_id, "yandex-file", "file")


@app.post("/api/speaker/tone")
async def api_speaker_tone(body: SpeakerToneBody) -> dict:
    """Сгенерировать синус и проиграть его спикером платы."""
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта")
    params = await _audio_params(port)
    if not params.get("ok"):
        return params
    rate = int(params["rate"])
    sec = max(0.1, min(float(body.sec), 10.0))
    freq = max(20.0, min(float(body.freq), rate / 2.0 - 1.0))
    amp = max(0.0, min(float(body.amp), 1.0))
    import numpy as np
    n = int(rate * sec)
    t = np.arange(n, dtype=np.float64) / rate
    x = (amp * 32767.0 * np.sin(2.0 * np.pi * freq * t)).astype("<i2")
    x = _apply_playback_volume(x)
    async with SPEAKER_LOCK:
        await _send_audio(port, x.tobytes(), rate)
    return {"ok": True, "rate": rate, "freq": freq, "sec": sec,
            "samples": n}


@app.post("/api/speaker/stop")
async def api_speaker_stop() -> dict:
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта")
    # 0x0A — немедленный AUDIO_STOP (новые прошивки). Дополнительно 0x09
    # AUDIO_END: старые STM32-прошивки не знают 0x0A, но по END доигрывают
    # кольцо за ~64 мс и останавливаются.
    frames = _audio_frame(bytes([0x0A])) + _audio_frame(bytes([0x09]))
    r = await sup("POST", "/api/uart/write",
                  {"port": port, "baud": BAUD, "hex": frames.hex()},
                  timeout=30)
    return {"ok": r.get("ok", False), "detail": r.get("detail")}


@app.post("/api/mic/record")
async def api_mic_record(body: MicRecBody) -> dict:
    """Записать звук и сохранить WAV.

    Пишем через ПОТОК (`CMD:micstream`): плата отдаёт готовые половины
    DMA-буфера строками "M"+hex, время не рвётся. Прежний путь `CMD:micrec`
    делал снимки одного и того же буфера с наложением и давал артефакты:
    в записи голоса было всего 457 уникальных значений на 68 000 отсчётов,
    полношкальные перескоки и 4 % нулей.
    """
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта")
    ms = max(200, min(int(body.ms), 60000))
    gain = max(0, min(int(body.gain), 6))

    # ВАЖНО: все три команды — ОДНОЙ записью и БЕЗ ожидания ответов.
    # Иначе каждая команда ждёт ответ через буфер CDC (~2 с), а `micrun`
    # к тому же ждал слово «такт», которого в ответе «приём уже идёт» нет —
    # запись стартовала через 6–10 секунд после нажатия кнопки.
    await sup("POST", "/api/uart/write",
              {"port": port, "baud": BAUD,
               "text": f"CMD:micrun\nCMD:micgain {gain}\nCMD:micstream 1\n"},
              timeout=20)

    need = int(MIC_FS * ms / 1000.0)
    samples: list[int] = []
    pend = ""
    mark = await _uart_mark(port)
    t_first = 0.0          # окно считаем от первого кадра, а не от нажатия
    deadline = time.time() + ms / 1000.0 + 12.0
    try:
        while time.time() < deadline and len(samples) < need:
            r = await sup("POST", "/api/uart/pull",
                          {"port": port, "baud": BAUD, "from": mark}, timeout=30)
            mark = r.get("to", mark)
            chunk = pend + (r.get("text") or "").replace("\r", "")
            *lines, pend = chunk.split("\n")
            for ln in lines:
                ln = ln.strip()
                # строго "M" + hex: иначе строка "MSG: ..." тоже начинается
                # с M и роняет разбор (проверено — запись обрывалась).
                m = _MIC_LINE.match(ln)
                if not m:
                    continue
                hx = m.group(1)
                for i in range(0, len(hx), 4):
                    v = int(hx[i:i + 4], 16)
                    samples.append(v - 0x10000 if v & 0x8000 else v)
            # собираем ровно need отсчётов: обрывать по часам нельзя, данные
            # приходят с задержкой, и 30 с давали 29.56 с
            await asyncio.sleep(0.005)
    finally:
        await mic_send(port, "CMD:micstream 0", "поток", timeout=3.0)

    samples = samples[:need]
    if len(samples) < 64:
        return {"ok": False, "detail": "не удалось получить отсчёты",
                "samples": len(samples)}

    # WAV + статистика. Суффикс платы не даёт двум STM32 перезаписать
    # файл друг друга при одновременной записи в общую папку.
    MIC_DIR.mkdir(parents=True, exist_ok=True)
    tag = await _record_board_tag()
    name = time.strftime(f"mic_%Y%m%d_%H%M%S_{tag}.wav")
    path = MIC_DIR / name
    import wave
    import struct
    raw = b"".join(struct.pack("<h", max(-32768, min(32767, v))) for v in samples)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(MIC_FS)
        w.writeframes(raw)

    stats = _wav_stats(samples)
    return {"ok": True, "file": name, "samples": len(samples),
            "sec": round(len(samples) / MIC_FS, 2), "fs": MIC_FS,
            "gain": gain, **stats}


def _wav_stats(samples: list[int]) -> dict:
    n = len(samples)
    if n == 0:
        return {}
    mean = sum(samples) / n
    ac = [v - mean for v in samples]
    peak = max(abs(v) for v in ac) or 1
    rms = (sum(v * v for v in ac) / n) ** 0.5
    clipped = sum(1 for v in samples if abs(v) >= 32760)
    import math
    return {
        "peak": int(peak),
        "dbfs": round(20 * math.log10(peak / 32768), 1),
        "rms": int(rms),
        "offset": int(mean),
        "clipped_pct": round(100 * clipped / n, 1),
    }


# ---------------------------------------------------------------------------
# Ассистент: поток с платы → Vosk → текст в GUI
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Текстовый чат DeepSeek (без микрофона и TTS)
# --------------------------------------------------------------------------- #
_llm: DeepSeekChat | None = None


class LlmChatBody(BaseModel):
    text: str


class LlmPromptBody(BaseModel):
    key: str


async def _get_llm() -> DeepSeekChat:
    global _llm
    if _llm is None:
        _llm = DeepSeekChat()
    return _llm


@app.get("/api/llm/state")
async def api_llm_state() -> dict:
    a = await _get_llm()
    return a.state()


@app.post("/api/llm/chat")
async def api_llm_chat(body: LlmChatBody) -> dict:
    a = await _get_llm()
    try:
        return await a.chat(body.text)
    except LLMError as e:
        raise HTTPException(502, str(e))


@app.post("/api/llm/prompt")
async def api_llm_prompt(body: LlmPromptBody) -> dict:
    a = await _get_llm()
    try:
        a.set_prompt(body.key)
        a.save_settings()
    except LLMError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, **a.state()}


@app.post("/api/llm/clear")
async def api_llm_clear() -> dict:
    a = await _get_llm()
    a.clear()
    return {"ok": True}


class AsrBackendBody(BaseModel):
    backend: str = "local"


class AsstBody(BaseModel):
    gain: int = 5
    cmds: bool = False   # голосовые команды плате по умолчанию выключены
    screen: int = 2      # 0 — не трогать, 1 — визуализация, 2 — текст (по умолчанию)
    clipboard: bool = False   # копировать распознанное в буфер обмена ПК
    phrases: list[str] | None = None   # грамматика: распознавать только эти фразы
    model: str | None = None           # имя каталога модели в data/models
    record: bool = False               # писать в WAV то, что идёт в Vosk
    llm_mode: bool | None = None       # свободная речь → LLM → TTS
    tts_engine: str | None = None      # piper | yandex
    mic_on_marker: str | None = None   # строка на дисплей при включении микрофона


_asst = None
_VOICE_TEST_PROC = None
_VOICE_TEST_DIR: Path | None = None
_VOICE_TEST_STARTED = 0.0
VOICE_TESTS_DIR = PROJ / "data" / "voice_tests"


def _voice_test_state() -> dict:
    global _VOICE_TEST_PROC, _VOICE_TEST_DIR
    proc = _VOICE_TEST_PROC
    running = bool(proc is not None and proc.poll() is None)
    out_dir = _VOICE_TEST_DIR
    if out_dir is None and VOICE_TESTS_DIR.is_dir():
        dirs = sorted((d for d in VOICE_TESTS_DIR.iterdir() if d.is_dir()),
                      key=lambda d: d.stat().st_mtime, reverse=True)
        out_dir = dirs[0] if dirs else None
    report = (out_dir / "report.md") if out_dir else None
    log = (out_dir / "run.log") if out_dir else None
    return {
        "ok": True, "running": running,
        "dir": str(out_dir) if out_dir else "",
        "report": str(report) if report and report.is_file() else "",
        "log": str(log) if log and log.is_file() else "",
        "started_at": _VOICE_TEST_STARTED,
    }


@app.get("/api/assistant/voice_test/state")
async def api_voice_test_state() -> dict:
    return _voice_test_state()


@app.post("/api/assistant/voice_test/start")
async def api_voice_test_start() -> dict:
    global _VOICE_TEST_PROC, _VOICE_TEST_DIR, _VOICE_TEST_STARTED
    if _VOICE_TEST_PROC is not None and _VOICE_TEST_PROC.poll() is None:
        return {"ok": False, "detail": "тест уже идёт",
                **{k: v for k, v in _voice_test_state().items() if k != "ok"}}
    out = VOICE_TESTS_DIR / time.strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    log = out / "run.log"
    cmd = [sys.executable, str(PROJ / "tools" / "voice_llm_test.py"),
           "--config", str(PROJ / "tools" / "voice_llm_test.yaml"),
           "--out", str(out)]
    try:
        with log.open("ab") as f:
            proc = subprocess.Popen(cmd, cwd=str(PROJ), stdout=f,
                                    stderr=subprocess.STDOUT,
                                    start_new_session=True)
    except Exception as e:                           # noqa: BLE001
        raise HTTPException(500, f"не запустить тест: {e}")
    _VOICE_TEST_PROC = proc
    _VOICE_TEST_DIR = out
    _VOICE_TEST_STARTED = time.time()
    return {"ok": True, "dir": str(out), "report": "",
            "running": True, "log": str(log)}


@app.post("/api/assistant/voice_test/stop")
async def api_voice_test_stop() -> dict:
    """Остановить фоновый тест голосов (вместе с дочерними paplay/curl)."""
    proc = _VOICE_TEST_PROC
    if proc is None or proc.poll() is not None:
        return {"ok": False, "detail": "тест не идёт", **_voice_test_state()}
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except ProcessLookupError:
        pass
    except Exception as e:                           # noqa: BLE001
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        await asyncio.to_thread(proc.wait, 4)
    except Exception:                                # noqa: BLE001
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            pass
        try:
            await asyncio.to_thread(proc.wait, 2)
        except Exception:
            pass
    return {"ok": True, "stopped": True, **_voice_test_state()}


async def _assistant_llm_chat(text: str) -> dict:
    a = await _get_llm()
    return await a.chat(text, action="voice_chat")


async def _assistant_llm_speak(text: str, engine: str, assistant=None) -> dict:
    port = await pick_port()
    if not port:
        raise RuntimeError("нет порта для озвучки")
    if engine not in ("piper", "yandex", "silero"):
        engine = "piper"
    x, src_rate = await asyncio.to_thread(synthesize, engine, text)
    if assistant is not None:
        assistant.llm_tts_audio_started_at = time.time()
    async with SPEAKER_LOCK:
        return await _play_samples(port, x, src_rate, "llm", engine, "llm")


async def _assistant_phrase_wav(phrase_id: str, assistant=None) -> dict:
    """Проиграть сохранённую фразу-подтверждение (не синтез TTS)."""
    p = _greeting_phrase_path(phrase_id)
    if not p:
        raise RuntimeError(f"нет сохранённой фразы {phrase_id}")
    port = await pick_port()
    if not port:
        raise RuntimeError("нет порта для озвучки")
    x, rate = await asyncio.to_thread(_load_wav, p)
    async with SPEAKER_LOCK:
        return await _play_samples(port, x, rate, phrase_id, "phrase", "confirmation")


async def _sync_assistant_port() -> None:
    """Если плата перечислилась на другой ACM, перепривязать ассистента.

    Иначе Assistant продолжает опрашивать старый /dev/ttyACM*; в интерфейсе
    порт новый, а M-строки не читаются (blocks=0, KeyError 'to').
    """
    global _asst
    if _asst is None:
        return
    try:
        cur = await pick_port()
    except Exception:                                # noqa: BLE001
        return
    if not cur or _asst._port == cur:
        return
    was_running = _asst.running
    try:
        if was_running:
            await _asst.stop(close_screen=False)
    except Exception:                                # noqa: BLE001
        pass
    _asst._port = cur
    _asst._port_changed = True
    _asst._mic_marker_pending = False
    _asst._queue_mic_marker()
    if was_running:
        try:
            await _asst.start(gain=_asst.gain, cmds=_asst.cmds_on,
                              screen=_asst.screen, clipboard=_asst.clipboard,
                              model=_asst.model_name,
                              llm_mode=_asst.llm_mode,
                              tts_engine=_asst.tts_engine,
                              asr_backend=_asst.asr_backend)
        except Exception as e:                       # noqa: BLE001
            _asst.error = f"порт изменён на {cur}, перезапуск не удался: {e}"


async def _get_assistant():
    """Создать ассистента при первом обращении (модель грузится лениво)."""
    global _asst
    if _asst is None:
        from assistant import Assistant
        port = await pick_port()
        if not port:
            raise HTTPException(409, "нет порта")
        _asst = Assistant(sup, port, BAUD, ASSISTANT_MODEL)
        _asst.native_micmarker = (BOARD in ("esp32", "stm32"))
        _asst.llm_chat = _assistant_llm_chat
        _asst.speak = _assistant_llm_speak
        _asst.speak_phrase = _assistant_phrase_wav
    return _asst


@app.post("/api/assistant/start")
async def api_assistant_start(body: AsstBody) -> dict:
    await _sync_assistant_port()
    a = await _get_assistant()
    return await a.start(gain=body.gain, cmds=body.cmds, screen=body.screen,
                         clipboard=body.clipboard, llm_mode=body.llm_mode,
                         tts_engine=body.tts_engine)


@app.post("/api/assistant/stop")
async def api_assistant_stop() -> dict:
    a = await _get_assistant()
    # «Стоп» в GUI — вернуть плату в меню; программные остановки экран не трогают
    return await a.stop(close_screen=True)


class LiveBody(BaseModel):
    gain: int = 5
    sink: str = "dsh_mic"


_live = None


async def _get_live():
    global _live
    if _live is None:
        from assistant import LiveSink
        port = await pick_port()
        if not port:
            raise HTTPException(409, "нет порта")
        _live = LiveSink(sup, port, BAUD)
    return _live


@app.post("/api/mic/live/start")
async def api_live_start(body: LiveBody) -> dict:
    a = await _get_live()
    a.sink = body.sink or "dsh_mic"
    return await a.start(gain=body.gain)


@app.post("/api/mic/live/stop")
async def api_live_stop() -> dict:
    a = await _get_live()
    return await a.stop()


@app.get("/api/mic/live/state")
async def api_live_state() -> dict:
    a = await _get_live()
    return {"ok": True, **a.state()}


@app.post("/api/assistant/settings")
async def api_assistant_settings(body: AsstBody) -> dict:
    """Сохранить настройки ассистента без запуска.

    Нужно, чтобы автозапуск с платы (сторож) брал усиление, экран и
    «копировать в буфер» из того, что выставлено в интерфейсе.
    """
    a = await _get_assistant()
    a.gain = max(0, min(int(body.gain), 6))
    a.cmds_on = bool(body.cmds)
    a.screen = int(body.screen)
    if body.llm_mode is not None:
        a.llm_mode = bool(body.llm_mode)
    if body.tts_engine is not None:
        eng = str(body.tts_engine).strip().lower()
        if eng not in ("piper", "yandex", "silero"):
            raise HTTPException(400, "tts_engine: piper, yandex или silero")
        a.tts_engine = eng
    if body.mic_on_marker is not None:
        a.mic_on_marker = (str(body.mic_on_marker)
                           .replace("\r", " ").replace("\n", " ")[:32])
    if body.record:
        a.record_path = str(OUT_DIR / "asr_self.wav")
    elif body.record is False and getattr(body, "record", None) is not None:
        a.record_path = ""
    if body.model:
        r = await a.set_model(body.model)
        if not r.get("ok"):
            raise HTTPException(400, r.get("detail") or "нет модели")
    if body.phrases is not None:
        a.phrases_grammar = [str(p) for p in body.phrases if str(p).strip()]
    _asr_save(a)
    a.clipboard = bool(body.clipboard)
    return {"ok": True, **{k: a.state()[k] for k in (
        "gain", "cmds_on", "screen", "clipboard", "llm_mode", "tts_engine",
        "mic_on_marker")}}


@app.post("/api/assistant/backend")
async def api_assistant_backend(body: AsrBackendBody) -> dict:
    """Переключить распознавание: local (Vosk на ПК) или ops (192.168.31.53)."""
    backend = (body.backend or "").strip().lower()
    if backend not in ("local", "ops"):
        raise HTTPException(400, "backend: local или ops")
    a = await _get_assistant()
    if a.running and backend != a.asr_backend:
        await a.stop(close_screen=False)
    a.asr_backend = backend
    _asr_save(a)
    return {"ok": True, **a.state()}


@app.get("/api/assistant/state")
async def api_assistant_state() -> dict:
    await _sync_assistant_port()
    a = await _get_assistant()
    st = a.state()
    st["watch_error"] = _asr_watch_err
    return {"ok": True, **st}


def _ring_state(a) -> dict:
    try:
        return a.ring_state()
    except Exception:                                  # noqa: BLE001
        return {"ring_sec": 0, "ring_duration": 0, "ring_total": 0,
                "ring_started_at": 0}


@app.get("/api/assistant/ring")
async def api_assistant_ring() -> dict:
    a = await _get_assistant()
    return {"ok": True, **_ring_state(a)}


@app.get("/api/assistant/ring.wav")
async def api_assistant_ring_wav():
    a = await _get_assistant()
    return Response(content=a.ring_wav(), media_type="audio/wav",
                    headers={"Cache-Control": "no-store"})


@app.post("/api/assistant/ring/reset")
async def api_assistant_ring_reset() -> dict:
    a = await _get_assistant()
    # Обновление страницы не должно стирать остановленную для анализа запись.
    if a._ring_recording:
        a._ring_clear()
    return {"ok": True, **_ring_state(a)}


NANOVNA_SERIAL = "002E001A3535511836323431"


async def _record_board_tag() -> str:
    """Суффикс имени записи: stm_NanoVna / stm_Maket / esp."""
    if BOARD != "stm32":
        return "esp"
    if (os.environ.get("STM32_WEBUI_INSTANCE") or "").strip().lower() == "old":
        return "stm_NanoVna"
    try:
        dev = await pick_port()
        b = await sup("GET", "/api/boards", timeout=10)
        for item in b.get("ports", []):
            if item.get("device") == dev:
                serial = str(item.get("usb_serial") or "")
                if serial == NANOVNA_SERIAL:
                    return "stm_NanoVna"
                break
    except Exception:
        pass
    return "stm_Maket"


@app.get("/api/assistant/ring/saved")
async def api_assistant_ring_saved() -> dict:
    """Путь к папке сохранённых вручную записей и список файлов."""
    RING_SAVE_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted((p for p in RING_SAVE_DIR.glob("*.wav") if p.is_file()),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    texts = sorted((p for p in RING_SAVE_DIR.glob("*.jsonl") if p.is_file()),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    return {"ok": True, "dir": str(RING_SAVE_DIR.resolve()),
            "files": [p.name for p in files[:100]], "count": len(files),
            "text_files": [p.name for p in texts[:100]],
            "text_count": len(texts)}


@app.post("/api/assistant/ring/save")
async def api_assistant_ring_save() -> dict:
    """Скопировать текущий циклический буфер в WAV с датой/временем в имени."""
    a = await _get_assistant()
    st = _ring_state(a)
    if float(st.get("ring_duration") or 0) <= 0.01:
        raise HTTPException(409, "буфер записи пуст")
    RING_SAVE_DIR.mkdir(parents=True, exist_ok=True)
    # В имени сразу видно плату: ..._stm_NanoVna.wav / ..._stm_Maket.wav
    # / ..._esp.wav (+ .jsonl). stm сохраняем, добавляя имя конкретной платы.
    tag = await _record_board_tag()
    base = time.strftime(f"asr_ring_%Y%m%d_%H%M%S_{tag}")
    path = RING_SAVE_DIR / f"{base}.wav"
    n = 2
    while path.exists():
        path = RING_SAVE_DIR / f"{base}_{n}.wav"
        n += 1
    was_recording = bool(a._ring_recording)
    export = a.ring_export(clear=was_recording)
    data = export["wav"]
    path.write_bytes(data)
    # Текстовый лог с тем же базовым именем, что и WAV: таймкоды относительно
    # первого сэмпла файла. JSONL удобен для последующего обучения/скриптов.
    text_path = path.with_suffix(".jsonl")
    text_path.write_text(export["jsonl"], encoding="utf-8")
    return {"ok": True, "file": str(path), "name": path.name,
            "text_file": str(text_path), "text_name": text_path.name,
            "bytes": len(data), "duration": st.get("ring_duration"),
            "phrases": len(export["phrases"]),
            "cleared": was_recording,
            "ring_recording": a._ring_recording,
            "ring_duration": _ring_state(a).get("ring_duration")}


@app.post("/api/assistant/ring/record/stop")
async def api_assistant_ring_record_stop() -> dict:
    a = await _get_assistant()
    a._ring_recording = False
    return {"ok": True, **_ring_state(a)}


@app.post("/api/assistant/ring/record/start")
async def api_assistant_ring_record_start() -> dict:
    a = await _get_assistant()
    # После остановки продолжение — это новая запись с нуля; старый
    # остановленный буфер считаем уже сохранённым/разобранным.
    a._ring_clear()
    return {"ok": True, **_ring_state(a)}


@app.post("/api/assistant/ring/play")
async def api_assistant_ring_play() -> dict:
    a = await _get_assistant()
    st = _ring_state(a)
    if float(st.get("ring_duration") or 0) <= 0.01:
        raise HTTPException(409, "буфер записи пуст")
    RING_DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    path = RING_DEBUG_DIR / "ring_debug.wav"
    path.write_bytes(a.ring_wav())
    return await _ring_player.play(path.name, restart=True)


@app.get("/api/assistant/ring/player")
async def api_assistant_ring_player() -> dict:
    return _ring_player.state()


@app.post("/api/assistant/ring/pause")
async def api_assistant_ring_pause() -> dict:
    return _ring_player.pause()


@app.post("/api/assistant/ring/resume")
async def api_assistant_ring_resume() -> dict:
    return _ring_player.resume()


@app.post("/api/assistant/ring/stop")
async def api_assistant_ring_stop() -> dict:
    return await _ring_player.stop()


@app.post("/api/assistant/ring/seek")
async def api_assistant_ring_seek(body: AudioSeekBody) -> dict:
    return _ring_player.seek(body.position)


ECHO_LOCK = asyncio.Lock()


class EchoBody(BaseModel):
    ms: int = 3000


@app.post("/api/assistant/echo")
async def api_assistant_echo(body: EchoBody | None = None) -> dict:
    """Записать ms с микрофона ESP32, проиграть запись через динамик ESP32
    и вернуть ассистента в рабочее состояние."""
    ms = max(500, min(int((body.ms if body else 3000)), 15000))
    async with ECHO_LOCK:
        a = await _get_assistant()
        was_running = bool(a.running)
        cfg = {
            "gain": a.gain, "cmds": a.cmds_on, "screen": a.screen,
            "clipboard": a.clipboard, "phrases": a.phrases_grammar or None,
            "model": a.model_name, "asr_backend": a.asr_backend,
            "llm_mode": a.llm_mode, "tts_engine": a.tts_engine,
        }
        if was_running:
            await a.stop(close_screen=False)
        try:
            rec = await api_mic_record(MicRecBody(ms=ms, gain=cfg["gain"]))
            if not rec.get("ok"):
                return {"ok": False, "detail": rec.get("detail") or "запись не удалась",
                        "record": rec}
            port = await pick_port()
            if not port:
                return {"ok": False, "detail": "нет порта", "record": rec}
            path = MIC_DIR / str(rec["file"])
            x, rate = await asyncio.to_thread(_load_wav, path)
            async with SPEAKER_LOCK:
                play = await _play_samples(port, x, rate, str(rec["file"]),
                                           "echo", "recorded")
            return {"ok": True, "record": rec, "play": play,
                    "assistant_restarted": was_running}
        except HTTPException:
            raise
        except Exception as e:                       # noqa: BLE001
            return {"ok": False, "detail": f"echo: {e}"}
        finally:
            if was_running:
                try:
                    await a.start(gain=cfg["gain"], cmds=cfg["cmds"],
                                  screen=cfg["screen"], clipboard=cfg["clipboard"],
                                  phrases=cfg["phrases"], model=cfg["model"],
                                  asr_backend=cfg["asr_backend"],
                                  llm_mode=cfg["llm_mode"],
                                  tts_engine=cfg["tts_engine"])
                except Exception as e:               # noqa: BLE001
                    print(f"[echo] не удалось вернуть ассистента: {e}")


@app.get("/api/assistant/models")
async def api_assistant_models() -> dict:
    """Доступные модели Vosk в data/models (каталоги с am/conf/graph)."""
    root = MODELS_DIR
    out = []
    if root.is_dir():
        for d in sorted(root.iterdir()):
            if d.is_dir() and (d / "am").is_dir():
                size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
                out.append({"name": d.name, "mb": round(size / 1048576)})
    a = await _get_assistant()
    return {"ok": True, "models": out, "current": a.model_name}


class AsstGainBody(BaseModel):
    gain: int


def _window_settings() -> dict:
    """Настройки окна: default-файл, поверх — сохранённый пользователем."""
    out = {
        "auto_assistant_on_open": True,
        "greet_on_llm_start": True,
        "greeting_phrase": "hello",
    }
    for path in (WINDOW_DEFAULTS, WINDOW_CFG):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                continue
            if "auto_assistant_on_open" in d:
                out["auto_assistant_on_open"] = bool(d["auto_assistant_on_open"])
            if "greet_on_llm_start" in d:
                out["greet_on_llm_start"] = bool(d["greet_on_llm_start"])
            if "greeting_phrase" in d and str(d["greeting_phrase"]).strip():
                out["greeting_phrase"] = str(d["greeting_phrase"]).strip()
        except Exception:                              # noqa: BLE001
            continue
    return out


def _window_settings_save(cfg: dict) -> None:
    cur = _window_settings()
    cur["auto_assistant_on_open"] = bool(cfg.get("auto_assistant_on_open",
                                                  cur["auto_assistant_on_open"]))
    if "greet_on_llm_start" in cfg:
        cur["greet_on_llm_start"] = bool(cfg["greet_on_llm_start"])
    if "greeting_phrase" in cfg and str(cfg["greeting_phrase"]).strip():
        cur["greeting_phrase"] = str(cfg["greeting_phrase"]).strip()
    WINDOW_CFG.parent.mkdir(parents=True, exist_ok=True)
    WINDOW_CFG.write_text(json.dumps(cur, ensure_ascii=False, indent=1),
                          encoding="utf-8")


def _asr_load() -> dict:
    """Прочитать сохранённые настройки ассистента (усиление и т.п.)."""
    try:
        return json.loads(ASR_CFG.read_text(encoding="utf-8"))
    except Exception:                                  # noqa: BLE001
        return {}


def _asr_save(a) -> None:
    """Сохранить настройки, чтобы они переживали перезапуск сервера."""
    try:
        ASR_CFG.parent.mkdir(parents=True, exist_ok=True)
        ASR_CFG.write_text(json.dumps({
            "gain": a.gain, "cmds": a.cmds_on, "screen": a.screen,
            "clipboard": a.clipboard, "model": a.model_name,
            "asr_backend": a.asr_backend,
            "llm_mode": a.llm_mode, "tts_engine": a.tts_engine,
            "record_ring_sec": a.record_ring_sec,
            "mic_on_marker": a.mic_on_marker,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:                                  # noqa: BLE001
        pass


async def _find_board() -> str | None:
    """Найти именно свою плату (BOARD) в /api/boards супервизора."""
    try:
        b = await sup("GET", "/api/boards", timeout=12)
    except Exception:                                  # noqa: BLE001
        return None
    # Окно, закреплённое за портом (STM32_PORT / /api/port), не имеет права
    # «найти» первую попавшуюся плату и перехватить её. Иначе обновление
    # второго окна сбрасывает его на ACM0 (макет ES8311).
    if _port_override:
        for p in b.get("ports", []):
            if p.get("device") == _port_override and p.get("board") == BOARD:
                return str(_port_override)
        return None              # плата окна временно отсутствует — не перехватываем
    for p in b.get("ports", []):
        if p.get("board") == BOARD and p.get("device"):
            return str(p["device"])
    return None


_GREETING_TASK: asyncio.Task | None = None


def _greeting_phrase_path(phrase: str) -> Path | None:
    """Найти сохранённый файл приветствия: id из phrases.json или имя файла."""
    phrase = str(phrase or "").strip()
    if not phrase:
        return None
    for item in _read_phrases():
        if str(item.get("id") or "") == phrase:
            p = PHRASES_DIR / Path(str(item.get("file") or "")).name
            if p.is_file():
                return p
    for base in (PHRASES_DIR, AUDIO_DIR):
        p = base / Path(phrase).name
        if p.is_file():
            return p
    return None


async def _greet_llm(a) -> None:
    """Проиграть сохранённую фразу приветствия при старте ассистента с LLM."""
    cfg = _window_settings()
    if not cfg.get("greet_on_llm_start", True):
        return
    phrase = str(cfg.get("greeting_phrase") or "hello")
    p = _greeting_phrase_path(phrase)
    if not p or not a or not a.running or not a.llm_mode:
        if not p:
            print(f"[greet] сохранённая фраза не найдена: {phrase}")
        return
    try:
        a.pause()
        port = await pick_port()
        if not port:
            return
        x, rate = await asyncio.to_thread(_load_wav, p)
        async with SPEAKER_LOCK:
            await _play_samples(port, x, rate, phrase, "file", "greeting")
    except Exception as e:                           # noqa: BLE001
        print(f"[greet] не удалось проиграть приветствие: {e}")
    finally:
        if a.running:
            a.resume()
            # Приветствие/TTS не должны оставлять плату без приёма:
            # resume() возобновляет только Vosk, микрофон перевзводим явно.
            await a.rearm_mic()


def _schedule_greeting(a) -> None:
    global _GREETING_TASK
    if _GREETING_TASK is not None and not _GREETING_TASK.done():
        return
    if not _window_settings().get("greet_on_llm_start", True):
        return
    _GREETING_TASK = asyncio.create_task(_greet_llm(a))


async def _auto_start_assistant(greet: bool = False) -> dict:
    """Автозапуск ассистента+LLM при открытии окна (если разрешён флагом).

    greet=True — приветствие проигрывает браузерное открытие окна;
    серверный старт в фоне приветствие не проигрывает, чтобы оно не
    прозвучало до появления окна.
    """
    cfg = _window_settings()
    if not cfg.get("auto_assistant_on_open", True):
        return {"ok": True, "started": False, "detail": "флаг автозапуска выключен"}
    dev = await _find_board()
    if not dev:
        return {"ok": True, "started": False, "detail": f"{BOARD_LABEL} не найдена"}
    global _port_override, _port_disabled, _ASR_IGNORE_UNTIL
    _port_override = dev
    _port_disabled = False
    _ASR_IGNORE_UNTIL = time.time() + 6.0
    await _sync_assistant_port()
    a = await _get_assistant()
    if a.running:
        if not a.llm_mode:
            a.llm_mode = True
            _asr_save(a)
        # Плата могла перезагрузиться в главное меню, а host-объект остался
        # running=true. Поэтому CMD:asr отправляем ВСЕГДА, а не только когда
        # у нас изменился screen: иначе приветствие звучит, а плата стоит в меню.
        # Заодно заново включаем приём: после перезагрузки платы поток сброшен.
        a.screen = 2
        try:
            await sup("POST", "/api/uart/write",
                      {"port": dev, "baud": BAUD,
                       "text": "CMD:micstop\nCMD:asr\n"
                               f"CMD:micrun\nCMD:micgain {a.gain}\n"
                               "CMD:micstream 1\n"}, timeout=20)
        except Exception:                            # noqa: BLE001
            pass
        if greet:
            _schedule_greeting(a)
        return {"ok": True, "started": False, "already": True, "device": dev,
                **a.state()}
    a.llm_mode = True
    r = await a.start(gain=a.gain, cmds=a.cmds_on, screen=2,
                      clipboard=a.clipboard,
                      phrases=a.phrases_grammar or None,
                      model=a.model_name, asr_backend=a.asr_backend,
                      llm_mode=True, tts_engine=a.tts_engine)
    if r.get("ok"):
        _asr_save(a)
        if greet:
            _schedule_greeting(a)
    return {"ok": bool(r.get("ok")), "started": bool(r.get("ok")),
            "already": False, "device": dev,
            "detail": r.get("detail", ""), **a.state()}


_AUTO_WINDOW_TRIED = False


async def _auto_window_wake() -> None:
    """Один раз при старте webui поднять ассистента, если разрешено флагом.

    До 30 с ждём появления ESP32: после включения платы окно уже может быть
    открыто, а браузерный обработчик не обязан открываться заново.
    """
    global _AUTO_WINDOW_TRIED
    if _AUTO_WINDOW_TRIED:
        return
    if not _window_settings().get("auto_assistant_on_open", True):
        _AUTO_WINDOW_TRIED = True
        return
    for _ in range(30):
        if not _window_settings().get("auto_assistant_on_open", True):
            _AUTO_WINDOW_TRIED = True
            return
        if await _find_board():
            await _auto_start_assistant(greet=False)
            _AUTO_WINDOW_TRIED = True
            return
        await asyncio.sleep(1.0)
    _AUTO_WINDOW_TRIED = True


class WindowSettingsBody(BaseModel):
    auto_assistant_on_open: bool | None = None
    greet_on_llm_start: bool | None = None
    greeting_phrase: str | None = None


@app.get("/api/window/settings")
async def api_window_settings() -> dict:
    return {"ok": True, **_window_settings(), "path": str(WINDOW_CFG),
            "default_path": str(WINDOW_DEFAULTS)}


@app.post("/api/window/settings")
async def api_window_settings_save(body: WindowSettingsBody) -> dict:
    cfg = _window_settings()
    if body.auto_assistant_on_open is not None:
        cfg["auto_assistant_on_open"] = bool(body.auto_assistant_on_open)
    if body.greet_on_llm_start is not None:
        cfg["greet_on_llm_start"] = bool(body.greet_on_llm_start)
    if body.greeting_phrase is not None:
        cfg["greeting_phrase"] = body.greeting_phrase
    _window_settings_save(cfg)
    return {"ok": True, **_window_settings(), "path": str(WINDOW_CFG)}


class AutoStartBody(BaseModel):
    greet: bool = True


@app.post("/api/window/auto-start")
async def api_window_auto_start(body: AutoStartBody | None = None) -> dict:
    return await _auto_start_assistant(greet=bool(body.greet if body else True))


# --------------------------------------------------------------------------- #
# ES8311: PGA, ADC_SCALE, регистры, цифровое усиление
# --------------------------------------------------------------------------- #
def _es_require_stm() -> None:
    if BOARD != "stm32":
        raise HTTPException(409, "ES8311-команды доступны только для STM32")


async def _es_regs_now(port: str) -> dict:
    text = await _es_cmd(port, "CMD:esregs", timeout=5.0)
    data = _es_parse_json(text)
    if not data:
        raise HTTPException(502, "плата не ответила ES8311:regs (старая прошивка?)")
    return data


@app.get("/api/es/regs")
async def api_es_regs() -> dict:
    _es_require_stm()
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта STM32")
    data = await _es_regs_now(port)
    a = await _get_assistant()
    return {"ok": True, **data, "digital_gain": a.gain}


@app.post("/api/es/pga")
async def api_es_pga(body: EsPgaBody) -> dict:
    _es_require_stm()
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта STM32")
    if body.pga < 0 or body.pga > 10:
        raise HTTPException(400, "PGA: 0..10 (0..30 дБ)")
    text = await _es_cmd(port, f"CMD:espga {body.pga}")
    if '"ready":1' not in text:
        raise HTTPException(502, "плата не ответила на ES8311 PGA")
    return {"ok": True, "pga": body.pga, **( _es_parse_json(text) or {})}


@app.post("/api/es/adc")
async def api_es_adc(body: EsAdcBody) -> dict:
    _es_require_stm()
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта STM32")
    if body.adc < 0 or body.adc > 7:
        raise HTTPException(400, "ADC_SCALE: 0..7 (0..42 дБ)")
    text = await _es_cmd(port, f"CMD:esadc {body.adc}")
    if '"ready":1' not in text:
        raise HTTPException(502, "плата не ответила на ES8311 ADC")
    return {"ok": True, "adc": body.adc, **( _es_parse_json(text) or {})}


@app.get("/api/es/reg")
async def api_es_read_reg(reg: int) -> dict:
    _es_require_stm()
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта STM32")
    if not (0 <= reg <= 0xFF):
        raise HTTPException(400, "регистр: 0..0xFF")
    text = await _es_cmd(port, f"CMD:esreg 0x{reg:02X}", needle="ES8311:REG", timeout=4.0)
    m = re.search(r"ES8311:REG\s+0x([0-9A-Fa-f]{2})=0x([0-9A-Fa-f]{2})", text)
    if not m:
        raise HTTPException(502, "плата не ответила на чтение регистра")
    return {"ok": True, "reg": int(m.group(1), 16), "value": int(m.group(2), 16)}


@app.post("/api/es/reg")
async def api_es_reg(body: EsRegBody) -> dict:
    _es_require_stm()
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта STM32")
    if not (0 <= body.reg <= 0xFF and 0 <= body.value <= 0xFF):
        raise HTTPException(400, "регистр/значение: 0..0xFF")
    text = await _es_cmd(port, f"CMD:esreg 0x{body.reg:02X} 0x{body.value:02X}",
                         needle="ES8311:REG", timeout=4.0)
    if "ES8311:REG" not in text:
        raise HTTPException(502, "плата не ответила на запись регистра")
    return {"ok": True, "reg": body.reg, "value": body.value}


@app.post("/api/es/save")
async def api_es_save() -> dict:
    """Сохранить текущие PGA/ADC/усиление/громкость/0x44 в flash STM32."""
    _es_require_stm()
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта STM32")
    a = await _get_assistant()
    gain = max(0, min(int(a.gain), 6))
    try:
        regs = await _es_regs_now(port)
    except HTTPException as e:
        raise HTTPException(502, "не удалось прочитать ES8311: " + str(e.detail))
    pga = max(0, min(int(regs.get("pga", 0)), 10))
    adc = max(0, min(int(regs.get("adc", 0)), 7))
    chan = 0x18
    try:
        text = await _es_cmd(port, "CMD:esreg 0x44", needle="ES8311:REG", timeout=4.0)
        m = re.search(r"ES8311:REG\s+0x44=0x([0-9A-Fa-f]{2})", text)
        if m:
            chan = int(m.group(1), 16)
    except HTTPException:
        pass
    try:
        params = await _audio_params(port)
        vol = int(params.get("volume", 10))
    except HTTPException as e:
        raise HTTPException(502, "не удалось прочитать громкость: " + str(e.detail))
    cmd = f"CMD:audiosave {vol} {gain} {pga} {adc} {chan}"
    reply = await mic_send(port, cmd, "[AUDIO]", timeout=15.0)
    saved = "saved=1" in reply
    return {"ok": True, "saved": saved, "vol": vol, "gain": gain,
            "pga": pga, "adc": adc, "chan": chan, "detail": reply[-300:]}


@app.post("/api/es/gain")
async def api_es_gain(body: EsGainBody) -> dict:
    _es_require_stm()
    a = await _get_assistant()
    g = max(0, min(int(body.gain), 6))
    a.gain = g
    _asr_save(a)
    port = await pick_port()
    applied = False
    if port:
        r = await sup("POST", "/api/uart/write",
                      {"port": port, "baud": BAUD,
                       "text": f"CMD:micgain {g}\n"}, timeout=10)
        applied = bool(r.get("ok"))
    return {"ok": True, "gain": g, "applied": applied}


@app.post("/api/es/tone")
async def api_es_tone(body: EsToneBody) -> dict:
    _es_require_stm()
    port = await pick_port()
    if not port:
        raise HTTPException(409, "нет порта STM32")
    if body.on is True:
        freq = max(50, min(int(body.freq), 7000))
        vol = body.vol if body.vol is not None else 2
        text = (f"CMD:tone on {freq} {max(0, min(int(vol), 100))}\n"
                f"CMD:tonevol {max(0, min(int(vol), 100))}\n")
    elif body.on is False:
        text = "CMD:tone off\n"
    elif body.vol is not None:
        text = f"CMD:tonevol {max(0, min(int(body.vol), 100))}\n"
    else:
        raise HTTPException(400, "нужно on=true/false или vol")
    r = await sup("POST", "/api/uart/write",
                  {"port": port, "baud": BAUD, "text": text}, timeout=10)
    return {"ok": bool(r.get("ok")), "sent": text.strip()}


@app.get("/api/assistant/volume")
async def api_assistant_volume() -> dict:
    if BOARD == "stm32":
        try:
            return {"ok": True, "percent": await _stm32_audio_volume_get(),
                    "source": "stm32-master"}
        except HTTPException as e:
            return {"ok": False, "detail": str(e.detail)}
    return {"ok": True, "percent": int(round(_playback_volume * 100))}


@app.post("/api/assistant/volume")
async def api_assistant_volume_set(body: PlaybackVolumeBody) -> dict:
    pct = max(0, min(100, int(body.percent)))
    if BOARD == "stm32":
        return await _stm32_audio_volume_set(pct, save=bool(body.save))
    global _playback_volume
    _playback_volume = pct / 100.0
    try:
        PLAYBACK_VOLUME_CFG.parent.mkdir(parents=True, exist_ok=True)
        PLAYBACK_VOLUME_CFG.write_text(
            json.dumps({"percent": pct}, ensure_ascii=False, indent=1),
            encoding="utf-8")
    except Exception:
        pass
    return {"ok": True, "percent": pct}


@app.post("/api/assistant/gain")
async def api_assistant_gain(body: AsstGainBody) -> dict:
    """Усиление — единственный источник правды: настройка + сразу плате.

    Раньше значение сохранялось и применялось только при старте распознавания,
    поэтому «x32» в GUI могло не совпадать с тем, что реально стоит на плате.
    """
    a = await _get_assistant()
    g = max(0, min(int(body.gain), 6))
    a.gain = g
    _asr_save(a)
    sent = None
    if a.running:
        port = await pick_port()
        if port:
            r = await sup("POST", "/api/uart/write",
                          {"port": port, "baud": BAUD, "text": f"CMD:micgain {g}\n"},
                          timeout=10)
            sent = bool(r.get("ok"))
    return {"ok": True, "gain": g, "applied": sent}


@app.post("/api/assistant/pause")
async def api_assistant_pause() -> dict:
    a = await _get_assistant()
    return a.pause()


@app.post("/api/assistant/resume")
async def api_assistant_resume() -> dict:
    await _sync_assistant_port()
    a = await _get_assistant()
    r = a.resume()
    await a.rearm_mic()
    return r


@app.post("/api/assistant/clear")
async def api_assistant_clear() -> dict:
    a = await _get_assistant()
    a.phrases.clear()
    a.partial = ""
    return {"ok": True}


# ---------------------------------------------------------------------------
# Сторож экрана «Ассистент» на плате
#
# Плата при входе в режим присылает в лог «[ASR] on», при выходе — «[ASR] off».
# Сервер сам поднимает поток и распознавание: браузер для этого не нужен.
# ---------------------------------------------------------------------------
_asr_mark = None
_asr_watch_err = ""
_asr_tail = ""      # хвост прошлого опроса: строки рвутся между порциями
# После нашей команды CMD:asr в логе ещё может лежать старый [ASR] off
# (плата была в меню). Не даём этому маркеру остановить только что поднятый
# ассистент; окно игнорирования ставится в _auto_start_assistant.
_ASR_IGNORE_UNTIL = 0.0


async def _asr_watch() -> None:
    global _asr_mark, _asr_tail
    while True:
        try:
            port = await pick_port()
            if port is None:
                _asr_mark = None
                await asyncio.sleep(2.0)
                continue
            if _asr_mark is None:
                # При старте смотрим последние строки: плата могла уже быть
                # на экране «Ассистент» (метка пришла раньше, чем мы встали).
                r0 = await sup("POST", "/api/uart/pull",
                               {"port": port, "baud": BAUD,
                                "from": 10 ** 9}, timeout=20)
                end = r0.get("to") or 0
                back = max(0, end - 8192)
                recent = await sup("POST", "/api/uart/pull",
                                   {"port": port, "baud": BAUD,
                                    "from": back}, timeout=20)
                _asr_mark = end
                text = recent.get("text") or ""
                if "[ASR] on" in text and "[ASR] off" not in text[text.rfind("[ASR] on"):]:
                    a = await _get_assistant()
                    if not a.running:
                        await a.start(gain=a.gain, cmds=a.cmds_on, screen=2,
                                       clipboard=a.clipboard,
                                       phrases=a.phrases_grammar or None,
                                       model=a.model_name)
            else:
                r = await sup("POST", "/api/uart/pull",
                              {"port": port, "baud": BAUD,
                               "from": _asr_mark}, timeout=20)
                # Строка может разрезаться между опросами («…\r\nM» + «SG: …»),
                # поэтому ищем маркер в хвосте прошлой порции плюс нынешней.
                text = _asr_tail + (r.get("text") or "")
                _asr_tail = text[-64:]
                _asr_mark = r.get("to", _asr_mark)
                if "[ASR] on" in text and time.time() >= _ASR_IGNORE_UNTIL:
                    a = await _get_assistant()
                    if time.time() < getattr(a, "redraw_until", 0.0):
                        pass
                    elif not a.running:
                        # screen=2: плата уже на экране «Ассистент», и фразы
                        # должны идти в его окно (с screen=0 окно оставалось пустым)
                        await a.start(gain=a.gain, cmds=a.cmds_on, screen=2,
                                       clipboard=a.clipboard,
                                       phrases=a.phrases_grammar or None,
                                       model=a.model_name)
                    elif time.time() - getattr(a, "started_at", 0) > 10.0:
                        # Плата перезагрузилась — её приём сброшен, а мы всё
                        # ещё «работаем» и ждём впустую. Перезапускаем начисто.
                        # НО: если ассистента запустили только что (< 10 с), это
                        # эхо нашей же команды [ASR] on — перезапуск съедал
                        # первые секунды речи (счётчики откатывались на нуль).
                        a.screen = 2
                        await a.stop()
                        await a.start(gain=a.gain, cmds=a.cmds_on, screen=2,
                                       clipboard=a.clipboard,
                                       phrases=a.phrases_grammar or None,
                                       model=a.model_name)
                if "[ASR] off" in text and time.time() >= _ASR_IGNORE_UNTIL:
                    a = await _get_assistant()
                    if a.running:
                        await a.stop()
        except Exception as e:                 # noqa: BLE001
            # не глотаем молча: последняя ошибка видна в состоянии ассистента
            global _asr_watch_err
            _asr_watch_err = f"{type(e).__name__}: {e}"
        await asyncio.sleep(1.0)


async def _apply_saved_settings() -> None:
    """Применить сохранённые настройки ассистента при старте сервера."""
    cfg = _asr_load()
    a = await _get_assistant()
    if "gain" in cfg:
        a.gain = max(0, min(int(cfg["gain"]), 6))
    a.asr_backend = "ops" if cfg.get("asr_backend") == "ops" else "local"
    a.cmds_on = bool(cfg.get("cmds", a.cmds_on))
    a.screen = int(cfg.get("screen", a.screen))
    a.clipboard = bool(cfg.get("clipboard", a.clipboard))
    a.llm_mode = bool(cfg.get("llm_mode", a.llm_mode))
    if str(cfg.get("tts_engine") or "") in ("piper", "yandex", "silero"):
        a.tts_engine = str(cfg["tts_engine"])
    if "mic_on_marker" in cfg:
        a.mic_on_marker = str(cfg.get("mic_on_marker") or "")[:32]
    if "record_ring_sec" in cfg:
        try:
            a.record_ring_sec = max(0.0, min(float(cfg["record_ring_sec"]), 600.0))
        except Exception:                              # noqa: BLE001
            pass
    if cfg.get("model"):
        await a.set_model(str(cfg["model"]))
    print(f"[asr] настройки: усиление x{1 << a.gain}, модель {a.model_name}, "
          f"ASR {'ops' if a.asr_backend == 'ops' else 'local'}, "
          f"экран {a.screen}, команды {'вкл' if a.cmds_on else 'выкл'}")


async def _preload_model() -> None:
    """Загрузить модель заранее, как в BPI: тогда первое нажатие «Слушать» не
    ждёт 1-40 с. Смена модели в GUI сбрасывает кеш, и следующий старт снова
    грузит её (это ожидаемо)."""
    try:
        a = await _get_assistant()
        if a.asr_backend == "ops":
            print("[asr] предзагрузка локальной модели не нужна: ASR на ops")
            return
        await asyncio.to_thread(a._load_model)
        print(f"[asr] модель предзагружена: {a.model_name}")
    except Exception as e:                             # noqa: BLE001
        print(f"[asr] предзагрузка не удалась: {e}")


@app.on_event("startup")
async def _start_watchers() -> None:
    asyncio.create_task(_asr_watch())
    await _apply_saved_settings()
    asyncio.create_task(_preload_model())
    asyncio.create_task(_auto_window_wake())


@app.get("/api/mic/files")
async def api_mic_files() -> dict:
    out = []
    if MIC_DIR.is_dir():
        for p in sorted(MIC_DIR.glob("*.wav"), reverse=True)[:50]:
            out.append({"name": p.name, "size": p.stat().st_size,
                        "mtime": int(p.stat().st_mtime)})
    return {"ok": True, "dir": str(MIC_DIR.resolve()), "files": out}


@app.get("/api/mic/file/{name}")
async def api_mic_file(name: str) -> FileResponse:
    safe = Path(name).name
    p = MIC_DIR / safe
    if not p.is_file() or p.suffix != ".wav":
        raise HTTPException(404, "нет такого файла")
    return FileResponse(str(p), media_type="audio/wav", filename=safe)


@app.get("/api/mic/spectrum/{name}")
async def api_mic_spectrum(name: str) -> dict:
    """Разбор записанного WAV: основная частота и гармоники (без numpy)."""
    import math
    import struct
    safe = Path(name).name
    p = MIC_DIR / safe
    if not p.is_file():
        raise HTTPException(404, "нет такого файла")
    data = p.read_bytes()
    # пропускаем 44-байтовый заголовок WAV
    body = data[44:]
    vals = list(struct.unpack("<%dh" % (len(body) // 2), body[:len(body) // 2 * 2]))
    if len(vals) < 256:
        return {"ok": False, "detail": "слишком короткая запись"}
    n = min(len(vals), 8192)
    segment = vals[:n]
    mean = sum(segment) / n
    ac = [v - mean for v in segment]

    # грубый поиск основной частоты: автокорреляция по диапазону 80..4000 Гц
    best_f, best_v = 0.0, 0.0
    lo = max(2, int(MIC_FS / 4000))
    hi = min(n // 2, int(MIC_FS / 80))
    norm = sum(v * v for v in ac) or 1
    for lag in range(lo, hi):
        acc = 0
        for i in range(0, n - lag):
            acc += ac[i] * ac[i + lag]
        v = acc / norm
        if v > best_v:
            best_v, best_f = v, MIC_FS / lag
    return {"ok": True, "file": safe, "freq": round(best_f, 1),
            "confidence": round(best_v, 3), "samples": n}


@app.get("/api/readme", response_class=HTMLResponse)
async def api_readme() -> HTMLResponse:
    """README проекта, отрендеренный в HTML (mdview без зависимостей)."""
    import mdview
    md = (FW_DIR / "README.md").read_text(encoding="utf-8", errors="replace")
    return HTMLResponse(mdview.render(md))


# справочник команд: то, что реально понимает handle_cmd() в uart_chat.c
COMMANDS: list[tuple[str, str]] = [
    ("menu", "меню режимов"),
    ("clock", "экран часов"),
    ("cube", "вращающийся 3D-куб"),
    ("colors", "эталонные цветные полосы"),
    ("keyboard", "клавиатура (латиница/кириллица)"),
    ("text", "большое текстовое окно (экран хоста)"),
    ("calib", "подменю калибровки тача (заглушка)"),
    ("calibrun", "экран калибровки тача (заглушка)"),
    ("caltest", "экран проверки тача (заглушка)"),
    ("tap X Y", "эмуляция касания (нажать и отпустить)"),
    ("down X Y", "нажать и держать"),
    ("up", "отпустить"),
    ("dot on|off", "показывать маркер эмуляции касания"),
    ("time HH:MM[:SS]", "установить время"),
    ("date DD.MM.YYYY", "установить дату"),
    ("imgbegin W H", "начать приём картинки (W×H, до 320×240)"),
    ("imghex <hex>", "пиксели RGB565 кусками"),
    ("imgend", "завершить приём картинки"),
    ("fillcolor RRGGBB", "залить экран цветом RGB565"),
    ("audio", "экран визуализации звука"),
    ("audioparams", "текущие rate/notch аудиотракта"),
    ("audiorate 16000|24000", "частота I2S на лету"),
    ("audionotch 0|1", "notch 8 кГц на лету (только 24 кГц)"),
    ("audioviz N", "вариант 0 осц, 1 спектр, 2 зеркальный, 3 оба, 4 без"),
    ("audioperiod N", "период кадров визуализации, мс"),
    ("audiotime", "статистика кадров визуализации"),
    ("audiovol 0..100", "громкость спикера"),
    ("sine 1000 2000", "синус 1 кГц 2 с, генерация на плате"),
    ("asr", "экран ассистента"),
    ("micrun", "включить приём с микрофона"),
    ("micstop", "выключить приём"),
    ("micgain N", "усиление 0..6 (x1..x64)"),
    ("micseq", "счётчики приёма и усиление"),
    ("mic", "один замер уровня (пик, dBFS, rms, размах)"),
    ("micstream 0|1", "поток звука на хост (строки M+hex)"),
]

BINARY_OPS: list[tuple[str, str]] = [
    ("0x01 PING", "проверка связи, ответ — кадр с 0x81"),
    ("0x02 IMG_BEGIN", "u16 w, u16 h — начать картинку"),
    ("0x03 IMG_DATA", "сырые RGB565 little-endian"),
    ("0x04 IMG_END", "картинка целиком"),
    ("0x05 TEXT", "utf-8 текст в окно хоста"),
    ("0x06 CMD", "utf-8 команда без префикса CMD:"),
    ("0x07 AUDIO_BEGIN", "u32 rate, u16 channels, u16 bits — начало PCM"),
    ("0x08 AUDIO_DATA", "PCM s16le mono (кадры до ~1 КБ)"),
    ("0x09 AUDIO_END", "конец фразы"),
    ("0x0A AUDIO_STOP", "остановить воспроизведение"),
]


@app.get("/api/commands")
async def api_commands() -> dict:
    return {"ok": True, "text": COMMANDS, "binary": BINARY_OPS}


@app.get("/api/config")
async def api_config() -> dict:
    return {"ok": True, "values": read_config(),
            "editable": {k: {"label": v[0], "kind": v[1], "options": v[2]}
                         for k, v in CFG_EDITABLE.items()}}


@app.post("/api/config")
async def api_config_set(body: CfgBody) -> dict:
    write_config(body.name, body.value)
    return {"ok": True, "values": read_config()}


@app.post("/api/build")
async def api_build() -> dict:
    return await sup("POST", "/api/build", {"board": BOARD}, timeout=600)


@app.post("/api/flash")
async def api_flash() -> dict:
    return await sup("POST", "/api/flash",
                     {"build": True, "verify": True, "reset": True,
                      "board": BOARD}, timeout=600)


@app.post("/api/reset")
async def api_reset() -> dict:
    path = "/api/stlink/reset" if BOARD == "stm32" else "/api/esp/reset"
    r = await sup("POST", path, {}, timeout=30)
    # после сброса плата переподключается — дадим ей время
    time.sleep(1.5)
    return r


# --------------------------------------------------------------------------- #
# камера
# --------------------------------------------------------------------------- #
@app.post("/api/snapshot")
async def api_snapshot() -> dict:
    r = await sup("POST", "/api/camera/grab", {"frames": 8}, timeout=60)
    if not r.get("ok"):
        return r
    return {"ok": True, "name": Path(r["path"]).name, "bytes": r.get("bytes")}


def main() -> None:
    ap = argparse.ArgumentParser(description="веб-интерфейс платы")
    ap.add_argument("--port", type=int, default=8078)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--reload", action="store_true")
    a = ap.parse_args()
    uvicorn.run("app:app" if a.reload else app, host=a.host, port=a.port,
                reload=a.reload, log_level="info")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Окно визуализации звука с шины I2S через логический анализатор.

Анализатор Saleae Logic16 подключён к шине I2S STM32 (D4=BCLK, D5=WS,
D8=INMP441 SD, D9=ES8311 DI). Сервис:
  1. просит супервизор (:8095) снять короткий захват -- POST /api/logic/capture_saleae;
  2. сам разбирает sigrok-файл .sr (zip + metadata, без внешних декодеров);
  3. декодирует I2S (BCLK/WS/SD -> 16-битные отсчёты, авто-выбор слота/канала/сдвига);
  4. отдаёт осциллограмму, спектр, метрики и WAV для прослушивания.

Запуск:
    .venv/bin/python 03_gui-i2s_audio/app.py          # http://127.0.0.1:8096
    I2S_AUDIO_PORT=8096 ./03_gui-i2s_audio/scripts/1_start_app.sh

API: /api/status, /api/latest, /api/history, /api/config, /api/auto,
     POST /api/capture {file?}, /api/audio/<name>.wav, /api/console,
     POST /api/shutdown.  Конфиг: config.yaml (линии анализатора -> signals).
"""
from __future__ import annotations

import argparse
import configparser
import json
import math
import os
import re
import threading
import time
import wave
import zipfile
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib import request as urlrequest

import numpy as np
import uvicorn
import yaml
from fastapi import Body, FastAPI, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CONFIG_FILE = Path(os.environ.get("I2S_AUDIO_CONFIG") or (HERE / "config.yaml"))
DATA_DIR = HERE / "data"
AUDIO_DIR = DATA_DIR / "audio"
LOG_DIR = HERE / "logs"
VERSION = "1.0.0"
PORT_DEFAULT = int(os.environ.get("I2S_AUDIO_PORT", "8096"))
SUP_URL_ENV = os.environ.get("SUP_URL") or ""

DEFAULT_CFG = {
    "supervisor": {"url": "http://127.0.0.1:8095"},
    "analyzer": {
        "samplerate": 8000000,
        "duration_s": 0.1,
        "signals": {"bclk": 4, "ws": 5, "sd": 8, "sd_tx": 9},
        "input": "sd",
        "ws_left_level": 0,
        "channel": "auto",
        "offset": "auto",
    },
    "audio": {"gain": 1.0, "remove_dc": True},
    "ui": {"auto": False, "poll_ms": 700, "live_gap_ms": 80, "history": 30},
    "logs": {"keep": 30},
}

CONFIG_HEADER = """# Настройки окна визуализации I2S (03_gui-i2s_audio/app.py).
# Линии анализатора: signals.* — номера каналов Saleae (D4 -> 4).
#   bclk   — такт I2S (PB3)
#   ws     — выбор канала L/R (PA15)
#   sd     — данные микрофона INMP441 (PB4)
#   sd_tx  — данные на кодек ES8311 (PB5), можно null
# input: sd | sd_tx — какую линию данных декодировать.
# channel: auto | left | right, offset: auto | 0..3.
# Файл сохраняется из интерфейса; комментарии в теле не сохраняются.
#
"""

CFG: dict = {}
CONSOLE: deque = deque(maxlen=300)
CHAN_RE = re.compile(r"^[A-Za-z0-9_.-]+\.wav$")


# --------------------------------------------------------------------------- #
# конфиг
# --------------------------------------------------------------------------- #
def _deep_merge(base: dict, over: dict | None) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def config_load() -> None:
    global CFG
    data = {}
    try:
        if CONFIG_FILE.is_file():
            data = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8")) or {}
    except Exception as e:  # noqa: BLE001
        console_add(f"config.yaml не прочитан: {e}", "warn")
        data = {}
    CFG = _deep_merge(DEFAULT_CFG, data if isinstance(data, dict) else {})


def config_save() -> None:
    try:
        body = yaml.safe_dump(CFG, allow_unicode=True, sort_keys=False)
        CONFIG_FILE.write_text(CONFIG_HEADER + body, encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        console_add(f"config.yaml не сохранён: {e}", "warn")


def console_add(text: str, level: str = "info") -> None:
    try:
        CONSOLE.append({
            "iso": datetime.now().isoformat(timespec="seconds"),
            "level": level,
            "text": str(text)[-800:],
        })
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# состояние
# --------------------------------------------------------------------------- #
config_load()


class State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        # RLock: run_capture держит его и внутри зовёт capture_via_supervisor
        self.capture_lock = threading.RLock()
        self.latest: dict | None = None
        self.history: deque = deque(maxlen=50)
        self.last_error: str | None = None
        self.auto = bool((CFG.get("ui") or {}).get("auto"))
        # живой захват = тот же фоновый цикл, но без ограничения по времени:
        # идёт, пока S.auto=True (кнопка «Стоп» / POST /api/live/stop).
        self.live_since = 0.0
        self.live_chunks = 0
        # запись живой сессии: чанки складываются в один PCM, по «Стоп» -> WAV
        self.session: dict | None = None
        self.stop = threading.Event()
        self.count = 0
        self.busy = False
        self.started = time.time()
        self.presence_cache: tuple[float, dict] = (0.0, {})

    def summary(self) -> dict:
        return {
            "count": self.count,
            "busy": self.busy,
            "auto": self.auto,
            "live": self.auto,
            "live_since": self.live_since,
            "live_chunks": self.live_chunks,
            "last_error": self.last_error,
            "has_latest": self.latest is not None,
        }


S = State()


# --------------------------------------------------------------------------- #
# запись живой сессии: чанки -> один PCM -> WAV + обзор для навигации
# --------------------------------------------------------------------------- #
def session_start() -> None:
    with S.lock:
        if S.session and S.session.get("active"):
            return
        sid = datetime.now().strftime("session_%Y%m%d_%H%M%S_%f")[:-3]
        S.session = {
            "id": sid,
            "active": True,
            "started": time.time(),
            "stopped": 0.0,
            "rate_hz": 0.0,
            "pcm_path": str(AUDIO_DIR / (sid + ".pcm")),
            "wav": None,
            "wav_url": None,
            "wav_bytes": 0,
            "samples": 0,
            "chunks": 0,
            "gaps": [],
            "last_cap_end": 0.0,
            "input": "",
            "signals": {},
            "data_line": 0,
            "capture_rate_hz": 0.0,
            "bits_per_frame": 0,
            "slot_bits": 0,
            "offset": None,
            "channel": "",
            "channel_used": "",
        }
    console_add("живой захват: запись сессии начата")


def session_append(pcm_bytes: bytes, result: dict, cap_end: float | None = None) -> None:
    """Дописать PCM-чанк в текущую запись (пока сессия активна)."""
    if not pcm_bytes:
        return
    try:
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    with S.lock:
        s = S.session
        if not s or not s.get("active"):
            return
        rate = float(result.get("rate_hz") or 0.0)
        if rate and not s.get("rate_hz"):
            s["rate_hz"] = rate
        elif rate and s.get("rate_hz") and abs(rate - s["rate_hz"]) / s["rate_hz"] > 0.005:
            if not s.get("rate_warned"):
                s["rate_warned"] = True
                console_add(f"запись: частота сменилась {s['rate_hz']:.1f} -> {rate:.1f} Гц", "warn")
        if not s.get("chunks"):
            for k in ("input", "signals", "data_line", "capture_rate_hz",
                      "bits_per_frame", "slot_bits", "offset", "channel",
                      "channel_used"):
                if k in result:
                    s[k] = result[k]
        # реальный разрыв между концом прошлого захвата и началом этого аудио:
        # cap_end - duration нового чанка = оценка начала его записи в wall-clock
        cap_end = float(cap_end) if cap_end else time.time()
        dur = float(result.get("duration_s") or 0.0)
        prev_end = float(s.get("last_cap_end") or 0.0)
        if prev_end > 0 and dur > 0:
            gap = cap_end - dur - prev_end
            if gap > 0.01:
                rate_for_pos = float(s.get("rate_hz") or rate or 0.0)
                at_s = (int(s.get("samples") or 0) / rate_for_pos) if rate_for_pos else 0.0
                s.setdefault("gaps", []).append({
                    "at_s": round(at_s, 4),
                    "gap_s": round(gap, 4),
                })
        s["last_cap_end"] = cap_end
        s["chunks"] = int(s.get("chunks") or 0) + 1
        s["samples"] = int(s.get("samples") or 0) + len(pcm_bytes) // 2
        s["last_id"] = result.get("id")
        s["last_ts"] = result.get("ts")
        pcm_path = Path(s["pcm_path"])
        try:
            with pcm_path.open("ab") as f:
                f.write(pcm_bytes)
        except Exception as e:  # noqa: BLE001
            console_add(f"запись: ошибка записи PCM: {e}", "error")
            return


def _read_session_samples(s: dict) -> np.ndarray:
    wav_name = s.get("wav")
    if wav_name:
        p = AUDIO_DIR / str(wav_name)
        if p.is_file():
            try:
                with wave.open(str(p), "rb") as w:
                    raw = w.readframes(w.getnframes())
                return np.frombuffer(raw, dtype="<i2").astype(np.int16)
            except Exception:
                pass
    pcm = Path(str(s.get("pcm_path") or ""))
    if pcm.is_file():
        try:
            raw = pcm.read_bytes()
            raw = raw[:len(raw) // 2 * 2]
            return np.frombuffer(raw, dtype="<i2").astype(np.int16)
        except Exception:
            pass
    return np.array([], dtype=np.int16)


def _prune_sessions(keep: int = 10) -> None:
    try:
        files = sorted(AUDIO_DIR.glob("session_*.wav"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[keep:]:
            old.unlink(missing_ok=True)
            old.with_suffix(".json").unlink(missing_ok=True)
    except Exception:
        pass


def session_finish() -> None:
    """Завершить запись: PCM -> session_*.wav, обновить метаданные."""
    with S.lock:
        s = S.session
        if not s or not s.get("active"):
            return
        s["active"] = False
        s["stopped"] = time.time()
        pcm_path = Path(str(s.get("pcm_path") or ""))
        rate = float(s.get("rate_hz") or 0.0)
        samples = int(s.get("samples") or 0)
    if samples <= 0 or rate <= 0 or not pcm_path.is_file():
        try:
            pcm_path.unlink(missing_ok=True)
        except Exception:
            pass
        with S.lock:
            if S.session is s and not s.get("wav"):
                S.session = None
        console_add("живой захват: запись пуста", "warn")
        return
    wav_name = str(s["id"]) + ".wav"
    wav_path = AUDIO_DIR / wav_name
    try:
        raw = pcm_path.read_bytes()
        raw = raw[:len(raw) // 2 * 2]
        pcm = np.frombuffer(raw, dtype="<i2")
        with wave.open(str(wav_path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(round(rate)))
            w.writeframes(pcm.tobytes())
        pcm_path.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        console_add(f"запись: WAV не создан: {e}", "error")
        with S.lock:
            if S.session is s:
                s["active"] = True
        return
    duration = samples / rate
    with S.lock:
        s["wav"] = wav_name
        s["wav_url"] = f"/api/audio/{wav_name}"
        s["wav_bytes"] = wav_path.stat().st_size
        s["duration_s"] = duration
    # sidecar-метаданные: последняя запись открывается и после перезапуска сервиса
    try:
        meta = {k: v for k, v in s.items() if k not in ("pcm_path", "rate_warned")}
        meta["active"] = False
        (AUDIO_DIR / (str(s["id"]) + ".json")).write_text(
            json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
    _prune_sessions()
    console_add(
        f"живой захват: запись {duration:.1f} с, {samples} отсч., "
        f"{s.get('chunks')} кадров, {wav_name}")


def session_summary() -> dict:
    with S.lock:
        s = S.session
        if not s:
            return {"has": False, "active": False}
        rate = float(s.get("rate_hz") or 0.0)
        samples = int(s.get("samples") or 0)
        return {
            "has": bool(samples),
            "active": bool(s.get("active")),
            "samples": samples,
            "chunks": int(s.get("chunks") or 0),
            "duration_s": round(samples / rate, 2) if rate else 0.0,
            "wav": s.get("wav"),
            "wav_url": s.get("wav_url"),
        }


def _restore_last_session() -> None:
    """После перезапуска сервиса подхватить последний session_*.wav с диска."""
    with S.lock:
        if S.session is not None:
            return
    try:
        files = sorted(AUDIO_DIR.glob("session_*.wav"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            return
        p = files[0]
        meta: dict = {}
        mp = p.with_suffix(".json")
        if mp.is_file():
            try:
                meta = json.loads(mp.read_text(encoding="utf-8")) or {}
            except Exception:
                meta = {}
        with wave.open(str(p), "rb") as w:
            frames = w.getnframes()
            rate = float(w.getframerate())
        s = {
            "id": p.stem,
            "active": False,
            "started": meta.get("started", p.stat().st_mtime),
            "stopped": meta.get("stopped", p.stat().st_mtime),
            "rate_hz": rate,
            "pcm_path": "",
            "wav": p.name,
            "wav_url": f"/api/audio/{p.name}",
            "wav_bytes": p.stat().st_size,
            "samples": frames,
            "chunks": 0,
            "gaps": [],
            "last_cap_end": 0.0,
            "input": "",
            "signals": {},
            "data_line": 0,
            "capture_rate_hz": 0.0,
            "bits_per_frame": 0,
            "slot_bits": 0,
            "offset": None,
            "channel": "",
            "channel_used": "",
        }
        if isinstance(meta, dict):
            s.update({k: v for k, v in meta.items() if k not in ("pcm_path",)})
        s.update({"id": p.stem, "active": False, "rate_hz": rate, "wav": p.name,
                  "wav_url": f"/api/audio/{p.name}",
                  "wav_bytes": p.stat().st_size, "samples": frames})
        if rate > 0:
            s["duration_s"] = frames / rate
        with S.lock:
            if S.session is None:
                S.session = s
    except Exception:
        pass


def session_public(max_points: int = 300000) -> dict:
    """Обзор последней записи для графика/навигации."""
    with S.lock:
        s = dict(S.session) if S.session else None
    if not s or int(s.get("samples") or 0) <= 0:
        return {"ok": False, "detail": "нет записи"}
    samples = _read_session_samples(s)
    rate = float(s.get("rate_hz") or 0.0)
    if samples.size == 0 or rate <= 0:
        return {"ok": False, "detail": "запись пуста"}
    total = int(samples.size)
    if total > max_points:
        idx = np.linspace(0, total - 1, max_points).round().astype(int)
        wave_arr = samples[idx]
        downsampled = True
    else:
        wave_arr = samples
        downsampled = False
    x = samples.astype(np.float64)
    dc = float(x.mean())
    centered = x - dc
    rms = float(centered.std()) if centered.size else 0.0
    peak = int(np.abs(centered).max()) if centered.size else 0
    clip_pct = float((np.abs(x) >= 32767).mean() * 100.0) if x.size else 0.0
    wf = wave_arr.astype(np.float64)
    spec = _spectrum(wf - wf.mean(), rate)
    duration = total / rate
    gaps = [g for g in (s.get("gaps") or []) if isinstance(g, dict)]
    gap_total = sum(max(0.0, float(g.get("gap_s") or 0.0)) for g in gaps)
    return {"ok": True, "session": {
        "id": s.get("id"),
        "source": "запись",
        "active": bool(s.get("active")),
        "started": s.get("started"),
        "stopped": s.get("stopped"),
        "duration_s": round(duration, 6),
        "frames": total,
        "samples": total,
        "rate_hz": round(rate, 2),
        "chunks": int(s.get("chunks") or 0),
        "gaps": gaps,
        "gap_count": len(gaps),
        "gap_total_s": round(gap_total, 4),
        "wall_s": round(duration + gap_total, 4),
        "wave": [int(v) for v in wave_arr],
        "downsampled": downsampled,
        "spectrum": spec,
        "rms": round(rms, 2),
        "peak": peak,
        "dc": round(dc, 2),
        "clipping_pct": round(clip_pct, 3),
        "peak_hz": spec.get("peak_hz", 0.0),
        "wav": s.get("wav"),
        "wav_url": s.get("wav_url"),
        "wav_bytes": s.get("wav_bytes"),
        "input": s.get("input"),
        "signals": s.get("signals"),
        "data_line": s.get("data_line"),
        "capture_rate_hz": s.get("capture_rate_hz"),
        "bits_per_frame": s.get("bits_per_frame"),
        "slot_bits": s.get("slot_bits"),
        "offset": s.get("offset"),
        "channel": s.get("channel"),
        "channel_used": s.get("channel_used"),
        "last_ts": s.get("last_ts"),
    }}


def set_live(enabled: bool) -> bool:
    """Включить/выключить живой захват (без сохранения в config.yaml)."""
    enabled = bool(enabled)
    was = S.auto
    if enabled:
        if not was or not S.live_since:
            S.auto = True
            S.live_since = time.time()
            S.live_chunks = 0
            session_start()
    else:
        S.auto = False
        active = False
        with S.lock:
            active = bool(S.session and S.session.get("active"))
        if active:
            # даём текущему захвату доиграть, чтобы он попал в запись
            deadline = time.time() + 3.0
            while S.busy and time.time() < deadline:
                time.sleep(0.05)
            session_finish()
        S.live_since = 0.0
        S.live_chunks = 0
    return S.auto


set_live(S.auto)


# --------------------------------------------------------------------------- #
# супервизор
# --------------------------------------------------------------------------- #
def sup_url() -> str:
    return (SUP_URL_ENV or (CFG.get("supervisor") or {}).get("url")
            or "http://127.0.0.1:8095").rstrip("/")


def _http_json(url: str, method: str = "GET", payload: dict | None = None,
               timeout: float = 3.0) -> dict:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urlrequest.Request(url, data=data, headers=headers, method=method)
    with urlrequest.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def supervisor_presence() -> dict:
    now = time.time()
    ts, val = S.presence_cache
    if val and now - ts < 5.0:
        return val
    try:
        val = _http_json(sup_url() + "/api/logic/presence", timeout=1.5)
        if not isinstance(val, dict):
            val = {"ok": False, "present": False, "detail": "неожиданный ответ"}
    except Exception as e:  # noqa: BLE001
        val = {"ok": False, "present": False, "devices": [],
               "detail": f"супервизор {sup_url()} недоступен: {e}"}
    S.presence_cache = (now, val)
    return val


def _chan_num(v) -> int | None:
    if v is None:
        return None
    s = str(v).strip().upper()
    if s in ("", "NONE", "NULL", "-"):
        return None
    if s.startswith("D"):
        s = s[1:]
    n = int(s)
    if not 0 <= n <= 63:
        raise ValueError(f"канал анализатора вне диапазона: {v!r}")
    return n


def signal_channels(cfg: dict | None = None) -> list[int]:
    sig = ((cfg or CFG).get("analyzer") or {}).get("signals") or {}
    out: list[int] = []
    a = (cfg or CFG).get("analyzer") or {}
    keys = ["bclk", "ws"]
    inp = str(a.get("input") or "sd")
    keys.append("sd_tx" if inp == "sd_tx" else "sd")
    # остальные линии (вторая SD) тоже снимаем, если заданы
    keys.extend(k for k in ("sd", "sd_tx") if k not in keys)
    for k in keys:
        try:
            n = _chan_num(sig.get(k))
        except Exception:  # noqa: BLE001
            continue
        if n is not None and n not in out:
            out.append(n)
    return out


def capture_via_supervisor() -> dict:
    a = CFG.get("analyzer") or {}
    rate = int(a.get("samplerate") or 8_000_000)
    dur = max(0.01, min(float(a.get("duration_s") or 0.1), 1.0))
    samples = int(round(rate * dur))
    channels = signal_channels()
    if len(channels) < 3:
        return {"ok": False,
                "detail": "в config.yaml задано меньше трёх линий (bclk/ws/sd)"}
    body = {"rate": rate, "samples": samples,
            "channels": ",".join(str(c) for c in channels)}
    try:
        with S.capture_lock:
            d = _http_json(sup_url() + "/api/logic/capture_saleae", "POST", body,
                           timeout=max(30.0, dur + 30.0))
    except Exception as e:  # noqa: BLE001
        return {"ok": False,
                "detail": f"супервизор {sup_url()} недоступен: {e}",
                "hint": "запустите ./1_supervisor_start.sh в терминале пользователя"}
    if not isinstance(d, dict) or not d.get("ok"):
        return {"ok": False,
                "detail": (d or {}).get("detail") if isinstance(d, dict) else "ошибка захвата",
                "hint": "проверьте анализатор: /api/logic/presence, /api/logic/status"}
    return {"ok": True, "file": d.get("file"), "channels": channels,
            "rate": rate, "samples": samples, "detail": d.get("detail", "")}


# --------------------------------------------------------------------------- #
# разбор .sr (srzip sigrok) и декодер I2S
# --------------------------------------------------------------------------- #
def _parse_samplerate(text: str) -> float:
    s = str(text or "").strip().lower().replace(" ", "")
    m = re.fullmatch(r"([0-9]*\.?[0-9]+)([kmg]?)hz?", s)
    if not m:
        m2 = re.fullmatch(r"([0-9]*\.?[0-9]+)([kmg]?)", s)
        if not m2:
            return 0.0
        m = m2
    val = float(m.group(1))
    mult = {"": 1.0, "k": 1e3, "m": 1e6, "g": 1e9}[m.group(2)]
    return val * mult


def load_sr(path: Path) -> dict:
    """Прочитать sigrok .sr (zip): metadata + сэмплы -> биты по каналам."""
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        if "metadata" not in names:
            raise ValueError("в .sr нет metadata (это не srzip sigrok?)")
        meta_text = zf.read("metadata").decode("utf-8", "replace")
        cp = configparser.ConfigParser()
        cp.read_string(meta_text)
        dev: dict = {}
        for sec in cp.sections():
            if sec.lower().startswith("device"):
                dev = dict(cp[sec])
                break
        if not dev:
            raise ValueError("в metadata нет секции [device N]")
        capturefile = dev.get("capturefile")
        if not capturefile:
            raise ValueError("в metadata нет capturefile")
        unitsize = int(dev.get("unitsize") or 1)
        if unitsize not in (1, 2, 4):
            raise ValueError(f"неподдерживаемый unitsize={unitsize}")
        parts = [n for n in names
                 if re.fullmatch(re.escape(capturefile) + r"-\d+", n)]
        parts.sort(key=lambda n: int(n.rsplit("-", 1)[1]))
        if not parts:
            raise ValueError(f"не найдены файлы данных {capturefile}-*")
        raw = b"".join(zf.read(n) for n in parts)
        dtype = {1: "<u1", 2: "<u2", 4: "<u4"}[unitsize]
        words = np.frombuffer(raw, dtype=dtype)
        probe_map: dict[int, str] = {}
        for k, v in dev.items():
            m = re.fullmatch(r"probe(\d+)", k)
            if m:
                probe_map[int(m.group(1))] = str(v).strip()
        if not probe_map:
            raise ValueError("в metadata нет probe*")
        channels: dict[int, np.ndarray] = {}
        for probe, cname in probe_map.items():
            try:
                key = int(cname)
            except ValueError:
                key = cname  # type: ignore[assignment]
            channels[key] = ((words >> (probe - 1)) & 1).astype(np.uint8)
        rate = _parse_samplerate(dev.get("samplerate") or "")
        if rate <= 0:
            raise ValueError("в metadata не указана samplerate")
        return {"rate": rate, "channels": channels, "metadata": meta_text,
                "samples": int(words.size)}


def _rising(sig: np.ndarray) -> np.ndarray:
    if sig.size < 2:
        return np.array([], dtype=np.int64)
    return np.flatnonzero((sig[1:] == 1) & (sig[:-1] == 0)) + 1


def _level_starts(sig: np.ndarray, level: int) -> np.ndarray:
    if sig.size < 2:
        return np.array([], dtype=np.int64)
    return np.flatnonzero((sig[1:] == level) & (sig[:-1] != level)) + 1


def _corr_lag1(x: np.ndarray) -> float:
    if x.size < 4:
        return 0.0
    a = x[:-1] - x[:-1].mean()
    b = x[1:] - x[1:].mean()
    den = math.sqrt(float((a * a).sum()) * float((b * b).sum()))
    if den < 1e-9:
        return 0.0
    return float((a * b).sum() / den)


def decode_i2s(channels: dict, sr: float, cfg: dict) -> dict:
    """Декодировать I2S: BCLK/WS/SD из каналов анализатора.

    I2S Philips: WS меняется за один BCLK до MSB, данные валидны по росту BCLK.
    Поэтому правильный сдвиг после фронта WS обычно 1; auto проверяет 0..3:
    берёт сдвиги с максимальной гладкостью (autocorr) и из них минимальную
    амплитуду (сдвинутое влево слово даёт тот же autocorr, но в 2 раза больше).
    """
    a = cfg.get("analyzer") or {}
    sig = a.get("signals") or {}
    inp = str(a.get("input") or "sd")
    key = "sd_tx" if inp == "sd_tx" else "sd"
    try:
        bclk_n = _chan_num(sig.get("bclk"))
        ws_n = _chan_num(sig.get("ws"))
        data_n = _chan_num(sig.get(key))
    except Exception as e:  # noqa: BLE001
        raise ValueError(str(e)) from e
    if bclk_n is None or ws_n is None:
        raise ValueError("в config.yaml не заданы bclk/ws")
    if data_n is None:
        raise ValueError(f"в config.yaml не задана линия данных {key}")
    missing = [f"D{n}" for n in (bclk_n, ws_n, data_n) if n not in channels]
    if missing:
        have = ", ".join(f"D{k}" for k in channels)
        raise ValueError(f"в захвате нет каналов {', '.join(missing)} "
                         f"(есть: {have}); проверьте signals в config.yaml")
    bclk = channels[bclk_n]
    ws = channels[ws_n]
    data = channels[data_n]

    rise_b = _rising(bclk)
    ws_left = int(a.get("ws_left_level") or 0)
    starts = _level_starts(ws, ws_left)
    if starts.size < 3:
        raise ValueError("не найдено фронтов WS — проверьте линии ws/bclk в config.yaml")
    pos = np.searchsorted(rise_b, starts)
    if pos.size < 3:
        raise ValueError("слишком мало тактов BCLK на кадр WS")
    counts = np.diff(pos)
    valid_counts = counts[counts > 0]
    if valid_counts.size == 0:
        raise ValueError("нет полных кадров I2S")
    full_bits = int(np.bincount(valid_counts).argmax())
    slot_bits = full_bits // 2
    if slot_bits < 8:
        raise ValueError(f"подозрительно мало BCLK на кадр: {full_bits}")
    # кадры с типовым числом тактов (крайние неполные пропускаем)
    frames = [(int(pos[k]), int(pos[k + 1]))
              for k in range(counts.size) if int(counts[k]) == full_bits]
    if len(frames) < 4:
        raise ValueError(f"полных кадров мало: {len(frames)} "
                         f"(BCLK/кадр={full_bits})")
    period = float(np.median(np.diff(starts)))
    if period <= 0:
        raise ValueError("нулевой период WS")
    frame_rate = sr / period

    requested_ch = str(a.get("channel") or "auto")
    offset_cfg = a.get("offset", "auto")
    if offset_cfg in (None, "", "auto"):
        offsets = [0, 1, 2, 3]
    else:
        offsets = [max(0, min(int(offset_cfg), max(0, slot_bits - 8)))]

    bases = {"left": 0, "right": slot_bits}
    ch_names = (["left"] if requested_ch == "left" else
                ["right"] if requested_ch == "right" else ["left", "right"])

    def extract(base: int, off: int, nbits: int = 16) -> np.ndarray:
        vals = np.empty(len(frames), dtype=np.int32)
        for i, (i0, _i1) in enumerate(frames):
            idx = i0 + base + off
            if idx < 0 or idx + nbits > rise_b.size:
                vals[i] = 0
                continue
            v = 0
            for e in rise_b[idx:idx + nbits]:
                v = (v << 1) | int(data[e])
            if v & (1 << (nbits - 1)):
                v -= 1 << nbits
            vals[i] = v
        return vals

    results: dict[str, dict] = {}
    for cname in ch_names:
        base = bases[cname]
        cands = []
        for off in offsets:
            vals = extract(base, off)
            x = vals.astype(np.float64)
            cands.append({"offset": off, "values": vals,
                          "std": float(x.std()), "mean": float(x.mean()),
                          "ac": _corr_lag1(x)})
        if offset_cfg in (None, "", "auto"):
            max_ac = max(c["ac"] for c in cands)
            pool = [c for c in cands if c["ac"] >= max_ac - 0.1]
            if max_ac <= 0.05:
                pool = [c for c in cands if c["offset"] == 1] or cands
            # из одинаково гладких — минимальная амплитуда (несдвинутое слово),
            # при равенстве — сдвиг 1 (стандарт I2S Philips)
            best = min(pool, key=lambda c: (
                round(c["std"], 6),
                0 if c["offset"] == 1 else 1,
                abs(c["offset"] - 1)))
        else:
            best = cands[0]
        results[cname] = best

    if requested_ch == "auto":
        left, right = results["left"], results["right"]
        # при почти равных каналах (моно, дублированное в L/R) — левый
        ch_used = "right" if right["std"] > left["std"] * 1.05 else "left"
        if left["std"] < 0.5 and right["std"] < 0.5:
            ch_used = "left"
    else:
        ch_used = requested_ch
    chosen = results[ch_used]
    return {
        "samples": chosen["values"],
        "sample_rate": frame_rate,
        "capture_rate": sr,
        "bits_per_frame": full_bits,
        "slot_bits": slot_bits,
        "offset": chosen["offset"],
        "channel": ch_used,
        "ac": chosen["ac"],
        "frames": len(chosen["values"]),
        "duration_s": len(chosen["values"]) / frame_rate if frame_rate else 0.0,
        "input": inp,
        "data_line": data_n,
        "ws_left_level": ws_left,
    }


# --------------------------------------------------------------------------- #
# анализ и WAV
# --------------------------------------------------------------------------- #
def _spectrum(x: np.ndarray, rate: float, max_points: int = 180) -> dict:
    n = int(x.size)
    if n < 16 or rate <= 0:
        return {"freq": [], "db": [], "peak_hz": 0.0, "max_hz": 0.0}
    y = x - x.mean()
    win = np.hanning(n)
    spec = np.abs(np.fft.rfft(y * win))
    freqs = np.fft.rfftfreq(n, 1.0 / rate)
    spec[0] = 0.0
    peak_i = int(np.argmax(spec)) if spec.size else 0
    peak_hz = float(freqs[peak_i]) if spec.size else 0.0
    max_hz = float(min(8000.0, rate / 2.0))
    mask = freqs <= max_hz
    f = freqs[mask]
    m = spec[mask]
    if m.size == 0:
        return {"freq": [], "db": [], "peak_hz": peak_hz, "max_hz": max_hz}
    # прореживание: максимум в каждой корзине
    if m.size > max_points:
        edges = np.linspace(0, m.size, max_points + 1).astype(int)
        mb = np.array([m[edges[i]:max(edges[i] + 1, edges[i + 1])].max()
                       for i in range(max_points)])
        fb = np.array([f[min(edges[i], f.size - 1)] for i in range(max_points)])
        f, m = fb, mb
    mmax = float(m.max()) or 1.0
    db = 20.0 * np.log10(m / mmax + 1e-12)
    db = np.clip(db, -90.0, 0.0)
    return {"freq": [round(float(v), 1) for v in f],
            "db": [round(float(v), 2) for v in db],
            "peak_hz": round(peak_hz, 2),
            "max_hz": round(max_hz, 1)}


def _wave_points(x: np.ndarray, max_points: int = 4000) -> list[int]:
    n = int(x.size)
    if n == 0:
        return []
    if n <= max_points:
        return [int(v) for v in x]
    idx = np.linspace(0, n - 1, max_points).round().astype(int)
    return [int(v) for v in x[idx]]


def _write_wav(samples: np.ndarray, rate: float) -> tuple[str, int]:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    name = datetime.now().strftime("i2s_%Y%m%d_%H%M%S_%f")[:-3] + ".wav"
    path = AUDIO_DIR / name
    pcm = np.clip(samples, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(round(rate)))
        w.writeframes(pcm.tobytes())
    return name, path.stat().st_size


def _prune_audio() -> None:
    try:
        keep = max(1, int((CFG.get("logs") or {}).get("keep") or 30))
        files = sorted(AUDIO_DIR.glob("i2s_*.wav"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[keep:]:
            old.unlink(missing_ok=True)
    except Exception:
        pass


def _resolve_sr_file(raw: str) -> Path:
    p = Path(str(raw)).expanduser()
    if not p.is_absolute():
        cand = ROOT / p
        if not cand.exists():
            cand = HERE / p
        p = cand
    p = p.resolve()
    if p != ROOT and ROOT not in p.parents:
        raise ValueError("файл должен быть внутри проекта")
    if p.suffix.lower() not in (".sr", ".srzip"):
        raise ValueError("нужен файл .sr (sigrok)")
    if not p.is_file():
        raise ValueError(f"нет файла {p}")
    return p


def _make_result(dec: dict, path: Path, parsed: dict, from_file: bool) -> dict:
    vals = dec["samples"].astype(np.float64)
    rate = float(dec["sample_rate"])
    dc = float(vals.mean()) if vals.size else 0.0
    centered = vals - dc
    rms = float(centered.std()) if centered.size else 0.0
    peak = int(np.abs(centered).max()) if centered.size else 0
    clip_raw = float((np.abs(vals) >= 32767).mean() * 100.0) if vals.size else 0.0

    audio_cfg = CFG.get("audio") or {}
    gain = max(0.01, min(float(audio_cfg.get("gain") or 1.0), 20.0))
    remove_dc = bool(audio_cfg.get("remove_dc", True))
    audio_src = centered if remove_dc else vals
    out = np.clip(audio_src * gain, -32768, 32767)
    clip_out = float((np.abs(audio_src * gain) >= 32767).mean() * 100.0) if vals.size else 0.0
    wav_name, wav_bytes = _write_wav(out, rate)
    _prune_audio()

    spec = _spectrum(centered, rate)
    wave_pts = _wave_points(centered)
    return {
        "ok": True,
        "id": int(time.time() * 1000),
        "ts": datetime.now().isoformat(timespec="seconds"),
        "source": "файл" if from_file else "анализатор",
        "file": str(path),
        "capture_rate_hz": round(float(parsed["rate"]), 1),
        "rate_hz": round(rate, 2),
        "bits_per_frame": dec["bits_per_frame"],
        "slot_bits": dec["slot_bits"],
        "offset": dec["offset"],
        "channel": dec["channel"],
        "channel_used": "левый" if dec["channel"] == "left" else "правый",
        "frames": dec["frames"],
        "duration_s": round(dec["duration_s"], 6),
        "input": dec["input"],
        "data_line": dec["data_line"],
        "signals": dict((CFG.get("analyzer") or {}).get("signals") or {}),
        "rms": round(rms, 2),
        "peak": peak,
        "dc": round(dc, 2),
        "clipping_pct": round(clip_raw, 3),
        "gain": gain,
        "remove_dc": remove_dc,
        "peak_after_gain": int(np.abs(out).max()) if out.size else 0,
        "clipping_after_gain_pct": round(clip_out, 3),
        "peak_hz": spec["peak_hz"],
        "ac": round(float(dec["ac"]), 3),
        "wave": wave_pts,
        "spectrum": spec,
        "wav": wav_name,
        "wav_url": f"/api/audio/{wav_name}",
        "wav_bytes": wav_bytes,
        # служебное: PCM для записи живой сессии; из ответа убирается в run_capture
        "_pcm": out.astype("<i2").tobytes(),
    }


def run_capture(file: str | None = None) -> dict:
    """Снять захват (или разобрать готовый .sr) и обновить latest."""
    with S.capture_lock:
        if S.busy:
            return {"ok": False, "detail": "захват уже идёт"}
        S.busy = True
        try:
            cap_end_wall = 0.0
            if file:
                path = _resolve_sr_file(file)
                cap = {"ok": True, "file": str(path)}
                source_note = f"файл {path.name}"
            else:
                cap = capture_via_supervisor()
                if not cap.get("ok"):
                    raise RuntimeError(cap.get("detail") or "ошибка захвата")
                cap_end_wall = time.time()
                path = Path(str(cap.get("file") or ""))
                if not path.is_file():
                    raise RuntimeError(f"супервизор не сохранил файл: {path}")
                source_note = f"захват {path.name}"
            parsed = load_sr(path)
            dec = decode_i2s(parsed["channels"], parsed["rate"], CFG)
            result = _make_result(dec, path, parsed, bool(file))
            pcm_bytes = result.pop("_pcm", b"")
            summary = {k: result[k] for k in (
                "id", "ts", "source", "rate_hz", "slot_bits", "offset",
                "channel", "frames", "duration_s", "rms", "peak", "dc",
                "clipping_pct", "peak_hz", "wav", "file")}
            with S.lock:
                S.latest = result
                S.history.append(summary)
                S.count += 1
                if S.auto:
                    S.live_chunks += 1
                S.last_error = None
            if pcm_bytes and not file:
                session_append(pcm_bytes, result, cap_end=cap_end_wall)
            console_add(
                f"{source_note}: {result['frames']} отсч. @ "
                f"{result['rate_hz']:.1f} Гц, слот {result['slot_bits']} бит, "
                f"сдвиг {result['offset']}, {result['channel_used']} канал, "
                f"RMS {result['rms']}, пик {result['peak_hz']} Гц")
            return {"ok": True, "latest": result}
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            with S.lock:
                S.last_error = msg
            console_add(f"ошибка: {msg}", "error")
            return {"ok": False, "detail": msg,
                    "hint": "проверьте линии в config.yaml и присутствие анализатора"}
        finally:
            S.busy = False


def auto_worker() -> None:
    """Фоновый цикл: в живом режиме снимает чанки подряд без лимита времени."""
    while not S.stop.is_set():
        if S.auto and not S.busy:
            r = run_capture()
            if not r.get("ok"):
                # нет BCLK/WS или анализатора — не долбим прибор каждые 80 мс
                S.stop.wait(1.0)
                continue
        ui = CFG.get("ui") or {}
        if S.auto:
            gap = float(ui.get("live_gap_ms") or 80) / 1000.0
        else:
            gap = float(ui.get("poll_ms") or 700) / 1000.0
        S.stop.wait(max(0.02, min(gap, 5.0)))


# --------------------------------------------------------------------------- #
# FastAPI
# --------------------------------------------------------------------------- #
SERVER = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    threading.Thread(target=auto_worker, daemon=True).start()
    yield
    S.stop.set()
    session_finish()


app = FastAPI(title="I2S Audio GUI", version=VERSION, lifespan=lifespan)
STATIC = HERE / "static"
if STATIC.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", media_type="text/html",
                        headers={"Cache-Control": "no-store, max-age=0"})


@app.get("/api/status")
def api_status():
    pres = supervisor_presence()
    return {
        "ok": True,
        "pid": os.getpid(),
        "port": PORT_DEFAULT,
        "version": VERSION,
        "uptime_s": round(time.time() - S.started, 1),
        **S.summary(),
        "session": session_summary(),
        "config": CFG,
        "supervisor": {"url": sup_url(), **pres},
    }


@app.get("/api/latest")
def api_latest():
    with S.lock:
        return {"ok": True, "latest": S.latest, "last_error": S.last_error,
                "busy": S.busy, "auto": S.auto, "live": S.auto,
                "live_since": S.live_since, "live_chunks": S.live_chunks,
                "count": S.count}


@app.get("/api/history")
def api_history(n: int = Query(30, ge=1, le=50)):
    with S.lock:
        return {"ok": True, "items": list(S.history)[-n:]}


@app.get("/api/config")
def api_config_get():
    return {"ok": True, "config": CFG, "path": str(CONFIG_FILE)}


@app.post("/api/config")
def api_config(body: dict = Body(default_factory=dict)):
    try:
        a = CFG.setdefault("analyzer", {})
        if "input" in body:
            if body["input"] not in ("sd", "sd_tx"):
                raise ValueError("input: sd | sd_tx")
            a["input"] = body["input"]
        if "channel" in body:
            if body["channel"] not in ("auto", "left", "right"):
                raise ValueError("channel: auto | left | right")
            a["channel"] = body["channel"]
        if "offset" in body:
            off = body["offset"]
            if off in (None, "", "auto"):
                a["offset"] = "auto"
            else:
                n = int(off)
                if not 0 <= n <= 16:
                    raise ValueError("offset: auto | 0..16")
                a["offset"] = n
        if "samplerate" in body:
            a["samplerate"] = int(max(1_000_000, min(int(body["samplerate"]), 16_000_000)))
        if "duration_s" in body:
            a["duration_s"] = round(max(0.01, min(float(body["duration_s"]), 1.0)), 3)
        if "ws_left_level" in body:
            a["ws_left_level"] = 1 if int(body["ws_left_level"]) else 0
        if "signals" in body and isinstance(body["signals"], dict):
            sig = a.setdefault("signals", {})
            for k in ("bclk", "ws", "sd", "sd_tx"):
                if k not in body["signals"]:
                    continue
                v = body["signals"][k]
                n = _chan_num(v)
                if k in ("bclk", "ws", "sd") and n is None:
                    raise ValueError(f"signals.{k} обязателен")
                sig[k] = n
        if "gain" in body:
            audio = CFG.setdefault("audio", {})
            audio["gain"] = round(max(0.01, min(float(body["gain"]), 20.0)), 3)
        if "remove_dc" in body:
            CFG.setdefault("audio", {})["remove_dc"] = bool(body["remove_dc"])
        if "poll_ms" in body:
            CFG.setdefault("ui", {})["poll_ms"] = int(max(150, min(int(body["poll_ms"]), 5000)))
        if "live_gap_ms" in body:
            CFG.setdefault("ui", {})["live_gap_ms"] = int(
                max(20, min(int(body["live_gap_ms"]), 5000)))
        if "auto" in body or "live" in body:
            en = bool(body.get("live", body.get("auto")))
            CFG.setdefault("ui", {})["auto"] = en
            set_live(en)
        config_save()
        return {"ok": True, "config": CFG}
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=400,
                            content={"ok": False, "detail": str(e)})


@app.post("/api/config/reload")
def api_config_reload():
    # живой захват — рантайм-режим: перечитывание YAML его не останавливает
    config_load()
    return {"ok": True, "config": CFG}


@app.post("/api/capture")
def api_capture(body: dict = Body(default_factory=dict)):
    return run_capture(str(body.get("file") or "") or None)


@app.post("/api/live/start")
def api_live_start():
    """Живой захват: цикл коротких захватов без лимита времени до /api/live/stop."""
    set_live(True)
    console_add("живой захват: старт (без ограничения по времени)")
    return {"ok": True, "live": True, "auto": True,
            "live_since": S.live_since, "live_chunks": S.live_chunks}


@app.post("/api/live/stop")
def api_live_stop():
    set_live(False)
    console_add("живой захват: остановлен")
    return {"ok": True, "live": False, "auto": False,
            "session": session_summary()}


@app.get("/api/session/latest")
def api_session_latest():
    """Обзор последней записи живой сессии (WAV + wave для навигации)."""
    return session_public()


@app.get("/api/session")
def api_session_alias():
    return session_public()


@app.post("/api/auto")
def api_auto(body: dict = Body(default_factory=dict)):
    """Совместимость со старым API: авто-цикл = тот же живой захват."""
    en = bool(body.get("enabled"))
    CFG.setdefault("ui", {})["auto"] = en
    set_live(en)
    config_save()
    return {"ok": True, "auto": S.auto, "live": S.auto}


@app.post("/api/console/clear")
def api_console_clear():
    CONSOLE.clear()
    return {"ok": True}


@app.get("/api/console")
def api_console(n: int = Query(200, ge=1, le=300)):
    return {"ok": True, "items": list(CONSOLE)[-n:]}


@app.get("/api/audio/{name}")
def api_audio(name: str):
    if not CHAN_RE.fullmatch(name):
        return JSONResponse(status_code=404, content={"ok": False, "detail": "bad name"})
    path = AUDIO_DIR / name
    if not path.is_file():
        return JSONResponse(status_code=404, content={"ok": False, "detail": "нет файла"})
    # без filename=: не ставим Content-Disposition attachment, чтобы <audio> играл inline
    return FileResponse(path, media_type="audio/wav",
                        headers={"Cache-Control": "no-store, max-age=0"})


@app.post("/api/shutdown")
def api_shutdown():
    def _bye() -> None:
        if SERVER is not None:
            SERVER.should_exit = True
        else:
            os._exit(0)
    threading.Timer(0.25, _bye).start()
    return {"ok": True, "detail": "остановлен"}


def main() -> None:
    global CONFIG_FILE, PORT_DEFAULT, SERVER
    ap = argparse.ArgumentParser(description="Окно визуализации звука I2S с лог-анализатора")
    ap.add_argument("--port", type=int, default=PORT_DEFAULT)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--config", default=str(CONFIG_FILE))
    args = ap.parse_args()
    CONFIG_FILE = Path(args.config)
    PORT_DEFAULT = args.port
    config_load()
    set_live(bool((CFG.get("ui") or {}).get("auto")))
    _restore_last_session()
    hist_max = max(1, min(int((CFG.get("ui") or {}).get("history") or 30), 50))
    S.history = deque(S.history, maxlen=hist_max)
    console_add(f"сервис запущен: http://{args.host}:{args.port}, "
                f"супервизор {sup_url()}, конфиг {CONFIG_FILE}")
    cfg = uvicorn.Config(app, host=args.host, port=args.port, log_level="warning")
    SERVER = uvicorn.Server(cfg)
    SERVER.run()


if __name__ == "__main__":
    main()

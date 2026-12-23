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
import shutil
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
SAVED_DIR = DATA_DIR / "saved"
LOGIC_DIR = ROOT / "data" / "logic"
LOG_DIR = HERE / "logs"
VERSION = "1.0.0"
PORT_DEFAULT = int(os.environ.get("I2S_AUDIO_PORT", "8096"))
SUP_URL_ENV = os.environ.get("SUP_URL") or ""

DEFAULT_CFG = {
    "supervisor": {"url": "http://127.0.0.1:8095"},
    "analyzer": {
        "samplerate": 8000000,
        "duration_s": 0.1,
        "signals": {"bclk": 4, "ws": 5, "sd": 8, "es8311_adc": 6, "sd_tx": 9},
        "input": "sd",
        "ws_left_level": 0,
        "channel": "auto",
        "offset": "auto",
    },
    "audio": {"gain": 1.0, "remove_dc": True},
    "ui": {
        "auto": False,
        "poll_ms": 700,
        "live_gap_ms": 80,
        "history": 30,
        "latest_points": 50000,    # обзор /api/latest (только график; сохранение не зависит)
        "session_points": 500000,  # обзор записи /api/session/latest
        "raw_values": False,       # разрешить строку значений под сырым I2S
    },
    "logs": {
        "keep": 10,        # последние записи сессий (session_*.wav + .json)
        "days": 3.0,       # как в референсе: не старше N суток (0 = без ограничения)
        "max_mb": 1000.0,  # общий лимит размера WAV/JSON/raw, МБ (0 = без лимита)
        "raw_keep": 10,    # последних raw .sr в data/logic
        "chunk_keep": 30,  # последних чанковых i2s_*.wav
    },
}

CONFIG_HEADER = """# Настройки окна визуализации I2S (03_gui-i2s_audio/app.py).
# Линии анализатора: signals.* — номера каналов Saleae (D4 -> 4).
#   bclk   — такт I2S (PB3)
#   ws     — выбор канала L/R (PA15)
#   sd     — данные микрофона INMP441 (PB4)
#   es8311_adc — выход ADC ES8311 (D6), можно null
#   sd_tx  — данные на кодек ES8311 (PB5), можно null
# input: sd | sd_tx | es8311_adc — какую линию данных декодировать.
# channel: auto | left | right, offset: auto | 0..3.
# Файл сохраняется из интерфейса; комментарии в теле не сохраняются.
#
"""

CFG: dict = {}
CONSOLE: deque = deque(maxlen=300)
CHAN_RE = re.compile(r"^[A-Za-z0-9_.-]+\.wav$")
SAVED_RE = re.compile(r"^[A-Za-z0-9_.-]+\.(wav|sr|srzip)$")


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
            "lossless_pcm_path": str(AUDIO_DIR / (sid + ".lossless.pcm")),
            "wav": None,
            "wav_url": None,
            "wav_bytes": 0,
            "lossless_wav": None,
            "samples": 0,
            "chunks": 0,
            "gaps": [],
            "last_cap_end": 0.0,
            "raw_files": [],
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


def session_append(pcm_bytes: bytes, result: dict, cap_end: float | None = None,
                   pcm_raw_bytes: bytes | None = None) -> None:
    """Дописать PCM-чанк в текущую запись (пока сессия активна).

    pcm_bytes — обработанный PCM для основного WAV (gain/remove_dc);
    pcm_raw_bytes — исходные декодированные отсчёты для lossless-копии WAV.
    """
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
        rate_for_pos = float(s.get("rate_hz") or rate or 0.0)
        chunk_at_s = (int(s.get("samples") or 0) / rate_for_pos) if rate_for_pos else 0.0
        prev_end = float(s.get("last_cap_end") or 0.0)
        if prev_end > 0 and dur > 0:
            gap = cap_end - dur - prev_end
            if gap > 0.01:
                s.setdefault("gaps", []).append({
                    "at_s": round(chunk_at_s, 4),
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
        if pcm_raw_bytes:
            lp = Path(str(s.get("lossless_pcm_path") or ""))
            try:
                with lp.open("ab") as f:
                    f.write(pcm_raw_bytes)
            except Exception as e:  # noqa: BLE001
                console_add(f"запись: ошибка записи lossless PCM: {e}", "warn")
        raw_file = result.get("file")
        if raw_file:
            s.setdefault("raw_files", []).append({
                "file": str(raw_file),
                "name": Path(str(raw_file)).name,
                "at_s": round(chunk_at_s, 4),
                "duration_s": round(dur, 4),
            })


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


def _log_cfg() -> dict:
    c = CFG.get("logs") or {}
    def as_int(key: str, default: int) -> int:
        try:
            return max(1, int(c.get(key) or default))
        except (TypeError, ValueError):
            return default
    def as_float(key: str, default: float) -> float:
        try:
            return max(0.0, float(c.get(key) if c.get(key) is not None else default))
        except (TypeError, ValueError):
            return default
    return {
        "keep": as_int("keep", 10),
        "days": as_float("days", 3.0),
        "max_mb": as_float("max_mb", 1000.0),
        "raw_keep": as_int("raw_keep", 10),
        "chunk_keep": as_int("chunk_keep", as_int("keep", 30)),
    }


def _lossless_twin(p: Path) -> Path:
    """Парный lossless-WAV для session_/i2s_ WAV (lossless_<имя>)."""
    return p.with_name("lossless_" + p.name)


def rotate_storage() -> None:
    """Циклический буфер записей: последние N сессий/чанков/raw и лимит размера.

    Настройки — в config.yaml -> logs.{keep,days,max_mb,raw_keep,chunk_keep}.
    Не трогает data/saved (сохранённое кнопками), активную сессию и последний
    текущий raw/wav (их можно сохранить до следующей ротации).
    """
    try:
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    c = _log_cfg()
    now = time.time()
    keep, days = c["keep"], c["days"]
    max_bytes = int(c["max_mb"] * 1024 * 1024) if c["max_mb"] > 0 else 0
    raw_keep, chunk_keep = c["raw_keep"], c["chunk_keep"]

    def too_old(p: Path) -> bool:
        if days <= 0:
            return False
        try:
            return (now - p.stat().st_mtime) > days * 86400.0
        except OSError:
            return True

    protected: set[Path] = set()
    with S.lock:
        s = S.session
        if s:
            for rf in s.get("raw_files") or []:
                f = rf.get("file") if isinstance(rf, dict) else None
                if f:
                    protected.add(Path(str(f)).resolve())
            if s.get("wav"):
                protected.add((AUDIO_DIR / str(s["wav"])).resolve())
            if s.get("pcm_path"):
                protected.add(Path(str(s["pcm_path"])).resolve())
            if s.get("lossless_wav"):
                protected.add((AUDIO_DIR / str(s["lossless_wav"])).resolve())
        if S.latest:
            if S.latest.get("file"):
                protected.add(Path(str(S.latest["file"])).resolve())
            if S.latest.get("wav"):
                protected.add((AUDIO_DIR / str(S.latest["wav"])).resolve())
            if S.latest.get("lossless_wav"):
                protected.add((AUDIO_DIR / str(S.latest["lossless_wav"])).resolve())

    def unlink(p: Path) -> None:
        try:
            if p.is_file() and p.resolve() not in protected:
                p.unlink()
        except OSError:
            pass

    try:
        # сессии: последние keep и не старше days
        sessions = sorted(AUDIO_DIR.glob("session_*.wav"),
                          key=lambda p: p.stat().st_mtime, reverse=True)
        for i, p in enumerate(sessions):
            if i >= keep or too_old(p):
                if p.resolve() in protected:
                    continue
                p.unlink(missing_ok=True)
                p.with_suffix(".json").unlink(missing_ok=True)
                unlink(_lossless_twin(p))
        for j in AUDIO_DIR.glob("session_*.json"):
            if not j.with_suffix(".wav").is_file():
                unlink(j)
        # чанковые WAV
        chunks = sorted(AUDIO_DIR.glob("i2s_*.wav"),
                        key=lambda p: p.stat().st_mtime, reverse=True)
        for i, p in enumerate(chunks):
            if i >= chunk_keep or too_old(p):
                unlink(p)
                unlink(_lossless_twin(p))
        for lp in AUDIO_DIR.glob("lossless_*.wav"):
            base = lp.name[len("lossless_"):]
            if not (AUDIO_DIR / base).is_file():
                unlink(lp)
        # сырые .sr из проекта (создаются супервизором для каждого захвата)
        raw = []
        if LOGIC_DIR.is_dir():
            raw = sorted(LOGIC_DIR.glob("i2s_*.sr"),
                         key=lambda p: p.stat().st_mtime, reverse=True)
        for i, p in enumerate(raw):
            if i >= raw_keep or too_old(p):
                unlink(p)
        # максимальный общий размер записей + raw
        if max_bytes > 0:
            files: list[tuple[float, Path, int]] = []
            for p in list(AUDIO_DIR.glob("*")) + raw:
                try:
                    if p.is_file():
                        st = p.stat()
                        files.append((st.st_mtime, p, st.st_size))
                except OSError:
                    continue
            total = sum(size for _, _, size in files)
            files.sort(key=lambda x: x[0])          # сначала самые старые
            for _, p, size in files:
                if total <= max_bytes:
                    break
                if p.resolve() in protected:
                    continue
                try:
                    p.unlink()
                    total -= size
                    if p.suffix == ".wav" and p.name.startswith("session_"):
                        p.with_suffix(".json").unlink(missing_ok=True)
                    if p.suffix == ".wav" and not p.name.startswith("lossless_"):
                        twin = _lossless_twin(p)
                        if twin.is_file() and twin.resolve() not in protected:
                            try:
                                tsize = twin.stat().st_size
                                twin.unlink()
                                total -= tsize
                            except OSError:
                                pass
                except OSError:
                    pass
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
            Path(str(s.get("lossless_pcm_path") or "")).unlink(missing_ok=True)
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
    # lossless-копия: исходные отсчёты декодера, без gain/remove_dc/клиппинга
    lossless_name = None
    lossless_pcm = Path(str(s.get("lossless_pcm_path") or ""))
    try:
        if lossless_pcm.is_file():
            raw_l = lossless_pcm.read_bytes()
            raw_l = raw_l[:len(raw_l) // 2 * 2]
            pcm_l = np.frombuffer(raw_l, dtype="<i2")
            lossless_name = "lossless_" + wav_name
            with wave.open(str(AUDIO_DIR / lossless_name), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(int(round(rate)))
                w.writeframes(pcm_l.tobytes())
        lossless_pcm.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        console_add(f"запись: lossless WAV не создан: {e}", "warn")
        lossless_name = None
        try:
            lossless_pcm.unlink(missing_ok=True)
        except OSError:
            pass
    duration = samples / rate
    with S.lock:
        s["wav"] = wav_name
        s["wav_url"] = f"/api/audio/{wav_name}"
        s["wav_bytes"] = wav_path.stat().st_size
        s["lossless_wav"] = lossless_name
        s["lossless_wav_bytes"] = ((AUDIO_DIR / lossless_name).stat().st_size
                                   if lossless_name else 0)
        s["duration_s"] = duration
    # sidecar-метаданные: последняя запись открывается и после перезапуска сервиса
    try:
        meta = {k: v for k, v in s.items()
                if k not in ("pcm_path", "lossless_pcm_path", "rate_warned")}
        meta["active"] = False
        (AUDIO_DIR / (str(s["id"]) + ".json")).write_text(
            json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
    rotate_storage()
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
            "lossless_pcm_path": "",
            "wav": p.name,
            "wav_url": f"/api/audio/{p.name}",
            "wav_bytes": p.stat().st_size,
            "lossless_wav": None,
            "lossless_wav_bytes": 0,
            "samples": frames,
            "chunks": 0,
            "gaps": [],
            "last_cap_end": 0.0,
            "raw_files": [],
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
        ll = s.get("lossless_wav")
        if ll and not (AUDIO_DIR / str(ll)).is_file():
            s["lossless_wav"] = None
            s["lossless_wav_bytes"] = 0
        with S.lock:
            if S.session is None:
                S.session = s
    except Exception:
        pass


def session_public(max_points: int | None = None) -> dict:
    """Обзор последней записи для графика/навигации."""
    if max_points is None:
        max_points = _ui_points("session_points", 500000)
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
        "lossless_wav": s.get("lossless_wav"),
        "lossless_wav_url": (f"/api/audio/{s['lossless_wav']}"
                             if s.get("lossless_wav") else None),
        "lossless_wav_bytes": s.get("lossless_wav_bytes") or 0,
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


def input_data_key(inp: str) -> str:
    """Ключ signals для выбранной входной линии (sd/sd_tx/es8311_adc)."""
    if inp == "sd_tx":
        return "sd_tx"
    if inp == "es8311_adc":
        return "es8311_adc"
    return "sd"


def signal_channels(cfg: dict | None = None) -> list[int]:
    sig = ((cfg or CFG).get("analyzer") or {}).get("signals") or {}
    out: list[int] = []
    a = (cfg or CFG).get("analyzer") or {}
    keys = ["bclk", "ws"]
    inp = str(a.get("input") or "sd")
    keys.append(input_data_key(inp))
    # остальные линии (вторая SD/ADC) тоже снимаем, если заданы
    keys.extend(k for k in ("sd", "sd_tx", "es8311_adc") if k not in keys)
    for k in keys:
        try:
            n = _chan_num(sig.get(k))
        except Exception:  # noqa: BLE001
            continue
        if n is not None and n not in out:
            out.append(n)
    return out


def decode_channels(cfg: dict | None = None) -> set[int]:
    """Номера линий, нужных декодеру (bclk/ws/выбранная линия данных)."""
    a = (cfg or CFG).get("analyzer") or {}
    sig = a.get("signals") or {}
    inp = str(a.get("input") or "sd")
    keys = ["bclk", "ws", input_data_key(inp)]
    out: set[int] = set()
    for k in keys:
        try:
            n = _chan_num(sig.get(k))
        except Exception:  # noqa: BLE001
            n = None
        if n is not None:
            out.add(n)
    return out


def capture_via_supervisor() -> dict:
    a = CFG.get("analyzer") or {}
    rate = int(a.get("samplerate") or 8_000_000)
    dur = max(0.01, min(float(a.get("duration_s") or 0.1), 20.0))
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
                           timeout=max(90.0, dur * 2.0 + 60.0))
    except Exception as e:  # noqa: BLE001
        return {"ok": False,
                "detail": f"супервизор {sup_url()} недоступен: {e}",
                "hint": "запустите ./1_supervisor_start.sh в терминале пользователя"}
    if not isinstance(d, dict) or not d.get("ok"):
        return {"ok": False,
                "detail": (d or {}).get("detail") if isinstance(d, dict) else "ошибка захвата",
                "hint": "проверьте анализатор: /api/logic/presence, /api/logic/status"}
    actual = d.get("samples")
    if actual is not None and samples and int(actual) < samples * 0.999:
        console_add(f"внимание: захвачено {int(actual)} из {samples} отсчётов "
                    f"({int(actual) / max(rate, 1):.3f} из {dur:.3f} с) — "
                    f"устройство отдало меньше запрошенного", "warn")
    return {"ok": True, "file": d.get("file"), "channels": channels,
            "rate": rate, "samples": samples,
            "samples_actual": int(actual) if actual is not None else None,
            "detail": d.get("detail", "")}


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


def load_sr(path: Path, want: set[int] | None = None) -> dict:
    """Прочитать sigrok .sr (zip): metadata + сэмплы -> биты по каналам.

    want — какие номера каналов нужны (остальные не распаковываем в массивы:
    для длинных 20-секундных захватов это экономит сотни МБ памяти).
    """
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
        n_samples = int(words.size)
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
            if want is not None and key not in want:
                continue
            channels[key] = ((words >> (probe - 1)) & 1).astype(np.uint8)
        del words, raw
        rate = _parse_samplerate(dev.get("samplerate") or "")
        if rate <= 0:
            raise ValueError("в metadata не указана samplerate")
        return {"rate": rate, "channels": channels, "metadata": meta_text,
                "samples": n_samples}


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
    key = input_data_key(inp)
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
    mask = (counts == full_bits)
    frame_starts = pos[:-1][mask].astype(np.int64)
    n_frames = int(frame_starts.size)
    if n_frames < 4:
        raise ValueError(f"полных кадров мало: {n_frames} "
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

    bit_idx = np.arange(16, dtype=np.int64)[None, :]
    weights = (1 << np.arange(15, -1, -1)).astype(np.int32)

    def extract(base: int, off: int, nbits: int = 16) -> np.ndarray:
        """Биты кадров -> int16; векторно (длинные 20-с захваты без Python-циклов)."""
        starts_i = frame_starts + (base + off)
        valid = (starts_i >= 0) & (starts_i + nbits <= rise_b.size)
        out = np.zeros(n_frames, dtype=np.int32)
        if np.any(valid):
            # глобальные индексы в rise_b: (N, 16), затем сами уровни data
            idx = starts_i[valid][:, None] + np.arange(nbits, dtype=np.int64)[None, :]
            bits = data[rise_b[idx]].astype(np.int32)
            vals = (bits * weights[:nbits]).sum(axis=1, dtype=np.int32)
            vals = np.where(vals >= (1 << (nbits - 1)),
                            vals - (1 << nbits), vals).astype(np.int32)
            out[valid] = vals
        return out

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


def _write_wav(samples: np.ndarray, rate: float,
               name: str | None = None) -> tuple[str, int]:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    if not name:
        name = datetime.now().strftime("i2s_%Y%m%d_%H%M%S_%f")[:-3] + ".wav"
    path = AUDIO_DIR / name
    pcm = np.clip(samples, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(round(rate)))
        w.writeframes(pcm.tobytes())
    return name, path.stat().st_size


def _ui_points(key: str, default: int) -> int:
    ui = CFG.get("ui") or {}
    try:
        return max(200, min(int(ui.get(key) or default), 2_000_000))
    except (TypeError, ValueError):
        return default


def _read_wav_file(path: Path) -> tuple[np.ndarray, float]:
    with wave.open(str(path), "rb") as w:
        rate = float(w.getframerate())
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype="<i2").astype(np.int16), rate


def _save_wav_copy(samples: np.ndarray, rate: float, prefix: str) -> dict:
    SAVED_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    safe_prefix = re.sub(r"[^A-Za-z0-9_.-]+", "_", prefix)[:80]
    name = f"wav_{safe_prefix}_{stamp}.wav"
    path = SAVED_DIR / name
    pcm = np.clip(samples, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(round(rate)))
        w.writeframes(pcm.tobytes())
    return {"file": name, "url": f"/api/saved/{name}", "bytes": path.stat().st_size}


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


def _sr_info(path: Path) -> dict:
    """Метаданные/размеры .sr без распаковки всех отсчётов в каналы."""
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        if "metadata" not in names:
            raise ValueError("в .sr нет metadata")
        meta_text = zf.read("metadata").decode("utf-8", "replace")
        version = zf.read("version") if "version" in names else b"2"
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
        part_sizes = {n: int(zf.getinfo(n).file_size) for n in parts}
        n_bytes = sum(part_sizes.values())
        probes: dict[int, str] = {}
        for k, v in dev.items():
            m = re.fullmatch(r"probe(\d+)", k)
            if m:
                probes[int(m.group(1))] = str(v).strip()
    return {
        "metadata": meta_text,
        "version": version,
        "capturefile": capturefile,
        "unitsize": unitsize,
        "parts": parts,
        "part_sizes": part_sizes,
        "probes": probes,
        "samples": n_bytes // unitsize,
        "rate": _parse_samplerate(dev.get("samplerate") or ""),
    }


def _load_sr_slice(path: Path, start: int, count: int,
                   want: set | None = None) -> dict:
    """Прочитать только локальный срез .sr (сжатые части распаковываются по
    необходимости). Возвращает сырые слова и нужные логические каналы."""
    info = _sr_info(path)
    u = int(info["unitsize"])
    n_total = int(info["samples"])
    i0 = max(0, min(int(start), n_total))
    i1 = max(i0, min(int(start) + int(count), n_total))
    if i1 <= i0:
        return {"rate": info["rate"], "channels": {},
                "words": np.array([], dtype=np.uint16), "start": i0,
                "samples": 0, "unitsize": u, "probes": info["probes"]}
    with zipfile.ZipFile(path) as zf:
        pos = 0
        chunks = []
        b0, b1 = i0 * u, i1 * u
        for part in info["parts"]:
            size = int(info["part_sizes"].get(part, zf.getinfo(part).file_size))
            p0, p1 = pos, pos + size
            pos = p1
            a, b = max(b0, p0), min(b1, p1)
            if a >= b:
                continue
            raw_part = zf.read(part)
            chunks.append(raw_part[a - p0:b - p0])
    raw = b"".join(chunks)
    dtype = {1: "<u1", 2: "<u2", 4: "<u4"}[u]
    words = np.frombuffer(raw, dtype=dtype)
    channels: dict[int, np.ndarray] = {}
    for probe, cname in info["probes"].items():
        try:
            key: int | str = int(cname)
        except ValueError:
            key = cname
        if want is not None and key not in want:
            continue
        channels[key] = ((words >> (probe - 1)) & 1).astype(np.uint8)
    return {"rate": info["rate"], "channels": channels, "words": words,
            "start": i0, "samples": int(words.size), "unitsize": u,
            "probes": info["probes"]}


def _frames_from_bits(channels: dict, bclk_ch: int, ws_ch: int,
                      data_ch: int, ws_left: int, bits_per_frame: int,
                      slot_bits: int, offset: int) -> list[dict]:
    """Декодировать L/R слова для полных WS-кадров внутри локального среза."""
    if bclk_ch not in channels or ws_ch not in channels or data_ch not in channels:
        return []
    bclk = channels[bclk_ch]
    ws = channels[ws_ch]
    data = channels[data_ch]
    if bclk.size < 2 or ws.size < 2:
        return []
    rise = np.flatnonzero((bclk[1:] == 1) & (bclk[:-1] == 0)) + 1
    starts = np.flatnonzero((ws[1:] == ws_left) & (ws[:-1] != ws_left)) + 1
    if rise.size < 16 or starts.size < 2:
        return []
    weights = (1 << np.arange(15, -1, -1)).astype(np.int32)
    frames: list[dict] = []
    for k in range(starts.size - 1):
        i0, i1 = int(starts[k]), int(starts[k + 1])
        p0 = int(np.searchsorted(rise, i0))
        p1 = int(np.searchsorted(rise, i1))
        if p1 - p0 != int(bits_per_frame):
            continue
        def word(base: int) -> int:
            if base < 0 or base + 16 > rise.size:
                return 0
            b = data[rise[base:base + 16]].astype(np.int32)
            v = int((b * weights).sum())
            return v - 0x10000 if v & 0x8000 else v
        frames.append({
            "start": i0, "end": i1,
            "left": word(p0 + int(offset)),
            "right": word(p0 + int(slot_bits) + int(offset)),
        })
    return frames


def _slice_sr_file(src: Path, dst: Path, frac0: float, frac1: float) -> dict:
    """Сохранить часть raw .sr по долям [frac0, frac1] от исходного файла.

    Метаданные (samplerate, probes, unitsize) сохраняются; данные — исходные
    слова без пересчёта/потерь. При полном покрытии файл копируется как есть.
    """
    info = _sr_info(src)
    n = int(info["samples"])
    if n <= 0:
        raise ValueError("пустой raw .sr")
    f0 = max(0.0, min(1.0, float(frac0)))
    f1 = max(f0, min(1.0, float(frac1)))
    full = f0 <= 0.0005 and f1 >= 0.9995
    if full:
        shutil.copy2(src, dst)
        return {"trimmed": False, "samples": n, "samplerate_hz": info["rate"]}
    i0 = max(0, min(n - 1, int(round(f0 * n))))
    i1 = max(i0 + 1, min(n, int(round(f1 * n))))
    with zipfile.ZipFile(src) as zf:
        raw = b"".join(zf.read(p) for p in info["parts"])
    words = raw[i0 * info["unitsize"]:i1 * info["unitsize"]]
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("version", info["version"])
        zf.writestr("metadata", info["metadata"])
        zf.writestr(f"{info['capturefile']}-1", words)
    return {"trimmed": True, "samples": i1 - i0,
            "samplerate_hz": info["rate"]}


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
    # lossless-копия: исходные декодированные отсчёты до gain/remove_dc/клиппинга
    lossless_name, lossless_bytes = _write_wav(
        vals.astype(np.int16), rate, name="lossless_" + wav_name)

    spec = _spectrum(centered, rate)
    wave_pts = _wave_points(centered, _ui_points("latest_points", 50000))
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
        "downsampled": len(wave_pts) < int(centered.size),
        "spectrum": spec,
        "wav": wav_name,
        "wav_url": f"/api/audio/{wav_name}",
        "wav_bytes": wav_bytes,
        "lossless_wav": lossless_name,
        "lossless_wav_url": f"/api/audio/{lossless_name}",
        "lossless_wav_bytes": lossless_bytes,
        # служебное: PCM для записи живой сессии; из ответа убирается в run_capture
        "_pcm": out.astype("<i2").tobytes(),
        "_pcm_raw": vals.astype("<i2").tobytes(),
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
            parsed = load_sr(path, want=decode_channels())
            dec = decode_i2s(parsed["channels"], parsed["rate"], CFG)
            result = _make_result(dec, path, parsed, bool(file))
            pcm_bytes = result.pop("_pcm", b"")
            pcm_raw = result.pop("_pcm_raw", b"")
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
                session_append(pcm_bytes, result, cap_end=cap_end_wall,
                               pcm_raw_bytes=pcm_raw)
            console_add(
                f"{source_note}: {result['frames']} отсч. @ "
                f"{result['rate_hz']:.1f} Гц, слот {result['slot_bits']} бит, "
                f"сдвиг {result['offset']}, {result['channel_used']} канал, "
                f"RMS {result['rms']}, пик {result['peak_hz']} Гц")
            rotate_storage()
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
            if body["input"] not in ("sd", "sd_tx", "es8311_adc"):
                raise ValueError("input: sd | sd_tx | es8311_adc")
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
            a["duration_s"] = round(max(0.01, min(float(body["duration_s"]), 20.0)), 3)
        if "ws_left_level" in body:
            a["ws_left_level"] = 1 if int(body["ws_left_level"]) else 0
        if "signals" in body and isinstance(body["signals"], dict):
            sig = a.setdefault("signals", {})
            for k in ("bclk", "ws", "sd", "sd_tx", "es8311_adc"):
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
        for k in ("latest_points", "session_points"):
            if k in body:
                CFG.setdefault("ui", {})[k] = int(max(200, min(int(body[k]), 2_000_000)))
        if "raw_values" in body:
            CFG.setdefault("ui", {})["raw_values"] = bool(body["raw_values"])
        if "auto" in body or "live" in body:
            en = bool(body.get("live", body.get("auto")))
            CFG.setdefault("ui", {})["auto"] = en
            set_live(en)
        if "logs" in body and isinstance(body["logs"], dict):
            lg = CFG.setdefault("logs", {})
            for k in ("keep", "raw_keep", "chunk_keep"):
                if k in body["logs"]:
                    lg[k] = max(1, min(int(body["logs"][k]), 10000))
            for k in ("days", "max_mb"):
                if k in body["logs"]:
                    lg[k] = max(0.0, min(float(body["logs"][k]), 1_000_000.0))
            rotate_storage()
        config_save()
        return {"ok": True, "config": CFG}
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=400,
                            content={"ok": False, "detail": str(e)})


@app.post("/api/config/reload")
def api_config_reload():
    # живой захват — рантайм-режим: перечитывание YAML его не останавливает
    config_load()
    rotate_storage()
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


@app.post("/api/save/wav")
def api_save_wav(body: dict = Body(default_factory=dict)):
    """Сохранить выбранный участок WAV в data/saved (вне ротации).

    Приоритет — lossless-копия исходных декодированных отсчётов (без
    gain/remove_dc/клиппинга). Для старых записей без неё — обработанный WAV.
    """
    source = str(body.get("source") or "latest")
    lossless_used = False
    if source == "session":
        with S.lock:
            s = dict(S.session) if S.session else None
        if not s or int(s.get("samples") or 0) <= 0:
            return JSONResponse(status_code=400,
                                content={"ok": False, "detail": "нет записи"})
        ll = s.get("lossless_wav")
        ll_path = (AUDIO_DIR / str(ll)) if ll else None
        if ll_path and ll_path.is_file():
            samples, rate = _read_wav_file(ll_path)
            lossless_used = True
        else:
            samples = _read_session_samples(s)
            rate = float(s.get("rate_hz") or 0.0)
        base = str(s.get("id") or "session")
    else:
        with S.lock:
            latest = dict(S.latest) if S.latest else None
        if not latest or not latest.get("wav"):
            return JSONResponse(status_code=400,
                                content={"ok": False, "detail": "нет захвата"})
        ll = latest.get("lossless_wav")
        ll_path = (AUDIO_DIR / str(ll)) if ll else None
        if ll_path and ll_path.is_file():
            samples, rate = _read_wav_file(ll_path)
            lossless_used = True
        else:
            wav_path = AUDIO_DIR / str(latest["wav"])
            if not wav_path.is_file():
                return JSONResponse(status_code=404,
                                    content={"ok": False,
                                             "detail": "WAV не найден (удалён ротацией?)"})
            samples, rate = _read_wav_file(wav_path)
        base = f"latest_{latest.get('id', 0)}"
    if samples.size == 0 or rate <= 0:
        return JSONResponse(status_code=400,
                            content={"ok": False, "detail": "пустой WAV"})
    duration = samples.size / rate
    try:
        start_s = max(0.0, min(float(body.get("start_s") or 0.0), duration))
        end_s = duration if body.get("end_s") is None else float(body.get("end_s"))
        end_s = max(0.0, min(end_s, duration))
    except (TypeError, ValueError):
        return JSONResponse(status_code=400,
                            content={"ok": False, "detail": "плохие start_s/end_s"})
    if end_s <= start_s + 1e-9:
        return JSONResponse(status_code=400,
                            content={"ok": False, "detail": "пустой выбранный участок"})
    i0 = int(round(start_s * rate))
    i1 = int(round(end_s * rate))
    i0 = max(0, min(i0, samples.size - 1))
    i1 = max(i0 + 1, min(i1, samples.size))
    out = _save_wav_copy(
        samples[i0:i1], rate,
        f"{base}_{'lossless_' if lossless_used else ''}"
        f"{int(round(start_s * 1000))}-{int(round(end_s * 1000))}ms")
    console_add(f"сохранён WAV участка {start_s:.3f}–{end_s:.3f} с "
                f"({'lossless' if lossless_used else 'обработанный'}): {out['file']}")
    return {"ok": True, **out, "source": source, "lossless": lossless_used,
            "start_s": round(start_s, 4), "end_s": round(end_s, 4)}


@app.post("/api/save/raw")
def api_save_raw(body: dict = Body(default_factory=dict)):
    """Сохранить raw .sr выбранного участка в data/saved.

    Raw хранится чанками; если участок покрывает чанк не полностью, из .sr
    вырезаются исходные слова (samplerate/probes не меняются). Полный чанк
    копируется как есть. Никакого пересчёта/даунсэмплинга нет.
    """
    source = str(body.get("source") or "latest")
    try:
        start_s = max(0.0, float(body.get("start_s") or 0.0))
        end_s = None if body.get("end_s") is None else float(body.get("end_s"))
    except (TypeError, ValueError):
        return JSONResponse(status_code=400,
                            content={"ok": False, "detail": "плохие start_s/end_s"})
    items: list[tuple[Path, dict]] = []
    base = "latest"
    if source == "session":
        with S.lock:
            s = dict(S.session) if S.session else None
        if not s:
            return JSONResponse(status_code=400,
                                content={"ok": False, "detail": "нет записи"})
        base = str(s.get("id") or "session")
        for rf in s.get("raw_files") or []:
            if not isinstance(rf, dict):
                continue
            a = float(rf.get("at_s") or 0.0)
            d = float(rf.get("duration_s") or 0.0)
            if d <= 0 or a + d <= start_s:
                continue
            if end_s is not None and not (a < end_s):
                continue
            sel_a = max(start_s, a)
            sel_b = min(a + d, end_s if end_s is not None else a + d)
            if sel_b <= sel_a:
                continue
            f = Path(str(rf.get("file") or ""))
            if f.is_file():
                items.append((f, {
                    "at_s": round(sel_a, 4),
                    "duration_s": round(sel_b - sel_a, 4),
                    "_frac": ((sel_a - a) / d, (sel_b - a) / d),
                }))
        if not items:
            return JSONResponse(status_code=404,
                                content={"ok": False,
                                         "detail": "raw-файлов для участка нет (удалены ротацией?)"})
    else:
        with S.lock:
            latest = dict(S.latest) if S.latest else None
        if not latest or not latest.get("file"):
            return JSONResponse(status_code=400,
                                content={"ok": False, "detail": "нет захвата"})
        f = Path(str(latest["file"]))
        if not f.is_file():
            return JSONResponse(status_code=404,
                                content={"ok": False,
                                         "detail": "raw-файл не найден (удалён ротацией?)"})
        d = float(latest.get("duration_s") or 0.0)
        if d <= 0:
            sel_a, sel_b = 0.0, 0.0
        else:
            sel_a = max(0.0, min(start_s, d))
            sel_b = min(d, end_s if end_s is not None else d)
        if sel_b <= sel_a:
            return JSONResponse(status_code=400,
                                content={"ok": False, "detail": "пустой выбранный участок"})
        items = [(f, {
            "at_s": round(sel_a, 4),
            "duration_s": round(sel_b - sel_a, 4),
            "_frac": ((sel_a / d) if d > 0 else 0.0,
                      (sel_b / d) if d > 0 else 1.0),
        })]
        base = f"latest_{latest.get('id', 0)}"
    SAVED_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    out_files = []
    trimmed_count = 0
    for idx, (f, meta) in enumerate(items):
        frac0, frac1 = meta.pop("_frac")
        save_a = float(meta["at_s"])
        save_b = save_a + float(meta["duration_s"])
        full = frac0 <= 0.0005 and frac1 >= 0.9995
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", f.name)
        if full:
            name = f"raw_{base}_{stamp}_{safe}"
        else:
            name = (f"raw_{base}_{stamp}_"
                    f"{int(round(save_a * 1000))}-"
                    f"{int(round(save_b * 1000))}ms.sr")
        dst = SAVED_DIR / name
        if dst.exists():
            name = f"{dst.stem}_{idx}{dst.suffix}"
            dst = SAVED_DIR / name
        try:
            info = _slice_sr_file(f, dst, frac0, frac1)
        except Exception as e:  # noqa: BLE001
            console_add(f"raw не сохранён {f.name}: {e}", "error")
            continue
        if info.get("trimmed"):
            trimmed_count += 1
        out_files.append({
            "file": name, "url": f"/api/saved/{name}",
            "bytes": dst.stat().st_size, "source_file": str(f),
            "at_s": meta["at_s"], "duration_s": meta["duration_s"],
            "trimmed": bool(info.get("trimmed")),
            "samplerate_hz": info.get("samplerate_hz"),
            "samples": info.get("samples"),
        })
    if not out_files:
        return JSONResponse(status_code=500,
                            content={"ok": False, "detail": "не удалось сохранить raw"})
    console_add(f"сохранено raw-файлов: {len(out_files)} ({base}, "
                f"обрезано: {trimmed_count})")
    return {"ok": True, "source": source, "files": out_files}


def _as_int(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


@app.post("/api/raw/window")
def api_raw_window(body: dict = Body(default_factory=dict)):
    """Сырой срез I2S-линий вокруг выбранного времени WAV-графика.

    Читает только локальные части .sr (не весь 20-с поток) и возвращает
    уровни BCLK/WS/SD/SD_TX на частоте захвата, границы/слова кадров и
    значение в маркере.
    """
    source = str(body.get("source") or "latest")
    try:
        time_s = float(body.get("time_s") or 0.0)
        half_frames = max(1, min(int(body.get("half_frames") or 4), 64))
    except (TypeError, ValueError):
        return JSONResponse(status_code=400,
                            content={"ok": False, "detail": "плохие time_s/half_frames"})
    with S.lock:
        sess = dict(S.session) if S.session else None
        latest = dict(S.latest) if S.latest else None
    base = "latest"
    raw_file_value = None
    local_time = 0.0
    chunk_dur = 0.0
    marker_audio_time = time_s
    if source == "session":
        s = sess
        if not s:
            return JSONResponse(status_code=400,
                                content={"ok": False, "detail": "нет записи"})
        sid = body.get("session_id")
        if sid and str(sid) != str(s.get("id")):
            return JSONResponse(status_code=409,
                                content={"ok": False,
                                         "detail": "открытая запись уже не является последней"})
        chosen = None
        for rf in s.get("raw_files") or []:
            if not isinstance(rf, dict):
                continue
            a = float(rf.get("at_s") or 0.0)
            d = float(rf.get("duration_s") or 0.0)
            if d > 0 and a <= time_s < a + d:
                chosen = (rf, a, d)
                break
        if not chosen:
            return JSONResponse(status_code=409,
                                content={"ok": False,
                                         "detail": "в этой точке разрыв между чанками — raw недоступен"})
        rf, at_s, chunk_dur = chosen
        raw_file_value = rf.get("file")
        local_time = max(0.0, time_s - at_s)
        base = str(s.get("id") or "session")
        audio_rate = float(s.get("rate_hz") or 0.0)
        input_line = str(s.get("input") or "sd")
        signals = s.get("signals") or {}
        bits_per_frame = int(s.get("bits_per_frame") or 0)
        slot_bits = int(s.get("slot_bits") or 0)
        offset = _as_int(s.get("offset"), 1)
        channel_used = s.get("channel_used")
    else:
        if not latest:
            return JSONResponse(status_code=400,
                                content={"ok": False, "detail": "нет захвата"})
        raw_file_value = body.get("file") or latest.get("file")
        def pick(key, default=None):
            if body.get(key) not in (None, ""):
                return body.get(key)
            return latest.get(key, default)
        chunk_dur = float(pick("duration_s", 0.0) or 0.0)
        local_time = max(0.0, min(time_s, chunk_dur if chunk_dur > 0 else time_s))
        audio_rate = float(pick("rate_hz", 0.0) or 0.0)
        input_line = str(pick("input", "sd") or "sd")
        signals = pick("signals", {}) or {}
        bits_per_frame = int(pick("bits_per_frame", 0) or 0)
        slot_bits = int(pick("slot_bits", 0) or 0)
        offset = _as_int(pick("offset", 1), 1)
        channel_used = pick("channel_used")
        base = f"latest_{latest.get('id', 0)}"
    if not raw_file_value:
        return JSONResponse(status_code=404,
                            content={"ok": False, "detail": "у этого захвата нет raw"})
    try:
        path = _resolve_sr_file(str(raw_file_value))
        info = _sr_info(path)
    except Exception as e:  # noqa: BLE001
        return JSONResponse(status_code=404,
                            content={"ok": False, "detail": str(e)})
    capture_rate = float(info["rate"])
    if capture_rate <= 0 or audio_rate <= 0:
        return JSONResponse(status_code=400,
                            content={"ok": False, "detail": "неизвестна частота"})
    raw_period = capture_rate / audio_rate
    n_total = int(info["samples"])
    if n_total <= 0:
        return JSONResponse(status_code=404,
                            content={"ok": False, "detail": "raw пуст"})
    est = int(round(local_time * capture_rate))
    est = max(0, min(est, n_total - 1))
    sig = signals or ((CFG.get("analyzer") or {}).get("signals") or {})
    keys = ("bclk", "ws", "sd", "es8311_adc", "sd_tx")
    line_names = {"bclk": "BCLK", "ws": "WS", "sd": "SD",
                  "es8311_adc": "ES8311 ADC", "sd_tx": "SD TX"}
    line_channels: dict[str, int] = {}
    for key in keys:
        ch = _as_int(sig.get(key))
        if ch is not None:
            line_channels[key] = ch
    if not line_channels:
        return JSONResponse(status_code=400,
                            content={"ok": False, "detail": "в конфиге нет линий I2S"})
    want = set(line_channels.values())
    margin_frames = half_frames + 2
    pre_start = max(0, est - int(round(margin_frames * raw_period)))
    pre_count = min(n_total - pre_start,
                    int(round((2 * margin_frames + 1) * raw_period)) + 8)
    pre = _load_sr_slice(path, pre_start, pre_count, want=want)
    ws_ch = line_channels.get("ws")
    ws_left = int(body.get("ws_left_level")
                  if body.get("ws_left_level") is not None
                  else ((CFG.get("analyzer") or {}).get("ws_left_level") or 0))
    marker_global = est
    if ws_ch is not None and ws_ch in pre["channels"]:
        starts = _level_starts(pre["channels"][ws_ch], ws_left)
        if starts.size:
            target = est - pre_start
            k = int(np.argmin(np.abs(starts.astype(np.int64) - target)))
            marker_global = pre_start + int(starts[k])
    radius = half_frames * raw_period
    f0 = max(pre_start, int(round(marker_global - radius)))
    f1 = min(pre_start + int(pre["samples"]),
             int(round(marker_global + radius)) + 1)
    if f1 <= f0:
        return JSONResponse(status_code=404,
                            content={"ok": False, "detail": "пустой raw-срез"})
    a, b = f0 - pre_start, f1 - pre_start
    channels_final = {k: v[a:b] for k, v in pre["channels"].items()}
    words_final = pre["words"][a:b]
    marker_local = max(0, min(int(marker_global - f0), int(words_final.size) - 1))
    lines_out = []
    for key in keys:
        ch = line_channels.get(key)
        if ch is None or ch not in channels_final:
            continue
        bits = channels_final[ch]
        lines_out.append({
            "key": key, "label": line_names[key], "channel": ch,
            "bits": bits.astype(int).tolist(),
        })
    frames = _frames_from_bits(
        channels_final, line_channels.get("bclk"), line_channels.get("ws"),
        line_channels.get(input_data_key(input_line)),
        ws_left, bits_per_frame, slot_bits, offset)
    marker_frame = None
    for fr in frames:
        if fr["start"] <= marker_local < fr["end"]:
            marker_frame = fr
            break
    if marker_frame is None and frames:
        marker_frame = min(frames, key=lambda fr: abs(fr["start"] - marker_local))
    return {
        "ok": True, "source": source, "file": str(path),
        "capture_rate_hz": capture_rate, "rate_hz": audio_rate,
        "half_frames": half_frames, "bits_per_frame": bits_per_frame,
        "slot_bits": slot_bits, "offset": offset, "input": input_line,
        "channel_used": channel_used,
        "window_start_sample": f0, "window_samples": int(words_final.size),
        "marker_sample": marker_global, "marker_local": marker_local,
        "marker_audio_time_s": marker_audio_time,
        "marker_word": int(words_final[marker_local]),
        "marker_left": marker_frame["left"] if marker_frame else None,
        "marker_right": marker_frame["right"] if marker_frame else None,
        "marker_frame_start_sample": (f0 + marker_frame["start"]) if marker_frame else None,
        "lines": lines_out, "frames": frames,
    }


@app.get("/api/saved/info")
def api_saved_info():
    """Абсолютный путь к папке, куда кнопки 💾 WAV/raw складывают файлы."""
    SAVED_DIR.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "path": str(SAVED_DIR.resolve()),
            "relative": "03_gui-i2s_audio/data/saved"}


@app.get("/api/saved/{name}")
def api_saved(name: str):
    if not SAVED_RE.fullmatch(name):
        return JSONResponse(status_code=404, content={"ok": False, "detail": "bad name"})
    p = SAVED_DIR / name
    if not p.is_file():
        return JSONResponse(status_code=404, content={"ok": False, "detail": "нет файла"})
    media = "audio/wav" if p.suffix.lower() == ".wav" else "application/octet-stream"
    return FileResponse(p, media_type=media,
                        headers={"Cache-Control": "no-store, max-age=0"})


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
    rotate_storage()
    hist_max = max(1, min(int((CFG.get("ui") or {}).get("history") or 30), 50))
    S.history = deque(S.history, maxlen=hist_max)
    console_add(f"сервис запущен: http://{args.host}:{args.port}, "
                f"супервизор {sup_url()}, конфиг {CONFIG_FILE}")
    cfg = uvicorn.Config(app, host=args.host, port=args.port, log_level="warning")
    SERVER = uvicorn.Server(cfg)
    SERVER.run()


if __name__ == "__main__":
    main()

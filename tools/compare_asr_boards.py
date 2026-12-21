#!/usr/bin/env python3
"""Сравнить распознанные фразы STM32 (локальный Vosk на YPC) и ESP32 (ops ASR).

Скрипт не запускает и не настраивает ассистентов — он читает уже работающие
webui :8077 (STM32, local Vosk) и :8078 (ESP32, ops) и сохраняет новые фразы.

Пример:
    .venv/bin/python tools/compare_asr_boards.py --seconds 60 --clear
    .venv/bin/python tools/compare_asr_boards.py --seconds 0   # до Ctrl+C
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STM_STATE = "http://127.0.0.1:8077/api/assistant/state"
ESP_STATE = "http://127.0.0.1:8078/api/assistant/state"
STM_CLEAR = "http://127.0.0.1:8077/api/assistant/clear"
ESP_CLEAR = "http://127.0.0.1:8078/api/assistant/clear"
OUT_DIR = ROOT / "data" / "compare"


def http(url: str, method: str = "GET", payload: dict | None = None,
         timeout: float = 5.0):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def get_state(url: str) -> dict:
    try:
        return http(url)
    except Exception as e:                           # noqa: BLE001
        return {"ok": False, "detail": str(e)}


def clear_both() -> None:
    for url in (STM_CLEAR, ESP_CLEAR):
        try:
            http(url, "POST", {})
        except Exception as e:                       # noqa: BLE001
            print(f"[warn] clear {url}: {e}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=60.0,
                    help="длительность сбора; 0 — до Ctrl+C")
    ap.add_argument("--interval", type=float, default=0.5)
    ap.add_argument("--clear", action="store_true",
                    help="очистить списки фраз перед началом")
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    a = ap.parse_args()

    st_stm = get_state(STM_STATE)
    st_esp = get_state(ESP_STATE)
    if not st_stm.get("ok"):
        print(f"STM32 webui не отвечает: {st_stm.get('detail')}")
        print("Запусти сервис STM32: curl -X POST "
              "http://127.0.0.1:8095/api/services/stm32/start -d '{}'")
        return 2
    if not st_esp.get("ok"):
        print(f"ESP32 webui не отвечает: {st_esp.get('detail')}")
        return 2
    if not st_stm.get("running"):
        print("[warn] STM32 assistant не запущен")
    if not st_esp.get("running"):
        print("[warn] ESP32 assistant не запущен")
    if st_esp.get("asr_backend") != "ops":
        print(f"[warn] ESP32 ASR backend = {st_esp.get('asr_backend')!r}, ожидается 'ops'")
    if a.clear:
        clear_both()

    seen = {"stm32": set(), "esp32": set()}
    rows = {"stm32": [], "esp32": []}
    t_start = time.time()
    try:
        while a.seconds <= 0 or time.time() - t_start < a.seconds:
            for key, url in (("stm32", STM_STATE), ("esp32", ESP_STATE)):
                st = get_state(url)
                if not st.get("ok"):
                    continue
                for p in st.get("phrases") or []:
                    text = str(p.get("text") or "")
                    stamp = str(p.get("t") or "")
                    k = (stamp, text)
                    if k in seen[key] or not text:
                        continue
                    seen[key].add(k)
                    rows[key].append({"t": stamp, "text": text,
                                      "cmd": p.get("cmd")})
            time.sleep(max(0.1, a.interval))
    except KeyboardInterrupt:
        print("\n[stop] Ctrl+C, сохраняю собранное")

    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    base = out_dir / f"asr_compare_{stamp}"
    data = {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "duration_s": round(time.time() - t_start, 1),
        "stm32": {
            "source": "STM32 microphone",
            "backend": "local Vosk (YPC)",
            "phrases": rows["stm32"],
        },
        "esp32": {
            "source": "ESP32 microphone",
            "backend": st_esp.get("asr_backend"),
            "phrases": rows["esp32"],
        },
    }
    base.with_suffix(".json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# Сравнение распознавания STM32 / ESP32",
        "",
        f"Собрано: {data['generated']}, длительность: {data['duration_s']} с",
        "",
        f"## STM32 — локальный Vosk (YPC), {len(rows['stm32'])} фраз",
        "",
    ]
    for p in rows["stm32"]:
        lines.append(f"- `{p['t']}` {p['text']}" +
                     (f"  → {p['cmd']}" if p.get("cmd") else ""))
    lines += [
        "",
        f"## ESP32 — ops ASR, {len(rows['esp32'])} фраз",
        "",
    ]
    for p in rows["esp32"]:
        lines.append(f"- `{p['t']}` {p['text']}" +
                     (f"  → {p['cmd']}" if p.get("cmd") else ""))
    # Списки STM32 и ESP32 намеренно не сводятся в одну строку по индексу:
    # пропуск одной фразы сдвигает весь хвост и сравнение становится ложным.
    # Точное сопоставление — по таймкодам/вручную.
    base.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"STM32: {len(rows['stm32'])} фраз")
    print(f"ESP32: {len(rows['esp32'])} фраз")
    print(f"JSON:  {base.with_suffix('.json')}")
    print(f"Отчёт: {base.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

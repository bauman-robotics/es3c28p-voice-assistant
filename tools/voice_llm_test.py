#!/usr/bin/env python3
"""Автотест голосового LLM: звуковая карта → ESP32 → LLM → TTS → запись STM32.

Результаты (report.md, report.json, audio/*.wav, questions/*.wav, config.yaml)
складываются в одну папку.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import wave
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "webui"))


def get_json(url: str, timeout: float = 15.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def post_json(url: str, body: dict, timeout: float = 60.0):
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def wait_assistant(esp: str, timeout: float = 30.0):
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        try:
            last = get_json(esp + "/api/assistant/state", 5)
            if (last.get("running") and last.get("ready") and
                    not last.get("loading") and not last.get("llm_busy") and
                    not last.get("paused")):
                return last
        except Exception:
            pass
        time.sleep(0.2)
    return last


def start_recording(stm: str, ms: int, gain: int):
    box = {"result": None, "error": None}

    def run():
        try:
            box["result"] = post_json(stm + "/api/mic/record",
                                      {"ms": int(ms), "gain": int(gain)},
                                      timeout=ms / 1000.0 + 30)
        except Exception as e:  # noqa: BLE001
            box["error"] = str(e)

    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th, box


def download_stm_audio(stm: str, name: str, dst: Path) -> None:
    url = f"{stm}/api/mic/file/{urllib.parse.quote(name)}"
    with urllib.request.urlopen(url, timeout=30) as r:
        dst.write_bytes(r.read())


def analyze_wav(path: Path, threshold: float, gap_min: float,
                post_start: float | None = None, post_len: float = 1.2,
                response_start: float | None = None,
                response_end: float | None = None):
    with wave.open(str(path), "rb") as w:
        fs = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32)
    duration = len(x) / fs
    hop = max(1, int(fs * 0.02))
    rms = np.array([float(np.sqrt(np.mean(x[i:i + hop] ** 2)))
                    for i in range(0, len(x) - hop, hop)])
    on = rms > threshold
    segs = []
    st = None
    for i, v in enumerate(list(on) + [False]):
        if v and st is None:
            st = i
        if not v and st is not None:
            if (i - st) * 0.02 >= 0.08:
                segs.append((st * 0.02, i * 0.02))
            st = None
    gaps = []
    for a, b in zip(segs, segs[1:]):
        g = b[0] - a[1]
        if g >= gap_min:
            gaps.append(round(g, 2))
    response_gaps = []
    if response_start is not None and response_end is not None:
        ri0 = max(0, int(response_start / 0.02))
        ri1 = min(len(rms), int(response_end / 0.02))
        ran = rms[ri0:ri1]
        if len(ran):
            ron = ran > threshold
            rsegs = []
            st2 = None
            for i, v in enumerate(list(ron) + [False]):
                if v and st2 is None:
                    st2 = i
                if not v and st2 is not None:
                    if (i - st2) * 0.02 >= 0.05:
                        rsegs.append((st2 * 0.02, i * 0.02))
                    st2 = None
            for a, b in zip(rsegs, rsegs[1:]):
                g = b[0] - a[1]
                if g >= gap_min:
                    response_gaps.append(round(g, 2))
    post_rms = None
    post_quiet = None
    if post_start is not None:
        i0 = int(max(0, post_start) / 0.02)
        i1 = int(min(duration, post_start + post_len) / 0.02)
        if i1 > i0:
            vals = rms[i0:i1]
            if len(vals):
                post_rms = round(float(np.mean(vals)), 1)
                post_quiet = bool(post_rms < threshold)
    return {
        "duration_s": round(duration, 2),
        "speech_segments": [[round(a, 2), round(b, 2)] for a, b in segs],
        "gaps_over_min_s": gaps,
        "max_gap_s": max(gaps) if gaps else 0.0,
        "response_gaps_s": response_gaps,
        "response_max_gap_s": max(response_gaps) if response_gaps else 0.0,
        "post_answer_rms": post_rms,
        "post_answer_quiet": post_quiet,
        "rms_threshold": threshold,
    }


def make_question_audio(text: str, path: Path) -> float:
    # Piper для вопроса, чтобы не зависеть от тестируемого TTS.
    from tts import synthesize
    x, rate = synthesize("piper", text)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.asarray(x, dtype="<i2").tobytes())
    return len(x) / rate


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "tools" / "voice_llm_test.yaml"))
    ap.add_argument("--out")
    args = ap.parse_args()
    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8")) or {}
    out = Path(args.out) if args.out else (
        ROOT / str(cfg.get("results_dir", "data/voice_tests")) /
        time.strftime("%Y%m%d_%H%M%S"))
    out.mkdir(parents=True, exist_ok=True)
    (out / "audio").mkdir(exist_ok=True)
    (out / "questions").mkdir(exist_ok=True)
    (out / "config.yaml").write_text(
        yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")

    esp = str(cfg["assistant_url"]).rstrip("/")
    stm = str(cfg["stm32_url"]).rstrip("/")
    try:
        post_json(stm + "/api/port", {"device": str(cfg["stm32_port"])})
    except Exception:
        pass

    # Сохраняем исходные настройки, чтобы вернуть их после теста.
    orig_state = get_json(esp + "/api/assistant/state")
    orig_llm_mode = bool(orig_state.get("llm_mode"))
    orig_tts = orig_state.get("tts_engine") or "piper"
    try:
        orig_prompt = get_json(esp + "/api/llm/state").get("prompt_key") or "neutral"
    except Exception:
        orig_prompt = "neutral"
    if not orig_state.get("running"):
        # Если ассистент выключен, запускаем его; параметры берём из состояния.
        post_json(esp + "/api/assistant/start", {
            "gain": 5, "cmds": bool(orig_state.get("cmds_on")),
            "screen": 2, "clipboard": False,
            "model": orig_state.get("model_name") or None,
            "llm_mode": True, "tts_engine": orig_tts,
            "asr_backend": orig_state.get("asr_backend") or "local",
        }, timeout=30)
    if cfg.get("prompt_key"):
        post_json(esp + "/api/llm/prompt", {"key": str(cfg["prompt_key"])})
    if cfg.get("clear_history", True):
        try:
            post_json(esp + "/api/llm/clear", {})
        except Exception:
            pass
    post_json(esp + "/api/assistant/settings", {
        "gain": int(orig_state.get("gain", 5)),
        "cmds": bool(orig_state.get("cmds_on")),
        "screen": 2, "clipboard": False,
        "llm_mode": True,
        "tts_engine": cfg["engines"][0],
    })
    time.sleep(float(cfg.get("startup_wait_s", 2.5)))

    report = {"date": time.strftime("%Y-%m-%d %H:%M:%S"),
              "config": cfg, "tone": None, "turns": [], "output": str(out)}
    # Проверка тракта: непрерывный тон с ESP32.
    tone = None
    if cfg.get("tone_check", False):
        try:
            wait_assistant(esp, 20)
            rec = start_recording(stm, int(cfg.get("tone_record_ms", 6000)),
                                  int(cfg.get("stm32_gain", 5)))
            time.sleep(0.8)
            post_json(esp + "/api/speaker/tone", {
                "freq": cfg.get("tone_freq", 1000),
                "sec": cfg.get("tone_sec", 3),
                "amp": cfg.get("tone_amp", 0.5)})
            rec[0].join(timeout=30)
            if rec[1].get("result"):
                name = rec[1]["result"]["file"]
                dst = out / "audio" / "tone.wav"
                download_stm_audio(stm, name, dst)
                a = analyze_wav(dst, float(cfg.get("silence_rms_threshold", 600)),
                                float(cfg.get("gap_min_s", 0.25)))
                tone = {"file": str(dst), **a}
        except Exception as e:  # noqa: BLE001
            tone = {"error": str(e)}
    report["tone"] = tone

    questions = [str(x) for x in cfg.get("questions", [])]
    engines = [str(x) for x in cfg.get("engines", [])]
    # Аудио вопросов готовим заранее (Piper).
    qfiles = {}
    for qi, q in enumerate(questions, 1):
        p = out / "questions" / f"q{qi}.wav"
        make_question_audio(q, p)
        qfiles[qi] = p

    for engine in engines:
        post_json(esp + "/api/assistant/settings", {
            "gain": int(orig_state.get("gain", 5)),
            "cmds": bool(orig_state.get("cmds_on")),
            "screen": 2, "clipboard": False,
            "llm_mode": True, "tts_engine": engine,
        })
        time.sleep(float(cfg.get("engine_warmup_s", 2.0)))
        for qi, question in enumerate(questions, 1):
            entry = {"engine": engine, "q": qi, "question": question}
            try:
                wait_assistant(esp, 20)
                st = get_json(esp + "/api/assistant/state")
                old_finished = float(st.get("llm_finished_at") or 0)
                rec = start_recording(stm, int(cfg.get("record_ms", 30000)),
                                      int(cfg.get("stm32_gain", 5)))
                t_rec_start = time.time()
                time.sleep(0.8)
                subprocess.run([
                    "paplay", "--volume", str(cfg.get("play_volume", 65536)),
                    str(qfiles[qi])], check=False)
                t_question_end = time.time()
                answer = None
                deadline = time.time() + float(cfg.get("answer_timeout_s", 24))
                while time.time() < deadline:
                    s = get_json(esp + "/api/assistant/state")
                    if (float(s.get("llm_finished_at") or 0) > old_finished
                            and not s.get("llm_busy")):
                        answer = s
                        break
                    time.sleep(0.15)
                entry["question_end"] = t_question_end
                entry["answer_done"] = bool(answer)
                if answer:
                    phrases = answer.get("phrases") or []
                    if phrases:
                        entry["recognized"] = phrases[-1].get("text") or ""
                    entry["reply"] = answer.get("llm_reply") or ""
                    entry["timings_ms"] = {
                        "asr": round((float(answer.get("llm_started_at") or 0) -
                                      t_question_end) * 1000),
                        "llm": round((float(answer.get("llm_answered_at") or 0) -
                                      float(answer.get("llm_started_at") or 0)) * 1000),
                        "tts": round((float(answer.get("llm_finished_at") or 0) -
                                      float(answer.get("llm_tts_started_at") or 0)) * 1000),
                        "total": round((float(answer.get("llm_finished_at") or 0) -
                                        t_question_end) * 1000),
                    }
                    entry["llm_finished_at"] = answer.get("llm_finished_at")
                    entry["tts_started_at"] = answer.get("llm_tts_started_at")
                    entry["llm_status"] = answer.get("llm_status")
                    entry["llm_error"] = answer.get("llm_error")
                rec[0].join(timeout=float(cfg.get("record_ms", 30000)) / 1000.0 + 40)
                if rec[1].get("result"):
                    rname = rec[1]["result"]["file"]
                    dst = out / "audio" / f"{engine}_q{qi}.wav"
                    download_stm_audio(stm, rname, dst)
                    post_start = None
                    if answer:
                        post_start = (float(answer.get("llm_finished_at") or 0) -
                                      t_rec_start +
                                      float(cfg.get("post_answer_margin_s", 0.7)))
                    entry["audio"] = str(dst)
                    response_start = None
                    if answer and answer.get("llm_tts_audio_started_at"):
                        response_start = (float(answer.get("llm_tts_audio_started_at")) -
                                          t_rec_start)
                    response_end = (float(answer.get("llm_finished_at") or 0) -
                                    t_rec_start) if answer else None
                    entry["analysis"] = analyze_wav(
                        dst, float(cfg.get("silence_rms_threshold", 600)),
                        float(cfg.get("gap_min_s", 0.25)),
                        post_start, float(cfg.get("post_answer_window_s", 1.2)),
                        response_start, response_end)
                else:
                    entry["record_error"] = rec[1].get("error")
                time.sleep(float(cfg.get("post_answer_pause_s", 1.5)))
                print(f"[test] {engine} q{qi}: answered={entry['answer_done']} "
                      f"reply={str(entry.get('reply'))[:80]!r}")
            except Exception as e:  # noqa: BLE001
                entry["error"] = str(e)
                print(f"[test] {engine} q{qi}: ERROR {e}")
            report["turns"].append(entry)

    # Восстановить исходные настройки.
    try:
        post_json(esp + "/api/assistant/settings", {
            "gain": int(orig_state.get("gain", 5)),
            "cmds": bool(orig_state.get("cmds_on")),
            "screen": int(orig_state.get("screen", 2)),
            "clipboard": bool(orig_state.get("clipboard")),
            "llm_mode": orig_llm_mode, "tts_engine": orig_tts,
        })
        post_json(esp + "/api/llm/prompt", {"key": orig_prompt})
    except Exception:
        pass

    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    # Человекочитаемый отчёт.
    lines = ["# Отчёт голосового LLM-теста", "",
             f"Дата: {report['date']}", "",
             f"Вопросов: {len(questions)}; голосов: {', '.join(engines)}", ""]
    if tone:
        lines += ["## Проверка тракта", "",
                  f"- файл: `{tone.get('file','')}`",
                  f"- длительность: {tone.get('duration_s','?')} с",
                  f"- gaps: {tone.get('gaps_over_min_s','?')}",
                  f"- max gap: {tone.get('max_gap_s','?')} с", ""]
    lines += ["## Сводка по голосам", "",
              "| голос | ответов | ASR, мс | LLM, мс | TTS, мс | всего, мс | max gap ответа, с | тишина после ответа |",
              "|---|---:|---:|---:|---:|---:|---:|---|"]
    for engine in engines:
        rows = [t for t in report["turns"] if t["engine"] == engine and t.get("answer_done")]
        if not rows:
            lines.append(f"| {engine} | 0 | — | — | — | — | — | — |")
            continue
        def avg(k):
            vals = [t["timings_ms"][k] for t in rows if t.get("timings_ms")]
            return round(sum(vals) / len(vals)) if vals else "—"
        quiet = [t.get("analysis", {}).get("post_answer_quiet") for t in rows]
        quiet_s = f"{sum(v is True for v in quiet)}/{len(quiet)}"
        gaps = [t.get("analysis", {}).get("response_max_gap_s", 0.0) for t in rows]
        gap_s = round(sum(gaps) / len(gaps), 2) if gaps else 0.0
        lines.append(f"| {engine} | {len(rows)} | {avg('asr')} | {avg('llm')} | "
                     f"{avg('tts')} | {avg('total')} | {gap_s} | {quiet_s} |")
    lines += ["", "## Детали", "",
              "| голос | № | ответ | ASR, мс | LLM, мс | TTS, мс | всего, мс | max gap ответа, с | тишина |",
              "|---|---:|---|---:|---:|---:|---:|---:|---|"]
    for t in report["turns"]:
        tm = t.get("timings_ms") or {}
        an = t.get("analysis") or {}
        lines.append(
            f"| {t['engine']} | {t['q']} | {str(t.get('reply',''))[:70].replace('|',' ')} | "
            f"{tm.get('asr','—')} | {tm.get('llm','—')} | {tm.get('tts','—')} | "
            f"{tm.get('total','—')} | {an.get('response_max_gap_s','—')} | "
            f"{an.get('post_answer_quiet','—')} |")
    lines += ["", "## Примечания", "",
              "- `ASR` — от конца проигрывания вопроса до старта LLM;",
              "- `LLM` — время ответа DeepSeek;",
              "- `TTS` — синтез + воспроизведение;",
              "- `тишина` — RMS после окончания ответа ниже порога;",
              "- max gap ответа — самый длинный тихий промежуток внутри речи TTS;",
              "- естественные паузы TTS тоже считаются gap;",
              "- тишина после ответа — RMS в окне после llm_finished_at ниже порога.", ""]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"[test] done: {out / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

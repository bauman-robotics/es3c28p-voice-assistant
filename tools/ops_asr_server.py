#!/usr/bin/env python3
"""ASR-сервер для режима «распознавание на ops» (Vosk small, 16 кГц).

Запуск:
  .venv/bin/python asr_server.py --port 18080
API:
  GET  /health
  POST /session
  POST /feed?id=...   тело: PCM s16le mono 16 кГц
  POST /end?id=...
"""
from __future__ import annotations

import argparse
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import vosk

ROOT = Path(__file__).resolve().parent
DEFAULT_MODEL = ROOT / "vosk" / "vosk-model-small-ru-0.22"
MAX_BODY = 1024 * 1024
SESSION_TTL = 300.0


class Asr:
    def __init__(self, model_path: Path):
        vosk.SetLogLevel(-1)
        self.model = vosk.Model(str(model_path))
        self.model_name = model_path.name
        self.sessions: dict[str, dict] = {}
        self.lock = threading.Lock()

    def _drop_old(self) -> None:
        now = time.time()
        for sid, sess in list(self.sessions.items()):
            if now - sess["last"] > SESSION_TTL:
                self.sessions.pop(sid, None)

    def new_session(self) -> str:
        with self.lock:
            self._drop_old()
            sid = secrets.token_hex(12)
            self.sessions[sid] = {
                "rec": vosk.KaldiRecognizer(self.model, 16000),
                "last": time.time(),
            }
            return sid

    def feed(self, sid: str, pcm: bytes) -> dict:
        with self.lock:
            sess = self.sessions.get(sid)
            if not sess:
                return {"ok": False, "error": "нет сессии"}
            sess["last"] = time.time()
            rec = sess["rec"]
            try:
                done = rec.AcceptWaveform(pcm)
            except Exception as e:                       # noqa: BLE001
                return {"ok": False, "error": str(e)}
            if done:
                data = json.loads(rec.Result())
                return {"ok": True, "done": True,
                        "final": (data.get("text") or "").strip(),
                        "partial": ""}
            data = json.loads(rec.PartialResult())
            return {"ok": True, "done": False, "final": "",
                    "partial": (data.get("partial") or "").strip()}

    def end(self, sid: str) -> dict:
        with self.lock:
            sess = self.sessions.pop(sid, None)
            if not sess:
                return {"ok": False, "error": "нет сессии"}
            try:
                data = json.loads(sess["rec"].FinalResult())
            except Exception as e:                       # noqa: BLE001
                return {"ok": False, "error": str(e)}
            return {"ok": True, "text": (data.get("text") or "").strip()}


class Handler(BaseHTTPRequestHandler):
    service: Asr = None

    def log_message(self, fmt, *args):               # noqa: A003
        pass

    def _send(self, obj: dict, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _query(self):
        q = parse_qs(urlparse(self.path).query)
        return (q.get("id") or [""])[0]

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > MAX_BODY:
            raise ValueError("слишком большое тело")
        return self.rfile.read(n) if n else b""

    def do_GET(self):                                # noqa: N802
        if self.path.startswith("/health"):
            self._send({"ok": True, "backend": "vosk",
                        "model": self.service.model_name})
        else:
            self._send({"ok": False, "error": "not found"}, 404)

    def do_POST(self):                               # noqa: N802
        try:
            if self.path.startswith("/session"):
                self._send({"ok": True, "id": self.service.new_session()})
            elif self.path.startswith("/feed"):
                sid = self._query()
                pcm = self._body()
                if len(pcm) % 2:
                    self._send({"ok": False, "error": "PCM должен быть s16le"}, 400)
                    return
                self._send(self.service.feed(sid, pcm))
            elif self.path.startswith("/end"):
                self._send(self.service.end(self._query()))
            else:
                self._send({"ok": False, "error": "not found"}, 404)
        except Exception as e:                       # noqa: BLE001
            self._send({"ok": False, "error": repr(e)}, 500)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=18080)
    ap.add_argument("--model", default=str(DEFAULT_MODEL))
    a = ap.parse_args()
    t0 = time.time()
    Handler.service = Asr(Path(a.model))
    print(f"[asr] model={Handler.service.model_name} load={time.time()-t0:.2f}s "
          f"http://{a.host}:{a.port}", flush=True)
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.daemon_threads = True
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Текстовый чат DeepSeek для голосового проекта.

Ключ — в .secrets/llm.env (не в git), настройки — data/llm_settings*.json,
системный промпт — data/prompts/voice_assistant.yaml.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import yaml

PROJ = Path(__file__).resolve().parent.parent
SECRETS = PROJ / ".secrets" / "llm.env"
SETTINGS_DEFAULT = PROJ / "data" / "llm_settings.default.json"
SETTINGS = PROJ / "data" / "llm_settings.json"
USAGE_LOG = PROJ / "data" / "llm_usage.jsonl"


class LLMError(RuntimeError):
    pass


def _read_env() -> dict[str, str]:
    vals: dict[str, str] = {}
    if SECRETS.is_file():
        for line in SECRETS.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("DEEPSEEK_API_KEY",):
        if os.environ.get(k):
            vals[k] = os.environ[k]
    return vals


def _load_settings() -> dict[str, Any]:
    out: dict[str, Any] = {
        "model": "deepseek-flash",
        "base_url": "https://api.deepseek.com/v1/chat/completions",
        "max_tokens": 250,
        "temperature": 0.4,
        "timeout": 30,
        "history_turns": 6,
        "thinking_disabled": True,
        "prompt_file": "data/prompts/voice_assistant.yaml",
        "prompt_key": "neutral",
        "fallback_reply": "Чего-чего.",
        "fallback_marker": "[[UNCLEAR]]",
        "fallback_enabled": True,
    }
    for path in (SETTINGS_DEFAULT, SETTINGS):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                out.update(data)
        except Exception:                            # noqa: BLE001
            pass
    return out


def _load_prompt_variants(settings: dict[str, Any]) -> list[dict[str, str]]:
    path = PROJ / str(settings["prompt_file"])
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        variants = data.get("prompt_variants") or {}
        return [{"key": str(k), "title": str(v)} for k, v in variants.items()]
    except Exception:                                # noqa: BLE001
        return []


def _load_system(settings: dict[str, Any]) -> str:
    path = PROJ / str(settings["prompt_file"])
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        section = data.get(settings["prompt_key"]) or data.get("neutral") or {}
        text = str(section.get("system") or "").strip()
    except Exception as e:                           # noqa: BLE001
        raise LLMError(f"не прочитан промпт {path}: {e}") from e
    if not text:
        raise LLMError(f"пустой system в {path} [{settings['prompt_key']}]")
    marker = str(settings.get("fallback_marker") or "").strip()
    if settings.get("fallback_enabled", True) and marker:
        text += ("\nЕсли не понял(а) запрос, не задавай длинных уточнений — "
                 f"ответь ровно одной строкой: {marker}")
    return text


def _fallback_if_unclear(reply: str, fallback: str) -> str:
    """Если модель явно не поняла запрос — вернуть короткий ответ из конфига."""
    fb = str(fallback or "").strip()
    if not fb:
        return reply
    low = reply.lower().replace("ё", "е")
    markers = (
        "не совсем понял", "не понял", "не понимаю", "не могу понять",
        "не уверен", "не ясно", "непонятно", "что именно",
        "что вы имеете в виду", "уточните", "поясните",
    )
    return fb if any(m in low for m in markers) else reply


class DeepSeekChat:
    def __init__(self) -> None:
        self.settings = _load_settings()
        self.prompts = _load_prompt_variants(self.settings)
        if self.prompts and not any(
                p["key"] == self.settings.get("prompt_key") for p in self.prompts):
            self.settings["prompt_key"] = self.prompts[0]["key"]
        self.system = _load_system(self.settings)
        self.key = _read_env().get("DEEPSEEK_API_KEY", "")
        self.history: list[dict[str, str]] = []
        self.totals = {
            "requests": 0, "prompt_tokens": 0, "completion_tokens": 0,
            "total_tokens": 0, "prompt_cache_hit_tokens": 0,
            "prompt_cache_miss_tokens": 0, "reasoning_tokens": 0,
        }
        self._lock = asyncio.Lock()

    def state(self) -> dict[str, Any]:
        return {
            "ok": True, "available": bool(self.key),
            "model": self.settings["model"],
            "prompt_key": self.settings["prompt_key"],
            "prompts": self.prompts,
            "max_tokens": self.settings["max_tokens"],
            "fallback_reply": self.settings.get("fallback_reply", ""),
            "fallback_marker": self.settings.get("fallback_marker", ""),
            "fallback_enabled": bool(self.settings.get("fallback_enabled", True)),
            "history_turns": self.settings["history_turns"],
            "history": self.history[-self.settings["history_turns"] * 2:],
            "usage": dict(self.totals),
        }

    def clear(self) -> None:
        self.history.clear()

    def set_prompt(self, key: str) -> str:
        key = (key or "").strip()
        valid = {p["key"] for p in self.prompts}
        if key not in valid:
            raise LLMError(f"неизвестная роль: {key!r}")
        self.settings["prompt_key"] = key
        self.system = _load_system(self.settings)
        return key

    def save_settings(self) -> None:
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps(self.settings, ensure_ascii=False, indent=1),
                            encoding="utf-8")

    def _log_usage(self, usage: dict, elapsed_ms: int, status: str,
                   action: str = "text_chat") -> None:
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "action": action,
            "model": self.settings["model"],
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "prompt_cache_hit_tokens": int(usage.get("prompt_cache_hit_tokens") or 0),
            "prompt_cache_miss_tokens": int(usage.get("prompt_cache_miss_tokens") or 0),
            "reasoning_tokens": int((usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0),
            "duration_ms": elapsed_ms, "status": status,
        }
        try:
            USAGE_LOG.parent.mkdir(parents=True, exist_ok=True)
            with USAGE_LOG.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:                                # noqa: BLE001
            pass

    async def chat(self, text: str, action: str = "text_chat") -> dict[str, Any]:
        text = text.strip()
        if not text:
            raise LLMError("пустое сообщение")
        if not self.key:
            raise LLMError("нет DEEPSEEK_API_KEY в .secrets/llm.env")
        max_turns = max(1, int(self.settings["history_turns"]))
        messages = [{"role": "system", "content": self.system}]
        messages.extend(self.history[-max_turns * 2:])
        messages.append({"role": "user", "content": text})
        payload: dict[str, Any] = {
            "model": self.settings["model"],
            "messages": messages,
            "temperature": float(self.settings["temperature"]),
            "max_tokens": int(self.settings["max_tokens"]),
        }
        if self.settings.get("thinking_disabled"):
            payload["thinking"] = {"type": "disabled"}
        headers = {"Content-Type": "application/json",
                   "Authorization": f"Bearer {self.key}"}
        async with self._lock:
            t0 = time.monotonic()
            try:
                async with httpx.AsyncClient(timeout=float(self.settings["timeout"])) as cl:
                    r = await cl.post(self.settings["base_url"], json=payload,
                                      headers=headers)
            except httpx.TimeoutException as e:
                raise LLMError(f"DeepSeek: таймаут {self.settings['timeout']} с") from e
            except httpx.ConnectError as e:
                raise LLMError(f"DeepSeek: нет соединения: {e}") from e
            except Exception as e:                    # noqa: BLE001
                raise LLMError(f"DeepSeek: ошибка запроса: {e}") from e
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            try:
                data = r.json()
            except Exception:                         # noqa: BLE001
                raise LLMError(f"DeepSeek: HTTP {r.status_code}, не JSON: {r.text[:300]}")
            if r.status_code != 200:
                err = data.get("error") if isinstance(data, dict) else None
                if isinstance(err, dict):
                    err = err.get("message") or str(err)
                self._log_usage({}, elapsed_ms, "http_error", action)
                raise LLMError(f"DeepSeek: HTTP {r.status_code}: {err or r.text[:300]}")
            choices = data.get("choices") or []
            if not choices:
                self._log_usage({}, elapsed_ms, "empty", action)
                raise LLMError("DeepSeek: пустой ответ")
            message = (choices[0].get("message") or {})
            reply = str(message.get("content") or "").strip()
            if not reply:
                self._log_usage({}, elapsed_ms, "empty_text", action)
                raise LLMError("DeepSeek: пустой текст ответа")
            usage = data.get("usage") or {}
            # Короткий ответ на непонятный вопрос — только при включённом
            # флаге fallback_enabled. Модель может вернуть маркер «не понял»,
            # тогда озвучиваем сохранённую фразу из fallback_reply.
            if self.settings.get("fallback_enabled", True):
                fb = self.settings.get("fallback_reply", "")
                marker = self.settings.get("fallback_marker", "")
                if marker and marker.lower() in reply.lower():
                    reply = str(fb or "").strip() or reply
                else:
                    reply = _fallback_if_unclear(reply, fb)
            # сохраняем только короткую историю
            self.history.append({"role": "user", "content": text})
            self.history.append({"role": "assistant", "content": reply})
            self.history = self.history[-max_turns * 2:]
            self.totals["requests"] += 1
            for k in ("prompt_tokens", "completion_tokens", "total_tokens",
                      "prompt_cache_hit_tokens", "prompt_cache_miss_tokens"):
                self.totals[k] += int(usage.get(k) or 0)
            reasoning = int((usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
            self.totals["reasoning_tokens"] += reasoning
            self._log_usage(usage, elapsed_ms, "ok", action)
            return {"ok": True, "reply": reply, "model": self.settings["model"],
                    "usage": usage, "elapsed_ms": elapsed_ms,
                    "history": self.history[-max_turns * 2:]}

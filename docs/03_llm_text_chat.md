# 3. Текстовый чат DeepSeek

Дата: 2026-12-19.

## Что сделано

В GUI добавлена вкладка **«Чат»**:

- текстовое поле и кнопка «Отправить»;
- история последних 6 реплик;
- счётчики токенов: prompt, completion, total, cache hit;
- кнопка «Очистить».

Пока это только текст: микрофон, ASR и TTS к чату не подключены.

## Конфигурация

| Что | Где |
|---|---|
| API-ключ | `.secrets/llm.env` (не в git) |
| Модель | `data/llm_settings.default.json` → `deepseek-flash` |
| Текущие настройки | `data/llm_settings.json` (не в git) |
| Роль / стиль | `data/prompts/voice_assistant.yaml` |
| Лог токенов | `data/llm_usage.jsonl` (не в git) |

Ключ взят тот же, что используется в Lichess-проекте
(`config/secrets.yaml`, `deepseek.api_key`).

Параметры по умолчанию:

```json
{
  "model": "deepseek-flash",
  "max_tokens": 250,
  "temperature": 0.4,
  "history_turns": 6,
  "thinking_disabled": true,
  "prompt_key": "voice_assistant"
}
```

## API

```text
GET  /api/llm/state    — модель, история, счётчики токенов
POST /api/llm/chat     {"text": "..."} → ответ + usage
POST /api/llm/clear    очистить историю
```

## Проверка

Запрос:

```text
Привет! Ответь одним коротким предложением, кто ты.
```

Ответ:

```text
Я голосовой ассистент устройства ES3C28P.
```

Токены:

```text
prompt=180, completion=15, total=195
cache_hit=0, reasoning=0, elapsed=658 мс
```

В `data/llm_usage.jsonl` появилась запись:

```json
{"action":"text_chat","model":"deepseek-flash",
 "prompt_tokens":180,"completion_tokens":15,
 "prompt_cache_hit_tokens":0,"reasoning_tokens":0,
 "duration_ms":658,"status":"ok"}
```

## Сценарии токенов

- обычные команды платы: LLM не вызывается, 0 токенов;
- текстовый чат: один запрос на сообщение;
- голосовой LLM-режим: один запрос на финальную фразу после ASR;
- ASR/TTS: DeepSeek-токены не расходуются.

Следующий шаг — подключить к этому же LLM-клиенту голосовой ввод,
локальный роутер команд, VAD и TTS с паузой распознавания во время
озвучки.

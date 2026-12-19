# TTS-фразы

Сюда собираются фразы, синтезированные разными движками на локальной машине.

```text
data/tts/
  piper/irina/          # Piper, голос irina, 22 050 Гц
  yandex/alena/         # Yandex SpeechKit, голос alena, 16 000 Гц
  silero/xenia/         # Silero TTS, голос xenia, 48 000 Гц
  manifest.json         # тексты, длительности, частоты, файлы
```

Файлы названы по исходным ID/именам из `data/phrases/phrases.json`.
Пересобрать коллекцию:

```bash
.venv/bin/python tools/collect_tts.py
.venv/bin/python tools/collect_tts.py --engines piper
```

Silero запускается из отдельного окружения `.venv-silero`
(`requirements-silero.txt`), модель лежит в `data/models/tts/silero/`.
Перед отправкой на спикер сервер сам ресемплит WAV под текущую частоту I2S.
Голос Piper лежит в `data/models/tts/piper/` (в git не входит).

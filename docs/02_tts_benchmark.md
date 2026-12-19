# 2. Сравнение скорости TTS: Piper и Silero на local и ops

Дата: 2026-12-19.

## Цель

Сравнить скорость синтеза русской речи Piper и Silero на локальной машине
и на `ops`.

## Железо

| Машина | CPU | RAM | GPU |
|---|---|---|---|
| локальная | Intel i7-6700, 8 потоков | 59 ГБ | нет |
| ops | Intel i3-4130T, 4 потока | 7 ГБ | нет |

## Где установлено

| Компонент | Локально | ops |
|---|---|---|
| Piper | `.venv/bin/piper`, голос `data/models/tts/piper/ru_RU-irina-medium.onnx` | `.venv/bin/piper`, `data/models/tts/piper/ru_RU-irina-medium.onnx` |
| Silero | `.venv-silero` (Python 3.12, torch CPU), модель `data/models/tts/silero/` | `.venv-silero` (Python 3.12, torch CPU), модель `data/models/tts/silero/` |

На ops также скопированы `tools/silero_say.py`, `tools/bench_tts.py` и
`data/phrases/phrases.json`.

## Методика

- 6 фраз из `data/phrases/phrases.json`.
- Каждый вызов — отдельный процесс, как сейчас делает GUI:
  - Piper CLI;
  - Silero через `.venv-silero/bin/python tools/silero_say.py`.
- Замеряется время синтеза; загрузка модели входит в каждый вызов.
- Silero: голос `xenia`, 48 кГц; Piper: `irina`, 22 050 Гц.
- Отправка на ESP32 и ожидание проигрывания в замер не входят.

## Результаты

| Движок | Машина | 6 фраз, с | Среднее, с | Аудио, с | RTF |
|---|---|---:|---:|---:|---:|
| Piper | локально | 6,10 | 1,02 | 18,30 | 0,333 |
| Piper | ops | 6,03 | 1,01 | 18,63 | 0,324 |
| Silero | локально | 34,51 | 5,75 | 11,76 | 2,934 |
| Silero | ops | 31,56 | 5,26 | 11,76 | 2,684 |

## Выводы

1. **Piper** синтезирует фразу примерно за 1 с на обеих машинах; разницы
   между local и ops практически нет. Это быстрый вариант для спикера.
2. **Silero** при текущей схеме (новый процесс на каждую фразу) тратит
   ~5–6 с: основное время — импорт torch и загрузка модели. На ops чуть
   быстрее в этом замере, но обе машины сильно медленнее Piper.
3. При этом чистая генерация Silero после загрузки модели занимает около
   1 с на фразу; если держать модель в постоянном процессе, Silero можно
   ускорить в разы. Сейчас GUI так не делает.
4. Для TTS **ops не даёт выигрыша**: Piper одинаково быстр, Silero зависит
   от накладных расходов на процесс. Локальная установка остаётся основной.

## Воспроизведение

```bash
# локально
.venv/bin/python tools/bench_tts.py --engines piper silero

# на ops
cd /home/ops/projects/01_ai_assistant
.venv/bin/python tools/bench_tts.py --engines piper silero
```

GUI пока переключает только локальные движки Piper/Silero/Yandex;
ops-установка использована для сравнения. Если нужно, можно добавить
режимы «Piper (ops)» / «Silero (ops)» в селектор.

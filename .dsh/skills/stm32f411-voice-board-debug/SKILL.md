---
name: stm32f411-voice-board-debug
description: Диагностика аудио/микрофона на STM32F411 (ES8311 + INMP441): карта плат 8077/8079/8078, эталонная запись старой платой, логический анализатор, UART/ST-Link, приоритет аудио и типовые грабли.
whenToUse: Когда нужно протестировать или починить звук/микрофон на STM32F411, разобрать прерывания/треск/тишину, проверить I2S DMA, громкость или передать проект новому агенту.
---

# STM32F411 voice board debug

Полный контекст и текущее состояние: `docs/stm32/22_agent_handoff.md`
(при необходимости прочитать его первым).

## Карта

- **Макетная STM32** (UID `002B…`, webui `:8077`): динамик ES8311 +
  NS4150B, микрофон INMP441 PB4 (I2S3ext). Целевая combined-прошивка:
  `es8311_inmp441_dma`.
- **Старая STM32** (UID `002E…`, webui `:8079`): INMP441 PB5 — эталонный
  микрофон для записи звука макетной.
- **ESP32** (`:8078`): источник голоса/1 кГц для проверки микрофона.
- Логический анализатор: D4=PB3 BCLK, D5=PA15 WS, D8=PB4 INMP441 SD,
  D9=PB5 ES8311 DI; GND общий.

## Порядок работы

1. Проверь `/api/state` и `/api/boards`: окно 8077 должно быть STM32 и
   смотреть на UID макетной; после reset порт ACM плавает — перепривяжи.
2. Перед изменением зафиксируй baseline (`es8311` 16-bit для динамика;
   старая плата для микрофона).
3. Меняй одно; тесты короткие (тон 0.5–1 с, запись 1–20 с по запросу),
   после теста `CMD:tone off`, `CMD:micstop`, player stop.
4. Смотри по слоям: webui/player state → UART audit → D9 (32/64 BCLK) →
   запись старой платы.
5. Если звук пропал через 3–4 с — ищи в audit 11-байтный `CMD:micrun`:
   он переключал I2S на 32-bit. Сейчас `MIC_Run` при `audio_play_active`
   игнорируется (audio priority).
6. После правки `webui/app.py` перезапускай именно
   `POST /api/services/stm32/start` (не общий `/api/webui/start` — может
   поднять ESP32 на 8077). После ST-Link reset проверь UID/порт.
7. Громкость STM32: assistant = 4 % (единый регулятор), firmware master =
   100 %. Слайдер во вкладке «Спикер ES8311» меняет assistant; файловый
   плеер масштабирует PCM на хосте. Amp PB12 выключен, пока нет вывода.
8. Не использовать 32-bit TX ES8311; 16-bit audio TX + 32-bit mic RX DMA
   Stream0 **Channel3** (не Channel0). INMP441: L_MSB, gain 0…5.
9. Находки — в `docs/stm32/` и `CHANGELOG.md`, затем commit/push по SSH.

## Команды

```bash
# платы/состояние
curl -s http://127.0.0.1:8095/api/boards
curl -s http://127.0.0.1:8077/api/state
# перепривязка
curl -X POST http://127.0.0.1:8077/api/port -H 'Content-Type: application/json' \
  -d '{"device":"/dev/ttyACM1"}'
# перезапуск STM32 webui
curl -X POST http://127.0.0.1:8095/api/services/stm32/start -d '{}'
# анализатор (0.1 с, 8 МГц)
curl -X POST http://127.0.0.1:8095/api/logic/capture_saleae \
  -H 'Content-Type: application/json' \
  -d '{"rate":8000000,"samples":800000,"channels":"4,5,9"}'
```

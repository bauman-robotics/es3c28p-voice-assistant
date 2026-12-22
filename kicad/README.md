# Схемы

Здесь лежат схемы двух вариантов платы на STM32F411 (KiCad 9).

## Варианты

| Папка | Аудиотракт | Примечание |
|---|---|---|
| `blackpill_f411_ili9341` | INMP441, I2S-микрофон | базовый вариант с MSP2807 |
| `blackpill_f411_ili9341_es8311` | WeAct ES8311MonoAudioCodecModule (ES8311 + NS4150B) | второй вариант: I2C-кодек и усилитель NS4150B, есть выход на динамик |

Оба варианта используют Blackpill F411CEU6 (WeAct V2.0) и дисплей
MSP2807 (ILI9341 + XPT2046); второй отличается аудиотрактом.

## Сборка схемы

```bash
cd kicad/blackpill_f411_ili9341
./build.sh
# или для варианта ES8311:
cd kicad/blackpill_f411_ili9341_es8311
./build.sh
```

`build.sh` запускает `gen.py`, ERC, экспорт netlist/PDF/SVG и `verify.py`.
Для сборки нужен `tools/kicad_env.sh` (портативная KiCad на этой машине).
Сгенерированные файлы лежат в `out/` (`.kicad_sch`, PDF, SVG, preview.png).

## ESP32

Схемы ESP32-S3 ES3C28P будут добавлены сюда отдельной папкой позже.

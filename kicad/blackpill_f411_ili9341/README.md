# Схема: Blackpill F411 + ILI9341 + INMP441

Сгенерировано из `gen.py` по распиновке `info/45_pinout.md` (проверена на железе).
Файл схемы: `blackpill_f411_ili9341.kicad_sch` (KiCad 9, лист A3).

## Сборка и проверки

```bash
cd kicad/blackpill_f411_ili9341
./build.sh          # генерация -> ERC -> netlist/PDF/SVG -> сверка
```

`build.sh` делает: `gen.py` (схема + символы + lib-таблицы + этот README),
`kicad_cli sch erc`, экспорт netlist/PDF/SVG в `out/`, затем `verify.py` —
сверку netlist с таблицей соединений и с фактами из распиновки.

Текущий результат: **ERC 0 ошибок / 0 предупреждений**, netlist сходится.

## Что на схеме

| Поз. | Что | Символ | Корпус |
|---|---|---|---|
| U1 | Blackpill STM32F411CEU6 (WeAct V2.0, 2×20) | `Blackpill_F411CE` | PinHeader_2x20 |
| J1 | Модуль MSP2807: ILI9341 320×240 + тач XPT2046, 14 контактов | `ILI9341_Touch_Module` | PinHeader_1x14 |
| J2 | Микрофон INMP441, I2S | `INMP441_Module` | PinHeader_1x06 |
| C1 | Развязка 100n | `Device:C` | C_0603 |
| C2 | Развязка 10u | `Device:C` | C_0805 |

Нумерация пинов U1: **1…20 — левый ряд сверху вниз, 21…40 — правый ряд**
(порядок WeAct V2.0). Свободные ноги помечены крестиком (no-connect),
в том числе 5V, NRST, PA0…PA3, PA8…PA10, PB4, PB6…PB8, PB10…PB12,
PB14, PB15, PC15.

## Соединения

| Цепь | Кто с кем |
|---|---|
| `I2S3_BCLK` | U1.PB3 — J2.SCK |
| `I2S3_WS` | U1.PA15 — J2.WS |
| `I2S3_SD` | U1.PB5 — J2.SD |
| `SPI1_SCK` | U1.PA5 — J1.SCK |
| `SPI1_MOSI` | U1.PA7 — J1.MOSI |
| `SPI1_MISO` | U1.PA6 — J1.MISO |
| `LCD_CS` | U1.PB0 — J1.CS |
| `LCD_DC` | U1.PA4 — J1.DC |
| `LCD_RST` | U1.PB1 — J1.RESET |
| `LCD_BL` | U1.PC14 — J1.LED |
| `TOUCH_SCK` | U1.PB10 — J1.T_CLK |
| `TOUCH_MOSI` | U1.PB15 — J1.T_DIN |
| `TOUCH_MISO` | U1.PB14 — J1.T_DO |
| `TOUCH_CS` | U1.PB13 — J1.T_CS |
| `TOUCH_IRQ` | U1.PB9 — J1.T_IRQ |
| `+3V3` | U1.3V3 — U1.3V3 — J1.VCC — J2.VDD — C1.1 — C2.1 |
| `GND` | U1.GND — U1.GND — U1.GND — J1.GND — J2.GND — J2.L/R — C1.2 — C2.2 |

## Замечания, перенесённые из распиновки

- **L/R микрофона — на GND** (левый канал). На +3.3 В слово данных уезжает в
  правый слот, и в записи появляются полношкальные скачки.
- **Две независимые шины.** Дисплей — SPI1: SCK = PA5, MOSI = PA7, CS = PB0,
  DC = PA4, RESET = PB1, подсветка = PC14. Тач — **отдельная SPI2**:
  SCK = PB10, MOSI = PB15 (T_DIN), MISO = PB14 (T_DO), CS = PB13, IRQ = PB9
  (активный низкий). Общих линий у шин нет.
- MISO дисплея (PA6) в прошивке настроен, но дисплей только принимает —
  линия есть на разъёме, данные по ней не идут.
- **PC13** — светодиод состояния на самой плате (резистор к +3.3 В), горит при
  низком уровне; на схеме это no-connect — деталей на плате нет.
  **PC14** — подсветка дисплея (`BACK_LIGHT_Pin` в main.h).
- **PA11/PA12** — USB на разъёме Blackpill, внешних цепей нет.
- PB4 и PC15 свободны (PB4 — резервный вход данных I2S3ext при `MIC_USE_SD_PB5 = 0`).

## Про допущения

- Нумерация выводов J1 (1…14) взята с самого модуля MSP2807
  (`info/00_pinouts.md`): 1 VCC, 2 GND, 3 CS, 4 RESET, 5 DC, 6 MOSI, 7 SCK,
  8 LED, 9 MISO, 10 T_CLK, 11 T_CS, 12 T_DIN, 13 T_DO, 14 T_IRQ.
  Если модуль другой — правится только `J1_PINS` в `gen.py`.
- Порядок рядов Blackpill взят для WeAct V2.0; у другой ревизии сверить
  `U1_LEFT` / `U1_RIGHT`.
- Проектный `.kicad_pro` минимальный (нужен только чтобы KiCad читал
  `sym-lib-table`); настройки ERC/DRC — по умолчанию.

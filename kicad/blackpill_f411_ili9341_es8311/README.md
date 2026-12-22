# Схема (вариант 2): Blackpill F411 + MSP2807 + ES8311/NS4150B

Второй вариант аудиотракта: вместо микрофона INMP441 — модуль
**WeAct ES8311MonoAudioCodecModule** (ES8311 + NS4150B, моно-кодек I2C+I2S
с усилителем 4Ω 2.8 Вт). Дисплей и тач — как в первом варианте
(`../blackpill_f411_ili9341`), его схема не менялась.

Файл схемы: `blackpill_f411_ili9341_es8311.kicad_sch` (KiCad 9, лист A3).

## Сборка и проверки

```bash
cd kicad/blackpill_f411_ili9341_es8311
./build.sh          # генерация -> ERC -> netlist/PDF/SVG -> сверка
```

## Что на схеме

| Поз. | Что | Символ | Корпус |
|---|---|---|---|
| U1 | Blackpill STM32F411CEU6 (WeAct V2.0, 2×20) | `Blackpill_F411CE` | PinHeader_2x20 |
| J1 | Модуль MSP2807: ILI9341 320×240 + тач XPT2046 | `ILI9341_Touch_Module` | PinHeader_1x14 |
| J2 | WeAct ES8311 + NS4150B (моно-кодек + усилитель) | `ES8311_Module` | PinHeader_1x10 |
| C1, C2 | Развязка +3V3 (100n, 10u) | `Device:C` | C_0603 / C_0805 |
| C3, C4 | Развязка +5V (10u, 100n) | `Device:C` | C_0805 / C_0603 |

Свободные ноги U1: PA0…PA3, PA9, PA10, PB8, PB11, PC15, NRST
(USB PA11/PA12 — на разъёме Blackpill).

## Соединения

| Цепь | Кто с кем |
|---|---|
| `I2S3_MCLK` | U1.PA8 — J2.MC |
| `I2S3_BCLK` | U1.PB3 — J2.BCK |
| `I2S3_WS` | U1.PA15 — J2.WS |
| `I2S3_DIN` | U1.PB5 — J2.DI |
| `I2S3_DOUT` | U1.PB4 — J2.DO |
| `I2C1_SCL` | U1.PB6 — J2.SCL |
| `I2C1_SDA` | U1.PB7 — J2.SDA |
| `AMP_SD` | U1.PB12 — J2.SD |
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
| `+3V3` | U1.3V3 — U1.3V3 — J1.VCC — C1.1 — C2.1 |
| `+5V` | U1.5V — U1.5V — J2.VCC — C3.1 — C4.1 |
| `GND` | U1.GND — U1.GND — U1.GND — J1.GND — J2.GND — C1.2 — C2.2 — C3.2 — C4.2 |

## Замечания по модулю ES8311

- **Две шины данных.** I2S3: MCLK = PA8 (MCO1), BCLK = PB3, WS = PA15,
  DI (вход кодека) = PB5, DO (выход АЦП кодека) = PB4.
  Управление — I2C1: SCL = PB6, SDA = PB7.
- **Адрес I2C 0x18** (CE = 0). Переключатель CE (S1) на модуле переключает
  адрес; подтяжки SDA/SCL 2 кОм уже на модуле.
- **MCLK.** ES8311 берёт MCLK с вывода MC; на Blackpill нет I2S3_MCK (PC7),
  поэтому PA8 (MCO1) — единственный удобный источник. Альтернатива:
  бит `MCLK_SEL` в регистре кодека = 1 — тактирование от BCLK, тогда
  PA8 свободен и провод MC можно не разводить.
- **/SD (pin 3)** управляет усилителем NS4150B (через R3 33k от CTRL),
  заведён на PB12. Высокий уровень = усилитель включён.
- **Питание:** модуль заведён на +5V (Blackpill pin 18 и 40). Внутри модуля
  свой LDO ME6231A33M3 делает 3.3 В для ES8311, а NS4150B питается прямо
  от VCC — от 5 В громче. От 3.3 В тоже заработает, но тише.
- **Динамик и микрофон** — на самом модуле: электротный микрофон 4 мм и
  колодка O+/O- под 4Ω динамик; на схеме внешних деталей нет.
- Дисплей/тач: SPI1 (PA5/PA7/PA6, CS PB0, DC PA4, RESET PB1, подсветка PC14)
  и отдельная SPI2 на тач (PB10/PB15/PB14, CS PB13, IRQ PB9).

## Про допущения

- Порядок выводов J2 (1…10): VCC, GND, SD, SDA, SCL, MC, BCK, DO, WS, DI —
  как на самом модуле (Schematics из репозитория WeAct + шелкография).
- Порядок рядов Blackpill и нумерация J1 — как в варианте 1 (WeAct V2.0,
  MSP2807).
- Назначение MCLK = PA8, /SD = PB12, I2C1 = PB6/PB7, I2S3 = PB3/PA15/PB4/PB5 —
  выбор этот, а не из прошивки: у варианта с ES8311 драйвера в проекте пока
  нет. Меняется в таблице `NETS` в `gen.py`.

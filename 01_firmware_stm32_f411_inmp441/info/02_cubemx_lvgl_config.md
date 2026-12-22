# Конфигурация STM32CubeMX для проекта часов с LVGL и SPI дисплеем

## Обзор конфигурации

Подробная настройка STM32CubeMX для проекта часов на STM32F411 с ILI9341 дисплеем через SPI и USB CDC устройством. Проект собирается без операционной системы (bare-metal).

## 1. Выбор микроконтроллера

- **MCU/MPU Series**: STM32F4
- **MCU/MPU Line**: STM32F411
- **MCU/MPU**: STM32F411CEU6

## 2. Конфигурация пинов (Pinout & Configuration)

### SPI1 для ILI9341 дисплея
```
SPI1_SCK  -> PA5 (AF5_SPI1)
SPI1_MISO -> PA6 (AF5_SPI1)  [опционально, если нужен]
SPI1_MOSI -> PA7 (AF5_SPI1)
```

### GPIO для управления дисплеем
```
LCD_CS   -> PB0 (GPIO_Output)
LCD_DC   -> PA4 (GPIO_Output)
LCD_RST  -> PB1 (GPIO_Output)
LCD_LED  -> PC14 (GPIO_Output, PWM для яркости)
```

### UART для отладки
```
USART1_TX -> PA9 (AF7_USART1)
USART1_RX -> PA10 (AF7_USART1)
```

### TIM для времени и LVGL
```
TIM2_CH1 -> PA15 (AF1_TIM2) [опционально для PWM подсветки]
TIM3_CH1 -> PB4 (AF2_TIM3)  [опционально]
```

### USB CDC устройство
```
USB_DM -> PA11 (AF10_OTG_FS)
USB_DP -> PA12 (AF10_OTG_FS)
```

### SWD для отладки
```
SWDIO -> PA13 (AF0_SWJ)
SWCLK -> PA14 (AF0_SWJ)
```

### Светодиод
```
LED -> PC13 (GPIO_Output)
```

## 3. Настройка периферии (Configuration)

### SPI1 Configuration
```
Parameter Settings:
- Mode: Full-Duplex Master
- Hardware NSS Signal: Disable
- Frame Format: Motorola
- Data Size: 8 Bits
- First Bit: MSB First
- Prescaler: 4 (SPI clock = 100MHz/4 = 25MHz)
- Clock Polarity (CPOL): Low
- Clock Phase (CPHA): 1 Edge
- CRC Calculation: Disable
- NSS Signal Type: Software
```

### DMA Configuration для SPI1
```
- SPI1_TX: DMA2 Stream 3 Channel 3
  - Mode: Normal
  - Priority: High
  - Memory Increment: Enable
  - Peripheral Increment: Disable
  - Memory Data Width: Byte
  - Peripheral Data Width: Byte
  - Direction: Memory to Peripheral
```

**DMA канал создавать?** - Да, обязательно для производительности. Без DMA SPI будет работать медленно и блокировать процессор.

### USART1 Configuration
```
Parameter Settings:
- Mode: Asynchronous
- Baud Rate: 115200 Bits/s
- Word Length: 8 Bits
- Parity: None
- Stop Bits: 1
- Data Direction: Receive and Transmit
- Over Sampling: 16 Samples
```

### TIM2 Configuration (для времени)
```
Parameter Settings:
- Clock Source: Internal Clock
- Channel1: PWM Generation CH1
- Prescaler: 999 (для 100kHz)
- Counter Period: 99 (для 1kHz прерываний)
- Auto-reload preload: Enable
```

### USB_DEVICE Configuration
```
Parameter Settings:
- Class: Communication Device Class (CDC)
- VID: 0483 (STMicroelectronics)
- PID: 5740 (Virtual COM Port)
- Manufacturer String: STM32
- Product String: STM32 Virtual ComPort
- Serial Number String: 123456789
```

## 4. Конфигурация тактирования (Clock Configuration)

### System Clock
```
Input Frequency: 25MHz (HSE)
PLL Source: HSE
PLL_M: 25
PLL_N: 192
PLL_P: 2
PLL_Q: 4

Результат:
- SYSCLK: 96MHz
- HCLK: 96MHz
- PCLK1: 48MHz (APB1)
- PCLK2: 96MHz (APB2)
- PLL Clock: 96MHz
```

### USB Clock
```
48MHz clock from PLL_Q (96MHz/2 = 48MHz)
```

## 5. Настройки проекта (Project Manager)

### Code Generator
```
- Toolchain/IDE: Makefile
- Firmware Package: STM32Cube FW_F4 V1.28.0
- Generate peripheral initialization as a pair of '.c/.h' files: Yes
- Backup previously generated files: Yes
- Delete previously generated files: No
```

### Advanced Settings
```
- HAL Timebase Source: TIM2
- USB_DEVICE: CDC
- DMA: Enabled
- NVIC: Enabled
```

## 6. Настройки памяти (Linker Script)

### Размеры стек и куча

Учитывая добавление USB CDC устройства и LVGL, рекомендуемые размеры:

```
Stack_Size = 0x1000;  /* 4KB - увеличено для USB */
Heap_Size = 0x2000;   /* 8KB - увеличено для LVGL и USB */
```

### Обоснование размеров

#### Stack (4KB)
- **Базовый HAL**: 1KB
- **USB CDC**: 1.5KB (буферы, обработчики)
- **LVGL**: 1KB (обработка событий, отрисовка)
- **SPI DMA**: 0.5KB
- **Резерв**: 1KB

#### Heap (8KB)
- **LVGL динамическая память**: 4KB (виджеты, строки, буферы)
- **USB буферы**: 2KB (передача/прием данных)
- **Драйвер ILI9341**: 1KB (буферы команд)
- **Системные нужды**: 1KB

### Общий бюджет памяти STM32F411CE (512KB Flash, 128KB RAM)

#### Flash (~200KB занято)
- **HAL и драйверы**: 80KB
- **LVGL**: 60KB
- **USB Stack**: 30KB
- **Приложение**: 30KB

#### RAM (~60KB занято)
- **Стек**: 4KB
- **Куча**: 8KB
- **Статические переменные**: 20KB
  - LVGL буферы дисплея: 8KB
  - USB буферы: 4KB
  - HAL структуры: 4KB
  - Глобальные переменные: 4KB
- **DMA буферы**: 4KB
- **Резерв**: 24KB

## 7. Настройки сборки (Makefile)

### Опции компилятора
```makefile
CFLAGS = $(MCU) $(C_DEFS) $(C_INCLUDES) $(OPT) -Wall -fdata-sections -ffunction-sections
CFLAGS += -g -gdwarf-2
CFLAGS += -MMD -MP -MF"$(@:%.o=%.d)"

# Оптимизация
OPT = -Og

# Для LVGL
CFLAGS += -DLV_CONF_INCLUDE_SIMPLE
CFLAGS += -Wno-unused-parameter  # Для LVGL
```

### Опции линковщика
```makefile
LDFLAGS = $(MCU) -specs=nano.specs -T$(LDSCRIPT) $(LIBS) -Wl,-Map=$(BUILD_DIR)/$(TARGET).map,--cref
LDFLAGS += -Wl,--gc-sections
LDFLAGS += -u _printf_float
```

## 8. Генерация кода и пост-обработка

### После генерации CubeMX:

1. **Добавить LVGL**:
```bash
cd Middlewares/Third_Party
git clone https://github.com/lvgl/lvgl.git
cd lvgl
git checkout v8.3.11
```

2. **Создать lv_conf.h**:
```c
#define LV_MEM_SIZE (32 * 1024U)  // 32KB для кучи
#define LV_COLOR_DEPTH 16
#define LV_DISP_DEF_REFR_PERIOD 16
#define LV_USE_ANIM 1
#define LV_USE_CLOCK 1
#define LV_USE_LABEL 1
#define LV_USE_BTN 1
```

3. **Обновить Makefile** для LVGL:
```makefile
LVGL_DIR = Middlewares/Third_Party/lvgl
LVGL_SOURCES = \
$(LVGL_DIR)/src/core/*.c \
$(LVGL_DIR)/src/draw/*.c \
$(LVGL_DIR)/src/font/*.c \
$(LVGL_DIR)/src/hal/*.c \
$(LVGL_DIR)/src/misc/*.c \
$(LVGL_DIR)/src/widgets/*.c

C_INCLUDES += -I$(LVGL_DIR)
C_SOURCES += $(LVGL_SOURCES)
```

## 9. Особенности bare-metal сборки

### Без RTOS
- **Преимущества**: Меньше ресурсов, проще отладка
- **Недостатки**: Нет многозадачности, ручное управление временем

### USB CDC в bare-metal
- USB стек работает в прерываниях
- Нужен системный тик для таймаутов
- Буферы должны быть в RAM (не в CCM)

### LVGL в bare-metal
- Вызов `lv_timer_handler()` в главном цикле
- Системный тик через TIM прерывание
- Буферы дисплея в RAM

## 10. Проверка конфигурации

### После генерации проверить:
1. **Пины**: Все SPI и GPIO правильно назначены
2. **DMA**: Каналы правильно настроены
3. **Тактирование**: USB 48MHz, SPI 25MHz
4. **Память**: Стек и куча достаточны
5. **USB**: CDC класс включен

### Тестирование:
1. **Сборка**: `make clean && make`
2. **Размер**: Проверить в .map файле
3. **USB**: Подключение как VCP
4. **SPI**: Инициализация дисплея

## 11. Возможные проблемы и решения

### DMA не работает
- Проверить приоритеты прерываний
- Убедиться, что SPI DMA включен в NVIC

### USB не определяется
- Проверить тактирование 48MHz
- Проверить подключение DM/DP

### Недостаточно памяти
- Уменьшить LVGL буферы
- Отключить неиспользуемые USB функции

### SPI медленно работает
- Увеличить частоту SPI до 50MHz
- Использовать DMA для всех передач

## Заключение

Эта конфигурация STM32CubeMX обеспечивает оптимальную работу LVGL с SPI дисплеем и USB CDC на STM32F411. Настройки памяти учитывают требования всех компонентов, DMA обеспечивает производительность, а bare-metal подход минимизирует накладные расходы.

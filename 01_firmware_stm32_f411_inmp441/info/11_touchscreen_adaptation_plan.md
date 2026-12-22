# План адаптации готовой библиотеки тачскрина для проекта

## Обнаруженная реализация
В папке `examples/STM32-ILI9341_stm32f411_version/Core/Src/ILI9341/` найдена готовая библиотека для тачскрина:
- `ILI9341_Touchscreen.h` - заголовочный файл
- `ILI9341_Touchscreen.c` - реализация драйвера

### Особенности библиотеки
- **Протокол**: Bit-banging SPI (программная реализация SPI через GPIO)
- **Чип**: XPT2046/MSP2807 совместимый
- **Функции**:
  - `TP_Touchpad_Pressed()` - проверка касания
  - `TP_Read_Coordinates(uint16_t Coordinates[2])` - чтение координат X,Y
- **Калибровка**: Хардкодные коэффициенты в заголовочном файле
- **Фильтрация**: Усреднение по 1000 сэмплов для снижения шума

**⚠️ Важно**: Поскольку в нашем проекте SPI2 уже настроен для тачскрина, мы НЕ будем копировать bit-banging код. Вместо этого создадим новую реализацию с использованием аппаратного SPI для лучшей производительности.

## Шаги адаптации

### 1. Создание драйвера тачскрина с аппаратным SPI
**Создать файлы в проекте:**
```
Core/Inc/touchscreen.h
Core/Src/touchscreen.c
```

#### Реализация с использованием HAL_SPI
```c
// touchscreen.h
#ifndef TOUCHSCREEN_H
#define TOUCHSCREEN_H

#include "stm32f4xx_hal.h"
#include <stdint.h>

// Функции API
void Touchscreen_Init(void);
uint8_t Touchscreen_IsPressed(void);
uint8_t Touchscreen_ReadXY(int32_t *x, int32_t *y);

#endif /* TOUCHSCREEN_H */
```

```c
// touchscreen.c
#include "touchscreen.h"
#include "spi.h"

// XPT2046 команды
#define CMD_X_READ  0x90  // Чтение X координаты
#define CMD_Y_READ  0xD0  // Чтение Y координаты
#define CMD_Z1_READ 0xB0  // Чтение давления Z1
#define CMD_Z2_READ 0xC0  // Чтение давления Z2

// Калибровочные коэффициенты (предварительные)
#define X_MIN 100
#define X_MAX 1900
#define Y_MIN 100
#define Y_MAX 1900
#define DISPLAY_WIDTH  320
#define DISPLAY_HEIGHT 240

static uint16_t Touchscreen_SPI_Transfer(uint8_t cmd) {
    uint8_t rx_data;
    // CS низкий
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_13, GPIO_PIN_RESET);
    HAL_SPI_TransmitReceive(&hspi2, &cmd, &rx_data, 1, HAL_MAX_DELAY);
    // CS высокий
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_13, GPIO_PIN_SET);
    return rx_data;
}

uint16_t Touchscreen_ReadADC(uint8_t channel) {
    // Отправка команды и чтение 12-битного значения
    Touchscreen_SPI_Transfer(channel);
    uint16_t result = Touchscreen_SPI_Transfer(0x00) << 8;
    result |= Touchscreen_SPI_Transfer(0x00);
    return result >> 4;  // 12 бит
}

void Touchscreen_Init(void) {
    // Инициализация GPIO для CS и IRQ
    __HAL_RCC_GPIOB_CLK_ENABLE();

    GPIO_InitTypeDef GPIO_InitStruct = {0};
    GPIO_InitStruct.Pin = GPIO_PIN_13;  // CS
    GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_PP;
    GPIO_InitStruct.Pull = GPIO_NOPULL;
    GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_HIGH;
    HAL_GPIO_Init(GPIOB, &GPIO_InitStruct);

    GPIO_InitStruct.Pin = GPIO_PIN_9;   // IRQ
    GPIO_InitStruct.Mode = GPIO_MODE_INPUT;
    GPIO_InitStruct.Pull = GPIO_PULLUP;
    HAL_GPIO_Init(GPIOB, &GPIO_InitStruct);

    // CS в высокий уровень
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_13, GPIO_PIN_SET);
}
```

### 2. Интеграция с LVGL Input Device
**Изменить файл: `Core/Src/lvgl_port.c`**

#### Добавить функции
```c
// Глобальные переменные для тачскрина
static lv_indev_t *indev_touchpad;

// Touchpad callbacks для LVGL
static void touchpad_read(lv_indev_t *indev, lv_indev_data_t *data) {
    if (Touchscreen_IsPressed()) {
        int32_t x, y;
        Touchscreen_ReadXY(&x, &y);
        data->point.x = x;
        data->point.y = y;
        data->state = LV_INDEV_STATE_PR;
    } else {
        data->state = LV_INDEV_STATE_REL;
    }
}
```

#### Инициализация в lvgl_init()
```c
// После создания дисплея добавить:
indev_touchpad = lv_indev_create();
lv_indev_set_type(indev_touchpad, LV_INDEV_TYPE_POINTER);
lv_indev_set_read_cb(indev_touchpad, touchpad_read);
```

### 3. Калибровка для нашего дисплея
**Проблема**: Библиотека написана для вертикальной ориентации SCREEN_VERTICAL_1

#### Необходимые изменения
- Наш дисплей использует `DISPLAY_ORIENTATION_90` (поворот 90°)
- Нужно скорректировать mapping координат X,Y
- Пересчитать калибровочные коэффициенты:
  - X_OFFSET, Y_OFFSET
  - X_MAGNITUDE, Y_MAGNITUDE
  - X_TRANSLATION, Y_TRANSLATION

#### Тестовая калибровка
1. Отобразить точки в углах экрана (0,0), (319,0), (0,239), (319,239)
2. Считать сырые значения тачскрина в этих точках
3. Рассчитать коэффициенты преобразования

### 4. Оптимизация производительности
**Преимущества аппаратного SPI**: Можно использовать меньше сэмплов для фильтрации

#### Решения
- Установить количество сэмплов в 5-10 (вместо 1000)
- Добавить debounce для предотвращения дребезга
- Использовать HAL_SPI с timeout для надежности

### 5. Обработка ошибок и шумов
#### Улучшения
- Добавить timeout для чтения
- Фильтр медианный вместо простого усреднения
- Валидация координат (проверка диапазона)

### 6. Добавление в Makefile
```
C_SOURCES =  \
...
Core/Src/touchscreen.c \
...
```

## Тестирование

### Этап 1: Базовое тестирование
- Проверить компиляцию
- Добавить отображение координат на экране
- Проверить реакцию на касания

### Этап 2: Калибровка
- Создать тестовый экран с точками калибровки
- Записать калибровочные коэффициенты

### Этап 3: Интеграция с клавиатурой
- Проверить нажатия клавиш
- Тестировать ввод текста

### Этап 4: Производительность
- Измерить время отклика
- Оптимизировать параметры

## Файлы для изменения
1. `Core/Inc/touchscreen.h` (новый, реализация с HAL_SPI)
2. `Core/Src/touchscreen.c` (новый, реализация с HAL_SPI)
3. `Core/Src/lvgl_port.c` (добавление input device)
4. `Core/Src/main.c` (инициализация touchscreen)
5. `Makefile` (добавление touchscreen.c)

## Риски
1. **Несоответствие ориентации**: Решение - адаптировать mapping координат
2. **Низкая производительность**: Решение - уменьшить количество сэмплов
3. **Шум измерений**: Решение - добавить фильтры
4. **GPIO конфликты**: Решение - проверить соответствие пинов

## Следующие действия
1. Скопировать файлы touchscreen.h и touchscreen.c в проект
2. Адаптировать под stm32f4xx_hal.h
3. Добавить в lvgl_port.c input device
4. Скомпилировать и протестировать базовую функциональность
5. Провести калибровку для нашей ориентации дисплея
6. Интегрировать с клавиатурой LVGL

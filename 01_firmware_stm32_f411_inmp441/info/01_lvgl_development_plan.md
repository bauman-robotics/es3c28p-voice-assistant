# План разработки проекта часов с LVGL с нуля

## Обзор проекта

Создание цифровых и аналоговых часов на STM32F411 с ILI9341 дисплеем используя LVGL. Проект использует текущую распиновку и аппаратную конфигурацию.

## Текущая распиновка (сохраняется)

### SPI1 для LCD
- **MOSI**: PA7 (SPI1_MOSI)
- **MISO**: PA6 (SPI1_MISO)
- **SCK**: PA5 (SPI1_SCK)

### GPIO для управления LCD
- **CS**: PB0 (Chip Select)
- **DC**: PA4 (Data/Command)
- **RST**: PB1 (Reset)
- **LED**: PC14 (Backlight)

### UART для отладки
- **TX**: PA9 (USART1_TX)
- **RX**: PA10 (USART1_RX)

### TIM для системного времени
- **TIM2**: Для отсчета времени

### Прочие
- **SWD**: PA13 (SWDIO), PA14 (SWCLK)
- **LED**: PC13 (Светодиод)

## Этап 1: Настройка проекта и среды разработки

### 1.1 Создание базовой структуры проекта
```
STM32F411_Clock_LVGL/
├── Core/
│   ├── Inc/
│   │   ├── main.h
│   │   ├── stm32f4xx_hal.h
│   │   ├── lvgl.h
│   │   ├── ili9341.h
│   │   └── debug_uart.h
│   └── Src/
│       ├── main.c
│       ├── stm32f4xx_hal_msp.c
│       ├── stm32f4xx_it.c
│       ├── system_stm32f4xx.c
│       ├── gpio.c
│       ├── spi.c
│       ├── tim.c
│       ├── usart.c
│       ├── ili9341.c
│       ├── debug_uart.c
│       ├── lvgl_init.c
│       └── clock_app.c
├── Drivers/
│   ├── CMSIS/
│   └── STM32F4xx_HAL_Driver/
├── LVGL/
│   ├── src/
│   ├── examples/
│   └── demos/
├── Middlewares/
│   └── Third_Party/
│       └── LVGL/
├── Makefile
├── STM32F411CEUx_FLASH.ld
└── startup_stm32f411xe.s
```

### 1.2 Интеграция LVGL
```bash
cd Middlewares/Third_Party
git clone https://github.com/lvgl/lvgl.git
cd lvgl
git checkout v8.3.11  # Стабильная версия
```

### 1.3 Настройка Makefile
```makefile
# LVGL источники
LVGL_DIR = Middlewares/Third_Party/lvgl
LVGL_SRC = $(LVGL_DIR)/src
LVGL_EXAMPLES = $(LVGL_DIR)/examples
LVGL_DEMOS = $(LVGL_DIR)/demos

# Включить необходимые модули LVGL
LVGL_SOURCES = \
$(LVGL_SRC)/core/*.c \
$(LVGL_SRC)/draw/*.c \
$(LVGL_SRC)/font/*.c \
$(LVGL_SRC)/hal/*.c \
$(LVGL_SRC)/misc/*.c \
$(LVGL_SRC)/widgets/*.c \
$(LVGL_SRC)/extra/widgets/clock/*.c \
$(LVGL_SRC)/extra/themes/default/*.c

# Флаги компиляции
CFLAGS += -I$(LVGL_DIR) -DLV_CONF_INCLUDE_SIMPLE
CXXFLAGS += -I$(LVGL_DIR) -DLV_CONF_INCLUDE_SIMPLE
```

### 1.4 Создание lv_conf.h
```c
#ifndef LV_CONF_H
#define LV_CONF_H

/* Color depth: 1 (1 byte per pixel), 8 (RGB332), 16 (RGB565), 32 (ARGB8888) */
#define LV_COLOR_DEPTH 16

/* Memory size for dynamic allocations */
#define LV_MEM_SIZE (48 * 1024U)  /* 48KB */

/* Maximum buffer size to allocate for display */
#define LV_DISP_DEF_REFR_PERIOD 16

/* Enable/disable features */
#define LV_USE_ANIM 1
#define LV_USE_CLOCK 1
#define LV_USE_LABEL 1
#define LV_USE_BTN 1
#define LV_USE_BAR 1

#endif /* LV_CONF_H */
```

## Этап 2: HAL и драйверы

### 2.1 STM32 HAL базовый
- Использовать STM32CubeMX для генерации базового HAL
- Настроить SPI1, GPIO, UART2, TIM2
- Отключить генерацию TouchGFX

### 2.2 ILI9341 драйвер (адаптация под LVGL)
```c
// ili9341_lvgl.c
#include "ili9341.h"
#include "lvgl.h"

// Буфер дисплея
static lv_color_t disp_buf[ILI9341_WIDTH * 10];  // 2 буфера по 10 строк

// Flush функция для LVGL
void ili9341_flush(lv_disp_drv_t *drv, const lv_area_t *area, lv_color_t *color_p) {
    uint32_t width = area->x2 - area->x1 + 1;
    uint32_t height = area->y2 - area->y1 + 1;

    ILI9341_SetAddress(area->x1, area->y1, area->x2, area->y2);
    ILI9341_WriteData((uint8_t*)color_p, width * height * 2);

    lv_disp_flush_ready(drv);
}

// Touch функция (заглушка)
void ili9341_touch_read(lv_indev_drv_t *drv, lv_indev_data_t *data) {
    data->point.x = 0;
    data->point.y = 0;
    data->state = LV_INDEV_STATE_REL;
}
```

### 2.3 Debug UART
```c
// debug_uart.c
#include "debug_uart.h"
#include "usart.h"

void Debug_UART_Init(void) {
    MX_USART2_UART_Init();
}

void Debug_UART_Printf(const char *format, ...) {
    char buffer[256];
    va_list args;
    va_start(args, format);
    vsnprintf(buffer, sizeof(buffer), format, args);
    va_end(args);

    HAL_UART_Transmit(&huart2, (uint8_t*)buffer, strlen(buffer), 1000);
}
```

## Этап 3: LVGL интеграция

### 3.1 Инициализация LVGL
```c
// lvgl_init.c
#include "lvgl.h"
#include "ili9341_lvgl.h"
#include "FreeRTOS.h"  // Если используем RTOS

static lv_disp_drv_t disp_drv;
static lv_indev_drv_t indev_drv;

void LVGL_Init(void) {
    // Инициализация LVGL
    lv_init();

    // Настройка дисплея
    lv_disp_drv_init(&disp_drv);
    disp_drv.flush_cb = ili9341_flush;
    disp_drv.hor_res = ILI9341_WIDTH;
    disp_drv.ver_res = ILI9341_HEIGHT;
    disp_drv.draw_buf = &disp_draw_buf;
    lv_disp_drv_register(&disp_drv);

    // Настройка touch (опционально)
    lv_indev_drv_init(&indev_drv);
    indev_drv.type = LV_INDEV_TYPE_POINTER;
    indev_drv.read_cb = ili9341_touch_read;
    lv_indev_drv_register(&indev_drv);
}

void LVGL_Task(void) {
    while(1) {
        lv_timer_handler();
        vTaskDelay(pdMS_TO_TICKS(5));  // 5ms для 200 FPS
    }
}
```

### 3.2 Системный тик для LVGL
```c
// В TIM interrupt
void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim) {
    if(htim->Instance == TIM2) {
        lv_tick_inc(1);  // Увеличить тик LVGL на 1ms
    }
}
```

## Этап 4: Реализация часов

### 4.1 Источник времени
```c
// time_source.c
#include "time_source.h"

typedef struct {
    uint8_t hours;
    uint8_t minutes;
    uint8_t seconds;
} time_t;

static time_t current_time = {12, 0, 0};  // Начальное время

void Time_Init(void) {
    // Настройка TIM2 для секундного прерывания
    MX_TIM2_Init();
    HAL_TIM_Base_Start_IT(&htim2);
}

void Time_Update(void) {
    current_time.seconds++;
    if(current_time.seconds >= 60) {
        current_time.seconds = 0;
        current_time.minutes++;
        if(current_time.minutes >= 60) {
            current_time.minutes = 0;
            current_time.hours++;
            if(current_time.hours >= 24) {
                current_time.hours = 0;
            }
        }
    }
}

time_t Time_GetCurrent(void) {
    return current_time;
}

void Time_Set(uint8_t h, uint8_t m, uint8_t s) {
    current_time.hours = h;
    current_time.minutes = m;
    current_time.seconds = s;
}
```

### 4.2 Цифровые часы
```c
// digital_clock.c
#include "lvgl.h"
#include "time_source.h"

lv_obj_t *digital_clock_label;

void Digital_Clock_Init(void) {
    // Создание метки для часов
    digital_clock_label = lv_label_create(lv_scr_act());
    lv_obj_set_style_text_font(digital_clock_label, &lv_font_montserrat_48, 0);
    lv_obj_align(digital_clock_label, LV_ALIGN_CENTER, 0, 0);
    lv_label_set_text(digital_clock_label, "12:00:00");
}

void Digital_Clock_Update(void) {
    static char time_str[9];
    time_t t = Time_GetCurrent();
    sprintf(time_str, "%02d:%02d:%02d", t.hours, t.minutes, t.seconds);
    lv_label_set_text(digital_clock_label, time_str);
}
```

### 4.3 Аналоговые часы
```c
// analog_clock.c
#include "lvgl.h"
#include "time_source.h"

#define CLOCK_RADIUS 80
#define CENTER_X (ILI9341_WIDTH/2)
#define CENTER_Y (ILI9341_HEIGHT/2)

lv_obj_t *analog_clock_canvas;

void Analog_Clock_Init(void) {
    // Создание canvas для рисования
    analog_clock_canvas = lv_canvas_create(lv_scr_act());
    lv_obj_align(analog_clock_canvas, LV_ALIGN_CENTER, 0, 0);
    lv_canvas_set_buffer(analog_clock_canvas, canvas_buf, ILI9341_WIDTH, ILI9341_HEIGHT, LV_IMG_CF_TRUE_COLOR);
}

void Analog_Clock_Update(void) {
    time_t t = Time_GetCurrent();

    // Очистка canvas
    lv_canvas_fill_bg(analog_clock_canvas, lv_color_white(), LV_OPA_COVER);

    // Рисование циферблата
    lv_canvas_draw_arc(analog_clock_canvas, CENTER_X, CENTER_Y, CLOCK_RADIUS,
                      0, 360, &lv_color_black(), 2);

    // Рисование часовых меток
    for(int i = 0; i < 12; i++) {
        float angle = i * 30 * 3.14159 / 180;
        int x1 = CENTER_X + (CLOCK_RADIUS - 10) * sin(angle);
        int y1 = CENTER_Y - (CLOCK_RADIUS - 10) * cos(angle);
        int x2 = CENTER_X + CLOCK_RADIUS * sin(angle);
        int y2 = CENTER_Y - CLOCK_RADIUS * cos(angle);
        lv_canvas_draw_line(analog_clock_canvas, x1, y1, x2, y2, &lv_color_black(), 2);
    }

    // Рисование стрелок
    // Часовая стрелка
    float hour_angle = (t.hours % 12) * 30 + t.minutes * 0.5;
    hour_angle *= 3.14159 / 180;
    int hx = CENTER_X + (CLOCK_RADIUS * 0.6) * sin(hour_angle);
    int hy = CENTER_Y - (CLOCK_RADIUS * 0.6) * cos(hour_angle);
    lv_canvas_draw_line(analog_clock_canvas, CENTER_X, CENTER_Y, hx, hy, &lv_color_black(), 4);

    // Минутная стрелка
    float min_angle = t.minutes * 6;
    min_angle *= 3.14159 / 180;
    int mx = CENTER_X + (CLOCK_RADIUS * 0.8) * sin(min_angle);
    int my = CENTER_Y - (CLOCK_RADIUS * 0.8) * cos(min_angle);
    lv_canvas_draw_line(analog_clock_canvas, CENTER_X, CENTER_Y, mx, my, &lv_color_black(), 2);

    // Секундная стрелка
    float sec_angle = t.seconds * 6;
    sec_angle *= 3.14159 / 180;
    int sx = CENTER_X + (CLOCK_RADIUS * 0.9) * sin(sec_angle);
    int sy = CENTER_Y - (CLOCK_RADIUS * 0.9) * cos(sec_angle);
    lv_canvas_draw_line(analog_clock_canvas, CENTER_X, CENTER_Y, sx, sy, &lv_color_red(), 1);
}
```

## Этап 5: Основное приложение

### 5.1 main.c
```c
// main.c
#include "main.h"
#include "lvgl_init.h"
#include "clock_app.h"
#include "debug_uart.h"

int main(void) {
    // Инициализация HAL
    HAL_Init();
    SystemClock_Config();

    // Инициализация периферии
    MX_GPIO_Init();
    MX_SPI1_Init();
    MX_USART2_UART_Init();
    MX_TIM2_Init();

    // Инициализация отладки
    Debug_UART_Init();
    Debug_UART_Printf("System started\n");

    // Инициализация дисплея
    ILI9341_Init();

    // Инициализация времени
    Time_Init();

    // Инициализация LVGL
    LVGL_Init();

    // Инициализация приложения часов
    Clock_App_Init();

    // Главный цикл
    while (1) {
        // Обработка LVGL
        lv_timer_handler();

        // Обновление часов
        Clock_App_Update();

        // Задержка
        HAL_Delay(10);
    }
}
```

### 5.2 Приложение часов
```c
// clock_app.c
#include "clock_app.h"
#include "digital_clock.h"
#include "analog_clock.h"
#include "time_source.h"

typedef enum {
    CLOCK_DIGITAL,
    CLOCK_ANALOG
} clock_mode_t;

static clock_mode_t current_mode = CLOCK_DIGITAL;

void Clock_App_Init(void) {
    Digital_Clock_Init();
    // Analog_Clock_Init();  // Для аналоговых часов
}

void Clock_App_Update(void) {
    static uint32_t last_update = 0;
    uint32_t now = HAL_GetTick();

    if(now - last_update >= 1000) {  // Обновление раз в секунду
        Time_Update();

        if(current_mode == CLOCK_DIGITAL) {
            Digital_Clock_Update();
        } else {
            Analog_Clock_Update();
        }

        last_update = now;
    }
}

void Clock_App_SwitchMode(void) {
    if(current_mode == CLOCK_DIGITAL) {
        current_mode = CLOCK_ANALOG;
        lv_obj_add_flag(digital_clock_label, LV_OBJ_FLAG_HIDDEN);
        // lv_obj_clear_flag(analog_clock_canvas, LV_OBJ_FLAG_HIDDEN);
    } else {
        current_mode = CLOCK_DIGITAL;
        // lv_obj_add_flag(analog_clock_canvas, LV_OBJ_FLAG_HIDDEN);
        lv_obj_clear_flag(digital_clock_label, LV_OBJ_FLAG_HIDDEN);
    }
}
```

## Этап 6: Тестирование и отладка

### 6.1 Компиляция и сборка
```bash
make clean
make
```

### 6.2 Прошивка
```bash
st-flash write build/New_CLOCK.elf 0x08000000
```

### 6.3 Отладка
- Проверка инициализации дисплея
- Тестирование SPI передачи
- Проверка работы таймеров
- Отладка через UART

### 6.4 Оптимизация
- Настройка буферов LVGL
- Оптимизация SPI скорости
- Настройка частоты обновления

## Этап 7: Дополнительные функции

### 7.1 Настройки времени
- Кнопка для установки времени
- Экран настроек

### 7.2 Темы и стили
- Светлая/темная тема
- Кастомные шрифты

### 7.3 Энергосбережение
- Автоматическое выключение подсветки
- Спящий режим

## Ожидаемые характеристики

- **Flash**: ~150-200KB
- **RAM**: ~60-80KB
- **FPS**: 30-60
- **Время разработки**: 2-3 недели

## Риски и решения

### SPI производительность
**Риск**: Низкая скорость обновления дисплея
**Решение**: Использовать DMA, увеличить частоту SPI до 40MHz

### LVGL ресурсы
**Риск**: Недостаточно RAM/Flash
**Решение**: Оптимизировать буферы, отключить ненужные функции

### Точность времени
**Риск**: Неточный ход часов
**Решение**: Добавить RTC модуль, калибровка таймера

## Заключение

Этот план позволяет создать функциональные часы с современным GUI, используя проверенные технологии. LVGL обеспечивает высокое качество интерфейса при минимальных ресурсах, а текущая распиновка полностью подходит для реализации проекта.

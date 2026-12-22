# Анализ touchscreen кода из NanoVNA_src

## Дата анализа
25 декабря 2025, 13:22

## Важное открытие

**NanoVNA использует ADC микроконтроллера для touchscreen, а не XPT2046!**

Это объясняет, почему наши попытки с XPT2046 не давали правильных значений - на плате ILI9341 touchscreen подключен напрямую к ADC MCU.

## Структура touchscreen в NanoVNA

### Используемые пины
```c
// Управление touchscreen линиями
#define BIT_UP1     3   // PA3 - кнопка UP
#define BIT_PUSH    2   // PA2 - кнопка PUSH
#define BIT_DOWN1   1   // PA1 - кнопка DOWN

// Touchscreen пины
PB0 - X+ (drive high/low)
PB1 - Y+ (drive high/low)
PA6 - X- (ADC input)
PA7 - Y- (ADC input)
```

### ADC каналы
```c
ADC_CHSELR_CHSEL6 - X координата (PA6)
ADC_CHSELR_CHSEL7 - Y координата (PA7)
```

## Функции touchscreen в NanoVNA

### touch_prepare_sense()
```c
void touch_prepare_sense(void) {
  // open Y line
  palSetPadMode(GPIOB, 1, PAL_MODE_INPUT_PULLDOWN);
  palSetPadMode(GPIOA, 7, PAL_MODE_INPUT_PULLDOWN);
  // force high X line
  palSetPadMode(GPIOB, 0, PAL_MODE_OUTPUT_PUSHPULL);
  palSetPad(GPIOA, 6);
  palSetPadMode(GPIOA, 6, PAL_MODE_OUTPUT_PUSHPULL);
  palSetPad(GPIOA, 6);
}
```

### touch_measure_x()
```c
static int touch_measure_x(void) {
  int v;
  // open X line
  palSetPadMode(GPIOB, 0, PAL_MODE_INPUT_PULLDOWN);
  palSetPadMode(GPIOA, 6, PAL_MODE_INPUT_PULLDOWN);
  // drive low to high on Y line
  palSetPadMode(GPIOB, 1, PAL_MODE_OUTPUT_PUSHPULL);
  palSetPad(GPIOB, 1);
  palSetPadMode(GPIOA, 7, PAL_MODE_OUTPUT_PUSHPULL);
  palClearPad(GPIOA, 7);

  chThdSleepMilliseconds(2);
  v = adc_single_read(ADC_CHSELR_CHSEL6);
  return v;
}
```

### touch_measure_y()
```c
static int touch_measure_y(void) {
  int v;
  // open Y line
  palSetPadMode(GPIOB, 1, PAL_MODE_INPUT_PULLDOWN);
  palSetPadMode(GPIOA, 7, PAL_MODE_INPUT_PULLDOWN);
  // drive low to high on X line
  palSetPadMode(GPIOB, 0, PAL_MODE_OUTPUT_PUSHPULL);
  palClearPad(GPIOB, 0);
  palSetPadMode(GPIOA, 6, PAL_MODE_OUTPUT_PUSHPULL);
  palSetPad(GPIOA, 6);

  chThdSleepMilliseconds(2);
  v = adc_single_read(ADC_CHSELR_CHSEL7);
  return v;
}
```

### touch_check()
```c
static int touch_check(void) {
  int stat = touch_status();
  if (stat) {
    chThdSleepMilliseconds(10);
    int x = touch_measure_x();
    int y = touch_measure_y();
    if (touch_status()) {
      last_touch_x = x;
      last_touch_y = y;
    }
    touch_prepare_sense();
  }

  if (stat != last_touch_status) {
    last_touch_status = stat;
    return stat ? EVT_TOUCH_PRESSED : EVT_TOUCH_RELEASED;
  }
  return stat ? EVT_TOUCH_DOWN : EVT_TOUCH_NONE;
}
```

## Адаптация для нашего проекта

### Что нужно изменить

1. **Заменить XPT2046 код на ADC код**
2. **Использовать GPIO пины PB0, PB1, PA6, PA7**
3. **Настроить ADC каналы 6 и 7**
4. **Использовать функции из NanoVNA**

### Совместимые функции
- `touch_measure_x()` - можно адаптировать
- `touch_measure_y()` - можно адаптировать
- `touch_prepare_sense()` - можно адаптировать
- `touch_check()` - можно адаптировать

### Калибровка
В NanoVNA используется калибровка:
```c
int16_t touch_cal[4] = { 1000, 1000, 130, 180 }; // x1, y1, x_scale, y_scale

void touch_position(int *x, int *y) {
  *x = (last_touch_x - config.touch_cal[0]) * 16 / config.touch_cal[2];
  *y = (last_touch_y - config.touch_cal[1]) * 16 / config.touch_cal[3];
}
```

## План адаптации

### Шаг 1: Заменить XPT2046 код
- Убрать весь код XPT2046
- Добавить функции из NanoVNA
- Настроить GPIO для touchscreen

### Шаг 2: Настроить ADC
- Включить ADC каналы 6 и 7
- Настроить ADC для однократных измерений

### Шаг 3: Калибровка
- Добавить процедуру калибровки touchscreen
- Сохранять калибровочные коэффициенты

### Шаг 4: Интеграция с LVGL
- Использовать touch_position() для получения координат
- Передать в LVGL touchscreen драйвер

## Преимущества подхода NanoVNA

1. **Простота** - не нужен дополнительный чип XPT2046
2. **Надежность** - прямое измерение через ADC
3. **Совместимость** - код уже протестирован на аналогичной плате
4. **Калибровка** - встроенная процедура калибровки

## Заключение

Код touchscreen из NanoVNA_src полностью совместим с нашей платой и может быть успешно адаптирован. Это решит проблемы с неправильными координатами, которые мы наблюдали при использовании XPT2046.

**Следующие шаги:** Адаптировать функции из NanoVNA для нашего проекта STM32F411.

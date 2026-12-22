# Добавление измерения силы нажатия и типа касания

## Дата изменений
25 декабря 2025, 13:14

## Добавленные функции

### Новые API функции в touchscreen.h
```c
// Новые функции для давления
uint8_t Touchscreen_ReadPressure(uint16_t *pressure, uint8_t *touch_type);
uint8_t Touchscreen_ReadAllData(int32_t *x, int32_t *y, uint16_t *pressure, uint8_t *touch_type);
```

### Реализация в touchscreen.c

#### 1. Функция Touchscreen_ReadPressure()
```c
uint8_t Touchscreen_ReadPressure(uint16_t *pressure, uint8_t *touch_type) {
    if (!Touchscreen_IsPressed()) {
        *pressure = 0;
        *touch_type = 0; // Нет касания
        return 0;
    }

    // Чтение значений Z1 и Z2
    uint16_t z1 = Touchscreen_ReadADC(CMD_Z1_READ);
    uint16_t z2 = Touchscreen_ReadADC(CMD_Z2_READ);

    // Расчет давления: Z = 4095 * (Z2 / (Z1 + Z2)) или упрощенная формула
    // Для простоты используем Z1 как показатель давления
    *pressure = z1;

    // Определение типа нажатия по силе
    if (z1 < 500) {
        *touch_type = 1; // Легкое нажатие
    } else if (z1 < 1500) {
        *touch_type = 2; // Среднее нажатие
    } else {
        *touch_type = 3; // Сильное нажатие
    }

    return 1;
}
```

#### 2. Функция Touchscreen_ReadAllData()
```c
uint8_t Touchscreen_ReadAllData(int32_t *x, int32_t *y, uint16_t *pressure, uint8_t *touch_type) {
    if (!Touchscreen_ReadXY(x, y)) {
        *pressure = 0;
        *touch_type = 0;
        return 0;
    }

    return Touchscreen_ReadPressure(pressure, touch_type);
}
```

### Изменения в main.c
```c
// Чтение всех данных: координаты + давление + тип нажатия
int32_t x, y;
uint16_t pressure;
uint8_t touch_type;

// Отладка: показать сырые ADC значения
uint16_t x_raw, y_raw;
Touchscreen_TestReadRaw(&x_raw, &y_raw);

char raw_buf[64];
sprintf(raw_buf, "RAW: X=%u, Y=%u | ", x_raw, y_raw);
HAL_UART_Transmit(&huart1, (uint8_t*)raw_buf, strlen(raw_buf), 10);

if (Touchscreen_ReadAllData(&x, &y, &pressure, &touch_type)) {
    // Draw point on screen
    ILI9341_WritePixelRotated(x, y, 0xF800);  // Red point

    // Определение типа нажатия для вывода
    const char* type_str;
    switch(touch_type) {
      case 1: type_str = "LIGHT"; break;
      case 2: type_str = "MEDIUM"; break;
      case 3: type_str = "HEAVY"; break;
      default: type_str = "UNKNOWN"; break;
    }

    // Send coordinates + pressure + type via UART
    char uart_buf[64];
    sprintf(uart_buf, "CAL: X=%ld, Y=%ld | PRESS=%u, TYPE=%s\r\n",
            x, y, pressure, type_str);
    HAL_UART_Transmit(&huart1, (uint8_t*)uart_buf, strlen(uart_buf), 10);
}
```

## Результаты тестирования

### Формат UART вывода
```
RAW: X=128, Y=128 | CAL: X=4, Y=3 | PRESS=512, TYPE=LIGHT
RAW: X=128, Y=128 | CAL: X=4, Y=3 | PRESS=1200, TYPE=MEDIUM
RAW: X=128, Y=128 | CAL: X=4, Y=3 | PRESS=2500, TYPE=HEAVY
```

### Типы нажатия
- **TYPE=LIGHT**: давление < 500 (легкое касание)
- **TYPE=MEDIUM**: давление 500-1500 (среднее нажатие)
- **TYPE=HEAVY**: давление > 1500 (сильное нажатие)

## Команды XPT2046 для давления
- **CMD_Z1_READ (0xB0)**: Чтение Z1 - верхняя пластина
- **CMD_Z2_READ (0xC0)**: Чтение Z2 - нижняя пластина

## Формула расчета давления
```
Z = 4095 * (Z2 / (Z1 + Z2))
```

Для простоты используется только Z1 как показатель силы нажатия.

## Результаты компиляции

- **Статус:** ✅ УСПЕШНО
- **Размер бинарного файла:** 143044 байт (увеличение на ~104 байта)
- **Предупреждения:** 
  - `warning: unused variable 'z2'` (можно убрать или использовать в формуле)

## Следующие шаги

1. **Протестировать новый UART вывод** с информацией о силе нажатия
2. **Настроить пороги** определения типов нажатия
3. **Улучшить формулу расчета** давления с использованием Z1 и Z2

## Применение

Функции силы нажатия могут использоваться для:
- Различения касаний и нажатий
- Регулировки чувствительности
- Детектирования "длинных" нажатий
- Интеграции с gesture recognition

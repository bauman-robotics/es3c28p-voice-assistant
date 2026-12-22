# Анализ touchscreen реализации в examples/STM32-ILI9341_stm32f411_version

## Дата анализа
25 декабря 2025, 13:48

## Обзор реализации

В папке `examples/STM32-ILI9341_stm32f411_version` найдена готовая реализация touchscreen для ILI9341 + STM32F411.

## Архитектура

### **Bit-banging SPI (программный SPI)**
- **Не использует аппаратный SPI** - работает через GPIO пины
- **CLK**: PB10 (SCK)
- **MOSI**: PB15 (SDO)
- **MISO**: PB14 (SDI)
- **CS**: PB13
- **IRQ**: PB9

### **Функции чтения**

#### **TP_Read()** - чтение 16 бит от touchscreen
```c
uint16_t TP_Read(void) {
    uint8_t i = 16;
    uint16_t value = 0;
    while(i > 0x00) {
        value <<= 1;
        HAL_GPIO_WritePin(TP_CLK_PORT, TP_CLK_PIN, GPIO_PIN_SET);
        HAL_GPIO_WritePin(TP_CLK_PORT, TP_CLK_PIN, GPIO_PIN_RESET);
        if(HAL_GPIO_ReadPin(TP_MISO_PORT, TP_MISO_PIN) != 0) {
            value++;
        }
        i--;
    };
    return value;
}
```

#### **TP_Write()** - отправка байта touchscreen
```c
void TP_Write(uint8_t value) {
    uint8_t i = 0x08;
    HAL_GPIO_WritePin(TP_CLK_PORT, TP_CLK_PIN, GPIO_PIN_RESET);
    while(i > 0) {
        if((value & 0x80) != 0x00) {
            HAL_GPIO_WritePin(TP_MOSI_PORT, TP_MOSI_PIN, GPIO_PIN_SET);
        } else {
            HAL_GPIO_WritePin(TP_MOSI_PORT, TP_MOSI_PIN, GPIO_PIN_RESET);
        }
        value <<= 1;
        HAL_GPIO_WritePin(TP_CLK_PORT, TP_CLK_PIN, GPIO_PIN_SET);
        HAL_GPIO_WritePin(TP_CLK_PORT, TP_CLK_PIN, GPIO_PIN_RESET);
        i--;
    };
}
```

## Последовательность чтения координат

### **TP_Read_Coordinates()**
```c
// 1. Подготовка пинов
HAL_GPIO_WritePin(TP_CLK_PORT, TP_CLK_PIN, GPIO_PIN_SET);
HAL_GPIO_WritePin(TP_MOSI_PORT, TP_MOSI_PIN, GPIO_PIN_SET);
HAL_GPIO_WritePin(TP_CS_PORT, TP_CS_PIN, GPIO_PIN_SET);

// 2. Выборка координат (NO_OF_POSITION_SAMPLES = 1000 раз!)
while((samples > 0)&&(HAL_GPIO_ReadPin(TP_IRQ_PORT, TP_IRQ_PIN) == 0)) {
    // Чтение Y (CMD_RDY = 0x90)
    TP_Write(CMD_RDY);
    rawy = TP_Read();
    avg_y += rawy;

    // Чтение X (CMD_RDX = 0xD0)
    TP_Write(CMD_RDX);
    rawx = TP_Read();
    avg_x += rawx;

    samples--;
    counted_samples++;
}

// 3. Усреднение
calculating_x /= counted_samples;
calculating_y /= counted_samples;

// 4. Калибровка
Coordinates[0] = ((240 - (rawx/X_TRANSLATION)) - X_OFFSET)*X_MAGNITUDE;
Coordinates[1] = ((rawy/Y_TRANSLATION)- Y_OFFSET)*Y_MAGNITUDE;
```

## Калибровка

### **Коэффициенты**
```c
#define X_OFFSET        13
#define Y_OFFSET        15
#define X_MAGNITUDE     1.16
#define Y_MAGNITUDE     1.16
#define X_TRANSLATION   273  // 65535/240
#define Y_TRANSLATION   204  // 65535/320
```

### **Формула преобразования**
```c
Coordinates[0] = ((240 - (rawx/X_TRANSLATION)) - X_OFFSET)*X_MAGNITUDE;
Coordinates[1] = ((rawy/Y_TRANSLATION)- Y_OFFSET)*Y_MAGNITUDE;
```

## Сравнение с нашей текущей реализацией

### **Плюсы найденной реализации:**

1. **✅ Bit-banging SPI** - не зависит от аппаратного SPI
2. **✅ Правильная последовательность** - CMD_RDY (0x90) для Y, CMD_RDX (0xD0) для X
3. **✅ Усреднение выборок** - 1000 измерений для точности
4. **✅ Правильное чтение 16 бит** - TP_Read() читает 16 бит
5. **✅ Калибровка** - использует оффсеты и магнитуды

### **Минусы:**

1. **❌ Очень медленная** - 1000 выборок = очень долгое чтение
2. **❌ Занимает GPIO пины** - PB10, PB14, PB15 вместо SPI2
3. **❌ Нет давления** - только координаты
4. **❌ Хардкод калибровки** - не runtime калибровка

### **Наша текущая реализация:**
- **✅ Быстрая** - аппаратный SPI2
- **✅ Давление** - измеряет Z1/Z2
- **✅ Совместима** с нашей схемой (SPI2 пины)
- **❌ Неправильный протокол** - RX_DATA всегда 0

## Вывод: ПОДХОДИТ ЛИ НАМ ЭТА РЕАЛИЗАЦИЯ?

### **Частично подходит:**

**✅ Можно использовать:**
- Протокол bit-banging SPI
- Правильную последовательность команд (CMD_RDY/CMD_RDX)
- Логику чтения 16 бит
- Калибровочные коэффициенты

**❌ Не подходит:**
- GPIO пины (PB10, PB14, PB15) вместо SPI2
- Слишком медленная (1000 выборок)
- Отсутствие измерения давления

## Рекомендация

**Использовать как основу, но адаптировать:**

1. **Взять правильный протокол** чтения XPT2046 из этой реализации
2. **Использовать аппаратный SPI2** вместо bit-banging
3. **Уменьшить количество выборок** до 10-50 для скорости
4. **Добавить измерение давления** (Z1/Z2)
5. **Настроить калибровку** под нашу плату

## Следующие действия

1. **Попробовать bit-banging** по этой схеме для проверки
2. **Адаптировать протокол** для аппаратного SPI2
3. **Протестировать** правильность координат

**Итог: Эта реализация - отличная основа для исправления нашей touchscreen!**

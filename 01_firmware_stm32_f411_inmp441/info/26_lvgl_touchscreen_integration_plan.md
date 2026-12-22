# План интеграции touchscreen с LVGL

## Дата плана
25 декабря 2025, 13:59

## Цель
Интегрировать рабочий touchscreen драйвер с LVGL для создания интерактивных пользовательских интерфейсов.

## Текущая ситуация
✅ Touchscreen работает корректно:
- Координаты читаются правильно
- Калибровка настроена
- SPI протокол реализован

❌ LVGL не знает о touchscreen:
- Нет input device драйвера
- Касания не передаются в LVGL

## Задачи интеграции

### **1. Создать LVGL touchscreen драйвер**
**Файл:** `Core/Src/lvgl_touchscreen.c`

**Функции:**
```c
// Callback функция для LVGL
void lvgl_touchscreen_read(lv_indev_t *indev, lv_indev_data_t *data);

// Регистрация touchscreen в LVGL
lv_indev_t* lvgl_touchscreen_init(void);
```

### **2. Настроить LVGL input device**
**В main.c добавить:**
```c
// После lvgl_init()
lv_indev_t *touch_indev = lvgl_touchscreen_init();
```

### **3. Протестировать базовые виджеты**
**Создать тестовый экран с:**
- Кнопками
- Слайдерами
- Textarea для ввода

### **4. Реализовать виртуальную клавиатуру**
**Интегрировать с существующим keyboard_screen:**
- Подключить touchscreen к клавиатуре
- Обработать касания клавиш
- Ввести текст в textarea

## Техническая реализация

### **LVGL Touchscreen драйвер:**
```c
void lvgl_touchscreen_read(lv_indev_t *indev, lv_indev_data_t *data) {
    int32_t x, y;

    if (Touchscreen_ReadXY(&x, &y)) {
        data->point.x = x;
        data->point.y = y;
        data->state = LV_INDEV_STATE_PRESSED;
    } else {
        data->state = LV_INDEV_STATE_RELEASED;
    }
}

lv_indev_t* lvgl_touchscreen_init(void) {
    lv_indev_t *indev = lv_indev_create();
    lv_indev_set_type(indev, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(indev, lvgl_touchscreen_read);
    return indev;
}
```

### **Интеграция с keyboard_screen:**
```c
// В keyboard_screen.c добавить обработку touchscreen
void keyboard_event_handler(lv_event_t *e) {
    lv_obj_t *btn = lv_event_get_target(e);
    const char *txt = lv_label_get_text(lv_obj_get_child(btn, 0));

    // Добавить символ к тексту
    lv_textarea_add_text(textarea, txt);
}
```

## Порядок выполнения

### **Шаг 1: Создать базовый драйвер (15 мин)**
1. Создать `lvgl_touchscreen.c`
2. Реализовать callback функцию
3. Зарегистрировать в main.c

### **Шаг 2: Тестирование виджетов (30 мин)**
1. Создать тестовый экран с кнопками
2. Проверить касания кнопок
3. Отладить позиционирование

### **Шаг 3: Виртуальная клавиатура (45 мин)**
1. Активировать keyboard_screen
2. Подключить touchscreen события
3. Тестировать ввод текста

### **Шаг 4: Финализация (15 мин)**
1. Отключить отладочные логи
2. Очистить код
3. Протестировать полную функциональность

## Ожидаемые результаты

### **После Шага 1:**
- LVGL распознает касания
- Можно нажимать на LVGL объекты

### **После Шага 2:**
- Рабочие кнопки, слайдеры, textarea
- Визуальная обратная связь

### **После Шага 3:**
- Полнофункциональная виртуальная клавиатура
- Ввод текста через touchscreen

### **После Шага 4:**
- Чистый, оптимизированный код
- Готовый к использованию проект

## Риски и решения

### **Проблема:** Координаты LVGL не совпадают с touchscreen
**Решение:** Проверить калибровку и ориентацию экрана

### **Проблема:** Касания не регистрируются
**Решение:** Проверить callback функцию и регистрацию indev

### **Проблема:** Клавиатура не реагирует
**Решение:** Проверить event handlers и связи между объектами

## Критерии успеха

- ✅ **LVGL объекты реагируют на касания**
- ✅ **Виртуальная клавиатура работает**
- ✅ **Текст вводится корректно**
- ✅ **Нет ложных срабатываний**

## Следующие действия

**Начать с Шага 1:** Создать базовый LVGL touchscreen драйвер.

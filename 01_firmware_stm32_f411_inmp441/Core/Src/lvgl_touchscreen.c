/**
 * @file lvgl_touchscreen.c
 * @brief LVGL touchscreen driver for XPT2046
 */

#include "lvgl.h"
#include "uart_chat.h"
#include "touchscreen.h"
#include "ui_menu.h"   /* ui_touch_vis_show */
#include "config.h"
#include "src/indev/lv_indev_private.h"   /* long_press_time/repeat_time */
#include <stdio.h>
#include <string.h>

// Extern UART handle
extern UART_HandleTypeDef huart1;

/* --- инъекция касаний (команды UART) --------------------------------- */
static volatile int32_t  sim_x, sim_y;
static volatile uint8_t  sim_on;          /* 1 — нажатие эмулируется */
static volatile uint32_t sim_release_at;  /* когда отпустить (0 — вручную) */

void lvgl_touch_sim_press(int32_t x, int32_t y, uint32_t hold_ms)
{
    if (x < 0) x = 0;
    if (y < 0) y = 0;
    if (x > 319) x = 319;
    if (y > 239) y = 239;
    sim_x = x;
    sim_y = y;
    sim_on = 1;
    sim_release_at = hold_ms ? (HAL_GetTick() + hold_ms) : 0;

    /* если включён режим визуализации — показать маркер в точке нажатия;
     * hold_ms=0 (CMD:down) — маркер живёт до отпускания */
    ui_touch_vis_show(sim_x, sim_y, hold_ms);
}

void lvgl_touch_sim_release(void)
{
    sim_on = 0;
    sim_release_at = 0;
    ui_touch_vis_hide();     /* отпустили — маркер гаснет сразу */
}

uint8_t lvgl_touch_sim_active(void)
{
    return sim_on;
}

/**
 * @brief LVGL touchscreen read callback
 * @param indev LVGL input device
 * @param data Input data structure
 */
void lvgl_touchscreen_read(lv_indev_t *indev, lv_indev_data_t *data) {
    int32_t x, y;

    /* эмуляция касания: она главнее реального тача */
    if (sim_on) {
        if (sim_release_at && HAL_GetTick() >= sim_release_at) {
            sim_on = 0;
            sim_release_at = 0;
            ui_touch_vis_hide();
            data->state = LV_INDEV_STATE_RELEASED;
            return;
        }
        data->point.x = sim_x;
        data->point.y = sim_y;
        data->state = LV_INDEV_STATE_PRESSED;
        return;
    }

    // Читаем координаты из touchscreen драйвера
    if (Touchscreen_ReadXY(&x, &y)) {
        /* Touchscreen_ReadXY() уже отдаёт координаты экрана (калибровка
         * 5x4 в touchscreen.c), поэтому инверсия осей здесь НЕ нужна.
         * Раньше тут было 319-x и 239-y — остаток от времён, когда драйвер
         * отдавал зеркальные координаты; на клавиатуре это переворачивало
         * экран по обеим осям (исторические коммиты «Need mirror»). */
        data->point.x = x;
        data->point.y = y;
        data->state = LV_INDEV_STATE_PRESSED;

        // Debug log for LVGL touchscreen
        static int counter = 0;
        if (counter++ % 10 == 0) {  // Log every 10th event to avoid spam
            char buf[64];
            sprintf(buf, "[LVGL_TS] X=%ld Y=%ld (corrected from %ld,%ld)\r\n", data->point.x, data->point.y, x, y);
            chat_send_raw((const uint8_t *)buf, (uint32_t)strlen(buf));
        }
    } else {
        // Касания нет
        data->state = LV_INDEV_STATE_RELEASED;
    }
}

/**
 * @brief Initialize LVGL touchscreen driver
 * @return Pointer to created input device
 */
lv_indev_t* lvgl_touchscreen_init(void) {
    // Создаем input device
    lv_indev_t *indev = lv_indev_create();

    // Настраиваем как pointer (touchscreen)
    lv_indev_set_type(indev, LV_INDEV_TYPE_POINTER);

    // Устанавливаем callback функцию чтения
    lv_indev_set_read_cb(indev, lvgl_touchscreen_read);

    /* Убираем «щедрый» автоповтор LVGL: 400 мс удержания давали 2-4 лишних
     * символа на клавиатуре (замерено: 14 повторов из 68 нажатий). */
    indev->long_press_time        = TOUCH_LONG_PRESS_MS;
    indev->long_press_repeat_time = TOUCH_LONG_PRESS_REPEAT_MS;

    return indev;
}

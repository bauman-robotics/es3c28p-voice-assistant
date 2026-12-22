/**
 * @file lvgl_touchscreen.h
 * @brief LVGL touchscreen driver header
 */

#ifndef LVGL_TOUCHSCREEN_H
#define LVGL_TOUCHSCREEN_H

#include "lvgl.h"
#include <stdint.h>

// Function declarations
lv_indev_t* lvgl_touchscreen_init(void);

/* Инъекция касаний по команде из UART: позволяет «нажимать» любую точку
 * экрана программно. hold_ms=0 — держать до явного release. */
void lvgl_touch_sim_press(int32_t x, int32_t y, uint32_t hold_ms);
void lvgl_touch_sim_release(void);
uint8_t lvgl_touch_sim_active(void);

#endif /* LVGL_TOUCHSCREEN_H */

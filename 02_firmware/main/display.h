#ifndef DISPLAY_H
#define DISPLAY_H

#include <stdbool.h>
#include <stdint.h>

#include "lvgl.h"

#define DISPLAY_WIDTH   320
#define DISPLAY_HEIGHT  240

void display_init(void);
void display_lock(void);
void display_unlock(void);

bool display_touch_read(uint16_t *x, uint16_t *y);

/* Эмуляция касания для CMD:tap / CMD:down / CMD:up. */
void display_touch_sim_press(int32_t x, int32_t y, uint32_t hold_ms);
void display_touch_sim_release(void);
void display_touch_sim_show(int32_t x, int32_t y);

void display_set_backlight(bool on);
uint32_t display_frame_count(void);

#endif

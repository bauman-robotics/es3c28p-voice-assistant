/**
 * @file touch_test.c
 * @brief Проверка калибровки: нажимаем на красные цели и видим промах в px.
 *
 * Рисуются те же 20 узлов, что и на калибровке. При касании:
 *   - красная цель — куда надо попасть;
 *   - зелёная точка — куда драйвер отнёс нажатие;
 *   - рядом подпись с ошибкой в пикселях и строка в UART.
 * Так видно, врёт ли калибровка в углу, в центре или равномерно.
 */

#include "touch_test.h"
#include "touchscreen.h"
#include "touch_grid.h"
#include "config.h"
#include "usart.h"
#include "main.h"
#include "uart_chat.h"
#include "lvgl.h"
#include "ui_menu.h"

LV_FONT_DECLARE(lv_font_cyr14);   /* кириллица: montserrat_14 её не содержит */

#include <stdio.h>
#include <string.h>
#include <math.h>

#define TT_POINTS (TG_NX * TG_NY)

static lv_obj_t *target[TT_POINTS];   /* красные цели */
static lv_obj_t *mark_dot;            /* зелёная точка — где «увидели» */
static lv_obj_t *err_label;           /* подпись с ошибкой */
static lv_obj_t *src_label;           /* заводская / пользовательская */
static uint8_t   was_pressed;
static uint8_t   hits;

static void tt_uart(const char *s)
{
    chat_send_raw((const uint8_t *)s, (uint32_t)(uint16_t)strlen(s));
}

static void tt_timer_cb(lv_timer_t *t);

void create_touch_test_screen(void)
{
    lv_obj_t *scr = lv_screen_active();

    lv_obj_set_style_bg_color(scr, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);

    /* цели */
    for (int k = 0; k < TT_POINTS; k++) {
        int i = k % TG_NX, j = k / TG_NX;
        target[k] = lv_obj_create(scr);
        lv_obj_remove_style_all(target[k]);
        lv_obj_set_size(target[k], 12, 12);
        lv_obj_set_style_radius(target[k], LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_bg_color(target[k], lv_color_make(220, 40, 40), 0);
        lv_obj_set_style_bg_opa(target[k], LV_OPA_COVER, 0);
        lv_obj_set_pos(target[k], tg_x[i] - 6, tg_y[j] - 6);
        lv_obj_remove_flag(target[k], LV_OBJ_FLAG_CLICKABLE);
        lv_obj_remove_flag(target[k], LV_OBJ_FLAG_SCROLLABLE);
    }

    /* зелёная точка — фактическое положение нажатия */
    mark_dot = lv_obj_create(scr);
    lv_obj_remove_style_all(mark_dot);
    lv_obj_set_size(mark_dot, 10, 10);
    lv_obj_set_style_radius(mark_dot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(mark_dot, lv_color_make(0, 255, 102), 0);
    lv_obj_set_style_bg_opa(mark_dot, LV_OPA_COVER, 0);
    lv_obj_remove_flag(mark_dot, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_remove_flag(mark_dot, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(mark_dot, LV_OBJ_FLAG_HIDDEN);

    /* подписи */
    src_label = lv_label_create(scr);
    lv_obj_set_style_text_font(src_label, &lv_font_cyr14, 0);
    lv_obj_set_style_text_color(src_label,
        Touchscreen_CalIsUser() ? lv_color_make(0, 255, 102) : lv_color_make(160, 160, 160), 0);
    lv_label_set_text(src_label, Touchscreen_CalIsUser()
                      ? "калибровка: пользовательская"
                      : "калибровка: заводская");
    lv_obj_align(src_label, LV_ALIGN_TOP_LEFT, 6, 4);

    err_label = lv_label_create(scr);
    lv_obj_set_style_text_font(err_label, &lv_font_cyr14, 0);
    lv_obj_set_style_text_color(err_label, lv_color_white(), 0);
    lv_label_set_text(err_label, "нажмите на красные точки");
    lv_obj_align(err_label, LV_ALIGN_TOP_MID, 0, 22);

    was_pressed = 0;
    hits = 0;

    ui_register_mode_timer(lv_timer_create(tt_timer_cb, 20, NULL));
}

/* Таймер проверки: вызывается из коммутатора экранов через ui_register_mode_timer. */
static void tt_timer_cb(lv_timer_t *t)
{
    (void)t;

    uint8_t pressed = (HAL_GPIO_ReadPin(T_IRQ_GPIO_Port, T_IRQ_Pin) == GPIO_PIN_RESET);
    if (!pressed) { was_pressed = 0; return; }
    if (was_pressed) return;
    was_pressed = 1;

    int32_t x, y;
    if (!Touchscreen_ReadXY(&x, &y)) return;

    /* ближайшая цель */
    int best = 0, best_d2 = 0x7FFFFFFF;
    for (int k = 0; k < TT_POINTS; k++) {
        int i = k % TG_NX, j = k / TG_NX;
        int dx = x - tg_x[i], dy = y - tg_y[j];
        int d2 = dx * dx + dy * dy;
        if (d2 < best_d2) { best_d2 = d2; best = k; }
    }
    int i = best % TG_NX, j = best / TG_NX;
    float err = sqrtf((float)best_d2);

    /* зелёная точка — куда драйвер отнёс нажатие */
    lv_obj_remove_flag(mark_dot, LV_OBJ_FLAG_HIDDEN);
    lv_obj_set_pos(mark_dot, x - 5, y - 5);

    lv_label_set_text_fmt(err_label, "промах %.1f px в точке (%d,%d)", (double)err, tg_x[i], tg_y[j]);
    lv_obj_align(err_label, LV_ALIGN_TOP_MID, 0, 22);

    char b[96];
    int n = snprintf(b, sizeof(b), "[TEST] target=(%d,%d) got=(%ld,%ld) err=%.1f px\r\n",
                     tg_x[i], tg_y[j], (long)x, (long)y, (double)err);
    if (n > 0) tt_uart(b);

    hits++;
    if (hits >= TT_POINTS) tt_uart("[TEST] все 20 точек проверены\r\n");
}

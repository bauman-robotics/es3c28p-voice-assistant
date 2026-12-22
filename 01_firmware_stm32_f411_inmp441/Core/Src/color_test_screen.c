/**
 * @file color_test_screen.c
 * @brief Диагностический экран: 8 эталонных полос фиксированных цветов.
 *
 * Цвета задаются обычным lv_color_make(r, g, b), без каких-либо костылей
 * вокруг BGR и байтового порядка. По тому, что реально видно на панели,
 * однозначно определяется преобразование цвета в текущем тракте и
 * проверяется правильность настройки (MADCTL + порядок байт).
 */

#include "color_test_screen.h"
#include "uart_chat.h"
#include "lvgl.h"
#include "config.h"
#include "usart.h"
#include <stdio.h>
#include <string.h>

void create_color_test_screen(void)
{
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);

    /* слева-направо: R G B WHITE YELLOW MAGENTA CYAN GRAY */
    static const lv_color_t cols[8] = {
        LV_COLOR_MAKE(255,   0,   0),   /* 1 красный   */
        LV_COLOR_MAKE(  0, 255,   0),   /* 2 зелёный   */
        LV_COLOR_MAKE(  0,   0, 255),   /* 3 синий     */
        LV_COLOR_MAKE(255, 255, 255),   /* 4 белый     */
        LV_COLOR_MAKE(255, 255,   0),   /* 5 жёлтый    */
        LV_COLOR_MAKE(255,   0, 255),   /* 6 пурпурный */
        LV_COLOR_MAKE(  0, 255, 255),   /* 7 голубой   */
        LV_COLOR_MAKE(128, 128, 128),   /* 8 серый     */
    };

    const int32_t bw = DISPLAY_WIDTH / 8;
    for (int i = 0; i < 8; i++) {
        lv_obj_t *bar = lv_obj_create(scr);
        lv_obj_remove_style_all(bar);
        lv_obj_set_pos(bar, i * bw, 0);
        lv_obj_set_size(bar, bw, DISPLAY_HEIGHT);
        lv_obj_set_style_bg_color(bar, cols[i], 0);
        lv_obj_set_style_bg_opa(bar, LV_OPA_COVER, 0);
    }
}

void color_test_report(void)
{
    static const char msg[] =
        "COLOR TEST (8 полос слева-направо, ширина 40px)\r\n"
        "ожидается: 1 красный | 2 зелёный | 3 синий | 4 белый |\r\n"
        "           5 жёлтый | 6 пурпурный | 7 голубой | 8 серый\r\n"
        "схема: MADCTL=0x28, байты меняются в flush (lv_draw_sw_rgb565_swap)\r\n";
    chat_send_raw((const uint8_t *)msg, (uint32_t)sizeof(msg) - 1);
}

/**
 * @file ui_menu.h
 * @brief Коммутатор экранов: меню и режимы (часы, куб, клавиатура, калибровка).
 *
 * Все экраны рисуются на активном экране LVGL, поэтому переключение — это
 * очистка текущего экрана + удаление таймеров режима + вызов конструктора.
 * Таймеры регистрируются сами (ui_register_mode_timer), иначе при каждом
 * переключении они бы накапливались.
 */

#ifndef UI_MENU_H
#define UI_MENU_H

#include "lvgl.h"

#ifdef __cplusplus
extern "C" {
#endif

void ui_show_menu(void);
void ui_show_image(void);
void ui_show_clock(void);
void ui_show_cube(void);
void ui_show_keyboard(void);
void ui_show_touch_calib(void);
void ui_show_calib_menu(void);
void ui_show_touch_test(void);
void ui_show_bigtext(void);
void ui_show_asr(void);   /* распознанный текст: тёмный фон, зелёные буквы */

/* Шрифт окна «Экран хоста»: 0 — 14 px, 1 — 18 px (как в меню). */
void ui_host_set_font(int idx);
int  ui_host_get_font(void);
void ui_show_colors(void);

/* Общие помощники для экранов в отдельных файлах: очистить экран и добавить
 * кнопку «меню» в угол. */
void ui_reset_screen(void);
void ui_add_menu_button(void);

/* Конструкторы режимов вызывают это для своих периодических таймеров,
 * чтобы коммутатор мог их удалить при переходе. */
void ui_register_mode_timer(lv_timer_t *t);

/* Статистика времени отрисовки (CMD:uitime): главный цикл кладёт сюда
 * суммарные такты, а команда их печатает и обнуляет. */
void ui_perf_set(uint32_t sum, uint32_t max, uint32_t cnt);
void ui_perf_report(void);
void ui_tick_report(void);   /* CMD:ticktest: HAL_GetTick и DWT->CYCCNT */

/* Визуализация эмулированного касания: красное кольцо в точке нажатия.
 * Живёт на верхнем слое LVGL, поэтому видно поверх любого экрана. */
void    ui_touch_vis_enable(int on);
int     ui_touch_vis_state(void);
void    ui_touch_vis_show(int32_t x, int32_t y, uint32_t hold_ms);
void    ui_touch_vis_hide(void);

#ifdef __cplusplus
}
#endif

#endif /* UI_MENU_H */

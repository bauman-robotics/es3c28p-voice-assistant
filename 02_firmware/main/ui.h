#ifndef UI_H
#define UI_H

#include <stdbool.h>
#include <stdint.h>

void ui_init(void);

void ui_lock(void);
void ui_unlock(void);

void ui_show_menu(void);
void ui_show_clock(void);
void ui_show_cube(void);
void ui_show_keyboard(void);
void ui_show_touch_calib(void);
void ui_show_calib_menu(void);
void ui_show_touch_test(void);
void ui_show_bigtext(void);
void ui_show_asr(void);
void ui_show_colors(void);
void ui_show_audio(void);
void ui_audio_stop(void);
void ui_audio_set_mode(int mode);
int ui_audio_get_mode(void);
void ui_audio_report(void);
void ui_audio_set_period(int ms);
int ui_audio_get_period(void);

void ui_host_set_font(int idx);
int ui_host_get_font(void);

/* Добавить строку в текущее текстовое окно (bigtext/asr/keyboard). */
void ui_text_append(const char *text);
/* Временная строка-приглашение: удаляется при следующей текстовой строке. */
void ui_text_mic_marker(const char *text);
void ui_set_sink(void *ta);
void ui_register_mode_timer(void *timer);

/* Бинарный протокол: картинка RGB565. */
void ui_image_begin(int w, int h);
void ui_image_data(const uint8_t *data, int len);
void ui_image_end(void);
bool ui_image_active(void);

#endif

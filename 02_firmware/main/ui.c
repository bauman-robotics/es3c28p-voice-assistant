#include "ui.h"
#include "display.h"
#include "audio.h"
#include "proto.h"
#include "keyboard.h"
#include "cube.h"
#include "app_config.h"
#include "audio_screen.h"

#include "esp_heap_caps.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "lvgl.h"

#include <stdio.h>
#include <string.h>
#include <time.h>

LV_FONT_DECLARE(lv_font_cyr14);
LV_FONT_DECLARE(lv_font_menu18);
LV_FONT_DECLARE(lv_font_clock48);
LV_FONT_DECLARE(lv_font_week30);

#define UI_BG           lv_color_black()
#define UI_CARD         lv_color_make(6, 16, 6)
#define UI_BORDER       lv_color_make(42, 96, 45)
#define UI_TEXT         lv_color_make(0, 255, 102)
#define UI_TEXT_DIM     lv_color_make(102, 187, 106)
#define UI_PRESSED      lv_color_make(12, 30, 12)

#define IMG_W_MAX       320
#define IMG_H_MAX       240
#define IMG_BUF_BYTES   (IMG_W_MAX * IMG_H_MAX * 2)

static SemaphoreHandle_t s_ui_mutex;
static lv_obj_t *s_sink_ta;
static lv_obj_t *s_host_ta;
static int s_host_font;
static int s_asr_active;
static lv_timer_t *s_mode_timer;
static bool s_mic_mark_active;
static size_t s_mic_mark_prefix_len;

static lv_obj_t *s_img_canvas;
static uint8_t *s_img_buf;
static int s_img_w;
static int s_img_h;
static int s_img_pos;
static bool s_img_active;

static void ui_reset_screen_locked(void);

void ui_lock(void)
{
    if (s_ui_mutex) {
        xSemaphoreTakeRecursive(s_ui_mutex, portMAX_DELAY);
    }
}

void ui_unlock(void)
{
    if (s_ui_mutex) {
        xSemaphoreGiveRecursive(s_ui_mutex);
    }
}

static lv_obj_t *add_menu_button(void)
{
    lv_obj_t *btn = lv_button_create(lv_screen_active());
    lv_obj_set_size(btn, 72, 28);
    lv_obj_align(btn, LV_ALIGN_TOP_RIGHT, -6, 4);
    lv_obj_set_style_bg_color(btn, UI_CARD, 0);
    lv_obj_set_style_bg_opa(btn, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(btn, 10, 0);
    lv_obj_set_style_border_width(btn, 1, 0);
    lv_obj_set_style_border_color(btn, UI_BORDER, 0);
    lv_obj_set_style_shadow_width(btn, 0, 0);

    lv_obj_t *lbl = lv_label_create(btn);
    lv_label_set_text(lbl, "меню");
    lv_obj_set_style_text_font(lbl, &lv_font_cyr14, 0);
    lv_obj_set_style_text_color(lbl, UI_TEXT, 0);
    lv_obj_center(lbl);
    return btn;
}

static void menu_cb(lv_event_t *e);

static lv_obj_t *add_menu_button_real(void)
{
    lv_obj_t *btn = add_menu_button();
    lv_obj_add_event_cb(btn, menu_cb, LV_EVENT_CLICKED, NULL);
    return btn;
}

static void set_screen_dark(void)
{
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, UI_BG, 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
}

static void reset_objects_locked(void)
{
    s_host_ta = NULL;
    s_sink_ta = NULL;
    s_mic_mark_active = false;
    s_mic_mark_prefix_len = 0;
    s_img_canvas = NULL;
    s_img_active = false;
    if (s_mode_timer) {
        lv_timer_delete(s_mode_timer);
        s_mode_timer = NULL;
    }
    lv_obj_clean(lv_screen_active());
}

static void ui_reset_screen_locked(void)
{
    if (s_img_buf) {
        /* буфер живёт отдельно от экрана, не освобождаем */
    }
    if (s_asr_active) {
        s_asr_active = 0;
        audio_mic_run(false);
        proto_send_line("[ASR] off");
    }
    ui_audio_stop();
    reset_objects_locked();
    set_screen_dark();
}

static void menu_cb(lv_event_t *e)
{
    (void)e;
    ui_show_menu();
}

static void menu_item_cb(lv_event_t *e)
{
    intptr_t id = (intptr_t)lv_event_get_user_data(e);
    switch (id) {
    case 0: ui_show_clock(); break;
    case 1: ui_show_cube(); break;
    case 2: ui_show_keyboard(); break;
    case 3: ui_show_calib_menu(); break;
    case 4: ui_show_bigtext(); break;
    case 5: ui_show_audio(); break;
    case 7: ui_show_asr(); break;
    default: break;
    }
}

static void menu_item_at(lv_obj_t *parent, const char *text, intptr_t id,
                         int32_t x, int32_t y, int32_t w)
{
    lv_obj_t *btn = lv_button_create(parent);
    lv_obj_set_size(btn, w, 28);
    lv_obj_set_pos(btn, x, y);
    lv_obj_set_style_bg_color(btn, UI_CARD, 0);
    lv_obj_set_style_bg_opa(btn, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(btn, 10, 0);
    lv_obj_set_style_border_width(btn, 1, 0);
    lv_obj_set_style_border_color(btn, UI_BORDER, 0);
    lv_obj_set_style_shadow_width(btn, 0, 0);
    lv_obj_add_event_cb(btn, menu_item_cb, LV_EVENT_CLICKED, (void *)id);

    lv_obj_t *lbl = lv_label_create(btn);
    lv_label_set_text(lbl, text);
    lv_obj_set_style_text_font(lbl, &lv_font_cyr14, 0);
    lv_obj_set_style_text_color(lbl, UI_TEXT, 0);
    lv_obj_center(lbl);
}

static void menu_item(lv_obj_t *parent, const char *text, intptr_t id, int32_t y)
{
    menu_item_at(parent, text, id, 20, y, DISPLAY_WIDTH - 40);
}

void ui_show_menu(void)
{
    ui_lock();
    ui_reset_screen_locked();
    lv_obj_t *scr = lv_screen_active();

    lv_obj_t *title = lv_label_create(scr);
    lv_label_set_text(title, "ВЫБОР РЕЖИМА");
    lv_obj_set_style_text_font(title, &lv_font_menu18, 0);
    lv_obj_set_style_text_color(title, UI_TEXT, 0);
    lv_obj_align(title, LV_ALIGN_TOP_MID, 0, 6);

    menu_item_at(scr, "Часы", 0, 30, 30, 126);
    menu_item_at(scr, "Куб (3D)", 1, 164, 30, 126);
    menu_item(scr, "Клавиатура", 2, 62);
    menu_item(scr, "Калибровка тача", 3, 94);
    menu_item(scr, "Экран хоста", 4, 126);
    menu_item(scr, "Визуализация звука", 5, 158);
    menu_item(scr, "Ассистент", 7, 190);
    ui_unlock();
}

static void bigtext_exit_cb(lv_event_t *e)
{
    (void)e;
    ui_show_menu();
}

static lv_obj_t *create_text_screen(const char *title, bool asr)
{
    lv_obj_t *scr = lv_screen_active();
    if (title) {
        lv_obj_t *lbl = lv_label_create(scr);
        lv_label_set_text(lbl, title);
        lv_obj_set_style_text_font(lbl, &lv_font_menu18, 0);
        lv_obj_set_style_text_color(lbl, UI_TEXT, 0);
        lv_obj_align(lbl, LV_ALIGN_TOP_LEFT, 8, 4);
    }

    lv_obj_t *ta = lv_textarea_create(scr);
    lv_obj_remove_style_all(ta);
    lv_obj_set_pos(ta, 4, 32);
    lv_obj_set_size(ta, DISPLAY_WIDTH - 8, DISPLAY_HEIGHT - 36);
    lv_obj_set_style_text_font(ta, &lv_font_cyr14, 0);
    lv_obj_set_style_bg_color(ta, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(ta, LV_OPA_COVER, 0);
    lv_obj_set_style_text_color(ta, asr ? UI_TEXT : UI_TEXT_DIM, 0);
    lv_obj_set_style_border_color(ta, UI_BORDER, 0);
    lv_obj_set_style_border_width(ta, 1, 0);
    lv_obj_set_style_radius(ta, 4, 0);
    lv_obj_set_style_pad_all(ta, 6, 0);
    /* Курсор в окне вывода не нужен: мигающая вертикальная черта
     * отвлекает и выглядит как лишний символ под меткой микрофона. */
    lv_obj_set_style_bg_opa(ta, LV_OPA_TRANSP, LV_PART_CURSOR);
    lv_obj_set_style_text_opa(ta, LV_OPA_TRANSP, LV_PART_CURSOR);
    lv_obj_set_style_border_width(ta, 0, LV_PART_CURSOR);
    lv_obj_set_style_outline_width(ta, 0, LV_PART_CURSOR);
    lv_obj_set_style_shadow_width(ta, 0, LV_PART_CURSOR);
    lv_textarea_set_text(ta, "");
    if (!asr) {
        lv_obj_add_event_cb(ta, bigtext_exit_cb, LV_EVENT_CLICKED, NULL);
    }
    s_sink_ta = ta;
    add_menu_button_real();
    return ta;
}

void ui_show_bigtext(void)
{
    ui_lock();
    ui_reset_screen_locked();
    create_text_screen(NULL, false);
    s_host_ta = s_sink_ta;
    s_host_font = 0;
    ui_unlock();
}

void ui_show_asr(void)
{
    ui_lock();
    s_asr_active = 0;
    ui_reset_screen_locked();
    create_text_screen("АССИСТЕНТ", true);
    s_asr_active = 1;
    proto_send_line("[ASR] on");
    ui_unlock();
}

static void ui_remove_mic_marker_locked(void)
{
    if (!s_mic_mark_active || !s_sink_ta) {
        return;
    }
    const char *cur = lv_textarea_get_text(s_sink_ta);
    while (cur && strlen(cur) > s_mic_mark_prefix_len) {
        lv_textarea_delete_char(s_sink_ta);
        cur = lv_textarea_get_text(s_sink_ta);
    }
    s_mic_mark_active = false;
    s_mic_mark_prefix_len = 0;
}

/* Показать временную строку-приглашение (например, «.»). Она будет
 * удалена при следующей обычной строке ui_text_append(). */
void ui_text_mic_marker(const char *text)
{
    if (!text || !*text) {
        return;
    }
    ui_lock();
    ui_remove_mic_marker_locked();
    if (s_sink_ta) {
        const char *cur = lv_textarea_get_text(s_sink_ta);
        s_mic_mark_prefix_len = cur ? strlen(cur) : 0;
        lv_textarea_add_text(s_sink_ta, text);
        lv_textarea_add_char(s_sink_ta, '\n');
        lv_textarea_set_cursor_pos(s_sink_ta, LV_TEXTAREA_CURSOR_LAST);
        s_mic_mark_active = true;
    }
    ui_unlock();
}

void ui_text_append(const char *text)
{
    if (!text) {
        return;
    }
    ui_lock();
    if (s_img_active) {
        /* текст пришёл после картинки — возвращаемся в окно текста */
        s_img_active = false;
        ui_reset_screen_locked();
        create_text_screen(NULL, false);
        s_host_ta = s_sink_ta;
        s_host_font = 0;
    }
    if (s_sink_ta) {
        ui_remove_mic_marker_locked();
        lv_textarea_add_text(s_sink_ta, text);
        lv_textarea_add_char(s_sink_ta, '\n');
        lv_textarea_set_cursor_pos(s_sink_ta, LV_TEXTAREA_CURSOR_LAST);
    }
    ui_unlock();
}

static void clock_timer_cb(lv_timer_t *t)
{
    (void)t;
    time_t now = time(NULL);
    struct tm tm_now;
    localtime_r(&now, &tm_now);
    lv_obj_t *lbl = (lv_obj_t *)lv_timer_get_user_data(t);
    if (lbl) {
        char buf[24];
        snprintf(buf, sizeof(buf), "%02d:%02d:%02d",
                 tm_now.tm_hour, tm_now.tm_min, tm_now.tm_sec);
        lv_label_set_text(lbl, buf);
    }
}

void ui_show_clock(void)
{
    ui_lock();
    ui_reset_screen_locked();
    lv_obj_t *scr = lv_screen_active();

    lv_obj_t *time_lbl = lv_label_create(scr);
    lv_obj_set_style_text_font(time_lbl, &lv_font_clock48, 0);
    lv_obj_set_style_text_color(time_lbl, UI_TEXT, 0);
    lv_obj_align(time_lbl, LV_ALIGN_CENTER, 0, -30);
    lv_label_set_text(time_lbl, "00:00:00");

    lv_obj_t *date_lbl = lv_label_create(scr);
    lv_obj_set_style_text_font(date_lbl, &lv_font_cyr14, 0);
    lv_obj_set_style_text_color(date_lbl, UI_TEXT_DIM, 0);
    lv_obj_align(date_lbl, LV_ALIGN_CENTER, 0, 40);
    time_t now = time(NULL);
    struct tm tm_now;
    localtime_r(&now, &tm_now);
    char buf[64];
    snprintf(buf, sizeof(buf), "%02d.%02d.%04d",
             tm_now.tm_mday, tm_now.tm_mon + 1, tm_now.tm_year + 1900);
    lv_label_set_text(date_lbl, buf);

    s_mode_timer = lv_timer_create(clock_timer_cb, 250, time_lbl);
    add_menu_button_real();
    ui_unlock();
}

void ui_show_audio(void)
{
    ui_lock();
    ui_reset_screen_locked();
    create_audio_screen();
    add_menu_button_real();
    ui_unlock();
}

void ui_show_colors(void)
{
    ui_lock();
    ui_reset_screen_locked();
    lv_obj_t *scr = lv_screen_active();
    (void)scr;
    static const uint32_t colors[] = {
        0xFF0000, 0x00FF00, 0x0000FF, 0xFFFF00,
        0xFF00FF, 0x00FFFF, 0xFFFFFF, 0x000000,
    };
    for (int i = 0; i < 8; i++) {
        lv_obj_t *bar = lv_obj_create(scr);
        lv_obj_remove_style_all(bar);
        lv_obj_set_pos(bar, i * (DISPLAY_WIDTH / 8), 40);
        lv_obj_set_size(bar, DISPLAY_WIDTH / 8, DISPLAY_HEIGHT - 80);
        lv_obj_set_style_bg_color(bar, lv_color_hex(colors[i]), 0);
        lv_obj_set_style_bg_opa(bar, LV_OPA_COVER, 0);
    }
    add_menu_button_real();
    ui_unlock();
}

static void placeholder(const char *title)
{
    ui_lock();
    ui_reset_screen_locked();
    lv_obj_t *scr = lv_screen_active();
    lv_obj_t *lbl = lv_label_create(scr);
    lv_label_set_text(lbl, title);
    lv_obj_set_style_text_font(lbl, &lv_font_menu18, 0);
    lv_obj_set_style_text_color(lbl, UI_TEXT, 0);
    lv_obj_center(lbl);
    add_menu_button_real();
    ui_unlock();
}

void ui_show_cube(void)
{
    ui_lock();
    ui_reset_screen_locked();
    create_cube_screen();
    add_menu_button_real();
    ui_unlock();
}

void ui_show_keyboard(void)
{
    ui_lock();
    ui_reset_screen_locked();
    create_keyboard_screen();
    ui_unlock();
}
void ui_show_touch_calib(void) { placeholder("Калибровка тача"); }
void ui_show_calib_menu(void) { placeholder("Калибровка тача"); }
void ui_show_touch_test(void) { placeholder("Тест тача"); }

void ui_set_sink(void *ta)
{
    ui_lock();
    s_sink_ta = (lv_obj_t *)ta;
    ui_unlock();
}

void ui_register_mode_timer(void *timer)
{
    ui_lock();
    if (s_mode_timer) {
        lv_timer_delete(s_mode_timer);
    }
    s_mode_timer = (lv_timer_t *)timer;
    ui_unlock();
}

void ui_host_set_font(int idx)
{
    ui_lock();
    s_host_font = (idx == 1) ? 1 : 0;
    if (s_host_ta) {
        lv_obj_set_style_text_font(s_host_ta,
                                   s_host_font ? &lv_font_menu18 : &lv_font_cyr14, 0);
        lv_obj_invalidate(s_host_ta);
    }
    ui_unlock();
}

int ui_host_get_font(void)
{
    return s_host_font;
}

/* ------------------------------------------------------------------ */
/* Картинка: RGB565 little-endian, буфер в PSRAM, вывод через LVGL.   */
/* ------------------------------------------------------------------ */
void ui_image_begin(int w, int h)
{
    if (w <= 0 || h <= 0 || w > IMG_W_MAX || h > IMG_H_MAX) {
        return;
    }
    ui_lock();
    ui_reset_screen_locked();
    if (!s_img_buf) {
        s_img_buf = heap_caps_malloc(IMG_BUF_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (!s_img_buf) {
            s_img_buf = heap_caps_malloc(IMG_BUF_BYTES, MALLOC_CAP_8BIT);
        }
    }
    s_img_w = w;
    s_img_h = h;
    s_img_pos = 0;
    s_img_active = true;
    if (s_img_buf) {
        lv_obj_t *canvas = lv_canvas_create(lv_screen_active());
        s_img_canvas = canvas;
        lv_canvas_set_buffer(canvas, s_img_buf, w, h, LV_COLOR_FORMAT_RGB565);
        lv_obj_set_pos(canvas, 0, 0);
    }
    add_menu_button_real();
    ui_unlock();
}

void ui_image_data(const uint8_t *data, int len)
{
    if (!s_img_active || !s_img_buf || len <= 0) {
        return;
    }
    int limit = s_img_w * s_img_h * 2;
    int n = limit - s_img_pos;
    if (n <= 0) {
        return;
    }
    if (len < n) {
        n = len;
    }
    memcpy(s_img_buf + s_img_pos, data, (size_t)n);
    s_img_pos += n;
}

void ui_image_end(void)
{
    ui_lock();
    if (s_img_active && s_img_canvas) {
        lv_obj_invalidate(s_img_canvas);
    }
    ui_unlock();
}

bool ui_image_active(void)
{
    return s_img_active;
}

static void ui_task(void *arg)
{
    (void)arg;
    while (1) {
        ui_lock();
        uint32_t wait = lv_timer_handler();
        ui_unlock();
        if (wait < 2) {
            wait = 2;
        }
        if (wait > 50) {
            wait = 50;
        }
        vTaskDelay(pdMS_TO_TICKS(wait));
    }
}

void ui_init(void)
{
    s_ui_mutex = xSemaphoreCreateRecursiveMutex();
#if ENABLE_UI_MENU
    ui_show_menu();
#else
    ui_show_clock();
#endif
    xTaskCreate(ui_task, "ui", 8192, NULL, 4, NULL);
}

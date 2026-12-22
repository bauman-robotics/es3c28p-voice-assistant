/**
 * @file ui_menu.c
 * @brief Меню выбора режима + коммутация экранов.
 */

#include "ui_menu.h"
#include "ui_image.h"
#include "lvgl.h"
#include "config.h"
#include "usart.h"

#include "lvgl_port.h"          /* create_clock_screen, create_hello_world_screen */
#include "anim_test_screen.h"   /* create_anim_cube_screen */
#include "keyboard_screen.h"    /* create_keyboard_screen */
#include "touch_calib.h"
#include "uart_chat.h"
#include "color_test_screen.h"
#include "ui_demo.h"
#include "audio_screen.h"
#include "mic_i2s.h"
#include "touch_test.h"
#include "touchscreen.h"
#include "config_store.h"        /* create_touch_calib_screen */

#include <stdio.h>
#include <string.h>

LV_FONT_DECLARE(lv_font_cyr14);
LV_FONT_DECLARE(lv_font_menu18);   /* DejaVu 18: полная кириллица */

#define UI_TIMERS_MAX 8
static lv_timer_t *mode_timers[UI_TIMERS_MAX];

static lv_obj_t *vis_dot;      /* маркер эмулированного касания */
static uint8_t   asr_screen_active;   /* открыт экран «Ассистент» */

/* Единая палитра интерфейса (та же, что на экране часов). */
#define UI_BG           lv_color_black()
#define UI_CARD         lv_color_make(6, 16, 6)
#define UI_BORDER       lv_color_make(42, 96, 45)
#define UI_TEXT_DIM     lv_color_make(102, 187, 106)
#define UI_TEXT         lv_color_make(0, 255, 102)
#define UI_PRESSED      lv_color_make(12, 30, 12)

static lv_font_t menu_font;         /* крупный, для страницы меню */
static lv_font_t menu_font_small;   /* мелкий, для кнопки «меню» */
static uint8_t   menu_font_ready;

static void menu_fonts_init(void);   /* определена ниже */


/* Статистика отрисовки из главного цикла (для CMD:uitime). */
static uint32_t ui_t_sum, ui_t_max, ui_t_cnt, ui_t_t0;

void ui_perf_set(uint32_t sum, uint32_t max, uint32_t cnt)
{
    if (ui_t_cnt == 0) ui_t_t0 = HAL_GetTick();
    ui_t_sum = sum; ui_t_max = max; ui_t_cnt = cnt;
}

/* Проверка тактирования: печатает HAL_GetTick и DWT->CYCCNT, чтобы снаружи
 * сравнить их с реальным временем (CMD:ticktest). */
void ui_tick_report(void)
{
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    char b[96];
    int n = snprintf(b, sizeof(b), "[TICK] ms=%lu cyc=%lu\r\n",
                     (unsigned long)HAL_GetTick(), (unsigned long)DWT->CYCCNT);
    if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
}

void ui_perf_report(void)
{
    char b[128];
    /* 96 МГц: 1 мкс = 96 тактов, 1 мс = 96000 тактов. */
    uint32_t win = HAL_GetTick() - ui_t_t0;      /* окно измерения, мс */
    double busy = (double)ui_t_sum / 96000.0;    /* всего в отрисовке, мс */
    int n = snprintf(b, sizeof(b),
        "[UI] окно=%lu мс | вызовов=%lu | средн=%.2f мс | макс=%.2f мс | занято %.1f%%\r\n",
        (unsigned long)win, (unsigned long)ui_t_cnt,
        ui_t_cnt ? busy / ui_t_cnt : 0.0,
        (double)ui_t_max / 96000.0,
        win ? busy * 100.0 / (double)win : 0.0);
    if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
    ui_t_sum = ui_t_max = ui_t_cnt = 0;
}

void ui_register_mode_timer(lv_timer_t *t)
{
    if (t == NULL) return;
    for (int i = 0; i < UI_TIMERS_MAX; i++) {
        if (mode_timers[i] == NULL) { mode_timers[i] = t; return; }
    }
}

void ui_reset_screen(void)
{
    ui_image_close();   /* картинка рисуется мимо LVGL — закрыть перед сменой экрана */
    /* Экран удаляется — приёмник UART-текста мог указывать на его объект.
     * Без этого после перехода приходил бы текст в освобождённую память. */
    chat_set_sink(NULL);
    clock_screen_forget();   /* метки часов удалены вместе с экраном */
    vis_dot = NULL;      /* объект удалён вместе с экраном */
    for (int i = 0; i < UI_TIMERS_MAX; i++) {
        if (mode_timers[i]) {
            lv_timer_delete(mode_timers[i]);
            mode_timers[i] = NULL;
        }
    }
    /* Ушли с экрана визуализации — микрофон (такт) гасим. */
    ui_audio_stop();

    /* Ушли с экрана ассистента — скажем хосту, чтобы он остановил
     * распознавание (см. pollLog в GUI). */
    if (asr_screen_active) {
        asr_screen_active = 0;
        MIC_Run(0);              /* ушли — гасим такт микрофона на самой плате */
        chat_send("[ASR] off");
    }

    lv_obj_t *scr = lv_screen_active();
    if (scr) lv_obj_clean(scr);
}

static void ui_log(const char *name)
{
    char b[64];
    int n = snprintf(b, sizeof(b), "[UI] t=%lu -> %s\r\n",
                     (unsigned long)HAL_GetTick(), name);
    if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)(uint16_t)n);
}

/* --------------------------------------------------------------------------
 * Меню
 * ------------------------------------------------------------------------ */
static void menu_item_cb(lv_event_t *e)
{
    intptr_t id = (intptr_t)lv_event_get_user_data(e);
    switch (id) {
        case 0: ui_show_clock();       break;
        case 1: ui_show_cube();        break;
        case 2: ui_show_keyboard();    break;
        case 3: ui_show_calib_menu(); break;
        case 4: ui_show_bigtext();     break;
        case 5: ui_show_audio();       break;   /* демо убрано из меню */
        case 7: ui_show_asr();         break;   /* текст от ассистента */
#if ENABLE_IMAGE_MODE && !HOST_SCREEN_COMBINED
        case 6: ui_show_image();       break;
#endif
        default: break;
    }
}

/* menu_font — сабсет 20 px только для страницы меню;
 * menu_font_small — полный кириллический 14 px (кнопка и большое окно). */
static void menu_fonts_init(void)
{
    if (menu_font_ready) return;
    memcpy(&menu_font, &lv_font_menu18, sizeof(menu_font));
    menu_font.fallback = &lv_font_montserrat_14;
    memcpy(&menu_font_small, &lv_font_cyr14, sizeof(menu_font_small));
    menu_font_small.fallback = &lv_font_montserrat_14;
    menu_font_ready = 1;
}

static lv_obj_t *menu_add_item_at(lv_obj_t *parent, const char *text, intptr_t id,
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
    lv_obj_set_style_bg_color(btn, UI_PRESSED, LV_STATE_PRESSED);
    lv_obj_add_event_cb(btn, menu_item_cb, LV_EVENT_CLICKED, (void *)id);

    lv_obj_t *lbl = lv_label_create(btn);
    lv_label_set_text(lbl, text);
    lv_obj_set_style_text_font(lbl, menu_font_ready ? &menu_font : &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl, UI_TEXT, 0);
    lv_obj_center(lbl);
    return btn;
}

static lv_obj_t *menu_add_item(lv_obj_t *parent, const char *text, intptr_t id, int32_t y)
{
    return menu_add_item_at(parent, text, id, 30, y, 260);
}

void ui_show_menu(void)
{
    ui_reset_screen();
    ui_log("MENU");

    menu_fonts_init();

    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, UI_BG, 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);

    lv_obj_t *title = lv_label_create(scr);
    lv_label_set_text(title, "ВЫБОР РЕЖИМА");
    lv_obj_set_style_text_font(title, &menu_font, 0);
    lv_obj_set_style_text_color(title, UI_TEXT, 0);
    lv_obj_align(title, LV_ALIGN_TOP_MID, 0, 8);

    /* Часы и Куб — в одну строку двумя кнопками: в меню стало на пункт
     * больше (Аудио), а по вертикали места впритык. */
    menu_add_item_at(scr, "Часы",     0, 30,  30, 126);
    menu_add_item_at(scr, "Куб (3D)", 1, 164, 30, 126);
    menu_add_item(scr, "Клавиатура",     2, 62);
    menu_add_item(scr, "Калибровка тача", 3, 94);
#if HOST_SCREEN_COMBINED
    /* текст и картинка — один режим: что пришлёт хост, то и на экране */
    menu_add_item(scr, "Экран хоста",    4, 126);
#else
    menu_add_item(scr, "Большой текст",  4, 126);
#endif
    /* Две отдельные строки: подписи длиннее, в половину ширины не влезают. */
    menu_add_item(scr, "Визуализация звука", 5, 158);
    menu_add_item(scr, "Ассистент",          7, 190);
#if ENABLE_IMAGE_MODE && !HOST_SCREEN_COMBINED
    menu_add_item(scr, "Картинка",       6, 190);
#endif
}

/* --------------------------------------------------------------------------
 * Режимы
 * ------------------------------------------------------------------------ */
/* Небольшая кнопка «меню» в углу: с часов и куба иначе не вернуться —
 * галочка есть только на клавиатуре. */
static void menu_btn_cb(lv_event_t *e)
{
    (void)e;
    ui_show_menu();
}

#if ENABLE_IMAGE_MODE
/* Режим «Картинка»: полосы приходят по COBS и пишутся прямо в панель.
 * Выход — касание экрана (см. main.c). */
void ui_show_image(void)
{
    ui_reset_screen();
    ui_image_begin(320, 240);   /* чёрный экран, ждём данные */
}
#endif

void ui_add_menu_button(void)
{
    menu_fonts_init();
    lv_obj_t *scr = lv_screen_active();
    lv_obj_t *btn = lv_button_create(scr);
    lv_obj_set_size(btn, 56, 20);
    lv_obj_align(btn, LV_ALIGN_TOP_RIGHT, -6, 6);
    lv_obj_set_style_bg_color(btn, UI_CARD, 0);
    lv_obj_set_style_bg_opa(btn, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(btn, 10, 0);
    lv_obj_set_style_border_width(btn, 1, 0);
    lv_obj_set_style_border_color(btn, UI_BORDER, 0);
    lv_obj_set_style_shadow_width(btn, 0, 0);
    lv_obj_add_event_cb(btn, menu_btn_cb, LV_EVENT_CLICKED, NULL);

    lv_obj_t *lbl = lv_label_create(btn);
    lv_label_set_text(lbl, "меню");
    lv_obj_set_style_text_font(lbl, menu_font_ready ? &menu_font_small : &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(lbl, UI_TEXT_DIM, 0);
    lv_obj_center(lbl);
}

void ui_show_clock(void)
{
    ui_reset_screen();
    ui_log("CLOCK");
    create_clock_screen();
    ui_add_menu_button();
}

void ui_show_cube(void)
{
    ui_reset_screen();
    ui_log("CUBE");
    create_anim_cube_screen();
    ui_add_menu_button();
}

void ui_show_keyboard(void)
{
    ui_reset_screen();
    ui_log("KEYBOARD");
    create_keyboard_screen();
}

/* --------------------------------------------------------------------------
 * Визуализация эмулированного касания
 *
 * Маркер — дочерний объект активного экрана. На этой сборке LVGL объект
 * на lv_layer_top() создавался с верными координатами, но в кадр не попадал,
 * поэтому верхний слой не используем.
 * ------------------------------------------------------------------------ */
#define VIS_DOT_SIZE  10
/* хвост после нажатия: маркер гаснет не мгновенно, иначе короткий тап
 * (120 мс) на 26-мс кадре можно вообще не увидеть */
#define VIS_TAIL_MS   80

static lv_obj_t   *vis_dot;
static lv_timer_t *vis_timer;
static int         vis_on;

static void vis_hide_cb(lv_timer_t *t)
{
    if (vis_dot) lv_obj_add_flag(vis_dot, LV_OBJ_FLAG_HIDDEN);
    vis_timer = NULL;
    lv_timer_delete(t);
}

static void vis_create(void)
{
    if (vis_dot) return;

    vis_dot = lv_obj_create(lv_screen_active());
    lv_obj_set_size(vis_dot, VIS_DOT_SIZE, VIS_DOT_SIZE);
    lv_obj_set_style_radius(vis_dot, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(vis_dot, lv_color_make(255, 0, 0), 0);
    lv_obj_set_style_bg_opa(vis_dot, LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(vis_dot, lv_color_white(), 0);
    lv_obj_set_style_border_width(vis_dot, 1, 0);
    lv_obj_set_style_pad_all(vis_dot, 0, 0);
    lv_obj_remove_flag(vis_dot, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_remove_flag(vis_dot, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(vis_dot, LV_OBJ_FLAG_HIDDEN);
}

void ui_touch_vis_enable(int on)
{
    vis_on = on ? 1 : 0;
    if (vis_on) {
        vis_create();
    } else if (vis_dot) {
        lv_obj_add_flag(vis_dot, LV_OBJ_FLAG_HIDDEN);
    }
}

int ui_touch_vis_state(void)
{
    return vis_on;
}

void ui_touch_vis_hide(void)
{
    if (vis_timer) {
        lv_timer_delete(vis_timer);
        vis_timer = NULL;
    }
    if (vis_dot && !lv_obj_has_flag(vis_dot, LV_OBJ_FLAG_HIDDEN)) {
        lv_obj_add_flag(vis_dot, LV_OBJ_FLAG_HIDDEN);
    }
}

/* hold_ms — сколько будет длиться нажатие; 0 — держим до CMD:up,
 * и тогда маркер живёт до ui_touch_vis_hide(). */
void ui_touch_vis_show(int32_t x, int32_t y, uint32_t hold_ms)
{
    if (!vis_on) return;
    vis_create();
    if (vis_dot == NULL) return;

    lv_obj_remove_flag(vis_dot, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_foreground(vis_dot);

    /* translate вместо set_pos: раскладка слоя/экрана перебивает позицию */
    lv_obj_align(vis_dot, LV_ALIGN_TOP_LEFT, 0, 0);
    lv_obj_set_style_translate_x(vis_dot, x - VIS_DOT_SIZE / 2, 0);
    lv_obj_set_style_translate_y(vis_dot, y - VIS_DOT_SIZE / 2, 0);
    lv_obj_invalidate(vis_dot);

    if (vis_timer) {
        lv_timer_delete(vis_timer);
        vis_timer = NULL;
    }
    if (hold_ms > 0) {
        vis_timer = lv_timer_create(vis_hide_cb, hold_ms + VIS_TAIL_MS, NULL);
    }
}

/* --------------------------------------------------------------------------
 * Подменю калибровки: заводская / калибровать / тест / сброс
 * ------------------------------------------------------------------------ */
static lv_obj_t *calib_src_label;

static void calib_status_refresh(void)
{
    if (calib_src_label == NULL) return;
    int user = Touchscreen_CalIsUser();
    lv_label_set_text(calib_src_label, user ? "текущая: пользовательская"
                                            : "текущая: заводская");
    lv_obj_set_style_text_color(calib_src_label,
        user ? lv_color_make(0, 255, 102) : UI_TEXT_DIM, 0);
}

static void calib_sub_cb(lv_event_t *e)
{
    intptr_t id = (intptr_t)lv_event_get_user_data(e);
    switch (id) {
    case 0:   /* калибровать */
        ui_show_touch_calib();
        break;
    case 1:   /* тест */
        ui_show_touch_test();
        break;
    case 2:   /* сброс к заводской */
        cfg_cal_erase();
        Touchscreen_CalUseDefault();
        ui_log("CALIB reset to default");
        calib_status_refresh();
        break;
    default:
        break;
    }
}

static lv_obj_t *calib_add_item(lv_obj_t *parent, const char *text, intptr_t id, int32_t y)
{
    lv_obj_t *btn = lv_button_create(parent);
    lv_obj_set_size(btn, 260, 34);
    lv_obj_set_pos(btn, 30, y);
    lv_obj_set_style_bg_color(btn, UI_CARD, 0);
    lv_obj_set_style_bg_opa(btn, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(btn, 10, 0);
    lv_obj_set_style_border_width(btn, 1, 0);
    lv_obj_set_style_border_color(btn, UI_BORDER, 0);
    lv_obj_set_style_shadow_width(btn, 0, 0);
    lv_obj_set_style_bg_color(btn, UI_PRESSED, LV_STATE_PRESSED);
    lv_obj_add_event_cb(btn, calib_sub_cb, LV_EVENT_CLICKED, (void *)id);

    lv_obj_t *lbl = lv_label_create(btn);
    lv_label_set_text(lbl, text);
    lv_obj_set_style_text_font(lbl, &menu_font_small, 0);
    lv_obj_set_style_text_color(lbl, UI_TEXT, 0);
    lv_obj_center(lbl);
    return btn;
}

void ui_show_calib_menu(void)
{
    ui_reset_screen();
    ui_log("CALIB MENU");

    menu_fonts_init();

    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, UI_BG, 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);

    lv_obj_t *title = lv_label_create(scr);
    lv_label_set_text(title, "КАЛИБРОВКА ТАЧА");
    lv_obj_set_style_text_font(title, &menu_font, 0);
    lv_obj_set_style_text_color(title, UI_TEXT, 0);
    lv_obj_align(title, LV_ALIGN_TOP_MID, 0, 8);

    calib_src_label = lv_label_create(scr);
    lv_obj_set_style_text_font(calib_src_label, &menu_font_small, 0);
    lv_obj_align(calib_src_label, LV_ALIGN_TOP_MID, 0, 34);
    calib_status_refresh();

    calib_add_item(scr, "Калибровать",      0, 64);
    calib_add_item(scr, "Тест калибровки",  1, 106);
    calib_add_item(scr, "Сброс к заводской", 2, 148);

    ui_add_menu_button();
}

/* Полноэкранное текстовое окно: сюда пишет и UART, и его же можно читать.
 * Выход — касание в любом месте экрана. */
static void bigtext_exit_cb(lv_event_t *e)
{
    (void)e;
    ui_log("BIGTEXT touch -> MENU");
    ui_show_menu();
}

/* Окно «Экран хоста» и его шрифт: 0 — 14 px, 1 — 18 px (как в меню).
 * CMD:textfont N переключает на ходу, HOST_TEXT_FONT — значение по умолчанию. */
static lv_obj_t *host_ta;
static int host_font_idx = HOST_TEXT_FONT;

static const lv_font_t *host_font(int idx)
{
    menu_fonts_init();
    return (idx == 1) ? &menu_font : &menu_font_small;
}

void ui_host_set_font(int idx)
{
    host_font_idx = (idx == 1) ? 1 : 0;
    if (host_ta != NULL) {
        lv_obj_set_style_text_font(host_ta, host_font(host_font_idx), 0);
        lv_obj_invalidate(host_ta);
    }
}

int ui_host_get_font(void) { return host_font_idx; }

void ui_show_bigtext(void)
{
    ui_reset_screen();
    ui_log("BIGTEXT");

    lv_obj_t *scr = lv_screen_active();
#if HOST_TEXT_DARK
    /* Тёмный вариант в палитре меню/часов: чёрный фон, зелёный текст. */
    lv_obj_set_style_bg_color(scr, UI_BG, 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
#else
    lv_obj_set_style_bg_color(scr, lv_color_white(), 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
#endif

    lv_obj_t *ta = lv_textarea_create(scr);
    lv_obj_set_pos(ta, 0, 0);
    lv_obj_set_size(ta, DISPLAY_WIDTH, DISPLAY_HEIGHT);
    lv_textarea_set_text(ta, "");
    /* ВАЖНО: полный кириллический шрифт, а не сабсет меню — в нём только
     * 44 символа, и текст вида «ДЕМОНСТРАЦИЯ» превращался в квадраты. */
    menu_fonts_init();
    lv_obj_set_style_text_font(ta, host_font(host_font_idx), 0);
    host_ta = ta;                       /* для смены шрифта на ходу */
#if HOST_TEXT_DARK
    lv_obj_set_style_bg_color(ta, UI_BG, 0);
    lv_obj_set_style_bg_opa(ta, LV_OPA_COVER, 0);
    lv_obj_set_style_text_color(ta, UI_TEXT, 0);
    lv_obj_set_style_border_width(ta, 0, 0);
    /* Курсор в окне вывода не нужен: это не поле ввода. */
    lv_obj_set_style_bg_opa(ta, LV_OPA_TRANSP, LV_PART_CURSOR);
    lv_obj_set_style_text_opa(ta, LV_OPA_TRANSP, LV_PART_CURSOR);
    lv_obj_set_style_border_width(ta, 0, LV_PART_CURSOR);
    lv_obj_set_style_outline_width(ta, 0, LV_PART_CURSOR);
    lv_obj_set_style_shadow_width(ta, 0, LV_PART_CURSOR);
#else
    lv_obj_set_style_bg_color(ta, lv_color_white(), 0);
    lv_obj_set_style_bg_opa(ta, LV_OPA_COVER, 0);
    lv_obj_set_style_text_color(ta, lv_color_black(), 0);
    lv_obj_set_style_border_width(ta, 0, 0);
#endif

    chat_set_sink(ta);                       /* UART-текст идёт сюда */

    /* Обработчик вешаем на САМО окно, а не на экран: объект экрана живёт
     * всё время работы и не удаляется lv_obj_clean(), поэтому обработчик
     * на нём срабатывал бы и в других режимах. */
    lv_obj_add_event_cb(ta, bigtext_exit_cb, LV_EVENT_CLICKED, NULL);
}

/* Экран «Ассистент»: распознанный текст в стиле аудио — тёмный фон,
 * зелёные буквы. Текст приходит по UART-строке (chat sink), как в bigtext. */
void ui_show_asr(void)
{
    /* Перерисовка того же экрана — не «выход»: сбрасываем флаг до чистки,
     * иначе уйдёт «[ASR] off» и хост остановит распознавание (получались
     * качели: on -> off -> on). */
    asr_screen_active = 0;
    ui_reset_screen();
    ui_log("ASR");

    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);

    menu_fonts_init();

    lv_obj_t *title = lv_label_create(scr);
    lv_label_set_text(title, "АССИСТЕНТ");
    lv_obj_set_style_text_font(title, &menu_font, 0);       /* 18 px, кириллица */
    lv_obj_set_style_text_color(title, lv_color_make(0, 255, 102), 0);
    lv_obj_align(title, LV_ALIGN_TOP_LEFT, 8, 4);

    lv_obj_t *ta = lv_textarea_create(scr);
    lv_textarea_set_text(ta, "");
    /* Снимаем стили темы целиком: иначе окно оставалось серым, а текст —
     * мелким. Дальше всё своё, в палитре экрана «Аудио». Позицию и размер
     * задаём ПОСЛЕ снятия стилей. */
    lv_obj_remove_style_all(ta);
    lv_obj_set_pos(ta, 4, 34);
    lv_obj_set_size(ta, DISPLAY_WIDTH - 8, DISPLAY_HEIGHT - 38);
    lv_obj_set_style_text_font(ta, &menu_font, 0);           /* 18 px, кириллица */
    lv_obj_set_style_bg_color(ta, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(ta, LV_OPA_COVER, 0);
    lv_obj_set_style_text_color(ta, lv_color_make(0, 255, 102), 0);
    lv_obj_set_style_border_color(ta, lv_color_make(24, 60, 28), 0);
    lv_obj_set_style_border_width(ta, 1, 0);
    lv_obj_set_style_radius(ta, 4, 0);
    lv_obj_set_style_pad_all(ta, 6, 0);
    /* Курсор в окне вывода не нужен. */
    lv_obj_set_style_bg_opa(ta, LV_OPA_TRANSP, LV_PART_CURSOR);
    lv_obj_set_style_text_opa(ta, LV_OPA_TRANSP, LV_PART_CURSOR);
    lv_obj_set_style_border_width(ta, 0, LV_PART_CURSOR);
    lv_obj_set_style_outline_width(ta, 0, LV_PART_CURSOR);
    lv_obj_set_style_shadow_width(ta, 0, LV_PART_CURSOR);

    chat_set_sink(ta);                       /* текст с ПК идёт сюда */

    /* Выход — только кнопкой «меню» в углу (как в остальных режимах).
     * Касание самого окна выходом НЕ делаем: случайное касание рвало
     * распознавание. */
    ui_add_menu_button();

    /* Сказать хосту: ассистент открыт с платы — поднимай поток и распознавание.
     * GUI видит это в логе (/api/log) и сам запускает ассистента. */
    asr_screen_active = 1;
    chat_send("[ASR] on");
}

void ui_show_colors(void)
{
    ui_reset_screen();
    ui_log("COLORS");
    create_color_test_screen();
    ui_add_menu_button();
}

void ui_show_touch_test(void)
{
    ui_reset_screen();
    ui_log("TOUCH_TEST");
    create_touch_test_screen();
    ui_add_menu_button();
}

void ui_show_touch_calib(void)
{
    ui_reset_screen();
    ui_log("TOUCH_CALIB");
    create_touch_calib_screen();
}

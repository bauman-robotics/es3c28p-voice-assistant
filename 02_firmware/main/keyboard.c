/**
 * @file keyboard_screen.c
 * @brief Экран с виртуальной клавиатурой: латиница + кириллица, два регистра.
 *
 * Переключение языка и регистра — клавишами внутри самой клавиатуры:
 *   нижний ряд, первая клавиша  — язык ("РУС" / "EN")
 *   третий ряд, первая клавиша  — регистр ("⇧")
 *
 * LVGL не считает эти тексты служебными и вставляет их в поле ввода как
 * обычные символы, поэтому в обработчике мы удаляем только что вставленное
 * и переключаем режим. Все четыре раскладки заданы явно, чтобы клавиши
 * языка/регистра стояли на одних и тех же местах.
 */

#include "lvgl.h"
#include "ui.h"
#include "proto.h"
#include "keyboard.h"
#include "esp_timer.h"

#define KEYBOARD_DARK 1

#include <stdio.h>
#include <string.h>

LV_FONT_DECLARE(lv_font_cyr14);

/* DejaVu без символов LVGL (backspace, стрелки, OK) — они берутся из
 * встроенного Montserrat через fallback. */
static lv_font_t cyr_font;

static lv_obj_t *kb_obj;
static lv_obj_t *ta_left;
static lv_obj_t *ta_right;
static uint8_t   lang_ru;      /* 0 — латиница, 1 — кириллица */

#define KBW(w) (LV_BUTTONMATRIX_CTRL_POPOVER | (w))

/* --------------------------------------------------------------------------
 * Раскладки. "\n" — конец строки, "" — конец карты.
 * ------------------------------------------------------------------------ */

/* латиница, нижний регистр */
static const char *const map_en_lc[] = {
    "1#", "q", "w", "e", "r", "t", "y", "u", "i", "o", "p", LV_SYMBOL_BACKSPACE, "\n",
    "a", "s", "d", "f", "g", "h", "j", "k", "l", ";", LV_SYMBOL_NEW_LINE, "\n",
    "⇧", "z", "x", "c", "v", "b", "n", "m", ",", ".", "\n",
    "РУС", LV_SYMBOL_LEFT, " ", LV_SYMBOL_RIGHT, LV_SYMBOL_OK, ""
};

/* латиница, верхний регистр */
static const char *const map_en_uc[] = {
    "1#", "Q", "W", "E", "R", "T", "Y", "U", "I", "O", "P", LV_SYMBOL_BACKSPACE, "\n",
    "A", "S", "D", "F", "G", "H", "J", "K", "L", ":", LV_SYMBOL_NEW_LINE, "\n",
    "⇧", "Z", "X", "C", "V", "B", "N", "M", ",", ".", "\n",
    "РУС", LV_SYMBOL_LEFT, " ", LV_SYMBOL_RIGHT, LV_SYMBOL_OK, ""
};

/* ЙЦУКЕН, нижний регистр */
static const char *const map_ru_lc[] = {
    "1#", "й", "ц", "у", "к", "е", "н", "г", "ш", "щ", "з", "х", "ъ", LV_SYMBOL_BACKSPACE, "\n",
    "ф", "ы", "в", "а", "п", "р", "о", "л", "д", "ж", "э", LV_SYMBOL_NEW_LINE, "\n",
    "⇧", "я", "ч", "с", "м", "и", "т", "ь", "б", "ю", "ё", ",", ".", "\n",
    "EN", LV_SYMBOL_LEFT, " ", LV_SYMBOL_RIGHT, LV_SYMBOL_OK, ""
};

/* ЙЦУКЕН, верхний регистр */
static const char *const map_ru_uc[] = {
    "1#", "Й", "Ц", "У", "К", "Е", "Н", "Г", "Ш", "Щ", "З", "Х", "Ъ", LV_SYMBOL_BACKSPACE, "\n",
    "Ф", "Ы", "В", "А", "П", "Р", "О", "Л", "Д", "Ж", "Э", LV_SYMBOL_NEW_LINE, "\n",
    "⇧", "Я", "Ч", "С", "М", "И", "Т", "Ь", "Б", "Ю", "Ё", ",", ".", "\n",
    "EN", LV_SYMBOL_LEFT, " ", LV_SYMBOL_RIGHT, LV_SYMBOL_OK, ""
};

/* цифры и знаки. Во встроенной карте LVGL нет Enter — добавляем свою.
 * "abc" LVGL обрабатывает сам: возврат к буквам (наш map_en_lc). */
static const char *const map_spec[] = {
    "1", "2", "3", "4", "5", "6", LV_SYMBOL_BACKSPACE, "\n",
    "7", "8", "9", "0", "-", "_", LV_SYMBOL_NEW_LINE, "\n",
    "&", "@", "%", "#", "!", "?", "*", "\n",
    "abc", ",", ".", ":", "=", " ", LV_SYMBOL_OK, ""
};

static const lv_buttonmatrix_ctrl_t ctrl_spec[] = {
    KBW(2), KBW(2), KBW(2), KBW(2), KBW(2), KBW(2), KBW(3),
    KBW(2), KBW(2), KBW(2), KBW(2), KBW(2), KBW(2), KBW(3),
    KBW(2), KBW(2), KBW(2), KBW(2), KBW(2), KBW(2), KBW(2),
    KBW(3), KBW(2), KBW(2), KBW(2), KBW(2), KBW(3), KBW(3)
};

/* ширины клавиш; количество элементов должно совпадать с картой */
static const lv_buttonmatrix_ctrl_t ctrl_en[] = {
    KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(5),
    KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(5),
    KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3),
    KBW(4), KBW(3), KBW(10), KBW(3), KBW(3)
};

static const lv_buttonmatrix_ctrl_t ctrl_ru[] = {
    KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(5),
    KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(5),
    KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3), KBW(3),
    KBW(4), KBW(3), KBW(10), KBW(3), KBW(3)
};

static void log_text(const char *tag, const char *txt);   /* определена ниже */

static uint8_t shift_pending;   /* регистр «взведён» только на один символ */

static void apply_mode(int log)
{
    lv_keyboard_mode_t m;
    if (!lang_ru) m = shift_pending ? LV_KEYBOARD_MODE_TEXT_UPPER : LV_KEYBOARD_MODE_TEXT_LOWER;
    else          m = shift_pending ? LV_KEYBOARD_MODE_USER_2   : LV_KEYBOARD_MODE_USER_1;
    lv_keyboard_set_mode(kb_obj, m);

    if (!log) return;
    char b[48];
    int n = snprintf(b, sizeof(b), "[KB] t=%lu lang=%s shift=%s\r\n",
                     (unsigned long)(esp_timer_get_time() / 1000), lang_ru ? "RU" : "EN",
                     shift_pending ? "on" : "off");
    if (n > 0) proto_write(b, (size_t)n, 100);
}

/* Клавиши, которые не должны «съедать» взведённый регистр. */
static int key_is_nonshift(const char *txt)
{
    static const char *const skip[] = {
        LV_SYMBOL_BACKSPACE, LV_SYMBOL_NEW_LINE, LV_SYMBOL_LEFT,
        LV_SYMBOL_RIGHT, LV_SYMBOL_OK, "1#", "abc", "ABC", " ", "\0"
    };
    for (int i = 0; skip[i][0] || i < 9; i++) {
        if (skip[i][0] == '\0') break;
        if (strcmp(txt, skip[i]) == 0) return 1;
    }
    return 0;
}

/* --------------------------------------------------------------------------
 * Содержимое поля ввода в UART
 * ------------------------------------------------------------------------ */
static void ta_changed_cb(lv_event_t *e)
{
    lv_obj_t *ta = lv_event_get_target(e);
    const char *txt = lv_textarea_get_text(ta);

    /* экранируем перевод строки: иначе запись в логе рвётся на несколько строк */
    char esc[128];
    size_t n_in = txt ? strlen(txt) : 0;
    size_t o = 0;
    for (size_t i = 0; i < n_in && o + 3 < sizeof(esc); i++) {
        if (txt[i] == '\n')      { esc[o++] = '\\'; esc[o++] = 'n'; }
        else if (txt[i] == '\r') { esc[o++] = '\\'; esc[o++] = 'r'; }
        else if (txt[i] == '"')   { esc[o++] = '\\'; esc[o++] = '"'; }
        else                       { esc[o++] = txt[i]; }
    }
    esc[o] = '\0';

    char b[160];
    int n = snprintf(b, sizeof(b), "[KB] t=%lu \"%s\"\r\n",
                     (unsigned long)(esp_timer_get_time() / 1000), esc);
    if (n > 0) proto_write(b, (size_t)n, 100);
}

/* --------------------------------------------------------------------------
 * Клавиши языка и регистра.
 *
 * LVGL уже вставил текст клавиши в поле ввода (он не считает "РУС"/"EN"/"⇧"
 * служебными), поэтому сначала удаляем вставленное, затем переключаем режим.
 * ------------------------------------------------------------------------ */
static void kb_special_cb(lv_event_t *e)
{
    lv_obj_t *kb = lv_event_get_target(e);
    uint32_t id = lv_buttonmatrix_get_selected_button(kb);
    if (id == LV_BUTTONMATRIX_BUTTON_NONE) return;
    const char *txt = lv_buttonmatrix_get_button_text(kb, id);
    if (txt == NULL) return;

    lv_obj_t *ta = lv_keyboard_get_textarea(kb);

    /* «⇧» — регистр на ОДИН следующий символ */
    if (strcmp(txt, "⇧") == 0) {
        shift_pending = 1;
        if (ta) lv_textarea_delete_char(ta);   /* убрать вставленный символ */
        apply_mode(1);
        return;
    }

    if (strcmp(txt, "РУС") == 0 || strcmp(txt, "EN") == 0) {
        int strip = (txt[0] == 'E') ? 2 : 3;
        lang_ru = (txt[0] != 'E');
        if (ta) for (int i = 0; i < strip; i++) lv_textarea_delete_char(ta);
        apply_mode(1);
        return;
    }

    /* «→» из левого поля — отправить набранное хосту.
     * LVGL для стрелок текст в поле не вставляет, только двигает курсор. */
    if (strcmp(txt, LV_SYMBOL_RIGHT) == 0) {
        if (ta && ta == ta_left) {
            const char *line = lv_textarea_get_text(ta);
            if (line && line[0]) {
                log_text("SEND", line);
                proto_send_line(line);

                /* Набранное ОСТАЁТСЯ в левом окне: так видно, что именно
                 * отправлено. Эхо в правое окно убрано — правое окно
                 * показывает только ответы хоста. */
            }
        }
        return;
    }

    /* любая обычная клавиша снимает взведённый регистр */
    if (shift_pending && !key_is_nonshift(txt)) {
        shift_pending = 0;
        apply_mode(1);
    }
}

/* Печать строки с экранированием переводов строк и кавычек. */
static void log_text(const char *tag, const char *txt)
{
    char esc[128];
    size_t n_in = txt ? strlen(txt) : 0, o = 0;
    for (size_t i = 0; i < n_in && o + 3 < sizeof(esc); i++) {
        if (txt[i] == '\n')      { esc[o++] = '\\'; esc[o++] = 'n'; }
        else if (txt[i] == '\r') { esc[o++] = '\\'; esc[o++] = 'r'; }
        else if (txt[i] == '"')   { esc[o++] = '\\'; esc[o++] = '"'; }
        else                       { esc[o++] = txt[i]; }
    }
    esc[o] = '\0';

    char b[160];
    int n = snprintf(b, sizeof(b), "[KB] t=%lu %s \"%s\"\r\n",
                     (unsigned long)(esp_timer_get_time() / 1000), tag, esc);
    if (n > 0) proto_write(b, (size_t)n, 100);
}

static void ta_event_cb(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    lv_obj_t *ta = lv_event_get_target(e);
    lv_obj_t *kb = lv_event_get_user_data(e);

    /* «галочка» (LV_SYMBOL_OK): ввод принят — фиксируем текст и закрываем
     * клавиатуру. Без этого обработчика клавиша не делала ничего. */
    if (code == LV_EVENT_READY) {
        /* «галочка» — выход в меню из любого поля, текст не трогаем */
        log_text("OK", lv_textarea_get_text(ta));
        lv_keyboard_set_textarea(kb, NULL);
        ui_show_menu();
        return;
    }

    if (code == LV_EVENT_FOCUSED) {
        lv_keyboard_set_textarea(kb, ta);
        lv_obj_remove_flag(kb, LV_OBJ_FLAG_HIDDEN);
    }
    if (code == LV_EVENT_DEFOCUSED) {
        lv_keyboard_set_textarea(kb, NULL);
        lv_obj_add_flag(kb, LV_OBJ_FLAG_HIDDEN);
    }
}

#if KEYBOARD_DARK
/* Палитра меню/часов для тёмного варианта клавиатуры. */
#define KB_BG      lv_color_black()
#define KB_CARD    lv_color_make(6, 16, 6)
#define KB_BORDER  lv_color_make(42, 96, 45)
#define KB_TEXT    lv_color_make(0, 255, 102)

/* lv_keyboard — это button matrix: клавиши рисует он сам, дочерних кнопок
 * у него нет. Поэтому красим через LV_PART_ITEMS (каждая клавиша). */
static void kb_paint_dark(lv_obj_t *kb)
{
    /* фон самой матрицы */
    lv_obj_set_style_bg_color(kb, KB_BG, 0);
    lv_obj_set_style_bg_opa(kb, LV_OPA_COVER, 0);

    /* клавиши: тёмный фон, зелёные символы, тонкая зелёная рамка */
    lv_obj_set_style_bg_color(kb, KB_CARD, LV_PART_ITEMS);
    lv_obj_set_style_bg_opa(kb, LV_OPA_COVER, LV_PART_ITEMS);
    lv_obj_set_style_text_color(kb, KB_TEXT, LV_PART_ITEMS);
    lv_obj_set_style_border_color(kb, KB_BORDER, LV_PART_ITEMS);
    lv_obj_set_style_border_width(kb, 1, LV_PART_ITEMS);
    lv_obj_set_style_radius(kb, 4, LV_PART_ITEMS);

    /* нажатая клавиша — тем же зелёным, что рамки меню */
    lv_obj_set_style_bg_color(kb, KB_BORDER, LV_PART_ITEMS | LV_STATE_PRESSED);
    lv_obj_set_style_bg_opa(kb, LV_OPA_COVER, LV_PART_ITEMS | LV_STATE_PRESSED);
}
#endif /* KEYBOARD_DARK */

void create_keyboard_screen(void)
{
    lv_obj_t *scr = lv_screen_active();
#if KEYBOARD_DARK
    lv_obj_set_style_bg_color(scr, KB_BG, 0);
#else
    lv_obj_set_style_bg_color(scr, lv_color_white(), 0);
#endif

    memcpy(&cyr_font, &lv_font_cyr14, sizeof(cyr_font));
    cyr_font.fallback = &lv_font_montserrat_14;

    lv_obj_t *kb = lv_keyboard_create(scr);
    kb_obj = kb;

    lv_keyboard_set_map(kb, LV_KEYBOARD_MODE_TEXT_LOWER, (const char **)map_en_lc, ctrl_en);
    lv_keyboard_set_map(kb, LV_KEYBOARD_MODE_TEXT_UPPER, (const char **)map_en_uc, ctrl_en);
    lv_keyboard_set_map(kb, LV_KEYBOARD_MODE_USER_1,   (const char **)map_ru_lc, ctrl_ru);
    lv_keyboard_set_map(kb, LV_KEYBOARD_MODE_USER_2,   (const char **)map_ru_uc, ctrl_ru);
    lv_keyboard_set_map(kb, LV_KEYBOARD_MODE_SPECIAL,  (const char **)map_spec,  ctrl_spec);

    lv_obj_add_event_cb(kb, kb_special_cb, LV_EVENT_VALUE_CHANGED, NULL);
    lv_obj_set_style_text_font(kb, &cyr_font, 0);
#if KEYBOARD_DARK
    lv_obj_set_style_bg_color(kb, KB_BG, 0);
    lv_obj_set_style_bg_opa(kb, LV_OPA_COVER, 0);
    kb_paint_dark(kb);
#endif

    lv_obj_t *ta = lv_textarea_create(scr);
    lv_obj_align(ta, LV_ALIGN_TOP_LEFT, 10, 10);
    lv_obj_add_event_cb(ta, ta_event_cb, LV_EVENT_ALL, kb);
    lv_obj_add_event_cb(ta, ta_changed_cb, LV_EVENT_VALUE_CHANGED, NULL);
    lv_textarea_set_placeholder_text(ta, "набрать");
    lv_obj_set_size(ta, 150, 100);
    lv_obj_set_style_text_font(ta, &cyr_font, 0);
#if KEYBOARD_DARK
    lv_obj_set_style_bg_color(ta, KB_CARD, 0);
    lv_obj_set_style_bg_opa(ta, LV_OPA_COVER, 0);
    lv_obj_set_style_text_color(ta, KB_TEXT, 0);
    lv_obj_set_style_border_color(ta, KB_BORDER, 0);
    lv_obj_set_style_border_width(ta, 1, 0);
#endif
    ta_left = ta;

    ta = lv_textarea_create(scr);
    lv_obj_align(ta, LV_ALIGN_TOP_RIGHT, -10, 10);
    lv_obj_add_event_cb(ta, ta_event_cb, LV_EVENT_ALL, kb);
    lv_obj_add_event_cb(ta, ta_changed_cb, LV_EVENT_VALUE_CHANGED, NULL);
    lv_obj_set_size(ta, 150, 100);
    lv_obj_set_style_text_font(ta, &cyr_font, 0);
    lv_textarea_set_placeholder_text(ta, "ответ");
#if KEYBOARD_DARK
    lv_obj_set_style_bg_color(ta, KB_CARD, 0);
    lv_obj_set_style_bg_opa(ta, LV_OPA_COVER, 0);
    lv_obj_set_style_text_color(ta, KB_TEXT, 0);
    lv_obj_set_style_border_color(ta, KB_BORDER, 0);
    lv_obj_set_style_border_width(ta, 1, 0);
#endif
    ta_right = ta;
    ui_set_sink(ta_right);      /* сюда попадают строки, принятые по UART */

    lv_keyboard_set_textarea(kb, ta);
}


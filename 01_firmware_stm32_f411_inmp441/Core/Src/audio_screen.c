/**
 * @file audio_screen.c
 * @brief Экран «Аудио»: визуализация звука с микрофона, в духе Winamp.
 *
 * Варианты (значение по умолчанию задаёт AUDIO_VIZ_MODE в config.h,
 * на ходу переключается CMD:audioviz):
 *   0 — осциллограф: форма сигнала одной линией (Winamp Oscilloscope);
 *   1 — спектр столбиками (Winamp Spectrum Analyzer);
 *   2 — спектр, зеркальный относительно центра;
 *   3 — осциллограф сверху + спектр снизу.
 *
 * Область графика занимает экран от строки уровня до самого нижнего края,
 * поэтому сигнал не обрезается.
 *
 * Как строится картинка:
 *   - таймер раз в AUD_PERIOD_MS забирает AUD_WIN свежих отсчётов
 *     из циклического DMA-буфера (MIC_GetWaveform);
 *   - осциллограф: кадр начинается с перехода через ноль снизу вверх
 *     (триггер), иначе картинка «плывёт» и вместо формы видна мешанина;
 *   - спектр: 16 полос по Гёртцелю, логарифмические шкалы по частоте
 *     и по амплитуде.
 *
 * Выход — кнопка «меню» в углу (общая для всех режимов).
 */

#include "audio_screen.h"
#include "ui_menu.h"
#include "mic_i2s.h"
#include "config.h"
#include "uart_chat.h"

#include "lvgl.h"
#include "main.h"

#include <math.h>
#include <stdio.h>

/* Шрифты проекта: DejaVu 18 с полной кириллицей и 14 для подписи. */
LV_FONT_DECLARE(lv_font_menu18);
LV_FONT_DECLARE(lv_font_cyr14);

#if ENABLE_I2S_MIC

/* --------------------------------------------------------------------------
 * Геометрия
 * ------------------------------------------------------------------------ */
#define AUD_POINTS     96      /* точек в ломаной */
/* Один снимок DMA-буфера даёт 128 кадров = 128 отсчётов (512 слов / 4),
 * больше за кадр не взять — таков размер буфера. */
#define AUD_WIN        128     /* отсчётов на кадр (~7.6 мс) */
#define AUD_TRIG       16      /* где ищем фронт для триггера */
#define AUD_PERIOD_MS  40      /* 25 кадров/с */

#define SCR_W          320
#define SCR_H          240

#define AUD_X0         8
#define AUD_W          (SCR_W - 2 * AUD_X0)    /* 304 px */
#define AUD_Y0         44                      /* сразу под строкой уровня */
#define AUD_Y1         (SCR_H - 2)             /* до нижнего края */
#define AUD_H          (AUD_Y1 - AUD_Y0)

#define AUD_BANDS      16

#if defined(BOARD_VARIANT_ES8311)
#define AUD_FS         16000.0f
#else
#define AUD_FS         16740.0f
#endif
#define AUD_PI         3.14159265f

/* Палитра как в остальном интерфейсе (тёмно-зелёный терминал). */
#define AUD_BG         lv_color_black()
#define AUD_FRAME      lv_color_make(24, 60, 28)
#define AUD_GRID       lv_color_make(16, 40, 18)
#define AUD_WAVE       lv_color_make(0, 255, 102)
#define AUD_BAR        lv_color_make(0, 200, 80)
#define AUD_TEXT       lv_color_make(102, 187, 106)
#define AUD_ALERT      lv_color_make(255, 80, 60)
#define AUD_BRIGHT     lv_color_make(160, 240, 175)   /* подпись — светлее */

/* --------------------------------------------------------------------------
 * Состояние
 * ------------------------------------------------------------------------ */
static lv_point_precise_t *aud_pts;      /* из кучи LVGL: .bss и так в обрез */
static lv_obj_t   *aud_line;             /* осциллограф */
static lv_obj_t   *aud_bar[AUD_BANDS];   /* столбики спектра (пунктир) */
static lv_point_precise_t aud_bar_pts[AUD_BANDS][2];
static lv_obj_t   *aud_lvl;
static int16_t     aud_buf[AUD_WIN];
static uint16_t    aud_n;                /* сколько отсчётов пришло */
static int32_t     aud_scale = 200;      /* текущий «полный размах», отсчёты */
static uint8_t     aud_mode;             /* текущий вариант визуализации */
static uint8_t     aud_mode_init;        /* вариант взят из конфига/команды */
static uint32_t    aud_tick;

/* Статистика кадра: сколько тактов уходит на подготовку картинки.
 * DWT->CYCCNT считает такты ядра, 96 МГц → 1 мкс = 96 тактов. */
static uint32_t    aud_cyc_sum, aud_cyc_max, aud_frames;
static uint32_t    aud_last_ms, aud_per_sum;   /* реальный период кадров */
static lv_timer_t *aud_timer;
static uint16_t    aud_period_ms = AUD_PERIOD_MS;
/* Пока хост забирает поток, рисовать в полную силу нельзя: отрисовка области
 * 304x194 через SPI съедает главный цикл, и DMA-половины не успевают
 * забираться. Замерено: 25 кадров/с -> 6 половин/с из 261, 6 кадров/с -> 193.
 * Поэтому при активном стриме кадры прореживаем. */
#define AUD_STREAM_DRAW_MS  300
static uint32_t    aud_draw_ms;
static uint8_t     aud_dwt_ready;

static uint32_t aud_cyc(void)
{
    if (!aud_dwt_ready) {
        CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
        DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
        aud_dwt_ready = 1;
    }
    return DWT->CYCCNT;
}

/* Полосы спектра: 16 значений, логарифмически от 90 Гц до 6.6 кГц. */
static const uint16_t aud_band_hz[AUD_BANDS] = {
    90, 120, 160, 213, 284, 378, 503, 670,
    892, 1188, 1582, 2107, 2806, 3737, 4976, 6627
};

/* --------------------------------------------------------------------------
 * Осциллограф
 * ------------------------------------------------------------------------ */
static void aud_draw_wave(int y_top, int h)
{
    int mid = y_top + h / 2;
    int amp = h / 2 - 4;
    if (amp < 8) amp = 8;

    /* Триггер: начинаем с перехода через ноль снизу вверх в начале окна.
     * Ищем только в первых AUD_TRIG отсчётах, иначе на показ остаётся
     * слишком мало данных. */
    uint16_t n = aud_n;
    uint16_t start = 0;
    uint16_t lim = (n < AUD_TRIG) ? (uint16_t)(n / 2) : AUD_TRIG;
    for (uint16_t i = 1; i < lim; i++) {
        if (aud_buf[i - 1] < 0 && aud_buf[i] >= 0) { start = i; break; }
    }
    uint16_t avail = (uint16_t)(n - start);
    if (avail < 2) { start = 0; avail = n; }

    for (int i = 0; i < AUD_POINTS; i++) {
        uint32_t idx = start + (uint32_t)i * (avail - 1) / (AUD_POINTS - 1);
        int32_t v = aud_buf[idx];
        int32_t y = (v * amp) / aud_scale;
        if (y >  amp) y =  amp;
        if (y < -amp) y = -amp;
        aud_pts[i].x = (AUD_W * i) / (AUD_POINTS - 1);   /* внутри рамки */
        aud_pts[i].y = mid - y;
    }
    lv_line_set_points(aud_line, aud_pts, AUD_POINTS);
    lv_obj_clear_flag(aud_line, LV_OBJ_FLAG_HIDDEN);
    lv_obj_invalidate(aud_line);
}

/* --------------------------------------------------------------------------
 * Спектр (Гёртцель по 16 полосам)
 * ------------------------------------------------------------------------ */
static float aud_goertzel(const int16_t *x, uint16_t n, float f)
{
    float w = 2.0f * AUD_PI * f / AUD_FS;
    float coeff = 2.0f * cosf(w);
    float s0 = 0.0f, s1 = 0.0f, s2 = 0.0f;
    for (uint16_t i = 0; i < n; i++) {
        s0 = (float)x[i] + coeff * s1 - s2;
        s2 = s1;
        s1 = s0;
    }
    float p = s1 * s1 + s2 * s2 - coeff * s1 * s2;
    if (p < 0.0f) p = 0.0f;
    return sqrtf(p) / (float)n;      /* нормированная амплитуда */
}

static void aud_draw_spectrum(int y_top, int h, int mirrored)
{
    int bar_w = AUD_W / AUD_BANDS;
    if (bar_w < 4) bar_w = 4;
    int gap = 2;
    float ref = (float)aud_scale / 8.0f;   /* тот же плавный масштаб, что и у волны */
    if (ref < 1.0f) ref = 1.0f;

    for (int b = 0; b < AUD_BANDS; b++) {
        float mag = aud_goertzel(aud_buf, aud_n ? aud_n : AUD_WIN, (float)aud_band_hz[b]);
        float v = mag / ref;
        if (v > 1.0f) v = 1.0f;
        if (v < 0.0f) v = 0.0f;
        int bh = (int)(v * (float)h);
        if (bh < 1 && mag > 0.0f) bh = 1;
        if (bh > h) bh = h;

        int cx = b * bar_w + (bar_w - gap) / 2;   /* внутри рамки */
        if (mirrored) {
            int mid = y_top + h / 2;
            if (bh > h / 2) bh = h / 2;
            if (bh < 1) bh = 1;
            aud_bar_pts[b][0].x = cx; aud_bar_pts[b][0].y = mid - bh;
            aud_bar_pts[b][1].x = cx; aud_bar_pts[b][1].y = mid + bh;
        } else {
            aud_bar_pts[b][0].x = cx; aud_bar_pts[b][0].y = y_top + h - bh;
            aud_bar_pts[b][1].x = cx; aud_bar_pts[b][1].y = y_top + h;
        }
        lv_line_set_points(aud_bar[b], aud_bar_pts[b], 2);
        lv_obj_clear_flag(aud_bar[b], LV_OBJ_FLAG_HIDDEN);
    }
}

static void aud_hide_bars(void)
{
    for (int b = 0; b < AUD_BANDS; b++)
        if (aud_bar[b]) lv_obj_add_flag(aud_bar[b], LV_OBJ_FLAG_HIDDEN);
}

/* --------------------------------------------------------------------------
 * Таймер кадра
 * ------------------------------------------------------------------------ */
static void aud_timer_cb(lv_timer_t *t)
{
    (void)t;
    if (aud_line == NULL) return;
    uint32_t now0 = HAL_GetTick();
    if (MIC_StreamActive() && (now0 - aud_draw_ms) < AUD_STREAM_DRAW_MS) {
        return;                       /* хост качает звук — экран не трогаем */
    }
    aud_draw_ms = now0;
    uint32_t cyc0 = aud_cyc();
    uint32_t now_ms = HAL_GetTick();
    if (aud_last_ms) { aud_per_sum += now_ms - aud_last_ms; }
    aud_last_ms = now_ms;

    uint16_t n = MIC_GetWaveform(aud_buf, AUD_WIN);
    aud_n = n;

    /* Пик кадра и плавная подстройка масштаба. */
    int32_t peak = 0;
    for (uint16_t i = 0; i < n; i++) {
        int32_t v = aud_buf[i];
        int32_t a = (v < 0) ? -v : v;
        if (a > peak) peak = a;
    }
    if (peak > aud_scale) aud_scale = peak;      /* мгновенно вверх */
    else aud_scale = (aud_scale * 97) / 100;     /* плавно вниз */
    if (aud_scale < 60) aud_scale = 60;

    if (n < 32) {                                 /* нет данных — ровная линия */
        for (int i = 0; i < AUD_POINTS; i++) {
            aud_pts[i].x = (AUD_W * i) / (AUD_POINTS - 1);
            aud_pts[i].y = AUD_H / 2;
        }
        lv_line_set_points(aud_line, aud_pts, AUD_POINTS);
        lv_obj_invalidate(aud_line);
        aud_hide_bars();
        if ((++aud_tick & 7) == 0) lv_label_set_text(aud_lvl, "нет данных");
        return;
    }

    switch (aud_mode) {
    case 1:                            /* спектр столбиками */
        lv_obj_add_flag(aud_line, LV_OBJ_FLAG_HIDDEN);
        aud_draw_spectrum(0, AUD_H, 0);
        break;
    case 2:                            /* спектр зеркальный */
        lv_obj_add_flag(aud_line, LV_OBJ_FLAG_HIDDEN);
        aud_draw_spectrum(0, AUD_H, 1);
        break;
    case 3:                            /* осциллограф + спектр */
        aud_draw_wave(0, AUD_H / 2);
        aud_draw_spectrum(AUD_H / 2, AUD_H / 2, 0);
        break;
    case 4:                            /* визуализация выключена */
        lv_obj_add_flag(aud_line, LV_OBJ_FLAG_HIDDEN);
        aud_hide_bars();
        break;
    default:                           /* 0 — осциллограф */
        aud_hide_bars();
        aud_draw_wave(0, AUD_H);
        break;
    }

    if ((++aud_tick & 7) == 0) {
        const char *nm = (aud_mode == 1) ? "спектр" :
                         (aud_mode == 2) ? "спектр зерк." :
                         (aud_mode == 3) ? "осц+спектр" :
                         (aud_mode == 4) ? "без визуализации" : "осциллограф";
        if (aud_mode == 4) {
            /* Всё равно обновляем подпись — она дешёвая (маленький объект). */
            char b0[64];
            snprintf(b0, sizeof(b0), "без визуализации  пик %ld", (long)peak);
            if ((++aud_tick & 7) == 0) lv_label_set_text(aud_lvl, b0);
            return;
        }
        char b[80];
        snprintf(b, sizeof(b), "%s  пик %ld", nm, (long)peak);
        lv_label_set_text(aud_lvl, b);
    }

    uint32_t dt = aud_cyc() - cyc0;
    aud_frames++;
    aud_cyc_sum += dt;
    if (dt > aud_cyc_max) aud_cyc_max = dt;
}

/* Печать статистики: CMD:audiotime */
void ui_audio_report(void)
{
    char b[128];
    double per = aud_frames > 1 ? (double)aud_per_sum / (aud_frames - 1) : 0.0;
    double busy = aud_frames ? (double)aud_cyc_sum / 96000.0 : 0.0;
    int n = snprintf(b, sizeof(b),
        "[AUD] кадров=%lu | период %.1f мс (%.1f кадр/с) | подготовка %.2f мс (макс %.2f), это %.1f%%\r\n",
        (unsigned long)aud_frames, per, per > 0 ? 1000.0 / per : 0.0,
        aud_frames ? busy / aud_frames : 0.0,
        (double)aud_cyc_max / 96000.0,
        (per > 0 && aud_frames) ? busy / aud_frames * 100.0 / per : 0.0);
    if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
    aud_frames = 0;
    aud_cyc_sum = 0;
    aud_cyc_max = 0;
    aud_per_sum = 0;
    aud_last_ms = 0;
}

/* --------------------------------------------------------------------------
 * Построение экрана
 * ------------------------------------------------------------------------ */
static void aud_hline(lv_obj_t *parent, int y, lv_color_t color, int w)
{
    lv_obj_t *ln = lv_line_create(parent);
    static lv_point_precise_t p[2];
    p[0].x = 0; p[0].y = y;
    p[1].x = AUD_W; p[1].y = y;
    lv_line_set_points(ln, p, 2);
    lv_obj_set_style_line_width(ln, w, 0);
    lv_obj_set_style_line_color(ln, color, 0);
    lv_obj_set_style_line_dash_width(ln, 1, 0);   /* точки, как в Winamp */
    lv_obj_set_style_line_dash_gap(ln, 2, 0);
}

static void aud_vline(lv_obj_t *parent, int x, lv_color_t color, int w)
{
    lv_obj_t *ln = lv_line_create(parent);
    static lv_point_precise_t p[2];
    p[0].x = x; p[0].y = 0;
    p[1].x = x; p[1].y = AUD_H;
    lv_line_set_points(ln, p, 2);
    lv_obj_set_style_line_width(ln, w, 0);
    lv_obj_set_style_line_color(ln, color, 0);
    lv_obj_set_style_line_dash_width(ln, 1, 0);   /* точки, как в Winamp */
    lv_obj_set_style_line_dash_gap(ln, 2, 0);
}

/* Экран визуализации открыт — при уходе гасим микрофон (такт не работает
 * в фоне). Флаг и остановку держим здесь, вызов из ui_reset_screen. */
static uint8_t aud_screen_active;

static void ui_audio_mark_active(void) { aud_screen_active = 1; }

void ui_audio_stop(void)
{
    if (!aud_screen_active) return;
    aud_screen_active = 0;
    /* Если идёт поток на хост (режим ассистента), микрофон не трогаем:
     * уход с визуализации не должен обрывать распознавание. */
    if (!MIC_StreamActive()) MIC_Run(0);
}

void ui_show_audio(void)
{
    ui_reset_screen();

    lv_obj_t *scr = lv_screen_active();

    lv_obj_t *title = lv_label_create(scr);
    lv_label_set_text(title, "АУДИО");
    lv_obj_set_style_text_font(title, &lv_font_menu18, 0);   /* 18 px, кириллица */
    lv_obj_set_style_text_color(title, AUD_WAVE, 0);
    lv_obj_align(title, LV_ALIGN_TOP_LEFT, AUD_X0, 4);

    aud_lvl = lv_label_create(scr);
    lv_label_set_text(aud_lvl, "…");
    lv_obj_set_style_text_font(aud_lvl, &lv_font_cyr14, 0);  /* 14 px, кириллица */
    lv_obj_set_style_text_color(aud_lvl, AUD_BRIGHT, 0);
    lv_obj_align(aud_lvl, LV_ALIGN_TOP_LEFT, AUD_X0, 26);

    /* Рамка области графика — до самого нижнего края экрана. */
    lv_obj_t *box = lv_obj_create(scr);
    lv_obj_set_size(box, AUD_W + 2, AUD_H + 2);
    lv_obj_align(box, LV_ALIGN_TOP_LEFT, AUD_X0 - 1, AUD_Y0 - 1);
    lv_obj_set_style_bg_color(box, AUD_BG, 0);
    lv_obj_set_style_bg_opa(box, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(box, 1, 0);
    lv_obj_set_style_border_color(box, AUD_FRAME, 0);
    lv_obj_set_style_radius(box, 3, 0);
    lv_obj_set_style_pad_all(box, 0, 0);
    lv_obj_clear_flag(box, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_clear_flag(box, LV_OBJ_FLAG_CLICKABLE);

    /* Сетка линиями (не объектами-точками: каждый объект ~100 байт кучи). */
    aud_hline(box, AUD_H / 2, AUD_FRAME, 1);
    aud_hline(box, AUD_H / 4, AUD_GRID, 1);
    aud_hline(box, 3 * AUD_H / 4, AUD_GRID, 1);
    aud_vline(box, AUD_W / 4, AUD_GRID, 1);
    aud_vline(box, AUD_W / 2, AUD_GRID, 1);
    aud_vline(box, 3 * AUD_W / 4, AUD_GRID, 1);

    /* Ломаная-осциллограф. */
    aud_line = lv_line_create(box);
    lv_obj_set_style_line_width(aud_line, 2, 0);
    lv_obj_set_style_line_color(aud_line, AUD_WAVE, 0);
    lv_obj_set_style_line_rounded(aud_line, true, 0);

    /* Столбики спектра: создаются один раз, дальше только меняют размер. */
    for (int b = 0; b < AUD_BANDS; b++) {
        aud_bar[b] = lv_line_create(box);
        lv_obj_set_style_line_width(aud_bar[b], 2, 0);      /* толщина колонки */
        lv_obj_set_style_line_color(aud_bar[b], AUD_BAR, 0);
        lv_obj_set_style_line_dash_width(aud_bar[b], 1, 0); /* пиксели, не сплошняк */
        lv_obj_set_style_line_dash_gap(aud_bar[b], 2, 0);
        lv_obj_add_flag(aud_bar[b], LV_OBJ_FLAG_HIDDEN);
    }

    if (aud_pts == NULL) aud_pts = lv_malloc(sizeof(lv_point_precise_t) * AUD_POINTS);
    if (aud_pts == NULL) {
        lv_obj_t *err = lv_label_create(scr);
        lv_label_set_text(err, "нет памяти");
        lv_obj_set_style_text_color(err, AUD_ALERT, 0);
        lv_obj_align(err, LV_ALIGN_CENTER, 0, 0);
        ui_add_menu_button();
        return;
    }
    for (int i = 0; i < AUD_POINTS; i++) {
        aud_pts[i].x = (AUD_W * i) / (AUD_POINTS - 1);
        aud_pts[i].y = AUD_H / 2;
    }
    lv_line_set_points(aud_line, aud_pts, AUD_POINTS);

    ui_add_menu_button();

    if (!MIC_RunActive()) MIC_Run(1);   /* без приёма показывать нечего */
    ui_audio_mark_active();

    /* Вариант из config.h берём только один раз: иначе повторный вход на экран
     * затирал бы CMD:audioviz N, которым вариант выбрали на ходу. */
    if (!aud_mode_init) { aud_mode = AUDIO_VIZ_MODE; aud_mode_init = 1; }
    aud_scale = 200;
    aud_tick = 0;
    aud_timer = lv_timer_create(aud_timer_cb, aud_period_ms, NULL);
    ui_register_mode_timer(aud_timer);
}

/* Переключение варианта на ходу: CMD:audioviz 0..3 — чтобы сравнить без
 * пересборки. Значение по умолчанию задаёт AUDIO_VIZ_MODE в config.h. */
void ui_audio_set_mode(int mode)
{
    if (mode < 0) mode = 0;
    if (mode > 4) mode = 4;
    aud_mode = (uint8_t)mode;
    aud_mode_init = 1;
}

int ui_audio_get_mode(void) { return aud_mode; }

/* Период кадров на ходу: CMD:audioperiod N (мс). Меньше период — красивее,
 * но отрисовка съедает главный цикл, и поток микрофона начинает голодать. */
void ui_audio_set_period(int ms)
{
    if (ms < 20) ms = 20;
    if (ms > 500) ms = 500;
    aud_period_ms = (uint16_t)ms;
    if (aud_timer) lv_timer_set_period(aud_timer, ms);
}

int ui_audio_get_period(void) { return aud_period_ms; }

#else  /* ENABLE_I2S_MIC == 0 */

void ui_show_audio(void) { }
void ui_audio_stop(void) { }
void ui_audio_report(void) { }
void ui_audio_set_mode(int mode) { (void)mode; }
int  ui_audio_get_mode(void) { return 0; }
void ui_audio_set_period(int ms) { (void)ms; }
int  ui_audio_get_period(void) { return 0; }

#endif /* ENABLE_I2S_MIC */

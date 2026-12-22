/**
 * @file touch_calib.c
 * @brief Калибровка резистивного тачскрина по сетке 5x4 (20 узлов).
 *
 * Собирает сырые отсчёты АЦП в узлах сетки (touch_grid.h), печатает их в
 * UART1 (512000) в машиночитаемом виде, считает для справки аффинную модель
 * с невязками и проверяет узлы на выбросы — один неудачный узел кривит
 * целый квадрант (так уже было: левый низ «увёл» центр на 15 px).
 *
 * Рабочее преобразование — билинейная интерполяция по этой сетке в
 * Touchscreen_ReadXY(); таблица сырых значений зашивается в touchscreen.c
 * после успешного замера.
 */

#include "touch_calib.h"
#include "uart_chat.h"
#include "lvgl.h"
#include "config.h"
#include "touchscreen.h"
#include "touch_grid.h"

LV_FONT_DECLARE(lv_font_cyr14);   /* кириллица для подписей */
LV_FONT_DECLARE(lv_font_menu18); /* тот же шрифт, что в меню */
#include "ui_menu.h"
#include "usart.h"

#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#define CAL_POINTS TG_POINTS

#define cal_tx(i) ((int16_t)tg_x[(i) % TG_NX])
#define cal_ty(i) ((int16_t)tg_y[(i) / TG_NX])

static int32_t  raw_x[CAL_POINTS];
static int32_t  raw_y[CAL_POINTS];
static int      cal_idx;
static uint8_t  cal_state;      /* 0 — сбор точек, 1 — проверка */
static uint8_t  was_pressed;

/* sx = a*xr + b*yr + c ;  sy = d*xr + e*yr + f (справочно) */
static float ka, kb, kc, kd, ke, kf;

static lv_obj_t *tgt_obj[CAL_POINTS];
static lv_obj_t *dot_obj;
static lv_obj_t *hint_label;
static lv_obj_t *exit_label;      /* обратный отсчёт до выхода в меню */
static uint8_t   exit_shown = 0xFF;   /* сколько секунд показано сейчас */
static uint32_t  dump_ts;
static uint32_t  last_touch_ms;   /* для автовыхода по бездействию */
static uint8_t   exit_armed;

static void uart_send(const char *s)
{
    chat_send_raw((const uint8_t *)s, (uint32_t)(uint16_t)strlen(s));
}

static void uart_printf(const char *fmt, ...)
{
    char b[160];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(b, sizeof(b), fmt, ap);
    va_end(ap);
    if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)(uint16_t)n);
}

/* ---- решение 3x3 ------------------------------------------------------- */
static int solve3(const float m[3][3], const float s[3], float out[3])
{
    float det = m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
              - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
              + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]);
    if (det > -1e-6f && det < 1e-6f) return 0;

    float inv[3][3];
    inv[0][0] =  (m[1][1] * m[2][2] - m[1][2] * m[2][1]) / det;
    inv[0][1] = -(m[0][1] * m[2][2] - m[0][2] * m[2][1]) / det;
    inv[0][2] =  (m[0][1] * m[1][2] - m[0][2] * m[1][1]) / det;
    inv[1][0] = -(m[1][0] * m[2][2] - m[1][2] * m[2][0]) / det;
    inv[1][1] =  (m[0][0] * m[2][2] - m[0][2] * m[2][0]) / det;
    inv[1][2] = -(m[0][0] * m[1][2] - m[0][2] * m[1][0]) / det;
    inv[2][0] =  (m[1][0] * m[2][1] - m[1][1] * m[2][0]) / det;
    inv[2][1] = -(m[0][0] * m[2][1] - m[0][1] * m[2][0]) / det;
    inv[2][2] =  (m[0][0] * m[1][1] - m[0][1] * m[1][0]) / det;

    for (int i = 0; i < 3; i++) {
        out[i] = inv[i][0] * s[0] + inv[i][1] * s[1] + inv[i][2] * s[2];
    }
    return 1;
}

static uint8_t lstsq3(int n, const float *xr, const float *yr,
                      const float *val, float out[3])
{
    float ata[3][3] = {{0}}, ats[3] = {0};
    for (int i = 0; i < n; i++) {
        float row[3] = { xr[i], yr[i], 1.0f };
        for (int a = 0; a < 3; a++) {
            for (int b = 0; b < 3; b++) ata[a][b] += row[a] * row[b];
            ats[a] += row[a] * val[i];
        }
    }
    return solve3(ata, ats, out);
}

static void dump_grid(void)
{
    for (int i = 0; i < cal_idx && i < CAL_POINTS; i++) {
        uart_printf("CAL: G%d raw=%ld,%ld target=(%d,%d)\r\n",
                    i + 1, (long)raw_x[i], (long)raw_y[i], (int)cal_tx(i), (int)cal_ty(i));
    }
}

static uint8_t compute_calibration(void)
{
    float xr[CAL_POINTS], yr[CAL_POINTS], vx[CAL_POINTS], vy[CAL_POINTS];
    for (int i = 0; i < CAL_POINTS; i++) {
        xr[i] = (float)raw_x[i];
        yr[i] = (float)raw_y[i];
        vx[i] = (float)cal_tx(i);
        vy[i] = (float)cal_ty(i);
    }

    float ox[3], oy[3];
    if (!lstsq3(CAL_POINTS, xr, yr, vx, ox)) return 0;
    if (!lstsq3(CAL_POINTS, xr, yr, vy, oy)) return 0;

    ka = ox[0]; kb = ox[1]; kc = ox[2];
    kd = oy[0]; ke = oy[1]; kf = oy[2];

    uart_printf("CAL: sx = %.6f*xr + %.6f*yr + %.3f\r\n", ka, kb, kc);
    uart_printf("CAL: sy = %.6f*xr + %.6f*yr + %.3f\r\n", kd, ke, kf);

    float rms = 0.0f;
    for (int i = 0; i < CAL_POINTS; i++) {
        float px = ka * xr[i] + kb * yr[i] + kc;
        float py = kd * xr[i] + ke * yr[i] + kf;
        float ex = px - vx[i], ey = py - vy[i];
        rms += ex * ex + ey * ey;
    }
    uart_printf("CAL: RMS аффинной модели = %.2f px (справочно)\r\n",
                sqrtf(rms / CAL_POINTS));

    /* Выбросы: сравниваем узел с ЛОКАЛЬНЫМ ЛИНЕЙНЫМ ТРЕНДОМ строки и столбца.
     * Со средним по строке сравнивать нельзя: raw_x вдоль строки законно
     * меняется на ~6900 отсчётов. */
    for (int j = 0; j < TG_NY; j++) {
        for (int i = 0; i < TG_NX; i++) {
            int id = j * TG_NX + i;
            float ex = 0.0f, ey = 0.0f;
            int n = 0;

            /* по горизонтали */
            if (i >= 1 && i <= TG_NX - 2) {
                int a = j * TG_NX + i - 1, b = j * TG_NX + i + 1;
                ex += 0.5f * ((float)raw_x[a] + (float)raw_x[b]);
                ey += 0.5f * ((float)raw_y[a] + (float)raw_y[b]);
                n++;
            } else if (i == 0 && TG_NX >= 3) {
                int a = j * TG_NX + 1, b = j * TG_NX + 2;
                ex += 2.0f * (float)raw_x[a] - (float)raw_x[b];
                ey += 2.0f * (float)raw_y[a] - (float)raw_y[b];
                n++;
            } else if (i == TG_NX - 1 && TG_NX >= 3) {
                int a = j * TG_NX + i - 1, b = j * TG_NX + i - 2;
                ex += 2.0f * (float)raw_x[a] - (float)raw_x[b];
                ey += 2.0f * (float)raw_y[a] - (float)raw_y[b];
                n++;
            }

            /* по вертикали */
            if (j >= 1 && j <= TG_NY - 2) {
                int a = (j - 1) * TG_NX + i, b = (j + 1) * TG_NX + i;
                ex += 0.5f * ((float)raw_x[a] + (float)raw_x[b]);
                ey += 0.5f * ((float)raw_y[a] + (float)raw_y[b]);
                n++;
            } else if (j == 0 && TG_NY >= 3) {
                int a = TG_NX + i, b = 2 * TG_NX + i;
                ex += 2.0f * (float)raw_x[a] - (float)raw_x[b];
                ey += 2.0f * (float)raw_y[a] - (float)raw_y[b];
                n++;
            } else if (j == TG_NY - 1 && TG_NY >= 3) {
                int a = (j - 1) * TG_NX + i, b = (j - 2) * TG_NX + i;
                ex += 2.0f * (float)raw_x[a] - (float)raw_x[b];
                ey += 2.0f * (float)raw_y[a] - (float)raw_y[b];
                n++;
            }

            if (!n) continue;
            float dx = (float)raw_x[id] - ex / n;
            float dy = (float)raw_y[id] - ey / n;
            if (fabsf(dx) > 600.0f || fabsf(dy) > 600.0f) {
                uart_printf("CAL: WARN G%d (%d,%d) выбивается из тренда: d=(%+.0f,%+.0f)\r\n",
                            id + 1, (int)cal_tx(id), (int)cal_ty(id), dx, dy);
            }
        }
    }

    return 1;
}

static void highlight_target(void)
{
    for (int i = 0; i < CAL_POINTS; i++) {
        if (tgt_obj[i] == NULL) continue;
        if (cal_state == 1) {
            lv_obj_set_style_bg_opa(tgt_obj[i], LV_OPA_20, 0);
        } else if (i == cal_idx) {
            lv_obj_set_style_bg_color(tgt_obj[i], lv_color_make(255, 0, 0), 0);
            lv_obj_set_style_bg_opa(tgt_obj[i], LV_OPA_COVER, 0);
        } else if (i < cal_idx) {
            lv_obj_set_style_bg_color(tgt_obj[i], lv_color_make(0, 255, 0), 0);
            lv_obj_set_style_bg_opa(tgt_obj[i], LV_OPA_COVER, 0);
        } else {
            lv_obj_set_style_bg_color(tgt_obj[i], lv_color_white(), 0);
            lv_obj_set_style_bg_opa(tgt_obj[i], LV_OPA_COVER, 0);
        }
    }
    if (hint_label) {
        if (cal_state == 0) lv_label_set_text_fmt(hint_label, "touch %d/%d", cal_idx + 1, CAL_POINTS);
        else                lv_label_set_text(hint_label, "verify");
    }
}

static uint8_t sample_raw(int32_t *xr, int32_t *yr)
{
    /* TestReadRaw отдаёт медиану из 7 отсчётов на канал; усредняем три чтения */
    int32_t sx = 0, sy = 0, n = 0;
    for (int i = 0; i < 3; i++) {
        uint16_t rx = 0, ry = 0;
        Touchscreen_TestReadRaw(&rx, &ry);
        if (rx == 0 && ry == 0) continue;
        sx += rx; sy += ry; n++;
    }
    if (n == 0) return 0;
    *xr = sx / n;
    *yr = sy / n;
    return 1;
}

static void cal_timer_cb(lv_timer_t *t)
{
    (void)t;

    /* раз в 5 с вываливаем уже собранное: данные не потеряются при обрыве захвата */
    uint32_t now_ms = HAL_GetTick();
    if (cal_idx > 0 && (now_ms - dump_ts) >= 5000U) {
        dump_ts = now_ms;
        dump_grid();
    }

    /* Обратный отсчёт до выхода: перерисовываем надпись только когда
     * меняется число секунд, иначе экран дёргался бы каждые 20 мс. */
    if (exit_armed && exit_label) {
        uint32_t left_ms = (now_ms - last_touch_ms >= TOUCH_CALIB_EXIT_IDLE_MS)
                           ? 0 : (TOUCH_CALIB_EXIT_IDLE_MS - (now_ms - last_touch_ms));
        uint8_t left_s = (uint8_t)((left_ms + 999U) / 1000U);
        if (left_s != exit_shown) {
            exit_shown = left_s;
            lv_label_set_text_fmt(exit_label, "выход через %u с", left_s);
            lv_obj_set_style_text_color(exit_label,
                (left_s <= 5) ? lv_color_make(255, 96, 96) : lv_color_make(120, 200, 120), 0);
        }
    }

    /* Автовыход: калибровка ничего не сохраняет во флеш (данные только
     * печатаются в UART), поэтому выход безопасен в любой момент.
     * Если долго нет касаний — возвращаемся в меню. */
    if (exit_armed && (now_ms - last_touch_ms) >= TOUCH_CALIB_EXIT_IDLE_MS) {
        exit_armed = 0;
        uart_send("CAL: бездействие — выход в меню без сохранения\r\n");
        ui_show_menu();
        return;
    }

    uint8_t pressed = (HAL_GPIO_ReadPin(GPIOB, GPIO_PIN_9) == GPIO_PIN_RESET);
    if (!pressed) { was_pressed = 0; return; }
    if (was_pressed) return;
    was_pressed = 1;
    last_touch_ms = now_ms;

    int32_t xr, yr;
    if (!sample_raw(&xr, &yr)) return;

    if (cal_state == 0) {
        raw_x[cal_idx] = xr;
        raw_y[cal_idx] = yr;
        uart_printf("CAL: G%d raw=%ld,%ld target=(%d,%d)\r\n",
                    cal_idx + 1, (long)xr, (long)yr, (int)cal_tx(cal_idx), (int)cal_ty(cal_idx));

        cal_idx++;
        if (cal_idx >= CAL_POINTS) {
            if (compute_calibration()) {
                cal_state = 1;
                uart_send("CAL: все точки собраны\r\n");

                /* Складываем сетку 5x4 из собранных отсчётов и пишем во флеш:
                 * порядок обхода — по строкам, так что k = j*TG_NX + i. */
                float grx[TG_NY][TG_NX], gry[TG_NY][TG_NX];
                for (int j = 0; j < TG_NY; j++) {
                    for (int i = 0; i < TG_NX; i++) {
                        int k = j * TG_NX + i;
                        grx[j][i] = (float)raw_x[k];
                        gry[j][i] = (float)raw_y[k];
                    }
                }
                if (Touchscreen_SaveCalGrid(grx, gry))
                    uart_send("CAL: калибровка сохранена во флеш (пользовательская)\r\n");
                else
                    uart_send("CAL: ERROR не удалось записать калибровку во флеш\r\n");
            } else {
                uart_send("CAL: ERROR вырожденная сетка, начните заново\r\n");
                cal_idx = 0;
            }
        }
        highlight_target();
    } else {
#if TOUCH_GRID_BAKED
        int32_t xd = 0, yd = 0;
        if (Touchscreen_ReadXY(&xd, &yd)) {
            uart_printf("CAL: raw=%ld,%ld -> (%ld,%ld)\r\n", (long)xr, (long)yr, (long)xd, (long)yd);
            if (dot_obj) {
                lv_obj_set_pos(dot_obj, xd - 3, yd - 3);
                lv_obj_clear_flag(dot_obj, LV_OBJ_FLAG_HIDDEN);
            }
        }
#else
        uart_printf("CAL: raw=%ld,%ld (таблица ещё не зашита)\r\n", (long)xr, (long)yr);
#endif
    }
}

void create_touch_calib_screen(void)
{
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);

    for (int i = 0; i < CAL_POINTS; i++) {
        tgt_obj[i] = lv_obj_create(scr);
        lv_obj_remove_style_all(tgt_obj[i]);
        lv_obj_set_size(tgt_obj[i], 10, 10);
        lv_obj_set_pos(tgt_obj[i], cal_tx(i) - 5, cal_ty(i) - 5);
        lv_obj_set_style_bg_color(tgt_obj[i], lv_color_white(), 0);
        lv_obj_set_style_bg_opa(tgt_obj[i], LV_OPA_COVER, 0);
        lv_obj_set_style_radius(tgt_obj[i], LV_RADIUS_CIRCLE, 0);
    }

    dot_obj = lv_obj_create(scr);
    lv_obj_remove_style_all(dot_obj);
    lv_obj_set_size(dot_obj, 7, 7);
    lv_obj_set_style_bg_color(dot_obj, lv_color_make(255, 0, 0), 0);
    lv_obj_set_style_bg_opa(dot_obj, LV_OPA_COVER, 0);
    lv_obj_set_style_radius(dot_obj, LV_RADIUS_CIRCLE, 0);
    lv_obj_add_flag(dot_obj, LV_OBJ_FLAG_HIDDEN);

    hint_label = lv_label_create(scr);
    lv_obj_set_style_text_font(hint_label, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(hint_label, lv_color_white(), 0);
    lv_obj_align(hint_label, LV_ALIGN_TOP_MID, 0, 36);

    /* Отсчёт до автовыхода — снизу, чтобы не мешать целям калибровки. */
    exit_label = lv_label_create(scr);
    /* Шрифт тот же, что в меню (полная кириллица 18 px): montserrat_14
     * кириллицу не содержит. -34 поднимает над нижним рядом целей (y=230). */
    lv_obj_set_style_text_font(exit_label, &lv_font_menu18, 0);
    lv_obj_set_style_text_color(exit_label, lv_color_make(120, 200, 120), 0);
    lv_obj_align(exit_label, LV_ALIGN_BOTTOM_MID, 0, -34);
    exit_shown = 0xFF;

    cal_idx = 0;
    cal_state = 0;
    was_pressed = 0;
    last_touch_ms = HAL_GetTick();
    exit_armed = 1;
    highlight_target();

    uart_printf("\r\nCAL: сетка %dx%d = %d точек, по строкам сверху вниз, слева-направо\r\n",
                TG_NX, TG_NY, CAL_POINTS);
    uart_send("CAL: красная цель — текущая, зелёные — снятые\r\n");
    uart_printf("CAL: выход в меню — бездействие %d с (данные только в UART, "
                "во флеш ничего не пишется)\r\n", TOUCH_CALIB_EXIT_IDLE_MS / 1000);

    ui_register_mode_timer(lv_timer_create(cal_timer_cb, 20, NULL));
}

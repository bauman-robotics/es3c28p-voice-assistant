/**
 * @file anim_test_screen.c
 * @brief Демо-анимация для замера FPS: вращающийся 3D-куб.
 *
 * Куб рисуется ОДНИМ объектом через LV_EVENT_DRAW_MAIN: все 12 рёбер
 * выводятся в слой напрямую (lv_draw_line). Так у LVGL одна область
 * инвалидации на кадр вместо 24 (по две на каждое ребро-объект) — по замеру
 * это разница между ~15 и ~28 кадрами в секунду, потому что при 12 отдельных
 * объектах программный рендер тратит ~30 мс на повторную отрисовку
 * перекрывающихся прямоугольников.
 *
 * Включается флагом ENABLE_ANIM_CUBE в config.h.
 */

#include "cube.h"
#include "ui.h"
#include "proto.h"
#include "display.h"
#include "lvgl.h"
#include "esp_timer.h"

#define ANIM_PERIOD_MS     16
#define ANIM_FULL_REDRAW   1
#define ANIM_LINE_WIDTH    3
#define ANIM_LINE_ROUNDED  1
#define ANIM_SEGMENTS      1
#define ANIM_FOCAL_PX      170

#include <math.h>
#include <stdio.h>
#include <string.h>

#define CUBE_VERTS 8
#define CUBE_EDGES 12

static const float cube[CUBE_VERTS][3] = {
    {-1, -1, -1}, { 1, -1, -1}, { 1,  1, -1}, {-1,  1, -1},
    {-1, -1,  1}, { 1, -1,  1}, { 1,  1,  1}, {-1,  1,  1},
};

static const unsigned char edges[CUBE_EDGES][2] = {
    {0, 1}, {1, 2}, {2, 3}, {3, 0},
    {4, 5}, {5, 6}, {6, 7}, {7, 4},
    {0, 4}, {1, 5}, {2, 6}, {3, 7},
};

static lv_obj_t *cube_obj;
static lv_obj_t *fps_label;
static lv_point_precise_t pts[CUBE_EDGES][2];

static float ang_x, ang_y;

/* статистика */
static uint32_t frames_seen;
static uint32_t print_ts;
static uint32_t prev_ts;
static uint32_t dt_min = 0xFFFFFFFFu, dt_max;

#define ANIM_FOCAL      ((float)ANIM_FOCAL_PX)
#define ANIM_DIST       3.6f

/* Все рёбра рисуются здесь: один проход, никаких дочерних объектов. */
static void cube_draw_cb(lv_event_t *e)
{
    lv_layer_t *layer = lv_event_get_layer(e);
    if (layer == NULL) return;

    for (int i = 0; i < CUBE_EDGES; i++) {
        lv_color_t col = (i < 4) ? lv_color_make(0, 255, 0)      /* низ — зелёный */
                       : (i < 8) ? lv_color_make(0, 200, 255)    /* верх — голубой */
                                 : lv_color_make(255, 120, 0);   /* стойки — оранжевый */

        /* Ребро рисуется как ломаная из ANIM_SEGMENTS коротких отрезков.
         * Причина: draw_line_skew берёт blend-область по всему bounding box
         * линии и считает маски на каждый пиксель в нём. Для диагонали через
         * весь экран это ~60 000 пикселей на ребро; при дроблении на N частей
         * суммарная площадь падает примерно в N раз. */
        int32_t x0 = pts[i][0].x, y0 = pts[i][0].y;
        int32_t x1 = pts[i][1].x, y1 = pts[i][1].y;

        for (int s = 0; s < ANIM_SEGMENTS; s++) {
            int32_t xa = x0 + (x1 - x0) * s / ANIM_SEGMENTS;
            int32_t ya = y0 + (y1 - y0) * s / ANIM_SEGMENTS;
            int32_t xb = x0 + (x1 - x0) * (s + 1) / ANIM_SEGMENTS;
            int32_t yb = y0 + (y1 - y0) * (s + 1) / ANIM_SEGMENTS;

            lv_draw_line_dsc_t dsc;
            lv_draw_line_dsc_init(&dsc);
            dsc.width = ANIM_LINE_WIDTH;
            dsc.round_start = ANIM_LINE_ROUNDED;
            dsc.round_end   = ANIM_LINE_ROUNDED;
            dsc.raw_end = true;          /* без перпендикулярных «заглушек» */
            dsc.color = col;
            dsc.p1.x = xa; dsc.p1.y = ya;
            dsc.p2.x = xb; dsc.p2.y = yb;
            lv_draw_line(layer, &dsc);
        }
    }
}

static void anim_timer_cb(lv_timer_t *t)
{
    (void)t;
    uint32_t now = (uint32_t)(esp_timer_get_time() / 1000);

    /* --- поворот и проекция --- */
    ang_x += 0.030f;
    ang_y += 0.045f;
    float sx = sinf(ang_x), cx = cosf(ang_x);
    float sy = sinf(ang_y), cy = cosf(ang_y);

    float rx[CUBE_VERTS], ry[CUBE_VERTS], rz[CUBE_VERTS];
    for (int i = 0; i < CUBE_VERTS; i++) {
        float x = cube[i][0], y = cube[i][1], z = cube[i][2];
        float y1 =  y * cx - z * sx;
        float z1 =  y * sx + z * cx;
        float x2 =  x * cy + z1 * sy;
        float z2 = -x * sy + z1 * cy;
        rx[i] = x2; ry[i] = y1; rz[i] = z2;
    }

    const float cx0 = DISPLAY_WIDTH / 2.0f;
    const float cy0 = DISPLAY_HEIGHT / 2.0f;

    for (int e = 0; e < CUBE_EDGES; e++) {
        for (int k = 0; k < 2; k++) {
            int v = edges[e][k];
            float z = ANIM_DIST + rz[v];
            if (z < 0.4f) z = 0.4f;
            float s = ANIM_FOCAL / z;
            pts[e][k].x = (lv_value_precise_t)(cx0 + rx[v] * s);
            pts[e][k].y = (lv_value_precise_t)(cy0 + ry[v] * s);
        }
    }

    /* --- перерисовка --- */
#if ANIM_FULL_REDRAW
    lv_obj_invalidate(lv_screen_active());
#else
    lv_obj_invalidate(cube_obj);
#endif

    /* --- статистика по завершённым кадрам --- */
    if (prev_ts) {
        uint32_t dt = now - prev_ts;
        if (dt < dt_min) dt_min = dt;
        if (dt > dt_max) dt_max = dt;
    }
    prev_ts = now;

    if ((now - print_ts) >= 1000U) {
        uint32_t elapsed = now - print_ts;
        uint32_t total = display_frame_count();
        uint32_t fr = total - frames_seen;
        frames_seen = total;

        uint32_t fps = (fr * 1000U + elapsed / 2U) / elapsed;

        char b[112];
        int n = snprintf(b, sizeof(b),
                         "[ANIM] fps=%lu frame=%lu.%02lums min=%lums max=%lums period=%dms\r\n",
                         (unsigned long)fps,
                         (unsigned long)(fr ? elapsed / fr : 0),
                         (unsigned long)(fr ? (elapsed * 100U / fr) % 100U : 0),
                         (unsigned long)(dt_min == 0xFFFFFFFFu ? 0 : dt_min),
                         (unsigned long)dt_max,
                         ANIM_PERIOD_MS);
        if (n > 0) proto_write(b, (size_t)n, 100);

        if (fps_label) lv_label_set_text_fmt(fps_label, "%lu FPS", (unsigned long)fps);

        print_ts = now;
        dt_min = 0xFFFFFFFFu;
        dt_max = 0;
    }
}

void create_cube_screen(void)
{
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);

    /* один объект на весь экран: и фон, и все рёбра */
    cube_obj = lv_obj_create(scr);
    lv_obj_remove_style_all(cube_obj);
    lv_obj_set_pos(cube_obj, 0, 0);
    lv_obj_set_size(cube_obj, DISPLAY_WIDTH, DISPLAY_HEIGHT);
    lv_obj_add_event_cb(cube_obj, cube_draw_cb, LV_EVENT_DRAW_MAIN, NULL);

    fps_label = lv_label_create(scr);
    lv_obj_set_style_text_font(fps_label, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(fps_label, lv_color_white(), 0);
    lv_obj_set_pos(fps_label, 8, 8);
    lv_label_set_text(fps_label, "ANIM");

    ang_x = 0.3f;
    ang_y = 0.5f;
    frames_seen = display_frame_count();
    print_ts = (uint32_t)(esp_timer_get_time() / 1000);
    prev_ts = 0;

    ui_register_mode_timer(lv_timer_create(anim_timer_cb, ANIM_PERIOD_MS, NULL));
}

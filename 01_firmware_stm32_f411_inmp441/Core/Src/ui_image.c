/**
 * @file ui_image.c
 * @brief Приём картинки полосами и вывод напрямую в панель (минуя LVGL).
 *
 * Почему напрямую: если рисовать полосу канвой LVGL и сдвигать её вниз,
 * LVGL при каждом шаге закрашивает фоном область предыдущей полосы — на
 * экране остаётся только последняя. Прямая запись в GRAM панели не трогает
 * состояние LVGL, поэтому полосы накапливаются.
 *
 * В памяти живёт одна полоса (IMG_BAND_H строк), полный кадр не хранится.
 */

#include "ui_image.h"
#include "config.h"
#include "ili9341.h"
#include "spi.h"

#if ENABLE_IMAGE_MODE

#include <string.h>

#ifndef DC_H
#define DC_H() HAL_GPIO_WritePin(DC_GPIO_Port, DC_Pin, GPIO_PIN_SET)
#endif

static lv_obj_t *img_root;                    /* экран-заглушка (для касаний) */
static uint8_t   img_band[IMG_BAND_BYTES] __attribute__((aligned(4)));
static int       img_w, img_h;
static int       img_y_next;                  /* первая строка след. полосы  */
static int       img_filled;                  /* байт в текущей полосе       */
static int       img_pending;
static int       img_active;

/* диагностика прямой записи в панель (читается отладчиком) */
volatile uint32_t img_dbg_status;   /* HAL_SPI_Transmit: HAL_OK = 0 */
volatile uint32_t img_dbg_state;    /* hspi1.State перед передачей     */
volatile uint32_t img_dbg_calls;

int ui_image_active(void)  { return img_active; }
int ui_image_pending(void) { return img_pending; }

int ui_image_begin(int w, int h)
{
    if (w <= 0 || h <= 0 || w > 320 || h > 240) return -1;

    ui_image_end();

    img_w = w;
    img_h = h;
    img_y_next = 0;
    img_filled = 0;
    img_pending = 0;
    img_active = 1;

    /* Экран-заглушка: перехватывает касания, чтобы они не уходили в меню.
     * Сами пиксели рисуем мимо LVGL. */
    img_root = lv_obj_create(NULL);
    lv_obj_set_style_bg_color(img_root, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(img_root, LV_OPA_COVER, 0);
    lv_obj_set_style_border_width(img_root, 0, 0);
    lv_obj_set_style_pad_all(img_root, 0, 0);
    lv_obj_clear_flag(img_root, LV_OBJ_FLAG_SCROLLABLE);
    lv_screen_load(img_root);
    /* Сбросить отложенную перерисовку СРАЗУ: иначе LVGL закрасит экран
     * позже, уже поверх принятых полос (проверено — полосы исчезали). */
    lv_refr_now(lv_display_get_default());

    return 0;
}

/* Отправить накопленную полосу прямо в GRAM панели. */
static void img_show_band(int rows)
{
    if (rows <= 0) return;

    int pixels = rows * img_w;

    /* Панель ждёт старший байт первым, а хост присылает RGB565 little-endian */
    for (int i = 0; i < pixels; i++) {
        uint8_t lo = img_band[i * 2];
        img_band[i * 2]     = img_band[i * 2 + 1];
        img_band[i * 2 + 1] = lo;
    }

    ILI9341_SetWindow(0, (uint16_t)img_y_next, (uint16_t)(img_w - 1),
                      (uint16_t)(img_y_next + rows - 1));
    LCD_WR_REG(0x2C);
    DC_H();
    img_dbg_state  = (uint32_t)hspi1.State;
    /* Блокирующая передача: полоса маленькая (~1 мс), зато не мешает
     * DMA-состоянию LVGL. */
    img_dbg_status = (uint32_t)HAL_SPI_Transmit(&hspi1, img_band,
                                                (uint16_t)(pixels * 2),
                                                HAL_MAX_DELAY);
    img_dbg_calls++;

    img_y_next += rows;
    img_filled = 0;
}

int ui_image_feed(const uint8_t *data, int len)
{
    if (!img_active || data == NULL || len <= 0) return 0;

    const int row_bytes  = img_w * 2;
    const int band_bytes = row_bytes * IMG_BAND_H;
    const int total      = row_bytes * img_h;
    int consumed = 0;

    while (consumed < len) {
        int done = img_y_next * row_bytes + img_filled;
        if (done >= total) break;

        int space = band_bytes - img_filled;
        if (space > total - done) space = total - done;

        int take = len - consumed;
        if (take > space) take = space;

        memcpy(&img_band[img_filled], &data[consumed], (size_t)take);
        img_filled += take;
        consumed   += take;

        done = img_y_next * row_bytes + img_filled;
        if (img_filled >= band_bytes || done >= total) {
            /* Не рисуем здесь: передача блокирует разбор кольца, из-за чего
             * приём переполняется. Полосу выведет ui_image_flush_pending(). */
            img_pending = 1;
            break;
        }
    }
    return consumed;
}

void ui_image_flush_pending(void)
{
    if (!img_pending || img_filled == 0) { img_pending = 0; return; }
    int row_bytes = img_w * 2;
    img_pending = 0;
    img_show_band((img_filled + row_bytes - 1) / row_bytes);
}

void ui_image_end(void)
{
    if (!img_active) return;
    if (img_filled > 0) {
        img_pending = 0;
        img_show_band((img_filled + img_w * 2 - 1) / (img_w * 2));
    }
    /* Режим НЕ выключаем: пока картинка на экране, LVGL должен молчать,
     * иначе его перерисовка закрасит полосы. Выход — ui_image_close(). */
    img_pending = 0;
}

void ui_image_close(void)
{
    img_active = 0;
    img_pending = 0;
    img_filled = 0;
    img_y_next = 0;
}

/* Диагностика: залить весь экран одним цветом напрямую в панель. */
void ui_image_fill_screen(uint16_t color)
{
    static uint8_t row[320 * 2];
    for (int i = 0; i < 320; i++) {
        row[i * 2]     = (uint8_t)(color >> 8);   /* панель ждёт MSB первым */
        row[i * 2 + 1] = (uint8_t)(color & 0xFF);
    }
    /* ТЕСТ: используем родную функцию драйвера, чтобы понять, где разница */
    ILI9341_WriteRectangleRotated(0, 0, 320, 240, color);
    (void)row;
    img_dbg_calls++;
}

#else  /* ENABLE_IMAGE_MODE == 0: режим выключен */

int  ui_image_active(void) { return 0; }
int  ui_image_pending(void) { return 0; }
int  ui_image_ready(void) { return 1; }
int  ui_image_begin(int w, int h) { (void)w; (void)h; return -1; }
int  ui_image_feed(const uint8_t *d, int n) { (void)d; (void)n; return 0; }
void ui_image_flush_pending(void) { }
void ui_image_end(void) { }
void ui_image_close(void) { }
void ui_image_fill_screen(uint16_t c) { (void)c; }

#endif /* ENABLE_IMAGE_MODE */

/**
 * @file ui_image.h
 * @brief Экран «картинка»: изображение приходит по частям и рисуется полосами.
 *
 * Полный кадр 320x240 RGB565 — это 153.6 КБ, а свободной RAM ~14 КБ.
 * Поэтому в памяти живёт только одна горизонтальная полоса (IMG_BAND_H строк),
 * она сразу отправляется на экран, затем буфер переиспользуется.
 */
#ifndef UI_IMAGE_H
#define UI_IMAGE_H

#include <stdint.h>
#include "lvgl.h"

/* Сколько строк в одной полосе. 8 строк 320 px RGB565 = 5120 Б. */
#ifndef IMG_BAND_H
#define IMG_BAND_H 8
#endif

/* Размер буфера полосы */
#define IMG_BAND_BYTES (320 * IMG_BAND_H * 2)

/* Начать вывод картинки w x h. Возвращает 0 при успехе. */
int ui_image_begin(int w, int h);

/* Добавить пиксели (RGB565, little-endian). Как только набирается полоса —
 * она рисуется и уходит на экран. Возвращает число принятых байт. */
int ui_image_feed(const uint8_t *data, int len);

/* Готова ли полоса к выводу (набрана, но ещё не отрисована). */
int  ui_image_pending(void);

/* Вывести готовую полосу на экран. Вызывать из главного цикла, не из
 * обработчика прерывания. */
void ui_image_flush_pending(void);

/* Завершить приём: дослать неполную полосу. Экран остаётся на дисплее. */
void ui_image_end(void);

/* Закрыть режим картинки и вернуть управление LVGL. */
void ui_image_close(void);

/* Активен ли экран картинки. */
int ui_image_active(void);

/* Диагностика: залить экран одним цветом (RGB565) напрямую. */
void ui_image_fill_screen(uint16_t color);

#endif /* UI_IMAGE_H */

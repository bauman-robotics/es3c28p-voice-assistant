/**
 * @file lvgl_port.h
 * @brief LVGL HAL port header for STM32F411 with ILI9341 display
 */

#ifndef LVGL_PORT_H
#define LVGL_PORT_H

#ifdef __cplusplus
extern "C" {
#endif

/* Includes ------------------------------------------------------------------*/
#include "lvgl.h"

/* Exported functions ------------------------------------------------------- */
void lvgl_init(void);
void lvgl_tick_inc(uint32_t tick_period_ms);
void create_hello_world_screen(void);
void create_clock_screen(void);

/* Время и дата часов: устанавливаются по UART (CMD:time / CMD:date)
 * и отображаются на экране часов. */
void clock_set_time(int h, int m, int s);
void clock_set_date(int d, int mo, int y);
void clock_get_datetime(int *h, int *m, int *s, int *d, int *mo, int *y);
/* Вызывается коммутатором при смене экрана: ссылки на объекты LVGL
 * становятся недействительными после lv_obj_clean(). */
void clock_screen_forget(void);
/* 1 — время уже задано (командой или демо), сбрасывать его не нужно. */
int  clock_time_is_set(void);
/* профилирование перерисовки: счётчики + печать по UART1 раз в секунду */
void lvgl_perf_init(void);
void lvgl_perf_tick(void);
/* число завершённых кадров (последняя полоса экрана) — для честного FPS */
uint32_t lvgl_frame_count(void);
/* 1, пока полоса кадра уходит по SPI по DMA (прямые записи в панель запрещены) */
uint8_t lvgl_flush_busy(void);
/* вызывается из HAL_SPI_TxCpltCallback: сообщает LVGL, что полоса отправлена */
void lvgl_dma_tx_complete(void);

#ifdef __cplusplus
}
#endif

#endif /* LVGL_PORT_H */

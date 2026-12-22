/**
 * @file audio_screen.h
 * @brief Экран «Аудио»: осциллограмма с микрофона INMP441 (как в Winamp).
 *
 * Экран живёт на общем активном экране LVGL и перерисовывается своим
 * таймером: раз в AUD_PERIOD_MS забирает свежие отсчёты из циклического
 * DMA-буфера микрофона и обновляет ломаную.
 */
#ifndef AUDIO_SCREEN_H
#define AUDIO_SCREEN_H

#ifdef __cplusplus
extern "C" {
#endif

void ui_show_audio(void);

/* Вызывается при смене экрана: гасит микрофон, если ушли из визуализации. */
void ui_audio_stop(void);

/* Вариант визуализации: 0 — осциллограф, 1 — спектр, 2 — спектр зеркальный,
 * 3 — осциллограф + спектр. По умолчанию берётся AUDIO_VIZ_MODE из config.h. */
void ui_audio_set_mode(int mode);
int  ui_audio_get_mode(void);

/* Напечатать статистику отрисовки (CMD:audiotime). */
void ui_audio_report(void);

/* Период кадров визуализации, мс (CMD:audioperiod). */
void ui_audio_set_period(int ms);
int  ui_audio_get_period(void);

#ifdef __cplusplus
}
#endif

#endif /* AUDIO_SCREEN_H */

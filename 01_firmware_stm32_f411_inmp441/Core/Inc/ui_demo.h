/**
 * @file ui_demo.h
 * @brief Автономное демо: плата сама проходит сценарий (без ПК и UART).
 */

#ifndef UI_DEMO_H
#define UI_DEMO_H

#ifdef __cplusplus
extern "C" {
#endif

void ui_demo_start(void);
void ui_demo_stop(void);
void ui_demo_pause(int on);   /* 1 — пауза, 0 — продолжить */
int  ui_demo_paused(void);
void ui_demo_restart(void);   /* начать с первого шага */
int  ui_demo_active(void);
int  ui_demo_busy(void);   /* 1 — демо само переключает экран */

#ifdef __cplusplus
}
#endif

#endif /* UI_DEMO_H */

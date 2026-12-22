/**
 * @file color_test_screen.h
 * @brief Диагностический экран с эталонными цветами.
 */

#ifndef COLOR_TEST_SCREEN_H
#define COLOR_TEST_SCREEN_H

#ifdef __cplusplus
extern "C" {
#endif

/* Рисует 8 вертикальных полос фиксированных цветов. */
void create_color_test_screen(void);

/* Печатает по UART1 ожидаемый порядок цветов. */
void color_test_report(void);

#ifdef __cplusplus
}
#endif

#endif /* COLOR_TEST_SCREEN_H */

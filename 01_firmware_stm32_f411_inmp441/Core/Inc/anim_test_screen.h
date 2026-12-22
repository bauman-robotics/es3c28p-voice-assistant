/**
 * @file anim_test_screen.h
 * @brief Демо-анимация вращающегося куба для замера FPS.
 */

#ifndef ANIM_TEST_SCREEN_H
#define ANIM_TEST_SCREEN_H

#ifdef __cplusplus
extern "C" {
#endif

/* Создаёт экран анимации; FPS печатается в UART1 раз в секунду. */
void create_anim_cube_screen(void);

#ifdef __cplusplus
}
#endif

#endif /* ANIM_TEST_SCREEN_H */

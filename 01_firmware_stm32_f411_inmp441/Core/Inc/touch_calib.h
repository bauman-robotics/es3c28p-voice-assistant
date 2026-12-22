/**
 * @file touch_calib.h
 * @brief Четырёхточечная калибровка тачскрина (аффинное преобразование).
 */

#ifndef TOUCH_CALIB_H
#define TOUCH_CALIB_H

#ifdef __cplusplus
extern "C" {
#endif

/* Экран калибровки: 4 цели, сбор сырых отсчётов, проверка. */
void create_touch_calib_screen(void);

#ifdef __cplusplus
}
#endif

#endif /* TOUCH_CALIB_H */

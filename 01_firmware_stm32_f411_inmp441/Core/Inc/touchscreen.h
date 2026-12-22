/**
 * @file touchscreen.h
 * @brief Touchscreen driver header for XPT2046/MSP2807
 */

#ifndef TOUCHSCREEN_H
#define TOUCHSCREEN_H

#include "stm32f4xx_hal.h"
#include <stdint.h>

// API функции
void Touchscreen_Init(void);

/* Калибровка: заводская таблица в прошивке, пользовательская — во флеше. */
int  Touchscreen_CalIsUser(void);        /* 1 — работает пользовательская */
int  Touchscreen_CalLoadUser(void);      /* загрузить из флеша (0 — нет) */
void Touchscreen_CalUseDefault(void);    /* вернуться к заводской в RAM */
int  Touchscreen_SaveCalGrid(const float rx[4][5], const float ry[4][5]);
void Touchscreen_GetCalGrid(float rx[4][5], float ry[4][5]);
uint8_t Touchscreen_IsPressed(void);
uint8_t Touchscreen_ReadXY(int32_t *x, int32_t *y);

// Новые функции для давления
uint8_t Touchscreen_ReadPressure(uint16_t *pressure, uint8_t *touch_type);
uint8_t Touchscreen_ReadAllData(int32_t *x, int32_t *y, uint16_t *pressure, uint8_t *touch_type);

// Для отладки
void Touchscreen_TestReadRaw(uint16_t *x_raw, uint16_t *y_raw);

#endif /* TOUCHSCREEN_H */

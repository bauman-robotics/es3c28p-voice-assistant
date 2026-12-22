#ifndef ES8311_H
#define ES8311_H

#include <stdint.h>

/* ES8311 (WeAct MonoAudioCodecModule, ES8311 + NS4150B).
 * I2C: PB6=SCL, PB7=SDA, адрес 0x18 (CE=0).
 * I2S: PB3=BCK, PA15=WS, PB5=DI (STM32 -> DAC), PB4=DO (ADC -> STM32).
 * MCLK не обязателен: ES8311 тактируется от BCK (MCLK_SEL=1).
 * PA8 (MC) не используется; PB12=SD усилителя NS4150B, активный высокий. */
int ES8311_Init(void);
int ES8311_IsReady(void);

/* Доступ к регистрам для протокола/GUI (I2C 0x18). */
int ES8311_WriteReg(uint8_t reg, uint8_t val);
int ES8311_ReadReg(uint8_t reg, uint8_t *val);
void ES8311_SetAmp(int on);
int ES8311_SetWordLength(int bits);
int ES8311_SetPGA(int pga);       /* 0..10 -> 0..30 дБ, 3 дБ/шаг */
int ES8311_SetAdcScale(int scale);/* 0..7 -> 0..42 дБ, 6 дБ/шаг */
void ES8311_ReportRegs(void);     /* строка ES8311:{"ready":...} */

#endif

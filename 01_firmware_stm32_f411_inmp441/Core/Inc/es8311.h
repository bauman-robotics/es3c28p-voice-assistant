#ifndef ES8311_H
#define ES8311_H

/* ES8311 (WeAct MonoAudioCodecModule, ES8311 + NS4150B).
 * I2C: PB6=SCL, PB7=SDA, адрес 0x18 (CE=0).
 * I2S: PB3=BCK, PA15=WS, PB5=DI (STM32 -> DAC), PB4=DO (ADC -> STM32).
 * MCLK не обязателен: ES8311 тактируется от BCK (MCLK_SEL=1).
 * PA8 (MC) не используется; PB12=SD усилителя NS4150B, активный высокий. */
int ES8311_Init(void);
int ES8311_IsReady(void);

#endif

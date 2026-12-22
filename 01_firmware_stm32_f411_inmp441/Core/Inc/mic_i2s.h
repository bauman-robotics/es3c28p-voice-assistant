/**
 * @file mic_i2s.h
 * @brief I2S-микрофон на I2S3 + I2S3ext (full-duplex, MCU — мастер).
 *
 * Распиновка (STM32F411CE, 48 ног):
 *   PB3  — I2S3_CK   (BCLK,  такт)      AF6
 *   PA15 — I2S3_WS   (LRCLK, канал)     AF6
 *   PB4  — I2S3ext_SD (данные от микрофона, вход) AF6
 *
 * Микрофон (INMP441 / ICS-43434) в slave-режиме: такт и канал даёт MCU.
 * Full-duplex включён потому, что вход физически висит на блоке I2S3ext,
 * а он работает только вместе с I2S3.
 */
#ifndef MIC_I2S_H
#define MIC_I2S_H

#include <stdint.h>

/* Настроить PLLI2S, GPIO и I2S3 в режиме master TX + ext RX (16 кГц, 16 бит). */
void MIC_Init(void);

/* Захватить n сэмплов (n <= размер буфера). Возвращает 0 при успехе. */
int MIC_Capture(uint16_t *buf, uint16_t n);

/* Захватить и напечатать статистику в активный интерфейс: min/max/RMS/ZC.
 * Это и есть проверка «есть ли сигнал с микрофона». */
void MIC_Report(void);

/* Переинициализация с другими параметрами (edge: 0/1, bits: 16/24). */
void MIC_Reinit(int edge, int bits);

/* Уровни на линиях BCLK/WS/SD без осциллографа. */
void MIC_PinActivity(void);

/* Непрерывная генерация такта: on=1 включает (для осциллографа), 0 — стоп. */
void MIC_Run(int on);
int  MIC_RunActive(void);
void MIC_RunStep(void);

/* Измерение BCLK/WS самой платой (счёт переходов за 100 мс). */
void MIC_MeasureFreq(void);

/* Такт BCLK/WS без обмена (для осциллографа). */
void MIC_ClockOnly(int on);

/* Установить делитель I2SPR напрямую (калибровка частоты). */
void MIC_SetDiv(uint32_t div, uint32_t odd);

/* Чтение сэмплов прямо из DR приёмного блока (без DMA RX). */
void MIC_PollCapture(void);

/* Выбрать половину 32-битного слота: 0 — старшая, 1 — младшая. */
void MIC_SetHalf(int h);

/* Цифровое усиление 2^shift, 0..6 (как GAIN_SHIFT в проекте BPI). */
void MIC_SetGainShift(int g);

/* Дамп сырого потока: 16-битные куски с флагом канала L/R. */
void MIC_DumpStream(void);

/* Выгрузка отсчётов на ПК hex-строками (ms — длительность, до 3000). */
void MIC_RecordHex(uint32_t ms);

/* Кусок отсчётов hex-строками, до 128 штук. */
void MIC_RawChunk(uint32_t count);

/* micraw отдаёт все куски подряд (для разбора структуры потока). */
void MIC_SetRawAll(int on);

/* Непрерывный поток готовых половин DMA на хост (CMD:micstream 1).
 * По умолчанию выключен, чтобы не забивать консоль. */
void MIC_SetStream(int on);
int  MIC_StreamActive(void);

/* Последние n отсчётов из циклического буфера — для осциллограммы на экране.
 * Усиление и разбор кадра те же, что для CMD:mic. Возвращает число отсчётов. */
uint16_t MIC_GetWaveform(int16_t *out, uint16_t n);

/* Тест динамика: синус в DAC ES8311/NS4150B.
 * CMD:tone on [freq] [vol%], CMD:tone off, CMD:tonevol N. */
void MIC_ToneOn(int freq, int vol_pct);
void MIC_ToneOff(void);
void MIC_ToneSetVol(int vol_pct);
/* Совместимость: короткий тон на ms. */
void MIC_PlayTone(int freq, int ms);

/* Потоковое аудио на DAC ES8311 (COBS AUDIO_BEGIN/DATA/END). */
void MIC_AudioBegin(int rate, int channels, int bits);
void MIC_AudioData(const uint8_t *pcm, uint32_t len);
void MIC_AudioEnd(void);
void MIC_AudioStop(void);
void MIC_AudioSetVol(int vol_pct);
int  MIC_AudioGetVol(void);

/* Прямая проверка лампы на плате (CMD:led 0|1). */
void MIC_LedTest(int on);

/* Подавление сетевой наводки гребёнкой (CMD:miccomb 0|1). */
void MIC_SetComb(int on);
int  MIC_CombActive(void);

/* Счётчики прерываний HT/TC, номер готовой половины, фаза кадра и признак
 * переполнения DMA-буфера (проверка шага «колбэки только ставят флаг»). */
void MIC_ReportSeq(void);

/* Дамп циклического DMA-буфера (для разбора структуры). */
void MIC_DumpDma(uint32_t count);

#endif /* MIC_I2S_H */

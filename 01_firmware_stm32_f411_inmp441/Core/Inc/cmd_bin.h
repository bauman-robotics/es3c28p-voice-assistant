/**
 * @file cmd_bin.h
 * @brief Бинарный протокол управления с COBS-кадрированием.
 *
 * Зачем: текст «CMD:imgdata <hex>» тратит вдвое больше байт на данные
 * (2 символа на байт) и упирается в буфер строки. COBS добавляет ~0.4 %
 * и позволяет гнать картинку потоком.
 *
 * Формат кадра:  0x00 <COBS(payload)> 0x00
 * payload:       [opcode][данные]
 * Ответы:        0x00 <COBS([opcode|0x80][статус][данные])> 0x00
 */
#ifndef CMD_BIN_H
#define CMD_BIN_H

#include <stdint.h>

/* Опкоды команд хоста */
#define BIN_OP_PING      0x01   /* -> ответ PONG                     */
#define BIN_OP_IMG_BEGIN 0x02   /* u16 w, u16 h (little-endian)      */
#define BIN_OP_IMG_DATA  0x03   /* сырые байты RGB565                */
#define BIN_OP_IMG_END   0x04   /* завершить картинку                */
#define BIN_OP_TEXT      0x05   /* utf-8 текст в окно                */
#define BIN_OP_CMD       0x06   /* utf-8 команда (без префикса CMD:) */
#define BIN_OP_AUDIO_BEGIN 0x07 /* u32 rate, u16 ch, u16 bits */
#define BIN_OP_AUDIO_DATA  0x08 /* PCM s16le mono */
#define BIN_OP_AUDIO_END   0x09 /* конец потока */
#define BIN_OP_AUDIO_STOP  0x0A /* немедленная остановка AUDIO */

/* Размер полезной нагрузки кадра */
#define BIN_MAX_PAYLOAD  1088

/* Сбросить состояние парсера. */
void cmd_bin_reset(void);

/* Начался бинарный кадр (встретили ведущий 0x00). */
void cmd_bin_start(void);

/* Очередной байт кадра. Возвращает 1, если кадр завершён и обработан. */
int cmd_bin_byte(uint8_t b);

/* Доотправить остаток IMG_DATA после вывода полосы. */
void cmd_bin_resume(void);
int  cmd_bin_carry_pending(void);

/* Активен ли приём бинарного кадра. */
int cmd_bin_active(void);

#endif /* CMD_BIN_H */

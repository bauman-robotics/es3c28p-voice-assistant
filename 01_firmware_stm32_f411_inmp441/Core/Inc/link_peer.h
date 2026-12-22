/**
 * @file link_peer.h
 * @brief Канал связи со вторым МК по UART (COBS-кадры).
 *
 * Это НЕ интерфейс хоста: хост у нас по USB CDC (APP_IFACE_CDC).
 * Здесь отдельный линк для обмена с другим микроконтроллером — своя
 * периферия, свой протокол, свои опкоды.
 *
 * Кадр такой же, как в бинарном протоколе хоста:
 *
 *     0x00  COBS(op | payload)  0x00
 *
 * Первый байт после распаковки — опкод, дальше данные.
 */
#ifndef LINK_PEER_H
#define LINK_PEER_H

#include <stdint.h>

/* Опкоды линка. Специально отдельный диапазон, чтобы не путать с хостовыми
 * (0x01..0x06 в cmd_bin) — кроме PING, его удобно иметь общим. */
#define PEER_OP_PING     0x01U   /* -> 0x81 + версия платы              */
#define PEER_OP_TEXT     0x05U   /* -> текст в лог (как хостовый TEXT)  */
#define PEER_OP_CMD      0x06U   /* -> выполнить команду CMD:...        */
#define PEER_OP_STATUS   0x10U   /* -> 0x90 + счётчики и состояние      */
#define PEER_OP_ACK_FLAG 0x80U   /* ответ помечается старшим битом      */

/* Настроить USART1 (PA9/PA10) и приём по прерыванию. */
void PEER_Init(void);

/* Отправить кадр: опкод + данные (может быть NULL при len=0). */
int  PEER_Send(uint8_t op, const void *payload, uint16_t len);

/* Разобрать принятые байты и выполнить пришедшие команды.
 * Вызывать из главного цикла. */
void PEER_Poll(void);

/* Счётчики для диагностики. */
typedef struct {
    uint32_t rx_frames;      /* принято корректных кадров   */
    uint32_t rx_errors;      /* битых/слишком длинных       */
    uint32_t tx_frames;      /* отправлено кадров           */
    uint32_t tx_errors;      /* не удалось отправить        */
} peer_stats_t;

void PEER_GetStats(peer_stats_t *out);

/* Принять байт из общего HAL_UART_RxCpltCallback. */
void PEER_OnRxByte(uint8_t b);

#endif /* LINK_PEER_H */

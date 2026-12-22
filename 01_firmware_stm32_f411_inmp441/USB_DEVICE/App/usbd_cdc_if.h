/**
 * @file usbd_cdc_if.h
 * @brief Интерфейс CDC-ACM: байты хоста -> разбор команд, логи -> хост.
 */
#ifndef __USBD_CDC_IF_H
#define __USBD_CDC_IF_H

#include "usbd_cdc.h"

extern USBD_CDC_ItfTypeDef USBD_Interface_fops_FS;

/* Отправить строку в USB-CDC (если хост подключён и порт открыт).
 * Возвращает 1, если данные поставлены в очередь. */
int cdc_send(const char *data, unsigned len);

/* Открыт ли порт хостом (поднят DTR). */
int cdc_is_ready(void);

#endif /* __USBD_CDC_IF_H */

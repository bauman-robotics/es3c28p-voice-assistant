/**
 * @file usbd_cdc_if.c
 * @brief CDC-ACM: приём от хоста уходит в общий разбор команд (uart_chat),
 *        логи устройства дублируются в USB, если хост открыл порт.
 *
 * Плюс по сравнению с UART: нет бодовой скорости и нет прерывания на каждый
 * байт — данные приходят пакетами по 64 байта, переполнение приёма
 * невозможно по построению.
 */

#include "usbd_cdc_if.h"
#include "usbd_conf.h"
#include "uart_chat.h"
#include "usb_device.h"

#include <stdio.h>
#include "fault_log.h"


#include <string.h>

#define APP_RX_DATA_SIZE  512U
#define APP_TX_DATA_SIZE  512U

static uint8_t UserRxBufferFS[APP_RX_DATA_SIZE];
static uint8_t UserTxBufferFS[APP_TX_DATA_SIZE];
static volatile uint8_t cdc_ready;      /* хост открыл порт (SET_CONTROL_LINE_STATE) */
static volatile uint8_t tx_busy;

static int8_t CDC_Init_FS(void);
static int8_t CDC_DeInit_FS(void);
static int8_t CDC_Control_FS(uint8_t cmd, uint8_t *pbuf, uint16_t length);
static int8_t CDC_Receive_FS(uint8_t *pbuf, uint32_t *Len);
static int8_t CDC_TransmitCplt_FS(uint8_t *pbuf, uint32_t *Len, uint8_t epnum);

USBD_CDC_ItfTypeDef USBD_Interface_fops_FS = {
    CDC_Init_FS,
    CDC_DeInit_FS,
    CDC_Control_FS,
    CDC_Receive_FS,
    CDC_TransmitCplt_FS,
};

static int8_t CDC_Init_FS(void)
{
    USBD_CDC_SetTxBuffer(&hUsbDeviceFS, UserTxBufferFS, 0);
    USBD_CDC_SetRxBuffer(&hUsbDeviceFS, UserRxBufferFS);
    USBD_CDC_ReceivePacket(&hUsbDeviceFS);
    return USBD_OK;
}

static int8_t CDC_DeInit_FS(void)
{
    cdc_ready = 0;
    return USBD_OK;
}

static int8_t CDC_Control_FS(uint8_t cmd, uint8_t *pbuf, uint16_t length)
{
    (void)pbuf;
    (void)length;
    switch (cmd) {
    case CDC_SET_CONTROL_LINE_STATE:
        /* сбрасываем флаг занятости: предыдущая передача могла не завершиться
         * (хост не читал), и без этого новые сообщения не уходят */
        tx_busy = 0;
        /* хост поднял DTR — считаем порт открытым и шлём приветствие */
        cdc_ready = 1;
        CDC_Init_FS();
        {
            static const char hello[] = "\r\n[CDC] STM32F411: порт готов\r\n";
            cdc_send(hello, sizeof(hello) - 1);

            /* если прошлая загрузка закончилась падением — рассказать */
            const fault_rec_t *f = fault_log_get();
            if (f) {
                char buf[160];
                int n = snprintf(buf, sizeof(buf),
                             "[FAULT] cfsr=0x%08lX hfsr=0x%08lX pc=0x%08lX "
                             "lr=0x%08lX mmfar=0x%08lX bfar=0x%08lX\r\n",
                             (unsigned long)f->cfsr, (unsigned long)f->hfsr,
                             (unsigned long)f->pc, (unsigned long)f->lr,
                             (unsigned long)f->mmfar, (unsigned long)f->bfar);
                if (n > 0) cdc_send(buf, (unsigned)n);
                fault_log_clear();
            }
        }
        break;
    default:
        break;
    }
    return USBD_OK;
}

/* Приём пакета от хоста: отдаём в тот же разбор, что и UART. */
static int8_t CDC_Receive_FS(uint8_t *pbuf, uint32_t *Len)
{
    chat_feed(pbuf, *Len);
    USBD_CDC_SetRxBuffer(&hUsbDeviceFS, pbuf);
    USBD_CDC_ReceivePacket(&hUsbDeviceFS);
    return USBD_OK;
}

static int8_t CDC_TransmitCplt_FS(uint8_t *pbuf, uint32_t *Len, uint8_t epnum)
{
    (void)pbuf; (void)Len; (void)epnum;
    tx_busy = 0;
    return USBD_OK;
}

int cdc_send(const char *data, unsigned len)
{
    if (!cdc_ready || data == NULL || len == 0) return 0;
    if (tx_busy) return 0;                       /* не блокируем экран */
    if (len > APP_TX_DATA_SIZE) len = APP_TX_DATA_SIZE;

    memcpy(UserTxBufferFS, data, len);
    USBD_CDC_SetTxBuffer(&hUsbDeviceFS, UserTxBufferFS, (uint16_t)len);
    if (USBD_CDC_TransmitPacket(&hUsbDeviceFS) == USBD_OK) {
        tx_busy = 1;
        return 1;
    }
    return 0;
}

int cdc_is_ready(void)
{
    return cdc_ready;
}

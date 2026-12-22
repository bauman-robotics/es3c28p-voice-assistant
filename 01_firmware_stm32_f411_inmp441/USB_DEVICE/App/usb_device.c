/**
 * @file usb_device.c
 * @brief USB-устройство как CDC-ACM (виртуальный COM-порт).
 *
 * Зачем: UART на 512000 бод теряет байты, когда кадр рисуется долго —
 * приём по прерыванию не успевает. USB не имеет бодовой скорости,
 * данные идут пакетами по 64 байта регистром, а не прерыванием на байт.
 */

#include "usb_device.h"
#include "usbd_core.h"
#include "usbd_desc.h"
#include "usbd_cdc.h"
#include "usbd_cdc_if.h"

USBD_HandleTypeDef hUsbDeviceFS;

void MX_USB_DEVICE_Init(void)
{
    USBD_DescInit();

    if (USBD_Init(&hUsbDeviceFS, &FS_Desc, USBD_SPEED_FULL) != USBD_OK) return;
    if (USBD_RegisterClass(&hUsbDeviceFS, &USBD_CDC) != USBD_OK) return;
    if (USBD_CDC_RegisterInterface(&hUsbDeviceFS, &USBD_Interface_fops_FS) != USBD_OK) return;
    USBD_Start(&hUsbDeviceFS);
}

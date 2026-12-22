/**
 * @file usbd_desc.c
 * @brief Дескрипторы USB-устройства (CDC-ACM, VID/PID ST: 0483:5740).
 */

#include "usbd_core.h"
#include "usbd_desc.h"
#include "usbd_conf.h"

#include <string.h>

#define USBD_VID                      0x0483U   /* STMicroelectronics */
#define USBD_PID_FS                   0x5740U   /* Virtual COM Port */
#define USBD_LANGID_STRING            0x409U    /* English (US) */
/* USB_SIZ_STRING_SERIAL в этой версии библиотеки не определён */
#define SERIAL_STR_SIZE               (2 + 96)  /* 48 hex-символов UID */

static uint8_t USBD_DeviceDesc[USB_LEN_DEV_DESC] = {
    0x12,                       /* bLength */
    USB_DESC_TYPE_DEVICE,       /* bDescriptorType */
    0x00, 0x02,                 /* bcdUSB 2.00 */
    0x02,                       /* bDeviceClass: CDC */
    0x00,                       /* bDeviceSubClass */
    0x00,                       /* bDeviceProtocol */
    USB_MAX_EP0_SIZE,           /* bMaxPacketSize */
    LOBYTE(USBD_VID), HIBYTE(USBD_VID),
    LOBYTE(USBD_PID_FS), HIBYTE(USBD_PID_FS),
    0x00, 0x02,                 /* bcdDevice 2.00 */
    1,                          /* iManufacturer */
    2,                          /* iProduct */
    3,                          /* iSerialNumber */
    0x01                        /* bNumConfigurations */
};

/* Строки: язык, производитель, продукт, серийник, конфигурация, интерфейс */
static uint8_t USBD_LangIDDesc[USB_LEN_LANGID_STR_DESC] = {
    USB_LEN_LANGID_STR_DESC, USB_DESC_TYPE_STRING,
    LOBYTE(USBD_LANGID_STRING), HIBYTE(USBD_LANGID_STRING)
};

static uint8_t USBD_StringSerial[SERIAL_STR_SIZE] = {
    SERIAL_STR_SIZE, USB_DESC_TYPE_STRING,
};

static uint8_t USBD_StrDesc[USBD_MAX_STR_DESC_SIZ];

static void desc_get_string(const char *src, uint8_t *dst, uint16_t *len)
{
    /* UTF-16LE: по два байта на символ, старший всегда 0 */
    uint16_t l = 2;
    while (*src && l + 2 < USBD_MAX_STR_DESC_SIZ) {
        dst[l++] = (uint8_t)*src++;
        dst[l++] = 0;
    }
    dst[0] = (uint8_t)l;
    dst[1] = USB_DESC_TYPE_STRING;
    *len = l;
}

static void USBD_SerialStrInit(void)
{
    /* серийник = UID чипа, три 32-битных слова в 96 бит */
    uint32_t uid0 = HAL_GetUIDw0(), uid1 = HAL_GetUIDw1(), uid2 = HAL_GetUIDw2();
    const char hex[] = "0123456789ABCDEF";
    uint32_t src[3] = {uid0, uid1, uid2};
    uint16_t p = 2;
    for (int i = 0; i < 3; i++) {
        for (int shift = 28; shift >= 0; shift -= 4) {
            USBD_StringSerial[p++] = hex[(src[i] >> shift) & 0xF];
            USBD_StringSerial[p++] = 0;
        }
    }
    USBD_StringSerial[0] = (uint8_t)p;
    USBD_StringSerial[1] = USB_DESC_TYPE_STRING;
}

static uint8_t *USBD_DeviceDescriptor(USBD_SpeedTypeDef speed, uint16_t *length)
{
    (void)speed;
    *length = sizeof(USBD_DeviceDesc);
    return USBD_DeviceDesc;
}

static uint8_t *USBD_LangIDStrDescriptor(USBD_SpeedTypeDef speed, uint16_t *length)
{
    (void)speed;
    *length = sizeof(USBD_LangIDDesc);
    return USBD_LangIDDesc;
}

static uint8_t *USBD_ProductStrDescriptor(USBD_SpeedTypeDef speed, uint16_t *length)
{
    (void)speed;
    desc_get_string(USBD_PRODUCT_STRING_FS, USBD_StrDesc, length);
    return USBD_StrDesc;
}

static uint8_t *USBD_ManufacturerStrDescriptor(USBD_SpeedTypeDef speed, uint16_t *length)
{
    (void)speed;
    desc_get_string(USBD_MANUFACTURER_STRING, USBD_StrDesc, length);
    return USBD_StrDesc;
}

static uint8_t *USBD_SerialStrDescriptor(USBD_SpeedTypeDef speed, uint16_t *length)
{
    (void)speed;
    *length = SERIAL_STR_SIZE;
    return USBD_StringSerial;
}

static uint8_t *USBD_ConfigStrDescriptor(USBD_SpeedTypeDef speed, uint16_t *length)
{
    (void)speed;
    desc_get_string("CDC Config", USBD_StrDesc, length);
    return USBD_StrDesc;
}

static uint8_t *USBD_InterfaceStrDescriptor(USBD_SpeedTypeDef speed, uint16_t *length)
{
    (void)speed;
    desc_get_string("CDC Interface", USBD_StrDesc, length);
    return USBD_StrDesc;
}

USBD_DescriptorsTypeDef FS_Desc = {
    USBD_DeviceDescriptor,
    USBD_LangIDStrDescriptor,
    USBD_ManufacturerStrDescriptor,
    USBD_ProductStrDescriptor,
    USBD_SerialStrDescriptor,
    USBD_ConfigStrDescriptor,
    USBD_InterfaceStrDescriptor,
};

void USBD_DescInit(void)
{
    USBD_SerialStrInit();
}

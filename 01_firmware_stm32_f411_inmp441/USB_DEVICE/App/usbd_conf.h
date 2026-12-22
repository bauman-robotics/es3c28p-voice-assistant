/**
 * @file usbd_conf.h
 * @brief Настройки USB Device для этого проекта (CDC-ACM).
 */

#ifndef __USBD_CONF_H
#define __USBD_CONF_H

#ifdef __cplusplus
extern "C" {
#endif

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "stm32f4xx_hal.h"
#include "main.h"

/* ---------- общие настройки ---------- */
#define USBD_MAX_NUM_INTERFACES       1U
#define USBD_MAX_NUM_CONFIGURATION    1U
#define USBD_MAX_STR_DESC_SIZ         0x100U
#define USBD_SELF_POWERED             0U
#define USBD_DEBUG_LEVEL              0U

/* ---------- строки продукта (видит хост в lsusb) ---------- */
#define USBD_PRODUCT_STRING_FS        "STM32F411 LVGL CDC"
#define USBD_MANUFACTURER_STRING      "bauman-robotics"

/* ---------- CDC ---------- */
#define USBD_CDC_INTERVAL             1000U

/* ---------- память ---------- */
#define USBD_malloc                   (void *)USBD_static_malloc
#define USBD_free                     USBD_static_free
#define USBD_memset                   memset
#define USBD_memcpy                   memcpy
#define USBD_Delay                    HAL_Delay

void *USBD_static_malloc(uint32_t size);
void  USBD_static_free(void *p);

/* ---------- отладка ---------- */
#if (USBD_DEBUG_LEVEL > 0U)
#define USBD_UsrLog(...)   do { printf(__VA_ARGS__); printf("\n"); } while (0)
#else
#define USBD_UsrLog(...)   do { } while (0)
#endif

#ifdef __cplusplus
}
#endif

#endif /* __USBD_CONF_H */

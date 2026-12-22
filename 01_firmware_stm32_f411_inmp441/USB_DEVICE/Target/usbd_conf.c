/**
 * @file usbd_conf.c
 * @brief Связка USB Device Library с HAL PCD (STM32F411, USB OTG FS).
 *
 * Периферия USB уже инициализируется в usb_otg.c (MX_USB_OTG_FS_PCD_Init),
 * поэтому здесь только колбэки HAL → USBD_LL_* и реализация низкого уровня.
 */

#include "usbd_core.h"
#include "usbd_def.h"
#include "usbd_conf.h"
#include "usb_otg.h"

PCD_HandleTypeDef *pcd_handle = &hpcd_USB_OTG_FS;

#ifndef USB_DIAG
#define USB_DIAG 0
#endif
#if USB_DIAG
/* Счётчики событий USB — только для отладки. */
volatile uint32_t usb_ev_reset, usb_ev_setup, usb_ev_sof, usb_ev_out, usb_ev_in;
#define USB_EV(v) (v)++
#else
#define USB_EV(v) do { } while (0)
#endif

/* --------------------------------------------------------------------------
 * Память для стека USB: свой статический пул, без malloc из libc.
 * ------------------------------------------------------------------------ */
/* Пул под аллокации USB-стека. Классу CDC нужно ~48 Б (USBD_CDC_HandleTypeDef),
 * поэтому 1 КБ — запас в двадцать раз. Было 4 КБ: держали на всякий случай,
 * но каждый килобайт в F411 на счету. */
#define USBD_STATIC_POOL_SIZE 1024U
static uint8_t usbd_static_pool[USBD_STATIC_POOL_SIZE] __attribute__((aligned(8)));
static uint32_t usbd_static_used;

void *USBD_static_malloc(uint32_t size)
{
    /* выровнять до 8 байт */
    size = (size + 7U) & ~7U;
    if (usbd_static_used + size > USBD_STATIC_POOL_SIZE) return NULL;
    void *p = &usbd_static_pool[usbd_static_used];
    usbd_static_used += size;
    return p;
}

void USBD_static_free(void *p)
{
    /* одна аллокация на класс; освобождать поштучно не требуется */
    if (p == NULL) return;
    usbd_static_used = 0;
}

/* --------------------------------------------------------------------------
 * Низкий уровень
 * ------------------------------------------------------------------------ */
USBD_StatusTypeDef USBD_LL_Init(USBD_HandleTypeDef *pdev)
{
    /* Порядок как в рабочем проекте Reverse_Pendulum: сначала HAL_PCD_Init,
     * и только ПОТОМ FIFO эндпоинтов — иначе инициализация ядра их затирает
     * и bulk-эндпоинты CDC остаются без буферов. */
    hpcd_USB_OTG_FS.pData = pdev;
    pdev->pData = &hpcd_USB_OTG_FS;

    hpcd_USB_OTG_FS.Instance                 = USB_OTG_FS;
    hpcd_USB_OTG_FS.Init.dev_endpoints       = 4;
    hpcd_USB_OTG_FS.Init.speed               = PCD_SPEED_FULL;
    hpcd_USB_OTG_FS.Init.dma_enable          = DISABLE;
    hpcd_USB_OTG_FS.Init.phy_itface          = PCD_PHY_EMBEDDED;
    hpcd_USB_OTG_FS.Init.Sof_enable          = DISABLE;
    hpcd_USB_OTG_FS.Init.low_power_enable    = DISABLE;
    hpcd_USB_OTG_FS.Init.lpm_enable          = DISABLE;
    hpcd_USB_OTG_FS.Init.vbus_sensing_enable = DISABLE;
    hpcd_USB_OTG_FS.Init.use_dedicated_ep1   = DISABLE;

    if (HAL_PCD_Init(&hpcd_USB_OTG_FS) != HAL_OK) return USBD_FAIL;

    /* FIFO: приём 128 слов, EP0 64, EP1 (данные CDC) 128 — как в эталоне */
    HAL_PCDEx_SetRxFiFo(&hpcd_USB_OTG_FS, 0x80);
    HAL_PCDEx_SetTxFiFo(&hpcd_USB_OTG_FS, 0, 0x40);
    HAL_PCDEx_SetTxFiFo(&hpcd_USB_OTG_FS, 1, 0x80);

    return USBD_OK;
}

USBD_StatusTypeDef USBD_LL_DeInit(USBD_HandleTypeDef *pdev)
{
    (void)pdev;
    HAL_PCD_DeInit(pcd_handle);
    return USBD_OK;
}

USBD_StatusTypeDef USBD_LL_Start(USBD_HandleTypeDef *pdev)
{
    (void)pdev;
    HAL_PCD_Start(pcd_handle);
    return USBD_OK;
}

USBD_StatusTypeDef USBD_LL_Stop(USBD_HandleTypeDef *pdev)
{
    (void)pdev;
    HAL_PCD_Stop(pcd_handle);
    return USBD_OK;
}

USBD_StatusTypeDef USBD_LL_OpenEP(USBD_HandleTypeDef *pdev, uint8_t ep_addr,
                                  uint8_t ep_type, uint16_t ep_mps)
{
    (void)pdev;
    HAL_PCD_EP_Open(pcd_handle, ep_addr, ep_mps, ep_type);
    return USBD_OK;
}

USBD_StatusTypeDef USBD_LL_CloseEP(USBD_HandleTypeDef *pdev, uint8_t ep_addr)
{
    (void)pdev;
    HAL_PCD_EP_Close(pcd_handle, ep_addr);
    return USBD_OK;
}

USBD_StatusTypeDef USBD_LL_FlushEP(USBD_HandleTypeDef *pdev, uint8_t ep_addr)
{
    (void)pdev;
    HAL_PCD_EP_Flush(pcd_handle, ep_addr);
    return USBD_OK;
}

USBD_StatusTypeDef USBD_LL_StallEP(USBD_HandleTypeDef *pdev, uint8_t ep_addr)
{
    (void)pdev;
    HAL_PCD_EP_SetStall(pcd_handle, ep_addr);
    return USBD_OK;
}

USBD_StatusTypeDef USBD_LL_ClearStallEP(USBD_HandleTypeDef *pdev, uint8_t ep_addr)
{
    (void)pdev;
    HAL_PCD_EP_ClrStall(pcd_handle, ep_addr);
    return USBD_OK;
}

uint8_t USBD_LL_IsStallEP(USBD_HandleTypeDef *pdev, uint8_t ep_addr)
{
    (void)pdev;
    PCD_EPTypeDef *ep = (ep_addr & 0x80U) ? &pcd_handle->IN_ep[ep_addr & 0x7FU]
                                          : &pcd_handle->OUT_ep[ep_addr & 0x7FU];
    return ep->is_stall;
}

USBD_StatusTypeDef USBD_LL_SetUSBAddress(USBD_HandleTypeDef *pdev, uint8_t dev_addr)
{
    (void)pdev;
    HAL_PCD_SetAddress(pcd_handle, dev_addr);
    return USBD_OK;
}

USBD_StatusTypeDef USBD_LL_Transmit(USBD_HandleTypeDef *pdev, uint8_t ep_addr,
                                    uint8_t *pbuf, uint32_t size)
{
    (void)pdev;
    HAL_PCD_EP_Transmit(pcd_handle, ep_addr, pbuf, size);
    return USBD_OK;
}

USBD_StatusTypeDef USBD_LL_PrepareReceive(USBD_HandleTypeDef *pdev, uint8_t ep_addr,
                                          uint8_t *pbuf, uint32_t size)
{
    (void)pdev;
    HAL_PCD_EP_Receive(pcd_handle, ep_addr, pbuf, size);
    return USBD_OK;
}

uint32_t USBD_LL_GetRxDataSize(USBD_HandleTypeDef *pdev, uint8_t ep_addr)
{
    (void)pdev;
    return HAL_PCD_EP_GetRxCount(pcd_handle, ep_addr);
}

void USBD_LL_Delay(uint32_t Delay)
{
    HAL_Delay(Delay);
}

/* --------------------------------------------------------------------------
 * Колбэки HAL PCD → стек USB
 * ------------------------------------------------------------------------ */
void HAL_PCD_SetupStageCallback(PCD_HandleTypeDef *hpcd)
{
    USB_EV(usb_ev_setup);
    USBD_LL_SetupStage((USBD_HandleTypeDef *)hpcd->pData, (uint8_t *)hpcd->Setup);
}

void HAL_PCD_DataOutStageCallback(PCD_HandleTypeDef *hpcd, uint8_t epnum)
{
    USB_EV(usb_ev_out);
    USBD_LL_DataOutStage((USBD_HandleTypeDef *)hpcd->pData, epnum,
                         hpcd->OUT_ep[epnum].xfer_buff);
}

void HAL_PCD_DataInStageCallback(PCD_HandleTypeDef *hpcd, uint8_t epnum)
{
    USB_EV(usb_ev_in);
    USBD_LL_DataInStage((USBD_HandleTypeDef *)hpcd->pData, epnum,
                        hpcd->IN_ep[epnum].xfer_buff);
}

void HAL_PCD_SOFCallback(PCD_HandleTypeDef *hpcd)
{
    USB_EV(usb_ev_sof);
    USBD_LL_SOF((USBD_HandleTypeDef *)hpcd->pData);
}

void HAL_PCD_ResetCallback(PCD_HandleTypeDef *hpcd)
{
    USB_EV(usb_ev_reset);
    USBD_SpeedTypeDef speed = USBD_SPEED_FULL;
    USBD_LL_SetSpeed((USBD_HandleTypeDef *)hpcd->pData, speed);
    USBD_LL_Reset((USBD_HandleTypeDef *)hpcd->pData);
}

void HAL_PCD_SuspendCallback(PCD_HandleTypeDef *hpcd)
{
    USBD_LL_Suspend((USBD_HandleTypeDef *)hpcd->pData);
}

void HAL_PCD_ResumeCallback(PCD_HandleTypeDef *hpcd)
{
    USBD_LL_Resume((USBD_HandleTypeDef *)hpcd->pData);
}

void HAL_PCD_ISOOUTIncompleteCallback(PCD_HandleTypeDef *hpcd, uint8_t epnum)
{
    USBD_LL_IsoOUTIncomplete((USBD_HandleTypeDef *)hpcd->pData, epnum);
}

void HAL_PCD_ISOINIncompleteCallback(PCD_HandleTypeDef *hpcd, uint8_t epnum)
{
    USBD_LL_IsoINIncomplete((USBD_HandleTypeDef *)hpcd->pData, epnum);
}

void HAL_PCD_ConnectCallback(PCD_HandleTypeDef *hpcd)
{
    USBD_LL_DevConnected((USBD_HandleTypeDef *)hpcd->pData);
}

void HAL_PCD_DisconnectCallback(PCD_HandleTypeDef *hpcd)
{
    USBD_LL_DevDisconnected((USBD_HandleTypeDef *)hpcd->pData);
}

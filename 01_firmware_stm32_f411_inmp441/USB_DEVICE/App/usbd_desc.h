/**
 * @file usbd_desc.h
 * @brief Дескрипторы USB-устройства.
 */
#ifndef __USBD_DESC_H
#define __USBD_DESC_H

#include "usbd_def.h"

extern USBD_DescriptorsTypeDef FS_Desc;
void USBD_DescInit(void);

#endif /* __USBD_DESC_H */

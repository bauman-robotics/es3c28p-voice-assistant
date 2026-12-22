/**
 * @file config_store.c
 * @brief Пользовательская калибровка тача в секторе 7 флеша.
 *
 * Почему сектор 7: образ занимает 0x08000000…0x08054B28 (339 КБ), то есть
 * секторы 0–6. Сектор 7 (128 КБ, 0x08060000) целиком свободен, и его стирание
 * не затрагивает код. Проверить занятость можно по размеру build/*.bin.
 *
 * Формат записи: заголовок с магией и версией, таблица 5×4 (rx, ry) и CRC.
 * Заводская таблица остаётся в прошивке — если записи нет или она повреждена,
 * драйвер работает по ней.
 */

#include "config_store.h"
#include "main.h"
#include "uart_chat.h"
#include "usart.h"     /* отладочные сообщения о записи */

#include <stdio.h>

#include <string.h>

#define CFG_FLASH_ADDR   0x08060000U
#define CFG_FLASH_SECTOR FLASH_SECTOR_7
#define CFG_MAGIC        0x314C4143U   /* "CAL1" */
#define FLASH_DEBUG      0      /* 1 — печатать шаги записи калибровки */
#define CFG_VERSION      1U
#define CFG_TABLES_BYTES ((uint32_t)(TG_NY * TG_NX * 4 * 2))   /* rx + ry */

typedef struct {
    uint32_t magic;
    uint16_t version;
    uint16_t size;                      /* байт в таблицах */
    float    rx[TG_NY][TG_NX];
    float    ry[TG_NY][TG_NX];
    uint32_t crc;                       /* FNV-1a по всему до crc */
} cfg_cal_t;

/* FNV-1a: свой, чтобы не тянуть libc/CRC-модуль ради 172 байт. */
static uint32_t fnv1a(const void *data, uint32_t len, uint32_t h)
{
    const uint8_t *p = (const uint8_t *)data;
    for (uint32_t i = 0; i < len; i++) {
        h ^= p[i];
        h *= 16777619U;
    }
    return h;
}

static uint32_t record_crc(const cfg_cal_t *r)
{
    return fnv1a(r, offsetof(cfg_cal_t, crc), 2166136261U);
}

int cfg_cal_present(void)
{
    const cfg_cal_t *r = (const cfg_cal_t *)CFG_FLASH_ADDR;
    if (FLASH_DEBUG) {
        char b[128];
        int n = snprintf(b, sizeof(b),
                         "[FLASH] read magic=0x%lX ver=%u size=%u crc=0x%lX calc=0x%lX\r\n",
                         (unsigned long)r->magic, r->version, r->size,
                         (unsigned long)r->crc, (unsigned long)record_crc(r));
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)(uint16_t)n);
    }
    if (r->magic != CFG_MAGIC) return 0;
    if (r->version != CFG_VERSION) return 0;
    if (r->size != (uint16_t)CFG_TABLES_BYTES) return 0;
    return (r->crc == record_crc(r)) ? 1 : 0;
}

int cfg_cal_load(float rx[TG_NY][TG_NX], float ry[TG_NY][TG_NX])
{
    if (!cfg_cal_present()) return 0;
    const cfg_cal_t *r = (const cfg_cal_t *)CFG_FLASH_ADDR;
    memcpy(rx, r->rx, sizeof(r->rx));
    memcpy(ry, r->ry, sizeof(r->ry));
    return 1;
}

/* Стирание сектора: единственный способ перезаписать флеш на F4. */
static void flash_log(const char *what, int ok, uint32_t code)
{
    if (!FLASH_DEBUG) { (void)what; (void)ok; (void)code; return; }
    char b[96];
    int n = snprintf(b, sizeof(b), "[FLASH] %s %s code=0x%lX err=0x%lX\r\n",
                     what, ok ? "ok" : "FAIL", (unsigned long)code,
                     (unsigned long)HAL_FLASH_GetError());
    if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)(uint16_t)n);
}

static int cfg_erase_sector(void)
{
    FLASH_EraseInitTypeDef er = {0};
    uint32_t err = 0;

    HAL_FLASH_Unlock();
    er.TypeErase    = FLASH_TYPEERASE_SECTORS;
    er.VoltageRange = FLASH_VOLTAGE_RANGE_3;
    er.Sector       = CFG_FLASH_SECTOR;
    er.NbSectors    = 1;

    HAL_StatusTypeDef st = HAL_FLASHEx_Erase(&er, &err);
    HAL_FLASH_Lock();
    flash_log("erase sector7", st == HAL_OK, err);
    return (st == HAL_OK) && (err == 0xFFFFFFFFU);
}

int cfg_cal_save(const float rx[TG_NY][TG_NX], const float ry[TG_NY][TG_NX])
{
    cfg_cal_t rec;
    memset(&rec, 0, sizeof(rec));
    rec.magic   = CFG_MAGIC;
    rec.version = CFG_VERSION;
    rec.size    = (uint16_t)CFG_TABLES_BYTES;   /* обе таблицы: rx и ry */
    memcpy(rec.rx, rx, sizeof(rec.rx));
    memcpy(rec.ry, ry, sizeof(rec.ry));
    rec.crc     = record_crc(&rec);

    if (!cfg_erase_sector()) return 0;

    /* пишем по словам: минимальная гранула программирования на F4 */
    const uint32_t *w = (const uint32_t *)&rec;
    uint32_t words = (sizeof(rec) + 3U) / 4U;

    HAL_FLASH_Unlock();
    int ok = 1;
    for (uint32_t i = 0; i < words; i++) {
        HAL_StatusTypeDef st = HAL_FLASH_Program(FLASH_TYPEPROGRAM_WORD,
                                                CFG_FLASH_ADDR + i * 4U, w[i]);
        if (st != HAL_OK) {
            flash_log("program", 0, i);
            ok = 0;
            break;
        }
    }
    HAL_FLASH_Lock();
    if (ok) flash_log("program", 1, words);

    return ok && cfg_cal_present();
}

void cfg_cal_erase(void)
{
    cfg_erase_sector();
}

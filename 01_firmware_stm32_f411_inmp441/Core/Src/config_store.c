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

/* Запись громкости — отдельно в том же секторе, после калибровки. */
#define CFG_AUDIO_OFFSET  0x100U
#define CFG_AUDIO_ADDR    (CFG_FLASH_ADDR + CFG_AUDIO_OFFSET)
#define CFG_AUDIO_MAGIC   0x4C4F5641U   /* "AVOL" */
#define CFG_AUDIO_VERSION 2U

typedef struct {
    uint32_t magic;
    uint16_t version;
    uint16_t size;                      /* байт в таблицах */
    float    rx[TG_NY][TG_NX];
    float    ry[TG_NY][TG_NX];
    uint32_t crc;                       /* FNV-1a по всему до crc */
} cfg_cal_t;

typedef struct {
    uint32_t magic;
    uint16_t version;
    uint8_t  vol;
    uint8_t  gain;
    uint8_t  pga;
    uint8_t  adc;
    uint8_t  chan;
    uint8_t  reserved;
    uint32_t crc;
} cfg_audio_t;

/* Старая (v1) запись содержала только громкость. */
typedef struct {
    uint32_t magic;
    uint16_t version;
    uint8_t  vol;
    uint8_t  reserved;
    uint32_t crc;
} cfg_audio_v1_t;

typedef char cfg_store_layout_check[
    (sizeof(cfg_cal_t) <= CFG_AUDIO_OFFSET) ? 1 : -1];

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

static uint32_t audio_record_crc(const cfg_audio_t *r)
{
    return fnv1a(r, offsetof(cfg_audio_t, crc), 2166136261U);
}

static int audio_record_valid(const cfg_audio_t *r)
{
    if (r->magic != CFG_AUDIO_MAGIC) return 0;
    if (r->version != CFG_AUDIO_VERSION) return 0;
    if (r->vol > 100U || r->gain > 6U || r->pga > 10U ||
        r->adc > 7U || r->chan > 0x3FU) return 0;
    return r->crc == audio_record_crc(r);
}

static int audio_record_read(cfg_audio_t *out)
{
    const cfg_audio_t *r = (const cfg_audio_t *)CFG_AUDIO_ADDR;
    if (!audio_record_valid(r)) return 0;
    *out = *r;
    return 1;
}

static int audio_record_v1_read(cfg_audio_v1_t *out)
{
    const cfg_audio_v1_t *r = (const cfg_audio_v1_t *)CFG_AUDIO_ADDR;
    if (r->magic != CFG_AUDIO_MAGIC || r->version != 1U ||
        r->vol > 100U) return 0;
    if (r->crc != fnv1a(r, offsetof(cfg_audio_v1_t, crc), 2166136261U))
        return 0;
    *out = *r;
    return 1;
}

void cfg_audio_load_all(uint8_t *vol, uint8_t *gain, uint8_t *pga,
                        uint8_t *adc, uint8_t *chan)
{
    *vol = CFG_AUDIO_VOL_DEFAULT;
    *gain = CFG_AUDIO_GAIN_DEFAULT;
    *pga = CFG_AUDIO_PGA_DEFAULT;
    *adc = CFG_AUDIO_ADC_DEFAULT;
    *chan = CFG_AUDIO_CHAN_DEFAULT;
    cfg_audio_t r;
    if (audio_record_read(&r)) {
        *vol = r.vol; *gain = r.gain; *pga = r.pga;
        *adc = r.adc; *chan = r.chan;
        return;
    }
    cfg_audio_v1_t old;
    if (audio_record_v1_read(&old)) *vol = old.vol;
}

static int flash_program_words(uint32_t addr, const void *data, uint32_t len)
{
    const uint8_t *p = (const uint8_t *)data;
    HAL_FLASH_Unlock();
    int ok = 1;
    for (uint32_t i = 0; i < len; i += 4U) {
        uint32_t w = 0;
        uint32_t chunk = len - i < 4U ? len - i : 4U;
        memcpy(&w, p + i, chunk);
        if (HAL_FLASH_Program(FLASH_TYPEPROGRAM_WORD, addr + i, w) != HAL_OK) {
            ok = 0;
            break;
        }
    }
    HAL_FLASH_Lock();
    return ok;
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

uint8_t cfg_audio_vol_load(void)
{
    uint8_t vol, gain, pga, adc, chan;
    cfg_audio_load_all(&vol, &gain, &pga, &adc, &chan);
    return vol;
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
    cfg_audio_t old_audio;
    int have_audio = audio_record_read(&old_audio);
    memset(&rec, 0, sizeof(rec));
    rec.magic   = CFG_MAGIC;
    rec.version = CFG_VERSION;
    rec.size    = (uint16_t)CFG_TABLES_BYTES;   /* обе таблицы: rx и ry */
    memcpy(rec.rx, rx, sizeof(rec.rx));
    memcpy(rec.ry, ry, sizeof(rec.ry));
    rec.crc     = record_crc(&rec);

    if (!cfg_erase_sector()) return 0;

    int ok = flash_program_words(CFG_FLASH_ADDR, &rec, sizeof(rec));
    if (ok && have_audio) {
        ok = flash_program_words(CFG_AUDIO_ADDR, &old_audio, sizeof(old_audio));
    }
    if (ok) flash_log("program", 1, (uint32_t)((sizeof(rec) + 3U) / 4U));
    return ok && cfg_cal_present();
}

int cfg_audio_save_all(uint8_t vol, uint8_t gain, uint8_t pga,
                       uint8_t adc, uint8_t chan)
{
    if (vol > 100U) vol = 100U;
    if (gain > 6U) gain = 6U;
    if (pga > 10U) pga = 10U;
    if (adc > 7U) adc = 7U;
    if (chan > 0x3FU) chan = 0x18U;
    cfg_cal_t old_cal;
    cfg_audio_t rec;
    int have_cal = cfg_cal_present();
    if (have_cal) memcpy(&old_cal, (const void *)CFG_FLASH_ADDR, sizeof(old_cal));
    memset(&rec, 0, sizeof(rec));
    rec.magic   = CFG_AUDIO_MAGIC;
    rec.version = CFG_AUDIO_VERSION;
    rec.vol     = vol;
    rec.gain    = gain;
    rec.pga     = pga;
    rec.adc     = adc;
    rec.chan    = chan;
    rec.crc     = audio_record_crc(&rec);

    if (!cfg_erase_sector()) return 0;
    int ok = 1;
    if (have_cal) {
        ok = flash_program_words(CFG_FLASH_ADDR, &old_cal, sizeof(old_cal));
    }
    if (ok) {
        ok = flash_program_words(CFG_AUDIO_ADDR, &rec, sizeof(rec));
    }
    if (ok) flash_log("program", 1, 1);
    cfg_audio_t check;
    return ok && (!have_cal || cfg_cal_present()) &&
           audio_record_read(&check) &&
           check.vol == vol && check.gain == gain && check.pga == pga &&
           check.adc == adc && check.chan == chan;
}

int cfg_audio_vol_save(uint8_t vol)
{
    uint8_t old_vol, gain, pga, adc, chan;
    cfg_audio_load_all(&old_vol, &gain, &pga, &adc, &chan);
    (void)old_vol;
    return cfg_audio_save_all(vol, gain, pga, adc, chan);
}

void cfg_cal_erase(void)
{
    cfg_audio_t old_audio;
    int have_audio = audio_record_read(&old_audio);
    if (cfg_erase_sector() && have_audio) {
        (void)flash_program_words(CFG_AUDIO_ADDR, &old_audio, sizeof(old_audio));
    }
}

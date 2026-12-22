/**
 * @file cmd_bin.c
 * @brief COBS-кадрирование и разбор бинарных команд.
 */

#include "cmd_bin.h"
#include "ui_image.h"
#include "uart_chat.h"
#include "mic_i2s.h"
#include "config.h"

#include <string.h>

static uint8_t  bin_raw[BIN_MAX_PAYLOAD];   /* принятый кадр (COBS)   */
static int      bin_len;
static uint8_t  bin_out[BIN_MAX_PAYLOAD];   /* декодированный payload */
static int      bin_active;
/* Остаток IMG_DATA, не влезший в полосу: полоса выводится отложенно, поэтому
 * хвост кадра сохраняем и отдаём после отрисовки. */
static uint8_t  bin_carry[BIN_MAX_PAYLOAD];
static int      bin_carry_len;

/* ---------------- COBS ---------------- */

/* Декодирование на месте: возвращает длину или -1. */
static int cobs_decode(const uint8_t *src, int n, uint8_t *dst)
{
    int i = 0, o = 0;
    while (i < n) {
        uint8_t code = src[i++];
        if (code == 0) return -1;                 /* 0 внутри кадра — ошибка */
        int run = code - 1;
        if (i + run > n) return -1;
        for (int k = 0; k < run; k++) {
            if (o >= BIN_MAX_PAYLOAD) return -1;
            dst[o++] = src[i + k];
        }
        i += run;
        if (code != 0xFF && i < n) {
            if (o >= BIN_MAX_PAYLOAD) return -1;
            dst[o++] = 0;
        }
    }
    return o;
}

/* Кодирование: dst должен вмещать src_len + src_len/254 + 2. */
static int cobs_encode(const uint8_t *src, int n, uint8_t *dst)
{
    int o = 1, code_pos = 0;
    uint8_t code = 1;
    for (int i = 0; i < n; i++) {
        if (src[i] == 0) {
            dst[code_pos] = code;
            code_pos = o++;
            code = 1;
        } else {
            dst[o++] = src[i];
            code++;
            if (code == 0xFF) {
                dst[code_pos] = code;
                code_pos = o++;
                code = 1;
            }
        }
    }
    dst[code_pos] = code;
    return o;
}

/* ---------------- ответ хосту ---------------- */

static void bin_reply(uint8_t op, uint8_t status, const uint8_t *data, int n)
{
    uint8_t payload[64];
    uint8_t frame[80];
    int plen = 0;

    payload[plen++] = (uint8_t)(op | 0x80);
    payload[plen++] = status;
    for (int i = 0; i < n && plen < (int)sizeof(payload); i++) payload[plen++] = data[i];

    int elen = cobs_encode(payload, plen, frame + 1);
    frame[0] = 0x00;
    frame[1 + elen] = 0x00;
    chat_send_raw(frame, (uint32_t)(elen + 2));
}

/* ---------------- разбор ---------------- */

static void bin_dispatch(const uint8_t *p, int n)
{
    if (n < 1) return;

    switch (p[0]) {
    case BIN_OP_PING:
        bin_reply(BIN_OP_PING, 0, NULL, 0);
        break;

#if ENABLE_IMAGE_MODE
    case BIN_OP_IMG_BEGIN:
        if (n >= 5) {
            int w = p[1] | (p[2] << 8);
            int h = p[3] | (p[4] << 8);
            int rc = ui_image_begin(w, h);
            bin_reply(BIN_OP_IMG_BEGIN, rc == 0 ? 0 : 1, NULL, 0);
        } else {
            bin_reply(BIN_OP_IMG_BEGIN, 2, NULL, 0);
        }
        break;

    case BIN_OP_IMG_DATA: {
        int len = n - 1;
        const uint8_t *data = p + 1;

        /* сначала отдаём накопленный хвост предыдущего кадра */
        if (bin_carry_len > 0) {
            int used = ui_image_feed(bin_carry, bin_carry_len);
            if (used > 0 && used < bin_carry_len) {
                memmove(bin_carry, bin_carry + used, (size_t)(bin_carry_len - used));
                bin_carry_len -= used;
            } else if (used == bin_carry_len) {
                bin_carry_len = 0;
            }
            if (bin_carry_len > 0) break;      /* полоса ещё не выведена */
        }

        int used = ui_image_feed(data, len);
        if (used < len) {
            int rest = len - used;
            if (rest > (int)sizeof(bin_carry)) rest = (int)sizeof(bin_carry);
            memcpy(bin_carry, data + used, (size_t)rest);
            bin_carry_len = rest;
        }
        break;
    }

    case BIN_OP_IMG_END:
        ui_image_end();
        bin_reply(BIN_OP_IMG_END, 0, NULL, 0);
        break;
#endif /* ENABLE_IMAGE_MODE */

    case BIN_OP_CMD: {
        /* Текст команды пришёл COBS-кадром — разбираем как обычную строку. */
        char buf[192];
        int len = n - 1;
        if (len > (int)sizeof(buf) - 1) len = (int)sizeof(buf) - 1;
        memcpy(buf, p + 1, (size_t)len);
        buf[len] = '\0';
        chat_handle_cmd(buf);
        bin_reply(BIN_OP_CMD, 0, NULL, 0);
        break;
    }

    case BIN_OP_AUDIO_BEGIN: {
        if (n >= 9) {
            uint32_t rate = (uint32_t)p[1] | ((uint32_t)p[2] << 8) |
                            ((uint32_t)p[3] << 16) | ((uint32_t)p[4] << 24);
            uint16_t ch = (uint16_t)p[5] | ((uint16_t)p[6] << 8);
            uint16_t bits = (uint16_t)p[7] | ((uint16_t)p[8] << 8);
            MIC_AudioBegin((int)rate, ch, bits);
        }
        break;
    }
    case BIN_OP_AUDIO_DATA:
        MIC_AudioData(p + 1, (uint32_t)(n - 1));
        break;
    case BIN_OP_AUDIO_END:
        MIC_AudioEnd();
        break;
    case BIN_OP_AUDIO_STOP:
        MIC_AudioStop();
        bin_reply(BIN_OP_AUDIO_STOP, 0, NULL, 0);
        break;

    case BIN_OP_TEXT:
        chat_show_text((const char *)(p + 1));
        break;

    default:
        bin_reply(p[0], 3, NULL, 0);   /* неизвестный опкод */
        break;
    }
}

/* ---------------- интерфейс парсера ---------------- */

void cmd_bin_reset(void)
{
    bin_len = 0;
    bin_active = 0;
    bin_carry_len = 0;
}

/* Доотправить остаток кадра, когда полоса уже выведена. */
void cmd_bin_resume(void)
{
    while (bin_carry_len > 0 && !ui_image_pending()) {
        int used = ui_image_feed(bin_carry, bin_carry_len);
        if (used <= 0) break;
        if (used < bin_carry_len) {
            memmove(bin_carry, bin_carry + used, (size_t)(bin_carry_len - used));
            bin_carry_len -= used;
        } else {
            bin_carry_len = 0;
        }
    }
}

int cmd_bin_carry_pending(void)
{
    return bin_carry_len > 0;
}

void cmd_bin_start(void)
{
    bin_len = 0;
    bin_active = 1;
}

int cmd_bin_active(void)
{
    return bin_active;
}

int cmd_bin_byte(uint8_t b)
{
    if (bin_len >= (int)sizeof(bin_raw)) {
        /* переполнение — кадр битый, начинаем заново */
        bin_len = 0;
        bin_active = (b != 0);
        return 0;
    }

    if (b == 0) {
        /* конец кадра */
        int done = 0;
        if (bin_len > 0) {
            int n = cobs_decode(bin_raw, bin_len, bin_out);
            if (n > 0) {
                bin_dispatch(bin_out, n);
                done = 1;
            }
        }
        bin_len = 0;
        bin_active = 0;   /* следующий кадр начнётся с нового 0x00 */
        return done;
    }

    bin_raw[bin_len++] = b;
    return 0;
}

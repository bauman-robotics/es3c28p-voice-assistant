#include "cobs.h"

size_t cobs_encode(const uint8_t *src, size_t len, uint8_t *dst, size_t cap)
{
    if (dst == NULL || cap < 2) {
        return 0;
    }
    size_t out = 1;
    size_t code_pos = 0;
    uint8_t code = 1;
    for (size_t i = 0; i < len; i++) {
        if (src[i] == 0) {
            dst[code_pos] = code;
            code_pos = out++;
            if (out >= cap) {
                return 0;
            }
            code = 1;
        } else {
            if (out >= cap) {
                return 0;
            }
            dst[out++] = src[i];
            code++;
            if (code == 0xFF) {
                dst[code_pos] = code;
                code_pos = out++;
                if (out >= cap) {
                    return 0;
                }
                code = 1;
            }
        }
    }
    dst[code_pos] = code;
    return out;
}

int cobs_decode(const uint8_t *src, size_t len, uint8_t *dst, size_t cap)
{
    if (src == NULL || dst == NULL || len == 0) {
        return -1;
    }
    size_t i = 0;
    size_t out = 0;
    while (i < len) {
        uint8_t code = src[i++];
        if (code == 0) {
            return -1;
        }
        size_t run = (size_t)code - 1;
        if (i + run > len) {
            return -1;
        }
        for (size_t k = 0; k < run; k++) {
            if (out >= cap) {
                return -1;
            }
            dst[out++] = src[i + k];
        }
        i += run;
        if (code != 0xFF && i < len) {
            if (out >= cap) {
                return -1;
            }
            dst[out++] = 0;
        }
    }
    return (int)out;
}

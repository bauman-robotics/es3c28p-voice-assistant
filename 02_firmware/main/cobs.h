#ifndef COBS_H
#define COBS_H

#include <stddef.h>
#include <stdint.h>

/* Возвращает длину закодированного кадра или 0 при переполнении. */
size_t cobs_encode(const uint8_t *src, size_t len, uint8_t *dst, size_t cap);

/* Возвращает длину раскодированных данных или -1 при ошибке. */
int cobs_decode(const uint8_t *src, size_t len, uint8_t *dst, size_t cap);

#endif

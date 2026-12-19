#ifndef PROTO_H
#define PROTO_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

void proto_init(void);

/* Записать байты в USB Serial/JTAG. timeout_ms = 0 — без ожидания.
 * Возвращает 1, если всё отправлено. */
int proto_write(const void *data, size_t len, uint32_t timeout_ms);

/* Строка с CRLF (для логов и ответов на CMD:). */
void proto_send_line(const char *text);

#endif

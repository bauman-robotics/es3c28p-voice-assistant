/**
 * @file uart_chat.h
 * @brief Приём текста по USART1 и вывод его в поле ввода (диалог с хостом).
 *
 * Входящие байты копятся в кольцевом буфере из прерывания, а разбираются и
 * попадают в LVGL из главного цикла (chat_poll) — LVGL не потокобезопасен,
 * поэтому из ISR звать его нельзя.
 */

#ifndef UART_CHAT_H
#define UART_CHAT_H

#include "lvgl.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Включает приём по прерываниям. Вызывать после MX_USART1_UART_Init(). */
void chat_init(void);

/* Поле ввода, в которое попадают принятые строки (правое окно). */
void chat_set_sink(lv_obj_t *ta);

/* Разбор принятого. Вызывать из главного цикла. */
/* Выполнить команду (строка без префикса CMD:). Нужна бинарному протоколу. */
void chat_handle_cmd(const char *cmd);

/* Отправить сырые байты хосту по активному интерфейсу. */
void chat_send_raw(const uint8_t *data, uint32_t len);

void chat_poll(void);

/* Показать строку в текущем текстовом окне (без UART) — для автономного демо. */
void chat_show_text(const char *text);

/* Временная строка-приглашение: удаляется при следующей строке текста. */
void chat_text_mic_marker(const char *text);

/* Буферизовать принятые байты (из CDC-колбэка или другого источника).
 * Разбор и вывод в LVGL происходят в главном цикле, в chat_poll(). */
void chat_feed(const uint8_t *data, uint32_t len);

/* Отправить строку хосту в виде "MSG: <text>\r\n". */
void chat_send(const char *text);

/* Неблокирующая отправка: 1 — ушло, 0 — занято/нет хоста. Не ждём внутри,
 * это нужно потоку звука: залипать в главном цикле нельзя (пропадут половины). */
int chat_send_nb(const uint8_t *data, uint32_t len);

#ifdef __cplusplus
}
#endif

#endif /* UART_CHAT_H */

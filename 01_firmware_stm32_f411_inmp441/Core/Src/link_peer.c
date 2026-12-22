/**
 * @file link_peer.c
 * @brief UART-линк со вторым МК: приём по прерыванию, COBS-кадры.
 */

#include "link_peer.h"
#include "config.h"
#include "main.h"
#include "uart_chat.h"

#include <stdio.h>
#include <string.h>

#if ENABLE_PEER_UART

UART_HandleTypeDef huart_peer;

#define PEER_RING      512U    /* кольцо приёма                       */
#define PEER_MAX_FRAME 192U    /* максимум данных в кадре             */

static uint8_t  peer_ring[PEER_RING];
static volatile uint16_t peer_head, peer_tail;
static uint8_t  peer_rx_byte;   /* куда HAL кладёт принятый байт        */

static uint8_t  peer_frame[PEER_MAX_FRAME];
static uint16_t peer_frame_len;

static peer_stats_t peer_stats;

/* ------------------------------------------------------------------ */
/* пины и прерывание                                                   */
/* ------------------------------------------------------------------ */
void HAL_UART_PeerMspInit(UART_HandleTypeDef *huart)
{
    GPIO_InitTypeDef gpio = {0};

    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_USART2_CLK_ENABLE();

    /* PA2 — TX, PA3 — RX (USART2). Свободны; USART1 оставлен хосту. */
    gpio.Pin = GPIO_PIN_2 | GPIO_PIN_3;
    gpio.Mode = GPIO_MODE_AF_PP;
    gpio.Pull = GPIO_PULLUP;          /* линия не должна висеть в воздухе */
    gpio.Speed = GPIO_SPEED_FREQ_VERY_HIGH;
    gpio.Alternate = GPIO_AF7_USART2;
    HAL_GPIO_Init(GPIOA, &gpio);

    HAL_NVIC_SetPriority(USART2_IRQn, 6, 0);   /* ниже дисплея и USB */
    HAL_NVIC_EnableIRQ(USART2_IRQn);
}

void USART2_IRQHandler(void)
{
    HAL_UART_IRQHandler(&huart_peer);
}

/* Принятый байт передаёт общий HAL_UART_RxCpltCallback (он в uart_chat.c:
 * один callback на все UART — второй определение не соберётся). */
void PEER_OnRxByte(uint8_t b)
{
    uint16_t next = (uint16_t)((peer_head + 1U) % PEER_RING);
    if (next != peer_tail) {           /* при переполнении байт теряем */
        peer_ring[peer_head] = b;
        peer_head = next;
    }
    HAL_UART_Receive_IT(&huart_peer, &peer_rx_byte, 1);
}

/* ------------------------------------------------------------------ */
/* инициализация                                                       */
/* ------------------------------------------------------------------ */
void PEER_Init(void)
{
    huart_peer.Instance = USART2;
    huart_peer.Init.BaudRate = PEER_UART_BAUD;
    huart_peer.Init.WordLength = UART_WORDLENGTH_8B;
    huart_peer.Init.StopBits = UART_STOPBITS_1;
    huart_peer.Init.Parity = UART_PARITY_NONE;
    huart_peer.Init.Mode = UART_MODE_TX_RX;
    huart_peer.Init.HwFlowCtl = UART_HWCONTROL_NONE;
    huart_peer.Init.OverSampling = UART_OVERSAMPLING_16;

    HAL_UART_PeerMspInit(&huart_peer);
    if (HAL_UART_Init(&huart_peer) != HAL_OK) {
        chat_send("[PEER] USART2 не инициализировался");
        return;
    }
    HAL_UART_Receive_IT(&huart_peer, &peer_rx_byte, 1);
}

/* ------------------------------------------------------------------ */
/* COBS                                                                */
/* ------------------------------------------------------------------ */
static uint16_t cobs_encode(const uint8_t *in, uint16_t len, uint8_t *out, uint16_t cap)
{
    uint16_t rpos = 0, wpos = 1, code_pos = 0;
    uint8_t code = 1;

    while (rpos < len) {
        if (in[rpos] == 0) {
            if (code_pos >= cap) return 0;
            out[code_pos] = code;
            code_pos = wpos++;
            code = 1;
            rpos++;
            if (wpos > cap) return 0;
        } else {
            if (wpos >= cap) return 0;
            out[wpos++] = in[rpos++];
            code++;
            if (code == 0xFF) {
                if (code_pos >= cap) return 0;
                out[code_pos] = code;
                code_pos = wpos++;
                code = 1;
                if (wpos > cap) return 0;
            }
        }
    }
    if (code_pos >= cap) return 0;
    out[code_pos] = code;
    return wpos;
}

/* return: длина данных или -1 */
static int cobs_decode(const uint8_t *in, uint16_t len, uint8_t *out, uint16_t cap)
{
    uint16_t rpos = 0, wpos = 0;
    while (rpos < len) {
        uint8_t code = in[rpos++];
        if (code == 0) return -1;
        for (uint8_t i = 1; i < code; i++) {
            if (rpos >= len || wpos >= cap) return -1;
            out[wpos++] = in[rpos++];
        }
        if (code < 0xFF && rpos < len) {
            if (wpos >= cap) return -1;
            out[wpos++] = 0;
        }
    }
    return (int)wpos;
}

/* ------------------------------------------------------------------ */
/* отправка                                                            */
/* ------------------------------------------------------------------ */
int PEER_Send(uint8_t op, const void *payload, uint16_t len)
{
    uint8_t raw[PEER_MAX_FRAME];
    uint8_t enc[PEER_MAX_FRAME + 8];
    uint8_t framed[PEER_MAX_FRAME + 12];

    if ((uint32_t)len + 1U > sizeof(raw)) { peer_stats.tx_errors++; return -1; }
    raw[0] = op;
    if (len && payload) memcpy(&raw[1], payload, len);

    uint16_t n = cobs_encode(raw, (uint16_t)(len + 1U), enc, sizeof(enc));
    if (n == 0) { peer_stats.tx_errors++; return -1; }

    framed[0] = 0x00;
    memcpy(&framed[1], enc, n);
    framed[n + 1U] = 0x00;

    /* Блокирующая отправка: кадры короткие (десятки байт), на 921600
     * это доли миллисекунды. */
    if (HAL_UART_Transmit(&huart_peer, framed, (uint16_t)(n + 2U), 50) != HAL_OK) {
        peer_stats.tx_errors++;
        return -1;
    }
    peer_stats.tx_frames++;
    return 0;
}

/* ------------------------------------------------------------------ */
/* разбор кадра                                                        */
/* ------------------------------------------------------------------ */
static void peer_handle(uint8_t *frame, uint16_t len)
{
    if (len < 1) { peer_stats.rx_errors++; return; }
    uint8_t op = frame[0];
    uint8_t *data = &frame[1];
    uint16_t dlen = (uint16_t)(len - 1U);

    switch (op) {
        case PEER_OP_PING: {
            const char ver[] = "STM32F411 peer ok";
            PEER_Send((uint8_t)(PEER_OP_PING | PEER_OP_ACK_FLAG), ver, sizeof(ver) - 1U);
            break;
        }
        case PEER_OP_TEXT: {
            /* текст от второго МК — в лог хоста */
            if (dlen) {
                char b[96];
                int n = snprintf(b, sizeof(b), "[PEER] %.*s\r\n", (int)(dlen > 80 ? 80 : dlen), (char *)data);
                if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
            }
            break;
        }
        case PEER_OP_CMD: {
            /* команда вида "CMD:..." — выполняем тем же обработчиком */
            if (dlen) {
                char cmd[96];
                uint16_t n = dlen < sizeof(cmd) - 1U ? dlen : (uint16_t)(sizeof(cmd) - 1U);
                memcpy(cmd, data, n);
                cmd[n] = '\0';
                chat_handle_cmd(cmd);
            }
            break;
        }
        case PEER_OP_STATUS: {
            uint8_t st[12];
            st[0] = (uint8_t)(peer_stats.rx_frames & 0xFF);
            st[1] = (uint8_t)(peer_stats.rx_frames >> 8);
            st[2] = (uint8_t)(peer_stats.tx_frames & 0xFF);
            st[3] = (uint8_t)(peer_stats.tx_frames >> 8);
            st[4] = (uint8_t)(peer_stats.rx_errors & 0xFF);
            st[5] = (uint8_t)(peer_stats.tx_errors & 0xFF);
            PEER_Send((uint8_t)(PEER_OP_STATUS | PEER_OP_ACK_FLAG), st, 6);
            break;
        }
        default:
            /* чужой опкод — не ошибка, просто игнорируем */
            break;
    }
}

/* ------------------------------------------------------------------ */
/* приём                                                               */
/* ------------------------------------------------------------------ */
static int peer_rx_byte_pop(uint8_t *b)
{
    if (peer_tail == peer_head) return 0;
    *b = peer_ring[peer_tail];
    peer_tail = (uint16_t)((peer_tail + 1U) % PEER_RING);
    return 1;
}

void PEER_Poll(void)
{
    uint8_t b;
    while (peer_rx_byte_pop(&b)) {
        if (b == 0x00) {
            /* разделитель кадра */
            if (peer_frame_len > 0) {
                uint8_t dec[PEER_MAX_FRAME];
                int n = cobs_decode(peer_frame, peer_frame_len, dec, sizeof(dec));
                if (n > 0) {
                    peer_stats.rx_frames++;
                    peer_handle(dec, (uint16_t)n);
                } else {
                    peer_stats.rx_errors++;
                }
                peer_frame_len = 0;
            }
            continue;
        }
        if (peer_frame_len < sizeof(peer_frame)) {
            peer_frame[peer_frame_len++] = b;
        } else {
            peer_stats.rx_errors++;
            peer_frame_len = 0;    /* кадр слишком длинный — сбрасываем */
        }
    }
}

void PEER_GetStats(peer_stats_t *out)
{
    if (out) *out = peer_stats;
}

#else  /* ENABLE_PEER_UART == 0 */

void PEER_Init(void) { }
int  PEER_Send(uint8_t op, const void *payload, uint16_t len)
{ (void)op; (void)payload; (void)len; return -1; }
void PEER_Poll(void) { }
void PEER_GetStats(peer_stats_t *out) { if (out) memset(out, 0, sizeof(*out)); }

#endif /* ENABLE_PEER_UART */

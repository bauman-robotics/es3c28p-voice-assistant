/**
 * @file fault_log.h
 * @brief Запись причины аппаратного исключения в необнуляемую память.
 *
 * Зачем: прошивка с USB падает через ~1800 итераций главного цикла, и
 * увидеть причину нечем. Пишем CFSR/HFSR/PC в .noinit, перезагружаемся,
 * после чего отчёт читается через CDC.
 */
#ifndef FAULT_LOG_H
#define FAULT_LOG_H

#include <stdint.h>

#define FAULT_MAGIC 0xFA017000U

typedef struct {
    uint32_t magic;
    uint32_t cfsr;      /* Configurable Fault Status */
    uint32_t hfsr;      /* HardFault Status */
    uint32_t mmfar;     /* адрес при MemManage */
    uint32_t bfar;      /* адрес при BusFault */
    uint32_t pc;        /* где упали */
    uint32_t lr;        /* откуда вызвано */
    uint32_t psr;
} fault_rec_t;

/* Записать причину и перезагрузить плату. */
void fault_log_record(uint32_t cfsr, uint32_t hfsr, uint32_t pc, uint32_t lr, uint32_t psr);

/* Получить запись (NULL, если падений не было). */
const fault_rec_t *fault_log_get(void);

/* Очистить запись. */
void fault_log_clear(void);

#endif /* FAULT_LOG_H */

/**
 * @file fault_log.c
 * @brief Причина падения в необнуляемой памяти.
 */

#include "fault_log.h"
#include "main.h"

/* .noinit не обнуляется при старте — значение переживает NVIC_SystemReset */
static volatile fault_rec_t g_fault __attribute__((section(".noinit")));

void fault_log_clear(void)
{
    g_fault.magic = 0;
}

void fault_log_record(uint32_t cfsr, uint32_t hfsr, uint32_t pc, uint32_t lr, uint32_t psr)
{
    g_fault.cfsr  = cfsr;
    g_fault.hfsr  = hfsr;
    g_fault.mmfar = SCB->MMFAR;
    g_fault.bfar  = SCB->BFAR;
    g_fault.pc    = pc;
    g_fault.lr    = lr;
    g_fault.psr   = psr;
    g_fault.magic = FAULT_MAGIC;

    __DSB();
    NVIC_SystemReset();
}

const fault_rec_t *fault_log_get(void)
{
    return (g_fault.magic == FAULT_MAGIC) ? (const fault_rec_t *)&g_fault : NULL;
}

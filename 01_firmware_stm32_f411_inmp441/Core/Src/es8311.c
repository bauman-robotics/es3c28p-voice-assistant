/**
 * @file es8311.c
 * @brief Инициализация ES8311 + NS4150B по I2C1 (PB6/PB7) для варианта ES8311.
 *
 * Регистры взяты из открытого драйвера esp_codec_dev (es8311.c):
 * slave I2S, 16-bit, 16 кГц, MCLK от BCK, ADC+DAC. Тактирование I2S
 * формирует STM32 (I2S3 master), поэтому вывод MC модуля можно не паять.
 */
#include "es8311.h"
#include "config.h"
#include "main.h"
#include "stm32f4xx_hal_i2c.h"
#include "uart_chat.h"

#include <stdio.h>

#if defined(BOARD_VARIANT_ES8311)

#define ES8311_ADDR       (0x18U << 1)
#define ES8311_I2C_TO     100U
#if defined(BOARD_ES8311_32B)
#define ES8311_SDP_WL     0x10U   /* 32-bit serial word */
#else
#define ES8311_SDP_WL     0x0CU   /* 16-bit serial word */
#endif

static I2C_HandleTypeDef hi2c1;
static int s_ready;

static void es8311_i2c_gpio_init(void)
{
    GPIO_InitTypeDef g = {0};
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_I2C1_CLK_ENABLE();

    /* PB6=SCL, PB7=SDA, AF4, open-drain; подтяжки есть на модуле. */
    g.Pin = GPIO_PIN_6 | GPIO_PIN_7;
    g.Mode = GPIO_MODE_AF_OD;
    g.Pull = GPIO_PULLUP;
    g.Speed = GPIO_SPEED_FREQ_HIGH;
    g.Alternate = GPIO_AF4_I2C1;
    HAL_GPIO_Init(GPIOB, &g);

    hi2c1.Instance = I2C1;
    hi2c1.Init.ClockSpeed = 100000;
    hi2c1.Init.DutyCycle = I2C_DUTYCYCLE_2;
    hi2c1.Init.OwnAddress1 = 0;
    hi2c1.Init.AddressingMode = I2C_ADDRESSINGMODE_7BIT;
    hi2c1.Init.DualAddressMode = I2C_DUALADDRESS_DISABLE;
    hi2c1.Init.OwnAddress2 = 0;
    hi2c1.Init.GeneralCallMode = I2C_GENERALCALL_DISABLE;
    hi2c1.Init.NoStretchMode = I2C_NOSTRETCH_DISABLE;
    HAL_I2C_Init(&hi2c1);

    /* SD усилителя NS4150B: PB12, активный высокий. */
    GPIO_InitTypeDef a = {0};
    a.Pin = GPIO_PIN_12;
    a.Mode = GPIO_MODE_OUTPUT_PP;
    a.Pull = GPIO_NOPULL;
    a.Speed = GPIO_SPEED_FREQ_LOW;
    HAL_GPIO_Init(GPIOB, &a);
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_12, GPIO_PIN_RESET);
}

static int wr(uint8_t reg, uint8_t val)
{
    return HAL_I2C_Mem_Write(&hi2c1, ES8311_ADDR, reg, I2C_MEMADD_SIZE_8BIT,
                             &val, 1, ES8311_I2C_TO) == HAL_OK ? 0 : -1;
}

static int rd(uint8_t reg, uint8_t *val)
{
    return HAL_I2C_Mem_Read(&hi2c1, ES8311_ADDR, reg, I2C_MEMADD_SIZE_8BIT,
                            val, 1, ES8311_I2C_TO) == HAL_OK ? 0 : -1;
}

int ES8311_IsReady(void) { return s_ready; }

int ES8311_WriteReg(uint8_t reg, uint8_t val)
{
    if (!s_ready) return -1;
    return wr(reg, val);
}

int ES8311_ReadReg(uint8_t reg, uint8_t *val)
{
    if (!s_ready || !val) return -1;
    return rd(reg, val);
}

static int pga_to_db(int pga)
{
    if (pga < 0) pga = 0;
    if (pga > 10) pga = 10;
    return pga * 3;
}

void ES8311_SetAmp(int on)
{
    /* NS4150B SD: PB12, активный высокий. Держим выключенным, пока
     * реально не выводим звук: иначе 32-битный ES8311/DAC шумит в динамик. */
    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_12, on ? GPIO_PIN_SET : GPIO_PIN_RESET);
}

int ES8311_SetWordLength(int bits)
{
    if (!s_ready) return -1;
    uint8_t wl = (bits == 32) ? 0x10U : 0x0CU;
    /* pre_multi: для 32-bit BCLK вдвое выше, поэтому x4 (0x10), а не x8 (0x18). */
    uint8_t clk = (bits == 32) ? 0x10U : 0x18U;
    return wr(0x02, clk) | wr(0x09, wl) | wr(0x0A, wl);
}

int ES8311_SetPGA(int pga)
{
    uint8_t r;
    if (!s_ready || pga < 0 || pga > 10) return -1;
    if (rd(0x14, &r) != 0) return -1;
    r = (uint8_t)((r & 0xF0U) | (uint8_t)pga);  /* сохранить LINSEL/DMIC */
    return wr(0x14, r);
}

int ES8311_SetAdcScale(int scale)
{
    uint8_t r;
    if (!s_ready || scale < 0 || scale > 7) return -1;
    if (rd(0x16, &r) != 0) return -1;
    r = (uint8_t)((r & 0xF8U) | (uint8_t)scale); /* сохранить ADC_SYNC */
    return wr(0x16, r);
}

void ES8311_ReportRegs(void)
{
    char b[256];
    uint8_t r14 = 0, r16 = 0, r1b = 0, r1c = 0;
    if (!s_ready || rd(0x14, &r14) || rd(0x16, &r16) ||
        rd(0x1B, &r1b) || rd(0x1C, &r1c)) {
        chat_send("ES8311:{\"ready\":0}\r\n");
        return;
    }
    int pga = r14 & 0x0F;
    int adc = r16 & 0x07;
    int n = snprintf(b, sizeof(b),
        "ES8311:{\"ready\":1,\"pga\":%d,\"pga_db\":%d,"
        "\"adc\":%d,\"adc_db\":%d,"
        "\"r14\":\"0x%02X\",\"r16\":\"0x%02X\","
        "\"r1b\":\"0x%02X\",\"r1c\":\"0x%02X\"}\r\n",
        pga, pga_to_db(pga), adc, adc * 6, r14, r16, r1b, r1c);
    if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
}

int ES8311_Init(void)
{
    uint8_t reg = 0;
    int err = 0;

    if (s_ready) return 0;
    es8311_i2c_gpio_init();

    /* Проверяем наличие кодека по регистру CHIP ID (0xFD). */
    if (rd(0xFD, &reg) != 0) {
        chat_send("[ES8311] нет ответа по I2C (PB6/PB7, адрес 0x18)");
        return -1;
    }

    /* es8311_open() из esp_codec_dev */
    err |= wr(0x0D, 0xFA);
    err |= wr(0x44, 0x08);
    err |= wr(0x44, 0x08);
    err |= wr(0x01, 0x30);
    err |= wr(0x02, 0x00);
    err |= wr(0x03, 0x10);
    err |= wr(0x16, 0x24);
    err |= wr(0x04, 0x10);
    err |= wr(0x05, 0x00);
    err |= wr(0x0B, 0x00);
    err |= wr(0x0C, 0x00);
    err |= wr(0x10, 0x1F);
    err |= wr(0x11, 0x7F);
    err |= wr(0x00, 0x80);
    if (err) goto fail;

    /* Slave I2S, MCLK от BCK (use_mclk=false), без инверсии SCLK. */
    err |= rd(0x00, &reg);
    reg &= (uint8_t)~0x40;                 /* slave */
    err |= wr(0x00, reg);
    err |= wr(0x01, 0xBF);                 /* use_mclk=0, slave */
    err |= rd(0x06, &reg);
    reg &= (uint8_t)~0x20;
    err |= wr(0x06, reg);
    err |= wr(0x13, 0x10);
    err |= wr(0x1B, 0x0A);
    err |= wr(0x1C, 0x6A);
    err |= wr(0x44, 0x58);                 /* internal ADCL+DACR reference */

    /* 16 кГц, MCLK=4.096 МГц (коэффициент 4096000/16000), use_mclk=false. */
    err |= wr(0x02, 0x18);                 /* pre_div=1, pre_multi=x8 */
    err |= wr(0x05, 0x00);                 /* adc_div=1, dac_div=1 */
    err |= wr(0x03, 0x10);                 /* fs_mode=0, adc_osr=0x10 */
    err |= wr(0x04, 0x20);                 /* dac_osr=0x20 */
    err |= wr(0x07, 0x00);                 /* lrck_h */
    err |= wr(0x08, 0xFF);                 /* lrck_l */
    err |= rd(0x06, &reg);
    reg = (uint8_t)((reg & 0xE0) | 0x03);  /* bclk_div=4 -> 3 */
    err |= wr(0x06, reg);

    /* 16-битный I2S, обычный формат. */
    err |= wr(0x09, ES8311_SDP_WL);
    err |= wr(0x0A, ES8311_SDP_WL);

    /* es8311_start(): ADC+DAC, power up, снять mute DAC. */
    err |= wr(0x00, 0x80);
    err |= wr(0x01, 0xBF);
    err |= wr(0x09, ES8311_SDP_WL);
    err |= wr(0x0A, ES8311_SDP_WL);
    err |= wr(0x17, 0xBF);
    err |= wr(0x0E, 0x02);
    err |= wr(0x12, 0x00);
#if defined(BOARD_INMP441_INPUT)
    /* Только DAC: гасим аналоговый АЦП (bias/ref), DAC-цепи оставляем. */
    err |= wr(0x12, 0x30);
#endif
    err |= wr(0x14, 0x1A);
    err |= wr(0x0D, 0x01);
    err |= wr(0x15, 0x40);
    err |= wr(0x37, 0x08);
    err |= wr(0x45, 0x00);
    if (err) goto fail;

    err |= rd(0x31, &reg);
    reg &= (uint8_t)~0x60;
    err |= wr(0x31, reg);                  /* unmute DAC */
    /* DAC_VOLUME по умолчанию 0x00 = -95.5 дБ (фактически тишина!). */
    err |= wr(0x32, 0xBF);                 /* 0 дБ */

    /* Вариант 3: baseline HPF + сниженный PGA.
     * 0x1B=0x0A, 0x1C=0x6A — как в начальном варианте;
     * 0x14=0x14 — LINSEL=1, PGA 12 дБ вместо 30 дБ (0x1A). */
    err |= wr(0x1B, 0x0A);
    err |= wr(0x1C, 0x6A);
#if defined(BOARD_ES8311_ADC_MIC)
    /* MIC1P/MIC1N, PGA 12 дБ; 0x44=0x08 — ADC data на DO.
     * ADC_SCALE=0 (0x16=0x20): 24 дБ цифрового усиления ADC
     * вместе с software gain x32 перегружали тракт (клиппинг ~25%). */
    err |= wr(0x14, 0x10);          /* PGA 0 дБ: вместе с gain 0/ADC scale 0 */
    err |= wr(0x44, 0x08);
    err |= wr(0x16, 0x20);
#else
    err |= wr(0x14, 0x14);
    err |= wr(0x44, 0x58);
#endif
    if (err) goto fail;

    HAL_GPIO_WritePin(GPIOB, GPIO_PIN_12, GPIO_PIN_RESET); /* NS4150B выключен по умолчанию */
    s_ready = 1;
#if defined(BOARD_INMP441_INPUT)
    chat_send("[ES8311] готов: I2C 0x18, I2S 16-bit, только DAC, NS4150B SD=PB12; микрофон INMP441 на PB4");
#else
    chat_send("[ES8311] готов: I2C 0x18, I2S 16k/16bit, ADC+DAC, NS4150B SD=PB12");
#endif
    return 0;

fail:
    chat_send("[ES8311] ошибка I2C-инициализации");
    return -1;
}

#else
int ES8311_IsReady(void) { return 0; }
int ES8311_Init(void) { return 0; }
int ES8311_WriteReg(uint8_t reg, uint8_t val) { (void)reg; (void)val; return -1; }
int ES8311_ReadReg(uint8_t reg, uint8_t *val) { (void)reg; (void)val; return -1; }
int ES8311_SetPGA(int pga) { (void)pga; return -1; }
int ES8311_SetAdcScale(int scale) { (void)scale; return -1; }
void ES8311_ReportRegs(void) { chat_send("ES8311:{\"ready\":0}\r\n"); }
#endif

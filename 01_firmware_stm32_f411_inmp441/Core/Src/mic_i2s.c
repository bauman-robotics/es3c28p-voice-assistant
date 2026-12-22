/**
 * @file mic_i2s.c
 * @brief Приём с I2S-микрофона INMP441: основной блок I2S3 (PB3=BCLK,
 *        PA15=WS, PB5=SD) + циклический DMA, уровень и поток на ПК.
 */

#include "mic_i2s.h"
#include "config.h"
#include "main.h"
#include "stm32f4xx_hal_i2s.h"
#include "stm32f4xx_hal_i2s_ex.h"
#include "uart_chat.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

#if defined(BOARD_VARIANT_ES8311)
#include "es8311.h"
#endif

#if ENABLE_I2S_MIC

I2S_HandleTypeDef hi2s3;                 /* I2S поверх SPI3 (см. HAL)          */
static DMA_HandleTypeDef hdma_i2s_tx;
static DMA_HandleTypeDef hdma_i2s_rx;
#if defined(BOARD_ES8311_32B)
static uint32_t mic_tx[512];             /* 32-битный TX для DAC ES8311       */
#else
static uint16_t mic_tx[512];             /* «тишина» для TX-половины           */
#endif
static int mic_bits32;      /* 1 = 32-bit слот, 0 = 16-bit (combined switch) */
#if defined(BOARD_ES8311_32B)
static inline void mic_tx_put(unsigned i, int16_t v)
{
    if (mic_bits32)
        ((uint32_t *)mic_tx)[i] = ((uint32_t)(int32_t)v) << 16;
    else
        ((uint16_t *)mic_tx)[i] = (uint16_t)v;
}
#else
static inline void mic_tx_put(unsigned i, int16_t v)
{
    mic_tx[i] = (uint16_t)v;
}
#endif
static int mic_use_half;
static int mic_raw_all;    /* micraw отдаёт все куски, включая нули */
static int mic_gain_shift = 0;   /* цифровое усиление: 0..6 (x1..x64), как GAIN_SHIFT у BPI */
static uint16_t last_hi;   /* старшая половина текущего слота */   /* 0 — старшая половина 32-битного слота, 1 — младшая */
/* Блокирующий приём и опрос DR используют одну и ту же память: для
 * ES8311+INMP DMA-варианта это экономит 1 КБ SRAM (BSS почти впритык). */
static union {
    uint16_t rx16[512];
    uint32_t rx32[256];
} mic_rx_u;
#define mic_rx  mic_rx_u.rx16
#define mic_rx32 mic_rx_u.rx32
#if defined(BOARD_EXT_IRQ_RX)
/* Сырое кольцо всех 16-битных слов I2S3ext (4 слова на стереокадр).
 * Используем память mic_dma (2 КБ), DMA RX в этом варианте не работает.
 * Разбор кадра — в MIC_RunStep, не в прерывании. */
#define MIC_IRQ_RING_WORDS (MIC_DMA_WORDS * 2U)
#define mic_irq_ring ((volatile uint16_t *)mic_dma)
static volatile uint16_t mic_irq_head;
static volatile uint16_t mic_irq_tail;
#endif
/* Циклический приёмный буфер. Одно слово DMA = одна 16-битная половина
 * слота I2S (HAL настроен на 16-битный регистр данных, старшая половина
 * слова нулевая). Кадр = 4 слова: [L_msb][L_lsb][R_msb=0][R_lsb=0].
 * 512 слов = 128 кадров ≈ 7.6 мс при WS 16.74 кГц. */
#if defined(BOARD_EXT_IRQ_RX)
/* IRQ-вариант использует mic_dma как сырое кольцо 16-битных слов;
 * 256 слов DMA = 512 слов кольца ≈ 7.6 мс — SRAM впритык. */
#define MIC_DMA_WORDS 256U
#else
#define MIC_DMA_WORDS 512U
#endif
/* Контрольные слова — часть того же массива, сразу за рабочим буфером:
 * отдельной переменной доверять нельзя, линковщик вправе положить её перед
 * буфером (так и было), и переполнение осталось бы незамеченным.
 * Приёмный DMA один раз уже выходил за границу и тихо затирал переменные
 * (см. MIC_ClockOnly) — теперь это видно в CMD:micseq. */
#define MIC_GUARD_WORDS 4U
static uint32_t mic_dma[MIC_DMA_WORDS + MIC_GUARD_WORDS];
#define MIC_GUARD(i) (mic_dma[MIC_DMA_WORDS + (i)])
static uint8_t  mic_phase;        /* фаза кадра в буфере: 0..3 слова */
static int mic_ready;

/* Готовность половин буфера ставится ТОЛЬКО флагом из прерывания:
 * копирование буфера в ISR уже роняло плату (8 МБ/с в прерывании). */
static volatile uint8_t  mic_half_ready;  /* 0 — нет, 1 — первая, 2 — вторая */
static volatile uint32_t mic_ht_cnt;      /* прерываний Half Transfer */
static volatile uint32_t mic_tc_cnt;      /* прерываний Transfer Complete */
static uint8_t  mic_last_half;            /* какую половину забрали прошлый раз */
static uint32_t mic_overrun_cnt;          /* половины, перезаписанные до отправки */
static uint32_t mic_frames_sent;          /* сколько половин ушло на ПК */
static uint32_t mic_drop_cnt;             /* половины, не ушедшие (CDC занят) */
static int mic_stream_on;                 /* отдавать ли поток на хост */

#if defined(BOARD_VARIANT_ES8311)
/* Кольцо последних отсчётов ES8311 для экрана визуализации:
 * I2S3ext читается опросом, поэтому waveform нельзя брать из DMA. */
#define MIC_WAVE_RING 512U
static int16_t  mic_wave_ring[MIC_WAVE_RING];
static uint16_t mic_wave_head;
static uint16_t mic_wave_count;

static void mic_wave_push(const int16_t *x, uint16_t n)
{
    for (uint16_t i = 0; i < n; i++) {
        mic_wave_ring[mic_wave_head] = x[i];
        mic_wave_head = (uint16_t)((mic_wave_head + 1U) % MIC_WAVE_RING);
        if (mic_wave_count < MIC_WAVE_RING) mic_wave_count++;
    }
}
#endif

/* Извлечение отсчётов фиксированным шагом 4 слова (фаза определяется один раз
 * и держится до перезапуска). Эвристика «первое ненулевое после нуля» давала
 * сдвиг на полслова всякий раз, когда сам отсчёт оказывался равен нулю. */
static uint8_t  mic_detect_phase(const uint32_t *buf, uint16_t words);
static uint16_t mic_extract(const uint32_t *buf, uint16_t words, int16_t *out, uint16_t n);
/* Чтение DR приёмника опросом (определение ниже). */
static uint16_t mic_poll_fill(void);
static int16_t  mic_apply_gain(int16_t v);
#if defined(BOARD_VARIANT_ES8311)
static void mic_tone_fill_half(unsigned half);
#endif
/* Метки этапов инициализации: если плата зависла, отладчик покажет, на каком */
volatile uint32_t mic_stage;
volatile uint32_t mic_err;      /* код возврата HAL_I2S_Init */
volatile uint32_t mic_hwerr;    /* hi2s3.ErrorCode */

/* ---------- MSP: тактирование, пины, без DMA (блокирующий режим) ---------- */
void HAL_I2S_MspInit(I2S_HandleTypeDef *hi2s)
{
    if (hi2s->Instance != SPI3) return;

    GPIO_InitTypeDef gpio = {0};
    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_SPI3_CLK_ENABLE();

    /* PB3 — I2S3_CK, PA15 — I2S3_WS (оба AF6, выходы) */
    gpio.Pin = GPIO_PIN_3;
    gpio.Mode = GPIO_MODE_AF_PP;
    gpio.Pull = GPIO_NOPULL;
    gpio.Speed = GPIO_SPEED_FREQ_VERY_HIGH;
    gpio.Alternate = GPIO_AF6_SPI3;
    HAL_GPIO_Init(GPIOB, &gpio);

    gpio.Pin = GPIO_PIN_15;
    HAL_GPIO_Init(GPIOA, &gpio);

    /* DMA: SPI3_TX = DMA1 Stream5 Ch0, SPI3_RX (в т.ч. ext) = DMA1 Stream0 Ch0.
     * DMA1 у нас свободен — дисплей использует DMA2 Stream3. Оба потока
     * в циклическом режиме: такт идёт непрерывно без участия CPU. */
    __HAL_RCC_DMA1_CLK_ENABLE();

    hdma_i2s_tx.Instance = DMA1_Stream5;
    hdma_i2s_tx.Init.Channel = DMA_CHANNEL_0;
    hdma_i2s_tx.Init.Direction = DMA_MEMORY_TO_PERIPH;
    hdma_i2s_tx.Init.PeriphInc = DMA_PINC_DISABLE;
    hdma_i2s_tx.Init.MemInc = DMA_MINC_ENABLE;
#if defined(BOARD_ES8311_32B)
    hdma_i2s_tx.Init.PeriphDataAlignment = DMA_PDATAALIGN_WORD;
    hdma_i2s_tx.Init.MemDataAlignment = DMA_MDATAALIGN_WORD;
#else
    hdma_i2s_tx.Init.PeriphDataAlignment = DMA_PDATAALIGN_HALFWORD;
    hdma_i2s_tx.Init.MemDataAlignment = DMA_MDATAALIGN_HALFWORD;
#endif
    hdma_i2s_tx.Init.Mode = DMA_CIRCULAR;
    hdma_i2s_tx.Init.Priority = DMA_PRIORITY_MEDIUM;
    hdma_i2s_tx.Init.FIFOMode = DMA_FIFOMODE_DISABLE;
    HAL_DMA_Init(&hdma_i2s_tx);

#if defined(BOARD_EXT_DMA_RX)
    /* RM0383 Table 27: I2S3_EXT_RX = DMA1 Stream0 Channel3 или
     * Stream2 Channel2. Раньше здесь был Channel0 (SPI3_RX), поэтому
     * ext-DMA никогда не стартовал: HT/TC оставались нулевыми. */
    hdma_i2s_rx.Instance = DMA1_Stream0;
    hdma_i2s_rx.Init.Channel = DMA_CHANNEL_3;
#else
    hdma_i2s_rx.Instance = DMA1_Stream2;
    hdma_i2s_rx.Init.Channel = DMA_CHANNEL_0;
#endif
    hdma_i2s_rx.Init.Direction = DMA_PERIPH_TO_MEMORY;
    hdma_i2s_rx.Init.PeriphInc = DMA_PINC_DISABLE;
    hdma_i2s_rx.Init.MemInc = DMA_MINC_ENABLE;
    /* Формат слота 32 бита — значит и передача словами, иначе в буфер
     * попадают обрывки слов (0xFFFF8000) вместо отсчётов. */
    hdma_i2s_rx.Init.PeriphDataAlignment = DMA_PDATAALIGN_WORD;
    hdma_i2s_rx.Init.MemDataAlignment = DMA_MDATAALIGN_WORD;
    hdma_i2s_rx.Init.Mode = DMA_CIRCULAR;
    hdma_i2s_rx.Init.Priority = DMA_PRIORITY_HIGH;
    hdma_i2s_rx.Init.FIFOMode = DMA_FIFOMODE_DISABLE;
    HAL_DMA_Init(&hdma_i2s_rx);

    HAL_NVIC_SetPriority(DMA1_Stream5_IRQn, 6, 0);   /* ниже дисплея и UART */
    HAL_NVIC_EnableIRQ(DMA1_Stream5_IRQn);
#if defined(BOARD_EXT_DMA_RX)
    HAL_NVIC_SetPriority(DMA1_Stream0_IRQn, 6, 0);
    HAL_NVIC_EnableIRQ(DMA1_Stream0_IRQn);
#else
    HAL_NVIC_SetPriority(DMA1_Stream2_IRQn, 6, 0);
    HAL_NVIC_EnableIRQ(DMA1_Stream2_IRQn);
#endif

#if MIC_USE_SD_PB5
    /* PB5 — I2S3_SD (AF6): вход микрофона у основного блока I2S3.
     * У основного блока приёмный DMA работает штатно — в отличие от I2S3ext. */
    gpio.Pin = GPIO_PIN_5;
    gpio.Mode = GPIO_MODE_AF_PP;
    gpio.Pull = GPIO_PULLDOWN;
    gpio.Alternate = GPIO_AF6_SPI3;
    HAL_GPIO_Init(GPIOB, &gpio);
#else
    /* PB4 — I2S3ext_SD: вход от микрофона.
     * ВНИМАНИЕ: по таблице alternate function у PB4 это AF7, а не AF6!
     *   AF6 = SPI3_MISO, AF7 = I2S3ext_SD.
     * С AF6 линия видна осциллографом, но приёмник I2S её не видит — DR пуст.
     * Подтяжка вниз, чтобы при отключённом микрофоне читались нули, а не шум. */
    gpio.Pin = GPIO_PIN_4;
    gpio.Mode = GPIO_MODE_AF_PP;
    gpio.Pull = GPIO_PULLDOWN;
    gpio.Alternate = GPIO_AF7_SPI3;
    HAL_GPIO_Init(GPIOB, &gpio);
#if defined(BOARD_VARIANT_ES8311)
    /* PB5 — I2S3_SD: выход к DAC ES8311 (DI). */
    gpio.Pin = GPIO_PIN_5;
    gpio.Mode = GPIO_MODE_AF_PP;
    gpio.Pull = GPIO_NOPULL;
    gpio.Alternate = GPIO_AF6_SPI3;
    HAL_GPIO_Init(GPIOB, &gpio);
#endif
#endif
}

void HAL_I2S_MspDeInit(I2S_HandleTypeDef *hi2s)
{
    if (hi2s->Instance != SPI3) return;
    __HAL_RCC_SPI3_CLK_DISABLE();
    HAL_GPIO_DeInit(GPIOB, GPIO_PIN_3 | GPIO_PIN_4);
    HAL_GPIO_DeInit(GPIOA, GPIO_PIN_15);
}

/* ---------- PLLI2S: 25 МГц / M=25 × N=192 = 192 МГц, /R=5 = 38.4 МГц ----------
 * 38.4 МГц даёт ровно 16 кГц (2*I2SDIV+ODD = 75) и ровно 48 кГц (=25). */
static void mic_pll_init(void)
{
    RCC_PeriphCLKInitTypeDef pclk = {0};
    pclk.PeriphClockSelection = RCC_PERIPHCLK_I2S;
    pclk.PLLI2S.PLLI2SN = 192;
    pclk.PLLI2S.PLLI2SR = 5;
    if (HAL_RCCEx_PeriphCLKConfig(&pclk) != HAL_OK) {
        chat_send("[MIC] PLLI2S не настроился");
        return;
    }
    __HAL_RCC_I2S_CONFIG(RCC_I2SCLKSOURCE_PLLI2S);
}

/* Переинициализация с другими параметрами — для экспериментов:
 * edge: 0 = CPOL_LOW, 1 = CPOL_HIGH; bits: 16 или 24. */
void MIC_Reinit(int edge, int bits)
{
    mic_ready = 0;
    HAL_I2S_DeInit(&hi2s3);
    hi2s3.Init.CPOL = edge ? I2S_CPOL_HIGH : I2S_CPOL_LOW;
    if (bits == 32) hi2s3.Init.DataFormat = I2S_DATAFORMAT_32B;
    else if (bits == 24) hi2s3.Init.DataFormat = I2S_DATAFORMAT_24B;
    else hi2s3.Init.DataFormat = I2S_DATAFORMAT_16B;
    MIC_Init();
}

static void mic_led(int on);   /* определена ниже */

void MIC_Init(void)
{
    if (mic_ready) return;

    mic_stage = 1;   /* PLLI2S */
    mic_pll_init();

    mic_stage = 2;   /* HAL_I2S_Init */
    hi2s3.Instance = SPI3;
#if MIC_USE_SD_PB5
    hi2s3.Init.Mode = I2S_MODE_MASTER_RX;   /* микрофон: мастер-приём */
#else
    hi2s3.Init.Mode = I2S_MODE_MASTER_TX;   /* полный дуплекс через ext */
    mic_bits32 = 1;
#endif
    hi2s3.Init.Standard = I2S_STANDARD_PHILLIPS;
#if defined(BOARD_ES8311_32B)
    hi2s3.Init.DataFormat = mic_bits32 ? I2S_DATAFORMAT_32B : I2S_DATAFORMAT_16B;
#elif defined(BOARD_VARIANT_ES8311)
    /* ES8311 в этом варианте настроен на 16-битный слот. */
    hi2s3.Init.DataFormat = I2S_DATAFORMAT_16B;
#else
    /* 32-битный слот: INMP441 отдаёт 24 бита именно в такое окно.
     * В буфере DMA — одно слово на слот, кадр = два слова. */
    hi2s3.Init.DataFormat = I2S_DATAFORMAT_32B;
#endif
    hi2s3.Init.MCLKOutput = I2S_MCLKOUTPUT_DISABLE;
    /* HAL для I2S3 на F411 не умеет считать частоту: HAL_RCCEx_GetPeriphCLKFreq
     * возвращает 0, и инициализация падает с HAL_I2S_ERROR_PRESCALER.
     * Поэтому просим «по умолчанию» (HAL не трогает делитель), а I2SPR пишем сами. */
    hi2s3.Init.AudioFreq = I2S_AUDIOFREQ_DEFAULT;
    hi2s3.Init.CPOL = I2S_CPOL_LOW;
    hi2s3.Init.ClockSource = I2S_CLOCK_PLL;
    /* Вход микрофона висит на I2S3ext — он включается только в full-duplex */
#if MIC_USE_SD_PB5
    hi2s3.Init.FullDuplexMode = I2S_FULLDUPLEXMODE_DISABLE;
#else
    hi2s3.Init.FullDuplexMode = I2S_FULLDUPLEXMODE_ENABLE;
#endif

    mic_stage = 20;  /* внутри HAL_I2S_Init */
    /* DMA-хэндлы нужны уже во время HAL_I2S_Init (и в HAL_I2S_DeInit). */
    hi2s3.hdmatx = &hdma_i2s_tx;
    hi2s3.hdmarx = &hdma_i2s_rx;
    HAL_StatusTypeDef st = HAL_I2S_Init(&hi2s3);
    mic_err = (uint32_t)st;
    mic_hwerr = hi2s3.ErrorCode;
    if (st != HAL_OK) {
        chat_send("[MIC] I2S не инициализировался");
        return;
    }
    /* HAL этой версии НЕ выставляет Parent у DMA-хэндлов, а колбэки
     * I2S_DMARxHalfCplt/I2S_DMARxCplt достают из него указатель на hi2s.
     * Без этого HAL_I2S_RxHalfCpltCallback получал NULL, наш обработчик
     * сравнивал (NULL)->Instance со SPI3 и молча выходил: счётчики HT/TC
     * стояли на нуле, хотя прерывания приходили (измерено: DMA1->LISR
     * держал HTIF2|TCIF2, а NVIC ISPR — бит 13). */
    hdma_i2s_rx.Parent = &hi2s3;
    hdma_i2s_tx.Parent = &hi2s3;
    mic_stage = 3;   /* готов */
    /* I2SxCLK = PLLI2S VCO / R = 192 МГц / 5 = 38.4 МГц.
     * 16 кГц при 16-битном слоте (кадр 32 бита):
     *   fs = I2SxCLK / (32 × (2·I2SDIV + ODD))
     *   16000 = 38.4e6 / (32 × 75)  →  2·I2SDIV + ODD = 75  →  I2SDIV=37, ODD=1 */
    __HAL_I2S_DISABLE(&hi2s3);
    /* Подобрано замером на этой плате: реальная частота ядра I2S оказалась
     * 15 МГц (а не 38.4, как по расчёту PLLI2S), поэтому для BCLK≈500 кГц
     * нужен делитель 15. Формула: BCLK = I2SxCLK / (2*I2SDIV + ODD). */
    /* Делитель зависит от длины кадра:
     *   16-битный слот (кадр 32 бита): BCLK = 500 кГц → fs ≈ 15.6 кГц, DIV=15
     *   32-битный слот (кадр 64 бита): BCLK надо 1.024 МГц → DIV=7 (≈1.07 МГц)
     * INMP441 отдаёт данные в 32-битном слоте, поэтому по умолчанию ставим его. */
#if defined(BOARD_ES8311_32B)
    SPI3->I2SPR = mic_bits32 ? 7U : 14U;
#elif defined(BOARD_VARIANT_ES8311)
    /* 16-кГц 16-битный слот; при измеренной частоте ядра ~15 МГц DIV=14. */
    SPI3->I2SPR = 14U;
#else
    SPI3->I2SPR = (hi2s3.Init.DataFormat == I2S_DATAFORMAT_16B) ? 15U : 7U;
#endif
    /* Такт при загрузке НЕ включаем: микрофон включается только вместе
     * с режимом (визуализация/ассистент) — командой CMD:micrun. */
    __HAL_I2S_DISABLE(&hi2s3);
    mic_led(0);

    memset(mic_tx, 0, sizeof(mic_tx));
    mic_ready = 1;
#if defined(BOARD_VARIANT_ES8311)
#if defined(BOARD_NO_ES8311)
    /* Изолированный тест: ES8311 не инициализируется вообще. */
    chat_send("[MIC] тест: INMP441 на PB4, ES8311 не инициализируется");
#else
    if (ES8311_Init() != 0) {
        chat_send("[MIC] ES8311 не инициализировался");
    } else {
#if defined(BOARD_INMP441_INPUT)
        chat_send("[MIC] ES8311 DAC + INMP441 готов: PB3=BCLK, PA15=WS,"
                  " PB4=INMP441 SD, PB5=ES8311 DI, PB12=SD усилителя");
#else
        chat_send("[MIC] I2S3+ES8311 готов: PB3=BCLK, PA15=WS, PB4=DO,"
                  " PB5=DI, PB12=SD усилителя; включение: CMD:micrun");
#endif
    }
#endif
#else
    chat_send("[MIC] I2S3 готов: PB3=BCLK, PA15=WS, PB5=вход (такт выключен,"
              " включение: CMD:micrun)");
#endif
}

int MIC_Capture(uint16_t *buf, uint16_t n)
{
    if (!mic_ready) return -1;
    if (n > sizeof(mic_rx) / sizeof(mic_rx[0])) n = sizeof(mic_rx) / sizeof(mic_rx[0]);
    if (n > sizeof(mic_tx) / sizeof(mic_tx[0])) n = sizeof(mic_tx) / sizeof(mic_tx[0]);

    /* Блокирующий обмен: TX шлёт нули, RX принимает от микрофона.
     * 16 кГц × 2 канала × 16 бит = 64 кбит/с, 512 сэмплов ≈ 16 мс. */
    if (HAL_I2SEx_TransmitReceive(&hi2s3, (uint16_t *)mic_tx, mic_rx, n, 200) != HAL_OK)
        return -2;

    memcpy(buf, mic_rx, (size_t)n * sizeof(uint16_t));
    return 0;
}


/* ---------- опрос DR приёмного блока ----------
 * Приёмный DMA на I2S3ext запросов не получает (RXNE есть, NDTR стоит),
 * поэтому читаем DR вручную. 32-битный доступ: сэмпл приходит целиком. */
static uint16_t mic_poll_fill(void)
{
    SPI_TypeDef *ext = I2SxEXT(SPI3);
    uint16_t n = sizeof(mic_rx32) / sizeof(mic_rx32[0]);
    uint16_t got = 0;
    uint32_t guard = 0;
    CLEAR_BIT(ext->CR2, SPI_CR2_RXDMAEN);
    while (got < n && guard < 2000000U) {
        guard++;
        if (ext->SR & SPI_SR_RXNE) mic_rx32[got++] = ext->DR;
    }
    return got;
}


/* ---------- извлечение отсчётов из циклического буфера ----------
 * Структура проверена дампом CMD:micdma и логическим анализатором:
 *   слово DMA = 16-битная половина слота (старшая половина слова нулевая);
 *   кадр = 4 слова: [L_msb] [L_lsb] [R_msb=0] [R_lsb=0];
 *   микрофон ведёт левый канал (L/R на GND), сигнал — в L_msb.
 * Отсчёт = младшие 16 бит слова L_msb. */

/* Фаза кадра: ищем p, при котором на p+4k лежат данные, а на p+2, p+3 — нули
 * (правый канал). Возвращает лучшую фазу; при полной тишине — 0xFF (нет данных). */
static uint8_t mic_detect_phase(const uint32_t *buf, uint16_t words)
{
    uint8_t best = 0xFF;
    uint16_t best_score = 0;
    for (uint8_t p = 0; p < 4; p++) {
        uint16_t score = 0;
        for (uint16_t i = p; (uint16_t)(i + 3) < words; i += 4) {
            int16_t a = (int16_t)(buf[i] & 0xFFFFU);
            int16_t b = (int16_t)(buf[i + 2] & 0xFFFFU);
            int16_t c = (int16_t)(buf[i + 3] & 0xFFFFU);
            if (b == 0 && c == 0) score += (a != 0) ? 2 : 1;
        }
        if (score > best_score) { best_score = score; best = p; }
    }
    return best;
}

/* ---------- ФВЧ 120 Гц (второй порядок, Баттерворт) ----------
 * Сначала стоял однополюсный ФВЧ 13 Гц, но измерения показали, что в записи
 * 44 % энергии лежит НИЖЕ 100 Гц (дрейф смещения микрофона) — на слух это
 * «шум/рокот», поверх которого тон едва слышен. Для речи стандартный срез
 * 100–150 Гц, поэтому ставим биквад 120 Гц: ниже среза −12 дБ/окт, а тон
 * 613 Гц проходит с потерей 0.2 дБ.
 * Коэффициенты посчитаны для fs = 16 740 Гц, fc = 120 Гц, Q = 0.7071. */
#define MIC_HP_B0  0.96864f
#define MIC_HP_B1  (-1.93632f)
#define MIC_HP_B2  0.96864f
#define MIC_HP_A1  (-1.93632f)
#define MIC_HP_A2  0.93826f
static float mic_hp_x1, mic_hp_x2, mic_hp_y1, mic_hp_y2;

static void mic_hp_reset(void)
{
    mic_hp_x1 = mic_hp_x2 = mic_hp_y1 = mic_hp_y2 = 0.0f;
}

static int16_t mic_dc_block(int16_t x)
{
    float y = MIC_HP_B0 * (float)x + MIC_HP_B1 * mic_hp_x1 + MIC_HP_B2 * mic_hp_x2
            - MIC_HP_A1 * mic_hp_y1 - MIC_HP_A2 * mic_hp_y2;
    mic_hp_x2 = mic_hp_x1; mic_hp_x1 = (float)x;
    mic_hp_y2 = mic_hp_y1; mic_hp_y1 = y;
    if (y > 32767.0f) y = 32767.0f;
    else if (y < -32768.0f) y = -32768.0f;
    return (int16_t)y;
}

/* ---------- Подавление сетевой наводки гребёнкой ----------
 * y[n] = x[n] - x[n-D] при D = fs/f_гула даёт нули на всех кратных частотах.
 * Проверено на плате: 100 Гц 1341.6 -> 19.6 (-36.7 дБ). ВАЖНО: вырезает и
 * кратные 100 Гц полезные частоты (в т.ч. 500 Гц), поэтому по умолчанию
 * ВЫКЛЮЧЕНА (MIC_COMB_DEFAULT 0) и включается CMD:miccomb 1. */
#define MIC_COMB_MAX_D 384U   /* хватает и на 50 Гц (D=334) */
static int16_t  mic_comb_buf[MIC_COMB_MAX_D];
static uint16_t mic_comb_d;            /* задержка в отсчётах */
static uint16_t mic_comb_pos;
static int      mic_comb_on = (MIC_HUM_HZ > 0) && (MIC_COMB_DEFAULT);
/* Контрольные слова пишет только micrun: до первого запуска они нулевые,
 * и сравнивать их нельзя — иначе micseq врёт «переполнение ДА». */
static int      mic_guard_armed;

static int16_t mic_comb(int16_t x)
{
    if (!mic_comb_on || mic_comb_d == 0) return x;
    int16_t old = mic_comb_buf[mic_comb_pos];
    mic_comb_buf[mic_comb_pos] = x;
    if (++mic_comb_pos >= mic_comb_d) mic_comb_pos = 0;
    int32_t y = (int32_t)x - (int32_t)old;
    if (y > 32767) y = 32767;
    else if (y < -32768) y = -32768;
    return (int16_t)y;
}

/* Берём по одному отсчёту на кадр с шагом 4 слова, начиная с фазы mic_phase.
 * Фаза уточняется на каждом вызове: 4×128 сравнений — дешево. */
static uint16_t mic_extract(const uint32_t *buf, uint16_t words, int16_t *out, uint16_t n)
{
    uint8_t p = mic_detect_phase(buf, words);
    if (p != 0xFF) mic_phase = p;

    uint16_t got = 0;
    /* Отсчёт INMP441 лежит в СТАРШИХ битах 32-битного слота: референсный
     * проект для того же микрофона делает (word32 >> 8) — 24 бита, усиление,
     * затем >> 8 — то есть берёт именно старшие 16 бит. Слово DMA у нас и есть
     * старшая половина слота (16 бит), поэтому отсчёт — младшие 16 бит слова.
     * Биты 0..3 кадра выглядят константой 0111 только потому, что у микрофона
     * большое постоянное смещение (сигнал занимает ~12 верхних бит). */
    /* Нужно только слово данных (i), поэтому граница — words, а не words-1:
     * иначе при фазе 2..3 терялся последний отсчёт половины (63 вместо 64). */
    for (uint16_t i = mic_phase; i < words && got < n; i += 4) {
        /* Без фильтров: отдаём отсчёт как есть. ФВЧ и гребёнка оставлены в
         * коде, но из тракта убраны — по замерам они пока не помогают
         * (у ФВЧ были неверно округлённые коэффициенты), а без них видно
         * честный сигнал микрофона. */
        int16_t v = (int16_t)(buf[i] & 0xFFFFU);
        out[got++] = mic_apply_gain(v);
    }
    return got;
}

/* То же для сырого кольца 16-битных слов I2S3ext (IRQ-вариант):
 * кадр = [L_MSB][L_LSB][R_MSB=0][R_LSB=0], отсчёт — L_MSB. */
static uint8_t mic_detect_phase16(const uint16_t *buf, uint16_t words)
{
    uint8_t best = 0xFF;
    uint16_t best_score = 0;
    for (uint8_t p = 0; p < 4; p++) {
        uint16_t score = 0;
        for (uint16_t i = p; (uint16_t)(i + 3U) < words; i += 4U) {
            int16_t a = (int16_t)buf[i];
            int16_t b = (int16_t)buf[i + 2U];
            int16_t c = (int16_t)buf[i + 3U];
            if (b == 0 && c == 0) score += (a != 0) ? 2 : 1;
        }
        if (score > best_score) { best_score = score; best = p; }
    }
    return best;
}

static uint16_t mic_extract16(const uint16_t *buf, uint16_t words,
                              int16_t *out, uint16_t n)
{
    uint8_t p = mic_detect_phase16(buf, words);
    if (p != 0xFF) mic_phase = p;
    uint16_t got = 0;
    for (uint16_t i = mic_phase; (uint16_t)(i + 3U) < words && got < n; i += 4U) {
        int16_t v = (int16_t)buf[i];
        out[got++] = mic_apply_gain(v);
    }
    return got;
}

static uint16_t mic_poll_left(int16_t *out, uint16_t n)
{
#if defined(BOARD_ES8311_32B)
    /* 32-битный слот I2S3ext: кадр = [L_MSB][L_LSB][R_MSB][R_LSB] 16-битных
     * слов. CHSIDE на ext в этом режиме ненадёжен; ищем фазу по нулевому
     * правому каналу (INMP441 L/R=GND), как в DMA-варианте INMP441. */
    SPI_TypeDef *ext = I2SxEXT(SPI3);
    CLEAR_BIT(ext->CR2, SPI_CR2_RXDMAEN);
    uint16_t want_words = (uint16_t)(n * 4U);
    uint16_t got_words = 0;
    uint32_t guard = 0;
    uint16_t *ew = (uint16_t *)mic_rx32;   /* 512 слов, используем 256 */
    if (want_words > 512U) want_words = 512U;
    while (got_words < want_words && guard < 4000000U) {
        guard++;
        if (ext->SR & SPI_SR_RXNE) ew[got_words++] = (uint16_t)ext->DR;
    }
    if (got_words < 4U) return 0;
    uint8_t best = 0;
    uint16_t best_score = 0;
    for (uint8_t p = 0; p < 4; p++) {
        uint16_t score = 0;
        for (uint16_t i = p; (uint16_t)(i + 3U) < got_words; i += 4U) {
            int16_t a = (int16_t)ew[i];
            int16_t b = (int16_t)ew[i + 2U];
            int16_t c = (int16_t)ew[i + 3U];
            if (b == 0 && c == 0) score += (a != 0) ? 2 : 1;
        }
        if (score > best_score) { best_score = score; best = p; }
    }
    uint16_t got = 0;
    for (uint16_t i = best; (uint16_t)(i + 3U) < got_words && got < n; i += 4U) {
        out[got++] = mic_apply_gain((int16_t)ew[i]);
    }
    return got;
#elif defined(BOARD_VARIANT_ES8311)
    /* Вход ES8311 — I2S3ext (PB4). DMA расширенного блока не работает,
     * поэтому читаем DR опросом; берём левый слот по SR.CHSIDE. */
    SPI_TypeDef *ext = I2SxEXT(SPI3);
    CLEAR_BIT(ext->CR2, SPI_CR2_RXDMAEN);
    uint16_t got = 0;
    uint32_t guard = 0;
    while (got < n && guard < 4000000U) {
        guard++;
        if (ext->SR & SPI_SR_RXNE) {
            int left = ((ext->SR & SPI_SR_CHSIDE) == 0);
            int16_t v = (int16_t)(ext->DR & 0xFFFFU);
            if (left) out[got++] = mic_apply_gain(v);
        }
    }
    return got;
#elif MIC_USE_SD_PB5
    /* Данные уже лежат в циклическом DMA-буфере — ничего не теряется.
     * Просто снимаем копию и применяем усиление. */
    return mic_extract(mic_dma, MIC_DMA_WORDS, out, n);
#else
    SPI_TypeDef *ext = I2SxEXT(SPI3);
    uint16_t got = 0;
    uint32_t guard = 0;
    CLEAR_BIT(ext->CR2, SPI_CR2_RXDMAEN);

    /* Кадр приходит как [0][значимый кусок][0] и т.п.: берём все ненулевые
     * куски подряд. Проверено спектром: тон генератора 500 Гц виден ровно
     * на 500 Гц, значит частота дискретизации 16 740 Гц верна. */
    while (got < n && guard < 4000000U) {
        guard++;
        if (ext->SR & SPI_SR_RXNE) {
            int16_t v = (int16_t)(ext->DR & 0xFFFFU);
            if (v != 0) {
                out[got++] = (int16_t)mic_apply_gain(v);
            }
        }
    }
    return got;
#endif
}

/* Усиление: shift > 0 — влево (x2, x4...), shift < 0 — вправо (ослабление).
 * Отрицательные значения нужны, когда микрофон перегружен: телефон рядом
 * на громкости 60-70 % давал клиппинг 39 % и звук превращался в шум. */
static int16_t mic_apply_gain(int16_t v)
{
    int32_t a = v;
    int sh = mic_gain_shift;
    /* Страховка: сдвиг >= 32 — неопределённое поведение в C, а на ARM это
     * ноль. Именно так «пропадали» все отсчёты, когда DMA затирал
     * mic_gain_shift и в него попадал отсчёт (например 63188). */
    if (sh > MIC_GAIN_SHIFT_MAX) sh = MIC_GAIN_SHIFT_MAX;
    else if (sh < -4) sh = -4;
    if (sh > 0) {
        a = (int32_t)v << sh;
    } else if (sh < 0) {
        a = (int32_t)v >> (-sh);
    }
    if (a > 32767) a = 32767;
    if (a < -32768) a = -32768;
    return (int16_t)a;
}

void MIC_SetGainShift(int g)
{
    if (g < -4) g = -4;
    if (g > MIC_GAIN_SHIFT_MAX) g = MIC_GAIN_SHIFT_MAX;
    mic_gain_shift = g;
    char b[96];
    int k;
    if (g >= 0) k = snprintf(b, sizeof(b), "[MIC] усиление: x%d (shift=%d)\r\n", 1 << g, g);
    else        k = snprintf(b, sizeof(b), "[MIC] ослабление: /%d (shift=%d)\r\n", 1 << (-g), g);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

/* Оставлено для совместимости: старый переключатель половины слота. */
void MIC_SetHalf(int h) { (void)h; }

void MIC_PollCapture(void)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    static int16_t left[256];
    uint16_t got = mic_poll_left(left, sizeof(left) / sizeof(left[0]));
    if (got == 0) { chat_send("[MIC] DR пуст"); return; }
    int16_t lmin = 32767, lmax = -32768, rmin = 32767, rmax = -32768;
    uint32_t lnz = 0, rnz = 0;
    for (uint16_t i = 0; i < got; i++) {
        int16_t v = (int16_t)(mic_rx32[i] >> 16);
        if (i & 1) { if (v) rnz++; if (v < rmin) rmin = v; if (v > rmax) rmax = v; }
        else       { if (v) lnz++; if (v < lmin) lmin = v; if (v > lmax) lmax = v; }
    }
    char b[240];
    int k = snprintf(b, sizeof(b),
                     "[MIC] RAW8: %08lX %08lX %08lX %08lX %08lX %08lX %08lX %08lX\r\n",
                     (unsigned long)mic_rx32[0], (unsigned long)mic_rx32[1],
                     (unsigned long)mic_rx32[2], (unsigned long)mic_rx32[3],
                     (unsigned long)mic_rx32[4], (unsigned long)mic_rx32[5],
                     (unsigned long)mic_rx32[6], (unsigned long)mic_rx32[7]);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

/* ---------- непрерывный такт ----------
 * CK/WS у мастера идут только во время обмена, поэтому держим обмен
 * циклическим DMA: такт не останавливается, CPU свободен. */
static volatile int mic_run;
static int mic_tone_on;
static int mic_tone_freq = 1000;
static int mic_tone_vol = 2;       /* 0..100 %, амплитуда синуса */
static int mic_audio_vol = 100;    /* 0..100 %, master вывода; UI STM использует assistant-громкость */
static int mic_tone_owned;         /* тон сам запустил такт */

/* Потоковое TTS/аудио в DAC. DMA циркулирует по mic_tx[512]; колбэки
 * заполняют половины из кольца. Кольцо 1024 сэмпла = 64 мс при 16 кГц,
 * поэтому host шлёт маленькие пачки с паузами (см. _send_audio в webui). */
#define AUDIO_RING_SAMPLES 1024U
static uint16_t audio_ring[AUDIO_RING_SAMPLES];
static volatile uint16_t audio_head;
static volatile uint16_t audio_tail;
static volatile int audio_play_active;
static volatile int audio_ending;
static int audio_owned_clock;

static void audio_tx_fill(unsigned half)
{
    if (!audio_play_active) return;
    unsigned base = half * 256U;
    /* DMA-половина = 256 слов = 128 стереокадров (L+R по 16/32 бит).
     * Источник моно: один и тот же отсчёт обязан попасть и в L, и в R.
     * Раньше 256 отсчётов писались по одному в слово, то есть L и R
     * получали соседние (разные) отсчёты, а воспроизведение шло вдвое
     * быстрее и с разными каналами. */
    for (unsigned i = 0; i < 128U; i++) {
        uint16_t v = 0;
        if (audio_tail != audio_head) {
            v = audio_ring[audio_tail];
            audio_tail = (uint16_t)((audio_tail + 1U) % AUDIO_RING_SAMPLES);
        }
        int32_t s = ((int32_t)(int16_t)v * mic_audio_vol) / 100;
        if (s > 32767) s = 32767;
        if (s < -32768) s = -32768;
        mic_tx_put(base + 2U * i,      (int16_t)s);
        mic_tx_put(base + 2U * i + 1U, (int16_t)s);
    }
    if (audio_ending && audio_head == audio_tail) {
        audio_play_active = 0;
        ES8311_SetAmp(0);
    }
}

#if defined(BOARD_EXT_DMA_RX)
static void ext_tx_half_cb(DMA_HandleTypeDef *h) { (void)h; audio_tx_fill(0); }
static void ext_tx_cplt_cb(DMA_HandleTypeDef *h) { (void)h; audio_tx_fill(1); }
#endif

/* Лампа на плате (PC13, горит при низком уровне):
 *   ровно горит        — такт I2S идёт, поток выключен;
 *   редкие короткие вспышки — идёт поток звука на хост;
 *   погашена           — такта нет. */
#define MIC_LED_FLASH_MS   50U     /* длительность вспышки */
#define MIC_LED_PERIOD_MS  2000U   /* период вспышек */
static uint8_t  mic_led_on;
static uint32_t mic_led_tick;

static void mic_led(int on)
{
    mic_led_on = on ? 1 : 0;
    /* Лампа подключена к +3.3 В и горит при НИЗКОМ уровне на PC13 —
     * проверено осциллографом на пине и глазами на лампе. */
    HAL_GPIO_WritePin(LED_GPIO_Port, LED_Pin, on ? GPIO_PIN_RESET : GPIO_PIN_SET);
}
static int mic_dma_running;   /* приём по DMA реально запущен */
static int mic_audio_mode;    /* 1 = 16-bit вывод, 0 = 32-bit INMP-приём */

/* Переключение 32-bit (INMP + ES8311) <-> 16-bit (только ES8311 DAC).
 * Режимы чередуются, одновременно не нужны; переинициализируем I2S и
 * SDP-регистры ES8311 на границе режима. */
static void mic_i2s_set_bits(int bits32)
{
#if defined(BOARD_ES8311_32B)
    if (!mic_ready) return;
    if (mic_bits32 == bits32) {
        ES8311_SetWordLength(bits32 ? 32 : 16);
        return;                 /* формат уже нужный — I2S/ext не трогаем */
    }
    if (mic_dma_running) {
        HAL_I2S_DMAStop(&hi2s3);
        mic_dma_running = 0;
    }
    __HAL_I2SEXT_DISABLE(&hi2s3);
    __HAL_I2S_DISABLE(&hi2s3);
    mic_bits32 = bits32;
    /* DMA TX: для 16-bit нужен HALFWORD, для 32-bit WORD. Без этого
     * 16-битный I2S получает упакованные 32-битные слова и звучит как 2 кГц. */
    hdma_i2s_tx.Init.PeriphDataAlignment = bits32 ? DMA_PDATAALIGN_WORD
                                                  : DMA_PDATAALIGN_HALFWORD;
    hdma_i2s_tx.Init.MemDataAlignment    = bits32 ? DMA_MDATAALIGN_WORD
                                                  : DMA_MDATAALIGN_HALFWORD;
    if (HAL_DMA_Init(&hdma_i2s_tx) != HAL_OK) {
        chat_send("[MIC] не удалось перенастроить DMA TX");
        return;
    }
    hdma_i2s_tx.Parent = &hi2s3;
    hi2s3.Init.DataFormat = bits32 ? I2S_DATAFORMAT_32B : I2S_DATAFORMAT_16B;
    hi2s3.Init.FullDuplexMode = I2S_FULLDUPLEXMODE_ENABLE;
    if (HAL_I2S_Init(&hi2s3) != HAL_OK) {
        chat_send("[MIC] не удалось переключить формат I2S");
        return;
    }
    SPI3->I2SPR = bits32 ? 7U : 14U;
    ES8311_SetWordLength(bits32 ? 32 : 16);
    mic_phase = 0;
#else
    (void)bits32;
#endif
}

void MIC_ClockOnly(int on)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    if (on) {
        /* Идемпотентность: повторный micrun НЕ перезапускает DMA. Иначе любой
         * опрос уровня из GUI (CMD:micrun каждые 400 мс) рвёт поток и даёт
         * в записи одиночные «иглы» — проверено: 25 игл за 4 с.
         * Это одинаково важно и для INMP441 DMA, и для ES8311 (TX DMA + опрос
         * I2S3ext): повторный запуск оставлял ext-приёмник в мусоре. */
        if (mic_dma_running) {
            mic_led(1);                    /* такт идёт — лампа горит */
            chat_send("[MIC] приём уже идёт (перезапуск не нужен)");
            return;
        }
#if MIC_USE_SD_PB5
        /* Повторный запуск без «стоп» раньше возвращал HAL_BUSY, и уровень
         * молча показывал нули. Теперь всегда сначала останавливаем. */
        HAL_I2S_DMAStop(&hi2s3);
        __HAL_I2S_DISABLE(&hi2s3);
        hi2s3.State = HAL_I2S_STATE_READY;

        mic_phase = 0;
        mic_hp_reset();
        /* задержка гребёнки: fs / частота гула (fs = 16 740 Гц измерена) */
        mic_comb_d = (MIC_HUM_HZ > 0) ? (uint16_t)(16740U / MIC_HUM_HZ) : 0U;
        if (mic_comb_d > MIC_COMB_MAX_D) mic_comb_d = MIC_COMB_MAX_D;
        memset(mic_comb_buf, 0, sizeof(mic_comb_buf));
        mic_comb_pos = 0;
        mic_half_ready = 0;
        mic_last_half = 0;
        mic_overrun_cnt = 0;
        mic_frames_sent = 0;
        mic_drop_cnt = 0;
        MIC_GUARD(0) = 0xA5A50000U;
        MIC_GUARD(1) = 0xA5A50001U;
        MIC_GUARD(2) = 0xA5A50002U;
        MIC_GUARD(3) = 0xA5A50003U;
        mic_guard_armed = 1;

        /* ВАЖНО: HAL_I2S_Receive_DMA для форматов 24/32 бита умножает Size на 2
         * (stm32f4xx_hal_i2s.c: RxXferSize = Size << 1). При 32-битном слоте
         * элемент данных — это ПОЛОВИНА слова, поэтому передавать надо
         * половину числа слов буфера. Иначе NDTR выходит вдвое больше и DMA
         * пишет за границу буфера: так уже был затёрт mic_gain_shift
         * (в него попадали отсчёты, усиление становилось 63188, и все
         * отсчёты превращались в нули через сдвиг больше 31). */
        __HAL_I2S_ENABLE(&hi2s3);          /* такт (BCLK/WS) — только здесь */
        if (HAL_I2S_Receive_DMA(&hi2s3, (uint16_t *)mic_dma,
                                (uint16_t)(MIC_DMA_WORDS / 2U)) == HAL_OK) {
            mic_dma_running = 1;
            mic_led(1);                    /* такт пошёл — лампа горит */
            chat_send("[MIC] приём по DMA идёт: BCLK≈1.07 МГц, WS≈16.7 кГц. "
                      "Стоп: CMD:micstop");
        } else {
            chat_send("[MIC] DMA не запустился");
        }
        return;
#endif
#if defined(BOARD_EXT_IRQ_RX)
        /* TX DMA для ES8311 DAC; I2S3ext RX — по прерыванию RXNE.
         * DMA-запрос I2S3ext на этой плате не приходит (HT/TC=0). */
        mic_phase = 0;
        mic_irq_head = mic_irq_tail = 0;
        HAL_StatusTypeDef st = HAL_I2S_Transmit_DMA(&hi2s3, (uint16_t *)mic_tx,
                                    (uint16_t)(sizeof(mic_tx) / sizeof(mic_tx[0])));
        if (st == HAL_OK) {
            __HAL_I2SEXT_ENABLE(&hi2s3);
            CLEAR_BIT(I2SxEXT(SPI3)->CR2, SPI_CR2_RXDMAEN);
            /* сбросить возможный OVR и включить RXNE interrupt на ext */
            (void)I2SxEXT(SPI3)->DR;
            (void)I2SxEXT(SPI3)->SR;
            SET_BIT(I2SxEXT(SPI3)->CR2, SPI_CR2_RXNEIE);
            HAL_NVIC_SetPriority(SPI3_IRQn, 5, 0);
            HAL_NVIC_EnableIRQ(SPI3_IRQn);
            mic_dma_running = 1;
            mic_led(1);
            chat_send("[MIC] ES8311+INMP441 I2S: TX DMA, RX IRQ; Стоп: CMD:micstop");
        } else {
            chat_send("[MIC] ES8311+INMP441 I2S DMA не запустился");
        }
#elif defined(BOARD_EXT_DMA_RX)
        /* 16-bit audio: только TX, без RX DMA/ext. */
        if (mic_audio_mode) {
            HAL_StatusTypeDef st = HAL_I2S_Transmit_DMA(&hi2s3,
                (uint16_t *)mic_tx,
                (uint16_t)(sizeof(mic_tx) / sizeof(mic_tx[0])));
            if (st == HAL_OK) {
                __HAL_I2SEXT_DISABLE(&hi2s3);
                mic_dma_running = 1;
                mic_led(1);
                chat_send("[MIC] 16-bit audio TX запущен");
            } else {
                chat_send("[MIC] 16-bit audio DMA не запустился");
            }
            return;
        }
        /* TX DMA (ES8311 DAC) + RX DMA (I2S3ext INMP441). */
        mic_phase = 0;
        mic_half_ready = 0;
        mic_last_half = 0;
        HAL_StatusTypeDef st = HAL_I2SEx_TransmitReceive_DMA(
            &hi2s3, (uint16_t *)mic_tx, (uint16_t *)mic_dma,
            (uint16_t)(MIC_DMA_WORDS / 2U));
        if (st == HAL_OK) {
            /* HAL выставляет TX callbacks в NULL — вернуть их для TTS/тона. */
            hi2s3.hdmatx->XferHalfCpltCallback = ext_tx_half_cb;
            hi2s3.hdmatx->XferCpltCallback = ext_tx_cplt_cb;
            __HAL_I2SEXT_ENABLE(&hi2s3);
            mic_dma_running = 1;
            mic_led(1);
            chat_send("[MIC] ES8311+INMP441 I2S DMA идёт: PB5=DI, PB4=SD; Стоп: CMD:micstop");
        } else {
            chat_send("[MIC] ES8311+INMP441 I2S DMA не запустился");
        }
#elif defined(BOARD_VARIANT_ES8311)
        /* Только TX DMA: он генерирует BCLK/WS для кодека. Приём I2S3ext
         * идёт опросом DR в mic_poll_left(), поэтому RX DMA не нужен. */
        HAL_StatusTypeDef st = HAL_I2S_Transmit_DMA(&hi2s3, (uint16_t *)mic_tx,
                                    (uint16_t)(sizeof(mic_tx) / sizeof(mic_tx[0])));
        if (st == HAL_OK) {
            if (!mic_audio_mode) __HAL_I2SEXT_ENABLE(&hi2s3);
            else __HAL_I2SEXT_DISABLE(&hi2s3);
            mic_dma_running = 1;
            mic_led(1);
            chat_send(mic_audio_mode ?
                      "[MIC] 16-bit ES8311 DAC запущен" :
                      "[MIC] 32-bit ES8311+INMP441: TX DMA, RX polling");
        } else {
            chat_send("[MIC] ES8311 I2S DMA не запустился");
        }
#else
        HAL_StatusTypeDef st = HAL_I2SEx_TransmitReceive_DMA(&hi2s3, mic_tx, mic_rx,
                                                             sizeof(mic_rx) / sizeof(mic_rx[0]));
        if (st == HAL_OK) {
            __HAL_I2SEXT_ENABLE(&hi2s3);   /* HAL не включает приёмный блок */
            chat_send("[MIC] такт идёт: BCLK≈1.07 МГц, WS≈16.7 кГц. Стоп: CMD:micstop");
        } else {
            chat_send("[MIC] DMA не запустился");
        }
#endif
    } else {
#if defined(BOARD_EXT_IRQ_RX)
        CLEAR_BIT(I2SxEXT(SPI3)->CR2, SPI_CR2_RXNEIE);
        HAL_NVIC_DisableIRQ(SPI3_IRQn);
#endif
        HAL_I2S_DMAStop(&hi2s3);
        __HAL_I2SEXT_DISABLE(&hi2s3);
        __HAL_I2S_DISABLE(&hi2s3);         /* такт BCLK/WS выключаем совсем */
        mic_dma_running = 0;
        mic_tone_on = 0;
        mic_tone_owned = 0;
        audio_play_active = 0;
        audio_ending = 0;
        audio_head = audio_tail = 0;
        audio_owned_clock = 0;
        memset(mic_tx, 0, sizeof(mic_tx));
        ES8311_SetAmp(0);                  /* нет вывода — усилитель выключен */
        mic_led(0);                        /* такта нет — лампа погашена */
        mic_stream_on = 0;
        mic_half_ready = 0;
        chat_send("[MIC] такт выключен");
    }
}

void MIC_Run(int on)
{
    /* Аудио-вывод имеет приоритет: CMD:micrun/мониторинг/ASR или экранный
     * MIC_Run(1) во время воспроизведения не должен переключать I2S на
     * 32-bit и убивать звук. После AUDIO_END/MIC_AudioStop флаг снимается. */
    if (audio_play_active) {
        chat_send("[MIC] audio active: смена mic-режима отложена");
        return;
    }
#if defined(BOARD_ES8311_32B)
    if (on) {
        mic_audio_mode = 0;
        mic_i2s_set_bits(1);
        ES8311_SetAmp(0);          /* mic-режим: динамик молчит */
    }
#endif
    mic_run = on ? 1 : 0;
    MIC_ClockOnly(on);
}
int  MIC_RunActive(void) { return mic_run && mic_ready; }

void MIC_AudioBegin(int rate, int channels, int bits)
{
#if defined(BOARD_VARIANT_ES8311)
    if (!mic_ready) { chat_send("[AUDIO] MIC не готов"); return; }
    if ((rate != 16000 && rate != 16740) || channels != 1 || bits != 16) {
        chat_send("[AUDIO] поддерживается только 16000/16740/1/16");
        return;
    }
    mic_audio_mode = 1;
#if defined(BOARD_ES8311_32B)
    mic_i2s_set_bits(0);       /* вывод — проверенный 16-bit */
#endif
    mic_tone_on = 0;
    audio_head = audio_tail = 0;
    audio_ending = 0;
    audio_play_active = 1;
    ES8311_SetAmp(1);
    if (!mic_run) mic_run = 1;
    if (!mic_dma_running) {
        MIC_ClockOnly(1);
        audio_owned_clock = 1;
    } else {
        audio_owned_clock = 0;
    }
#else
    (void)rate; (void)channels; (void)bits;
    chat_send("[AUDIO] только для варианта es8311");
#endif
}

void MIC_AudioData(const uint8_t *pcm, uint32_t len)
{
#if defined(BOARD_VARIANT_ES8311)
    if (!audio_play_active || !pcm) return;
    for (uint32_t i = 0; i + 1U < len; i += 2U) {
        uint16_t v = (uint16_t)pcm[i] | ((uint16_t)pcm[i + 1U] << 8U);
        uint16_t next = (uint16_t)((audio_head + 1U) % AUDIO_RING_SAMPLES);
        if (next == audio_tail) break;      /* переполнение — отбрасываем */
        audio_ring[audio_head] = v;
        audio_head = next;
    }
#else
    (void)pcm; (void)len;
#endif
}

void MIC_AudioEnd(void)
{
#if defined(BOARD_VARIANT_ES8311)
    audio_ending = 1;
    if (audio_head == audio_tail) {
        audio_play_active = 0;
        ES8311_SetAmp(0);
    }
    if (audio_owned_clock && !mic_stream_on && mic_run) {
        /* дадим DMA доиграть последние 64 мс, остановка ниже — в основном
         * цикле/по следующему AUDIO_BEGIN; пока просто не трогаем такт */
    }
#else
#endif
}

void MIC_AudioStop(void)
{
#if defined(BOARD_VARIANT_ES8311)
    audio_play_active = 0;
    audio_ending = 0;
    audio_head = audio_tail = 0;
    ES8311_SetAmp(0);
    memset(mic_tx, 0, sizeof(mic_tx));
    if (audio_owned_clock && mic_run && !mic_stream_on && !mic_tone_on) {
        MIC_Run(0);
        audio_owned_clock = 0;
    }
#else
#endif
}

void MIC_AudioSetVol(int vol_pct)
{
    if (vol_pct < 0) vol_pct = 0;
    if (vol_pct > 100) vol_pct = 100;
    mic_audio_vol = vol_pct;
}

int MIC_AudioGetVol(void)
{
    return mic_audio_vol;
}

void HAL_I2S_TxHalfCpltCallback(I2S_HandleTypeDef *hi2s)
{
#if defined(BOARD_VARIANT_ES8311)
    if (hi2s->Instance == SPI3) {
        if (mic_tone_on) mic_tone_fill_half(0);
        else audio_tx_fill(0);
    }
#else
    (void)hi2s;
#endif
}

void HAL_I2S_TxCpltCallback(I2S_HandleTypeDef *hi2s)
{
#if defined(BOARD_VARIANT_ES8311)
    if (hi2s->Instance == SPI3) {
        if (mic_tone_on) mic_tone_fill_half(1);
        else audio_tx_fill(1);
    }
#else
    (void)hi2s;
#endif
}

/* Фаза тона в кадрах; обновляется на каждой DMA-половине, поэтому
 * повтор буфера не даёт скачка фазы/щелчков каждые 256 кадров. */
static float mic_tone_phase;

static void mic_tone_fill_half(unsigned half)
{
    if (!mic_tone_on) return;
    int amp = (mic_tone_vol * mic_audio_vol * 327) / 10000;
    if (amp < 0) amp = 0;
    if (amp > 32767) amp = 32767;
    /* половина буфера = 128 стереокадров (по два слова на кадр) */
    unsigned base = half * 256U;
    for (unsigned i = 0; i < 128U; i++) {
        float ph = 2.0f * 3.14159265f * (float)mic_tone_freq
                   * mic_tone_phase / (float)BOARD_SAMPLE_RATE;
        int16_t v = (int16_t)(sinf(ph) * (float)amp);
        mic_tx_put(base + 2U * i,      v);   /* L */
        mic_tx_put(base + 2U * i + 1U, v);   /* R: то же моно */
        mic_tone_phase += 1.0f;
        if (mic_tone_phase >= (float)BOARD_SAMPLE_RATE)
            mic_tone_phase -= (float)BOARD_SAMPLE_RATE;
    }
}

static void mic_tone_fill(void)
{
    if (!mic_tone_on) {
        memset(mic_tx, 0, sizeof(mic_tx));
        return;
    }
    mic_tone_phase = 0.0f;
    mic_tone_fill_half(0);
    mic_tone_fill_half(1);
}

void MIC_ToneOn(int freq, int vol_pct)
{
#if defined(BOARD_VARIANT_ES8311)
    if (!mic_ready) { chat_send("[TONE] MIC не готов"); return; }
    if (freq >= 50 && freq <= 7000) mic_tone_freq = freq;
    if (vol_pct >= 0 && vol_pct <= 100) mic_tone_vol = vol_pct;
    mic_tone_on = 1;
    ES8311_SetAmp(1);
    audio_play_active = 0;
    audio_ending = 0;
    audio_head = audio_tail = 0;
    mic_audio_mode = 1;
#if defined(BOARD_ES8311_32B)
    mic_i2s_set_bits(0);           /* тон — проверенный 16-bit DAC */
#endif
    if (!mic_run) mic_run = 1;
    if (!mic_dma_running) {
        MIC_ClockOnly(1);
        mic_tone_owned = 1;
    } else {
        mic_tone_owned = 0;
    }
    mic_tone_fill();
    char b[96];
    int n = snprintf(b, sizeof(b), "[TONE] on %d Гц, %d%%\r\n",
                     mic_tone_freq, mic_tone_vol);
    if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
#else
    (void)freq; (void)vol_pct;
    chat_send("[TONE] только для варианта es8311");
#endif
}

void MIC_ToneOff(void)
{
    mic_tone_on = 0;
    ES8311_SetAmp(0);
    memset(mic_tx, 0, sizeof(mic_tx));
    if (mic_tone_owned && mic_run && !mic_stream_on) MIC_Run(0);
    mic_tone_owned = 0;
    chat_send("[TONE] off");
}

void MIC_ToneSetVol(int vol_pct)
{
    if (vol_pct < 0) vol_pct = 0;
    if (vol_pct > 100) vol_pct = 100;
    mic_tone_vol = vol_pct;
    if (mic_tone_on) mic_tone_fill();
    char b[64];
    int n = snprintf(b, sizeof(b), "[TONE] vol=%d%%\r\n", mic_tone_vol);
    if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
}

void MIC_PlayTone(int freq, int ms)
{
    if (ms < 50) ms = 50;
    if (ms > 5000) ms = 5000;
    MIC_ToneOn(freq, mic_tone_vol);
    HAL_Delay((uint32_t)ms);
    MIC_ToneOff();
}
/* ---------- отдача готовой половины хосту ----------
 * Вызывается из главного цикла (main.c), НЕ из прерывания: в ISR только
 * флаг. Половина = MIC_HALF_SAMPLES отсчётов; каждый уходит одной строкой
 *   "M" + 4 hex на отсчёт + CRLF,
 * чтобы поток переживал текстовый UART/CDC-канал без бинарного транспорта.
 * 256 половин/с × 129 байт ≈ 33 КБ/с — CDC держит ~400 КБ/с. */
#define MIC_HALF_WORDS   (MIC_DMA_WORDS / 2U)
#define MIC_HALF_SAMPLES (MIC_HALF_WORDS / 4U)
#define MIC_STREAM_OP    'M'

static char mic_line[MIC_HALF_SAMPLES * 4U + 4U];

/* Поток на хост по умолчанию ВЫКЛЮЧЕН: иначе он забивает консоль и мешает
 * командам. Включается CMD:micstream 1, выключается micstream 0 / micstop. */
/* Прямая проверка лампы: CMD:led 0|1 — чтобы выяснить полярность на плате. */
void MIC_LedTest(int on)
{
    mic_led(on);
    char b[80];
    /* odr — что реально выставлено в регистре PC13 (проверка, что запись дошла) */
    int odr = (int)((GPIOC->ODR >> 13) & 1U);
    int idr = (int)((GPIOC->IDR >> 13) & 1U);   /* что реально на ножке */
    int mode = (int)((GPIOC->MODER >> (13 * 2)) & 3U);
    int k = snprintf(b, sizeof(b), "[MIC] лампа: pin=%d odr=%d idr=%d moder=%d\r\n",
                     on ? 1 : 0, odr, idr, mode);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

void MIC_SetStream(int on)
{
    mic_stream_on = on ? 1 : 0;
    mic_led_tick = HAL_GetTick();
    if (mic_stream_on) mic_led(0);         /* начнём мигать с погашенной */
    else if (mic_dma_running) mic_led(1);  /* поток снят — снова ровный свет */
    if (!mic_stream_on) mic_half_ready = 0;
    char b[80];
    int k = snprintf(b, sizeof(b), "[MIC] поток на хост: %s\r\n",
                     mic_stream_on ? "включён" : "выключен");
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

int MIC_StreamActive(void) { return mic_stream_on; }

/* Переключатель гребёнки на ходу: нужно, чтобы измерить её эффект
 * на одной и той же прошивке. */
void MIC_SetComb(int on)
{
    mic_comb_on = on ? 1 : 0;
    if (!mic_comb_on) {
        memset(mic_comb_buf, 0, sizeof(mic_comb_buf));
        mic_comb_pos = 0;
    }
    char b[96];
    int k = snprintf(b, sizeof(b), "[MIC] гребёнка %lu Гц: %s\r\n",
                     (unsigned long)MIC_HUM_HZ, mic_comb_on ? "включена" : "выключена");
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

int MIC_CombActive(void) { return mic_comb_on; }

uint16_t MIC_GetWaveform(int16_t *out, uint16_t n)
{
    if (!mic_ready || out == NULL || n == 0) return 0;
#if defined(BOARD_VARIANT_ES8311) && !defined(BOARD_EXT_DMA_RX)
    if (n > MIC_WAVE_RING) n = MIC_WAVE_RING;
    if (n > mic_wave_count) n = mic_wave_count;
    uint16_t start = (uint16_t)((mic_wave_head + MIC_WAVE_RING - n) % MIC_WAVE_RING);
    for (uint16_t i = 0; i < n; i++)
        out[i] = mic_wave_ring[(start + i) % MIC_WAVE_RING];
    return n;
#else
    return mic_extract(mic_dma, MIC_DMA_WORDS, out, n);
#endif
}

static void mic_send_samples(const int16_t *smp, uint16_t n)
{
    static const char hx[] = "0123456789ABCDEF";
    uint16_t k = 0;
    mic_line[k++] = MIC_STREAM_OP;
    for (uint16_t i = 0; i < n; i++) {
        uint16_t u = (uint16_t)smp[i];
        mic_line[k++] = hx[(u >> 12) & 0x0FU];
        mic_line[k++] = hx[(u >>  8) & 0x0FU];
        mic_line[k++] = hx[(u >>  4) & 0x0FU];
        mic_line[k++] = hx[ u        & 0x0FU];
    }
    mic_line[k++] = '\r';
    mic_line[k++] = '\n';
    if (chat_send_nb((const uint8_t *)mic_line, k)) mic_frames_sent++;
    else mic_drop_cnt++;
}

void MIC_RunStep(void)
{
    /* Поток: редкие короткие вспышки (50 мс раз в 2 с) — заметно, если
     * смотреть, но не отвлекает. Делается в главном цикле, не в прерывании. */
    if (mic_stream_on && mic_dma_running) {
        uint32_t now = HAL_GetTick();
        uint32_t phase = (now - mic_led_tick) % MIC_LED_PERIOD_MS;
        int want = (phase < MIC_LED_FLASH_MS);
        if (want != mic_led_on) mic_led(want);
    }

#if defined(BOARD_ES8311_32B)
    if (mic_audio_mode) { mic_half_ready = 0; return; }
#endif

#if defined(BOARD_EXT_IRQ_RX)
    if (!mic_run || !mic_ready) return;
    static int16_t smp_irq[MIC_HALF_SAMPLES];
    uint16_t got_words = 0;
    /* mic_rx (1 КБ) свободен в IRQ-варианте: используем как сырой буфер,
     * чтобы не добавлять ещё 1 КБ BSS (SRAM почти впритык). */
    while (mic_irq_tail != mic_irq_head && got_words < MIC_HALF_SAMPLES) {
        mic_rx[got_words++] = (uint16_t)mic_irq_ring[mic_irq_tail];
        mic_irq_tail = (uint16_t)((mic_irq_tail + 1U) % MIC_IRQ_RING_WORDS);
    }
    if (got_words >= 4U) {
        uint16_t got_irq = mic_extract16(mic_rx, got_words, smp_irq,
                                         MIC_HALF_SAMPLES);
        if (got_irq) {
            mic_wave_push(smp_irq, got_irq);
            if (mic_stream_on) mic_send_samples(smp_irq, got_irq);
        }
    }
    return;
#endif

#if defined(BOARD_VARIANT_ES8311) && !defined(BOARD_EXT_DMA_RX)
    if (mic_audio_mode) return;    /* режим динамика: микрофон не трогаем */
    /* I2S3ext читаем опросом всегда, пока включён такт: даже когда поток
     * на хост выключен, кольцо нужно экрану визуализации. */
    if (!mic_run || !mic_ready) { mic_half_ready = 0; return; }
    static int16_t smp_es[MIC_HALF_SAMPLES];
    uint16_t n_es = mic_poll_left(smp_es, MIC_HALF_SAMPLES);
    if (n_es) {
        mic_wave_push(smp_es, n_es);
        if (mic_stream_on) mic_send_samples(smp_es, n_es);
    }
    mic_half_ready = 0;
    return;
#endif

    if (!mic_run || !mic_ready || !mic_stream_on) { mic_half_ready = 0; return; }

    uint8_t half = mic_half_ready;
    if (!half) return;

    /* Половину не забрали до прихода следующей — DMA уже её перезаписал,
     * такие данные считать нельзя (иначе в поток попадут обрывки). */
    if (half == mic_last_half) {
        mic_half_ready = 0;
        mic_overrun_cnt++;
        return;
    }
    mic_half_ready = 0;
    mic_last_half = half;

    const uint32_t *src = &mic_dma[(half == 2) ? MIC_HALF_WORDS : 0U];
    static int16_t smp[MIC_HALF_SAMPLES];
    uint16_t n = mic_extract(src, MIC_HALF_WORDS, smp, MIC_HALF_SAMPLES);
    if (n == 0) return;

    mic_send_samples(smp, n);
}

/* Прямая установка делителя I2SPR (калибровка частоты). */
void MIC_SetDiv(uint32_t div, uint32_t odd)
{
    if (!mic_ready) return;
    int was = mic_run;
    MIC_ClockOnly(0);
    SPI3->I2SPR = (div & 0xFFU) | ((odd & 1U) << 8U);
    if (was) MIC_ClockOnly(1);
    char b[128];
    int k = snprintf(b, sizeof(b), "[MIC] I2SPR=0x%08lX (DIV=%lu ODD=%lu)\r\n",
                     (unsigned long)SPI3->I2SPR, (unsigned long)(div & 0xFF),
                     (unsigned long)(odd & 1));
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

/* Частоты на ногах самой платой: считаем переходы за 100 мс. */
void MIC_MeasureFreq(void)
{
    uint32_t t0 = HAL_GetTick(), bclk = 0, ws = 0;
    uint32_t pb = GPIOB->IDR & GPIO_PIN_3, pa = GPIOA->IDR & GPIO_PIN_15;
    while ((HAL_GetTick() - t0) < 100U) {
        uint32_t b = GPIOB->IDR & GPIO_PIN_3, a = GPIOA->IDR & GPIO_PIN_15;
        if (b != pb) { bclk++; pb = b; }
        if (a != pa) { ws++; pa = a; }
    }
    char b[200];
    int k = snprintf(b, sizeof(b),
                     "[MIC] BCLK≈%lu Гц, WS≈%lu Гц | I2SPR=0x%08lX\r\n",
                     (unsigned long)(bclk * 5U), (unsigned long)(ws * 5U),
                     (unsigned long)SPI3->I2SPR);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

/* Уровни на линиях без осциллографа. */
void MIC_PinActivity(void)
{
    uint32_t bclk = 0, ws = 0, sd = 0;
    uint32_t pb = GPIOB->IDR & GPIO_PIN_3, pa = GPIOA->IDR & GPIO_PIN_15;
    for (uint32_t i = 0; i < 200000U; i++) {
        uint32_t b = GPIOB->IDR, a = GPIOA->IDR;
        if ((b & GPIO_PIN_3) != pb) { bclk++; pb = b & GPIO_PIN_3; }
        if ((a & GPIO_PIN_15) != pa) { ws++; pa = a & GPIO_PIN_15; }
        if (b & GPIO_PIN_4) sd++;
    }
    char buf[180];
    int k = snprintf(buf, sizeof(buf),
                     "[MIC] BCLK=%lu смен, WS=%lu, SD(PB4) высоких=%lu из 200000\r\n",
                     (unsigned long)bclk, (unsigned long)ws, (unsigned long)sd);
    if (k > 0) chat_send_raw((const uint8_t *)buf, (uint32_t)k);
}

void DMA1_Stream5_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma_i2s_tx); }
#if defined(BOARD_EXT_DMA_RX)
void DMA1_Stream0_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma_i2s_rx); }
#else
void DMA1_Stream2_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma_i2s_rx); }
#endif

/* ---------- готовность половин буфера ----------
 * В прерывании ТОЛЬКО флаг и счётчик. Копировать буфер здесь нельзя:
 * попытка memcpy 1 КБ в этом колбэке (8 МБ/с в прерывании) роняла плату.
 * Саму половину забирает MIC_RunStep из главного цикла. */
void HAL_I2S_RxHalfCpltCallback(I2S_HandleTypeDef *hi2s)
{
    if (hi2s->Instance != SPI3) return;
    mic_ht_cnt++;
    mic_half_ready = 1;            /* готова ПЕРВАЯ половина */
}

void HAL_I2S_RxCpltCallback(I2S_HandleTypeDef *hi2s)
{
    if (hi2s->Instance != SPI3) return;
    mic_tc_cnt++;
    mic_half_ready = 2;            /* готова ВТОРАЯ половина */
}

#if defined(BOARD_EXT_IRQ_RX)
void SPI3_IRQHandler(void)
{
    SPI_TypeDef *ext = I2SxEXT(SPI3);
    uint32_t sr = ext->SR;
    if (sr & SPI_SR_RXNE) {
        uint16_t w = (uint16_t)ext->DR;
        uint16_t next = (uint16_t)((mic_irq_head + 1U) % MIC_IRQ_RING_WORDS);
        if (next != mic_irq_tail) {
            mic_irq_ring[mic_irq_head] = (uint16_t)w;
            mic_irq_head = next;
        }
    }
    if (sr & SPI_SR_OVR) {
        (void)ext->DR;
        (void)ext->SR;
    }
}
#endif

#if defined(BOARD_EXT_DMA_RX)
void HAL_I2SEx_TxRxHalfCpltCallback(I2S_HandleTypeDef *hi2s)
{
    if (hi2s->Instance != SPI3) return;
    mic_ht_cnt++;
    mic_half_ready = 1;
}
void HAL_I2SEx_TxRxCpltCallback(I2S_HandleTypeDef *hi2s)
{
    if (hi2s->Instance != SPI3) return;
    mic_tc_cnt++;
    mic_half_ready = 2;
}
#endif

/* Проверка шага 1: прерывания HT/TC приходят, половины чередуются, буфер
 * DMA не переполняется (контрольные слова целы). */
void MIC_ReportSeq(void)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    int ovf = mic_guard_armed &&
              (MIC_GUARD(0) != 0xA5A50000U || MIC_GUARD(1) != 0xA5A50001U ||
               MIC_GUARD(2) != 0xA5A50002U || MIC_GUARD(3) != 0xA5A50003U);
    char b[320];
    int k = snprintf(b, sizeof(b),
        "[MIC] seq: HT=%lu TC=%lu | half=%u last=%u | фаза=%u | усиление=%d | "
        "отправлено=%lu пропущено=%lu | гребёнка=%s | переполнение буфера=%s"
        " | лампа=%s (odr=%d)\r\n",
        (unsigned long)mic_ht_cnt, (unsigned long)mic_tc_cnt,
        (unsigned)mic_half_ready, (unsigned)mic_last_half,
        (unsigned)mic_phase, mic_gain_shift,
        (unsigned long)mic_frames_sent, (unsigned long)mic_drop_cnt,
        mic_comb_on ? "вкл" : "выкл",
        !mic_guard_armed ? "не проверялось" : (ovf ? "ДА" : "нет"),
        mic_led_on ? "горит" : "погашена",
        (int)((GPIOC->ODR >> 13) & 1U));
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

void MIC_Report(void)
{
    if (!mic_ready) {
        char b[160];
        int k = snprintf(b, sizeof(b),
                         "[MIC] не готов: stage=%lu err=%lu hwerr=0x%08lX\r\n",
                         (unsigned long)mic_stage, (unsigned long)mic_err,
                         (unsigned long)mic_hwerr);
        if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
        return;
    }

    /* Опрос DR с отбором ТОЛЬКО левого канала по SR.CHSIDE:
     * иначе выборка начинается в случайной фазе кадра и половина — нули. */
    static int16_t left[256];
    uint16_t got = mic_poll_left(left, sizeof(left) / sizeof(left[0]));
    if (got == 0) { chat_send("[MIC] DR пуст"); return; }

    /* INMP441: 24 бита в 32-битном слоте, L/R=GND → данные в левом канале
     * (чётные слова). Старшие 16 бит — самый громкий разряд. */
    /* Постоянная составляющая не должна попадать в уровень: у INMP441
     * в старших 16 битах виден заметный сдвиг, он раздувает обычный RMS. */
    int16_t vmin = 32767, vmax = -32768;
    int64_t sum = 0;
    int nz = 0;
    for (uint16_t i = 0; i < got; i++) {
        int16_t v = left[i];
        if (v) nz++;
        if (v < vmin) vmin = v;
        if (v > vmax) vmax = v;
        sum += v;
    }
    double mean = got ? (double)sum / got : 0.0;
    int64_t sum2 = 0;
    for (uint16_t i = 0; i < got; i++) {
        double d = (double)left[i] - mean;
        sum2 += (int64_t)(d * d);
    }
    double ac_rms = got ? sqrt((double)sum2 / got) : 0.0;
    /* Пик считаем ПОСЛЕ вычитания смещения: иначе постоянная составляющая
     * (у нас около +2700) выдаёт «громкую тишину» на -21 dBFS. */
    int peak = 1;
    for (uint16_t i = 0; i < got; i++) {
        int d = left[i] - (int)mean;
        if (d < 0) d = -d;
        if (d > peak) peak = d;
    }
    double dbfs = 20.0 * log10((peak > 0 ? peak : 1) / 32768.0);
    char b[200];
    int k = snprintf(b, sizeof(b),
                     "[MIC] x%d | пик=%d (%.1f dBFS) | AC rms=%.1f | размах=%d | HEX %04X %04X\r\n",
                     1 << mic_gain_shift, peak, dbfs, ac_rms,
                     (int)vmax - (int)vmin,
                     (uint16_t)left[0], (uint16_t)left[1]);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}


/* Дамп сырого потока: 64 куска по 16 бит с флагом канала.
 * Нужен, чтобы разобрать структуру слота (где старшие биты, где канал). */
void MIC_DumpStream(void)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    SPI_TypeDef *ext = I2SxEXT(SPI3);
    CLEAR_BIT(ext->CR2, SPI_CR2_RXDMAEN);

    char buf[120];
    int n = 0;
    for (int i = 0; i < 64; i++) {
        uint32_t guard = 0;
        while (!(ext->SR & SPI_SR_RXNE) && guard++ < 100000U) { }
        int left = ((ext->SR & SPI_SR_CHSIDE) == 0);
        uint16_t v = (uint16_t)(ext->DR & 0xFFFFU);
        n += snprintf(buf + n, sizeof(buf) - n, "%c%04X ",
                      left ? 'L' : 'R', v);
        if (n > 90 || i == 63) {
            chat_send_raw((const uint8_t *)buf, (uint32_t)n);
            n = 0;
        }
    }
}


/* Выгрузка отсчётов на ПК: hex-строки "D<4 цифры>" по 32 сэмпла.
 * Формат текстовый, потому что канал CDC у нас используется и для команд. */
void MIC_RecordHex(uint32_t ms)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    if (ms > 3000U) ms = 3000U;

    static int16_t buf[256];
    uint32_t t0 = HAL_GetTick();
    uint32_t total = 0;

    chat_send("[MIC] запись началась");
    while ((HAL_GetTick() - t0) < ms) {
        uint16_t got = mic_poll_left(buf, sizeof(buf) / sizeof(buf[0]));
        if (got == 0) break;
        for (uint16_t i = 0; i < got; i++) {
            char hx[8];
            snprintf(hx, sizeof(hx), "D%04X", (uint16_t)buf[i]);
            chat_send_raw((const uint8_t *)hx, 5);
            total++;
        }
    }
    char b[96];
    int k = snprintf(b, sizeof(b), "\r\n[MIC] запись окончена: %lu сэмплов\r\n",
                     (unsigned long)total);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}


/* Небольшой кусок отсчётов hex-строками (до 128). Крупная порция роняла
 * плату — непонятно, в чём дело (похоже на переполнение в отправке CDC),
 * поэтому хост забирает данные мелкими порциями. */
void MIC_SetRawAll(int on) { mic_raw_all = on ? 1 : 0; }

void MIC_RawChunk(uint32_t count)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    if (count == 0) count = 64;
    if (count > 128) count = 128;

    /* Режим разбора: отдаём ВСЕ куски подряд, включая нулевые. Так хост
     * видит реальную структуру потока и может подобрать шаг сам. */
    static int16_t buf[128];
    static int16_t rawbuf[128];
    uint16_t got;
    if (mic_raw_all) {
        SPI_TypeDef *ext = I2SxEXT(SPI3);
        got = 0;
        CLEAR_BIT(ext->CR2, SPI_CR2_RXDMAEN);
        uint32_t guard = 0;
        while (got < count && guard < 4000000U) {
            guard++;
            if (ext->SR & SPI_SR_RXNE) rawbuf[got++] = (int16_t)(ext->DR & 0xFFFFU);
        }
        memcpy(buf, rawbuf, (size_t)got * sizeof(int16_t));
    } else {
        got = mic_poll_left(buf, (uint16_t)count);
    }
    if (got == 0) { chat_send("[MIC] DR пуст"); return; }

    for (uint16_t i = 0; i < got; i++) {
        char hx[8];
        snprintf(hx, sizeof(hx), "D%04X", (uint16_t)buf[i]);
        chat_send_raw((const uint8_t *)hx, 5);
    }
    char b[56];
    int k = snprintf(b, sizeof(b), "\r\n[MIC] кусок %u\r\n", (unsigned)got);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}


/* Дамп циклического DMA-буфера: видно, как лежат каналы и где данные. */
void MIC_DumpDma(uint32_t count)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    if (count == 0) count = 32;
    if (count > 128) count = 128;
    char buf[120];
    int n = 0;
    for (uint32_t i = 0; i < count; i++) {
        n += snprintf(buf + n, sizeof(buf) - n, "%08lX ", (unsigned long)mic_dma[i]);
        if (n > 80 || i + 1 == count) {
            chat_send_raw((const uint8_t *)buf, (uint32_t)n);
            n = 0;
        }
    }
}

#else  /* ENABLE_I2S_MIC == 0 */
/* Заглушки: модуль выключен флагом ENABLE_I2S_MIC. Ровно по одной на функцию
 * из mic_i2s.h — раньше здесь оставались куски реального кода от правок. */

void MIC_Init(void) { }
int  MIC_Capture(uint16_t *buf, uint16_t n) { (void)buf; (void)n; return -1; }
void MIC_Report(void) { }
void MIC_PinActivity(void) { }
void MIC_Run(int on) { (void)on; }
int  MIC_RunActive(void) { return 0; }
void MIC_RunStep(void) { }
void MIC_MeasureFreq(void) { }
void MIC_SetDiv(uint32_t div, uint32_t odd) { (void)div; (void)odd; }
void MIC_ClockOnly(int on) { (void)on; }
void MIC_PollCapture(void) { }
void MIC_SetHalf(int h) { (void)h; }
void MIC_SetGainShift(int g) { (void)g; }
void MIC_DumpStream(void) { }
void MIC_RecordHex(uint32_t ms) { (void)ms; }
void MIC_RawChunk(uint32_t count) { (void)count; }
void MIC_SetRawAll(int on) { (void)on; }
void MIC_DumpDma(uint32_t count) { (void)count; }
void MIC_ReportSeq(void) { }
uint16_t MIC_GetWaveform(int16_t *out, uint16_t n) { (void)out; (void)n; return 0; }
/* Прямая проверка лампы: CMD:led 0|1 — чтобы выяснить полярность на плате. */
void MIC_LedTest(int on)
{
    mic_led(on);
    char b[80];
    /* odr — что реально выставлено в регистре PC13 (проверка, что запись дошла) */
    int odr = (int)((GPIOC->ODR >> 13) & 1U);
    int idr = (int)((GPIOC->IDR >> 13) & 1U);   /* что реально на ножке */
    int mode = (int)((GPIOC->MODER >> (13 * 2)) & 3U);
    int k = snprintf(b, sizeof(b), "[MIC] лампа: pin=%d odr=%d idr=%d moder=%d\r\n",
                     on ? 1 : 0, odr, idr, mode);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

void MIC_SetStream(int on) { (void)on; }
void MIC_LedTest(int on) { (void)on; }
int  MIC_StreamActive(void) { return 0; }
void MIC_AudioSetVol(int vol_pct) { (void)vol_pct; }
int  MIC_AudioGetVol(void) { return 70; }
void MIC_SetComb(int on) { (void)on; }
int  MIC_CombActive(void) { return 0; }

#endif /* ENABLE_I2S_MIC */

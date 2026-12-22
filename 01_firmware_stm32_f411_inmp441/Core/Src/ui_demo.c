/**
 * @file ui_demo.c
 * @brief Автономное демо на самой плате.
 *
 * Зачем: показ не должен зависеть от ПК и линии UART. Сценарий исполняется
 * по таймеру DEMO_TICK_MS; длительности сцен заданы в config.h, тексты —
 * ниже.
 *
 * Выход: касание экрана пальцем (реальный тач) или CMD:menu.
 * Переходы, которые делает само демо, его не останавливают — для этого
 * служит флаг demo_busy().
 */

#include "ui_demo.h"
#include "config.h"
#include "ui_menu.h"
#include "audio_screen.h"
#include "uart_chat.h"
#include "lvgl_touchscreen.h"
#include "lvgl_port.h"   /* clock_set_time/date */

#include "lvgl.h"
#include "main.h"
#include "usart.h"

#include <stdio.h>
#include <string.h>

/* --------------------------------------------------------------------------
 * Шаги сценария
 * ------------------------------------------------------------------------ */

typedef enum {
    OP_CAPTION = 0,   /* arg — подпись в большом окне */
    OP_MODE,          /* arg — режим */
    OP_DOT,           /* arg — "1"/"0": маркер эмулированного касания */
    OP_TAP,           /* x, y — эмулированное касание */
    OP_REPLY,         /* arg — строка в текущее текстовое окно */
    OP_TIME,          /* выставить время и дату сборки прошивки */
    OP_IMG,           /* попросить у ПК следующую картинку из pics_to_demo */
    OP_TTS,           /* попросить ПК произнести фразы для микрофона */
    OP_AUDIO,         /* попросить ПК подать звук для осциллографа */
} demo_op_t;

typedef struct {
    uint16_t    wait_ms;   /* сколько держать сцену ПОСЛЕ выполнения шага */
    uint8_t     op;
    const char *arg;
    int16_t     x, y;
} demo_step_t;

#define CAP_TITLE \
    "STM32F411 - ILI9341 320x240\n" \
    "LVGL 9.0 - тач XPT2046\n" \
    "\n" \
    "ДЕМОНСТРАЦИЯ ПРОЕКТА\n" \
    "\n" \
    "SPI 48 МГц + DMA - 3D на голом C"
#define CAP_MENU \
    "Меню режимов\n" \
    "переключение касанием, без перезагрузки"
#define CAP_CLOCK \
    "Часы\n" \
    "время и дата, установка по UART"
#define CAP_CUBE \
    "Вращающийся куб\n" \
    "полная перерисовка 320x240: 37 мс (~26 FPS)\n" \
    "SPI 48 МГц, DMA, 5.5 МБ/с"
#define CAP_COLORS \
    "Цвета\n" \
    "8 полос: порядок байт RGB565 свопается в flush_cb"
#define CAP_KEYBOARD \
    "Клавиатура\n" \
    "латиница и кириллица, два регистра\n" \
    "Shift действует на один следующий символ\n" \
    "стрелка вправо - отправить"
#define CAP_AUDIO \
    "Визуализация звука\n" \
    "микрофон INMP441 по I2S3: PB3 BCLK, PA15 WS, PB5 SD\n" \
    "плата просит ПК подать звук - на экране его форма"

#define CAP_ASR \
    "Ассистент\n" \
    "плата просит ПК произнести фразы\n" \
    "микрофон слышит, Vosk распознаёт, текст возвращается по USB"

#define CAP_IMG \
    "Картинки с ПК\n" \
    "демо просит кадр, ПК шлёт из photos/pics_to_demo\n" \
    "RGB565 полосами по COBS"

#define CAP_TEXT \
    "Экран хоста\n" \
    "текст с ПК, шрифт 18 px, кириллица и латиница"

#define CAP_CALIB \
    "Калибровка тача\n" \
    "сетка 5x4, билинейная интерполяция\n" \
    "средняя ошибка 2.4 px"
#define CAP_UART \
    "Управление по UART\n" \
    "команды CMD:... и эмуляция касаний\n" \
    "маркер показывает точку нажатия"
#define CAP_FINAL \
    "Готово\n" \
    "\n" \
    "меню - часы - куб - клавиатура - калибровка\n" \
    "управление по UART и эмуляция тача\n" \
    "\n" \
    "Спасибо за внимание"

static const demo_step_t demo_steps[] = {
    /* 1. Титул */
    { DEMO_TITLE_MS,    OP_CAPTION, CAP_TITLE, 0, 0 },

    /* 2. Меню */
    { DEMO_CAPTION_MS,  OP_CAPTION, CAP_MENU, 0, 0 },
    { DEMO_MENU_MS,     OP_MODE,    "menu", 0, 0 },

    /* 3. Часы */
    { DEMO_CAPTION_MS,  OP_CAPTION, CAP_CLOCK, 0, 0 },
    { 0,                OP_TIME,    NULL, 0, 0 },   /* время сборки - до показа */
    { DEMO_CLOCK_MS,    OP_MODE,    "clock", 0, 0 },

    /* 4. Куб */
    { DEMO_CAPTION_MS,  OP_CAPTION, CAP_CUBE, 0, 0 },
    { DEMO_CUBE_MS,     OP_MODE,    "cube", 0, 0 },

    /* 5. Цветовые полосы */
    /* Цвета из сценария убраны - сцена не показывает ничего нового */

    { DEMO_CAPTION_MS,  OP_CAPTION, CAP_AUDIO, 0, 0 },
    { DEMO_AUDIO_MS,    OP_MODE,    "audio", 0, 0 },
    { DEMO_AUDIO_MS,    OP_AUDIO,   NULL, 0, 0 },

    { DEMO_CAPTION_MS,  OP_CAPTION, CAP_ASR, 0, 0 },
    { DEMO_TAP_GAP_MS,  OP_MODE,    "asr", 0, 0 },
    { DEMO_TTS_MS,      OP_TTS,     NULL, 0, 0 },
    { DEMO_TAP_GAP_MS,  OP_MODE,    "menu", 0, 0 },   /* выходим из ассистента */

    { DEMO_CAPTION_MS,  OP_CAPTION, CAP_TEXT, 0, 0 },
    { DEMO_TAP_GAP_MS,  OP_MODE,    "text", 0, 0 },
    { DEMO_REPLY_MS,    OP_REPLY,   "Экран хоста: текст с ПК\n", 0, 0 },
    { DEMO_REPLY_MS,    OP_REPLY,   "Host screen: text from PC\n", 0, 0 },
    { DEMO_REPLY_MS,    OP_REPLY,   "Кириллица и English вместе\n", 0, 0 },

    /* Картинки с ПК: каждая сцена просит следующую */
    { DEMO_CAPTION_MS,  OP_CAPTION, CAP_IMG, 0, 0 },
    { DEMO_IMG_MS,      OP_IMG,     NULL, 0, 0 },
    { DEMO_IMG_MS,      OP_IMG,     NULL, 0, 0 },
    { DEMO_IMG_MS,      OP_IMG,     NULL, 0, 0 },

    /* 6. Клавиатура: набор «привет», отправка стрелкой, ответ хоста */
    { DEMO_CAPTION_MS,  OP_CAPTION, CAP_KEYBOARD, 0, 0 },
    { DEMO_TAP_GAP_MS,  OP_MODE,    "keyboard", 0, 0 },
    { DEMO_TAP_GAP_MS,  OP_DOT,     "1", 0, 0 },
    { DEMO_TAP_GAP_MS,  OP_TAP,     NULL, 28, 225 },   /* РУС */
    { DEMO_TAP_GAP_MS,  OP_TAP,     NULL, 114, 165 },  /* п */
    { DEMO_TAP_GAP_MS,  OP_TAP,     NULL, 139, 165 },  /* р */
    { DEMO_TAP_GAP_MS,  OP_TAP,     NULL, 135, 195 },  /* и */
    { DEMO_TAP_GAP_MS,  OP_TAP,     NULL, 63, 165 },   /* в */
    { DEMO_TAP_GAP_MS,  OP_TAP,     NULL, 126, 135 },  /* е */
    { DEMO_TAP_GAP_MS,  OP_TAP,     NULL, 160, 195 },  /* т */
    { DEMO_TAP_GAP_MS,  OP_DOT,     "0", 0, 0 },
    { DEMO_TAP_GAP_MS,  OP_TAP,     NULL, 257, 225 },  /* → отправить */
    { DEMO_TAP_GAP_MS,  OP_REPLY,   "Привет! Вижу тебя.\n", 0, 0 },
    { DEMO_KEYBOARD_MS, OP_REPLY,   "Набрано на устройстве - ответ по UART.\n", 0, 0 },

    /* 7. Калибровка */
    { DEMO_CAPTION_MS,  OP_CAPTION, CAP_CALIB, 0, 0 },
    { DEMO_CALIB_MS,    OP_MODE,    "calib", 0, 0 },

    /* 8. Эмуляция касаний по «командам» */
    { DEMO_CAPTION_MS,  OP_CAPTION, CAP_UART, 0, 0 },
    { DEMO_TAP_GAP_MS,  OP_MODE,    "uart", 0, 0 },
    { DEMO_TAP_GAP_MS,  OP_DOT,     "1", 0, 0 },
    { DEMO_TAP_GAP_MS * 2, OP_TAP,  NULL, 160, 53 },   /* Часы */
    { DEMO_TAP_GAP_MS,  OP_MODE,    "menu", 0, 0 },
    { DEMO_TAP_GAP_MS * 2, OP_TAP,  NULL, 160, 91 },   /* Куб */
    { DEMO_TAP_GAP_MS,  OP_DOT,     "0", 0, 0 },
    { DEMO_UART_MS,     OP_MODE,    "menu", 0, 0 },

    /* 9. Финал */
    { DEMO_FINAL_MS,    OP_CAPTION, CAP_FINAL, 0, 0 },
    { 0,                OP_MODE,    "menu", 0, 0 },
};

#define DEMO_STEPS (sizeof(demo_steps) / sizeof(demo_steps[0]))

/* --------------------------------------------------------------------------
 * Планировщик
 * ------------------------------------------------------------------------ */

static lv_timer_t *demo_timer;
static uint32_t    demo_idx;      /* индекс следующего шага */
static uint32_t    demo_ts;       /* когда выполнен предыдущий шаг */
static int         demo_running;
static int         demo_paused;   /* 1 - сценарий заморожен (пауза) */
static int         demo_busy;     /* 1 - демо само переключает экран */

static void demo_log(const char *what)
{
    char b[72];
    int n = snprintf(b, sizeof(b), "[DEMO] t=%lu %s\r\n",
                     (unsigned long)HAL_GetTick(), what);
    if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)(uint16_t)n);
}

int ui_demo_busy(void)
{
    return demo_busy;
}

int ui_demo_active(void)
{
    return demo_running;
}

void ui_demo_stop(void)
{
    if (demo_timer) {
        lv_timer_delete(demo_timer);
        demo_timer = NULL;
    }
    demo_running = 0;
    demo_paused = 0;
    demo_busy = 0;
    ui_touch_vis_enable(0);
}

/* Пауза: сдвигаем отметку времени на каждом такте, чтобы шаг не «дозрел».
 * Продолжение - просто снять флаг: текущая сцена доиграет свой wait_ms. */
void ui_demo_pause(int on)
{
    if (!demo_running) return;
    demo_paused = on ? 1 : 0;
    demo_ts = HAL_GetTick();
    demo_log(demo_paused ? "pause" : "resume");
}

int ui_demo_paused(void) { return demo_paused; }

/* Начать сценарий заново: сброс на первый шаг. */
void ui_demo_restart(void)
{
    ui_demo_start();
}

/* Время сборки: в автономном режиме других часов у платы нет (RTC не
 * настроен, батарейки нет). Пользователь может поправить командой CMD:time. */
static void demo_set_build_time(void)
{
    /* Если время уже выставили командой CMD:time - не перебиваем:
     * в кадре должно быть настоящее время, а не момент сборки. */
    if (clock_time_is_set()) return;

    static const char months[] = "JanFebMarAprMayJunJulAugSepOctNovDec";
    static const uint8_t mdays[] = {31,28,31,30,31,30,31,31,30,31,30,31};

    const char *d = __DATE__;      /* "Dec  1 2026" */
    const char *t = __TIME__;      /* "16:01:16"    */
    char mon[4] = {0};
    int day = 1, year = 2026, h = 0, mi = 0, sec = 0;

    if (sscanf(d, "%3s %d %d", mon, &day, &year) != 3) return;
    if (sscanf(t, "%d:%d:%d", &h, &mi, &sec) != 3) return;

    /* "JanFebMar..." - по 3 буквы на месяц, поэтому шаг 3 (был ошибочно 4,
     * из-за чего "Dec" не находился и месяц оставался январём). */
    int month = 1;
    for (int i = 0; i < 36; i += 3) {
        if (strncmp(mon, months + i, 3) == 0) { month = i / 3 + 1; break; }
    }
    (void)mdays;
    clock_set_date(day, month, year);
    clock_set_time(h, mi, sec);
}

static void demo_run_step(const demo_step_t *st)
{
    demo_busy = 1;
    switch (st->op) {
    case OP_CAPTION:
        ui_show_bigtext();
        chat_show_text(st->arg);
        break;

    case OP_MODE:
        /* Смена режима — сообщаем ПК: он играет комментарий к этому режиму
         * (синхронно со сменой экрана, без опоры на тайминги). */
        {
            char b[48];
            int n = snprintf(b, sizeof(b), "[DEMO] mode=%s\r\n", st->arg);
            if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        }
        if      (strcmp(st->arg, "menu") == 0)     ui_show_menu();
        else if (strcmp(st->arg, "uart") == 0)     ui_show_menu();
        else if (strcmp(st->arg, "clock") == 0)    ui_show_clock();
        else if (strcmp(st->arg, "cube") == 0)     ui_show_cube();
        else if (strcmp(st->arg, "colors") == 0)   ui_show_colors();
        else if (strcmp(st->arg, "keyboard") == 0) ui_show_keyboard();
        else if (strcmp(st->arg, "calib") == 0)    ui_show_touch_calib();
        else if (strcmp(st->arg, "audio") == 0) {
            ui_show_audio();
            ui_audio_set_mode(3);      /* осциллограф + спектр: видно и форму, и тон */
        }
        else if (strcmp(st->arg, "asr") == 0)      ui_show_asr();
        else if (strcmp(st->arg, "text") == 0)     ui_show_bigtext();
        break;

    case OP_DOT:
        ui_touch_vis_enable(st->arg[0] == '1');
        break;

    case OP_TAP:
        lvgl_touch_sim_press(st->x, st->y, 120);
        break;

    case OP_AUDIO:
        /* Просим ПК подать звук в динамики — осциллографу будет что показать. */
        chat_send("[DEMO] audio");
        break;

    case OP_TTS:
        /* ПК произнесёт фразы, микрофон их услышит, Vosk распознает и
         * вернёт текст на этот же экран (tools/demo_tts.py). */
        chat_send("[DEMO] tts");
        break;

    case OP_IMG:
        /* Просим у ПК картинку: строка уходит в лог, ПК видит её и шлёт
         * следующую из photos/pics_to_demo (tools/demo_pics.py). */
        chat_send("[DEMO] img");
        break;

    case OP_REPLY:
        chat_show_text(st->arg);
        break;

    case OP_TIME:
        demo_set_build_time();
        break;

    default:
        break;
    }
    demo_busy = 0;
}

static void demo_execute_next(void)
{
    if (demo_idx >= DEMO_STEPS) {
        demo_log("done");
        chat_send("[DEMO] mode=final");
        demo_running = 0;
        ui_demo_stop();
        demo_busy = 1;          /* финальный переход в меню не должен
                                 * отменять... уже остановленное демо */
        ui_show_menu();
        demo_busy = 0;
        return;
    }

    demo_run_step(&demo_steps[demo_idx]);
    demo_ts = HAL_GetTick();
    demo_idx++;
}

static void demo_tick_cb(lv_timer_t *t)
{
    (void)t;
    if (!demo_running) return;

    if (demo_paused) {
        demo_ts = HAL_GetTick();   /* шаг не дозревает, пока пауза */
        return;
    }

    /* Выход по касанию пальцем: проверяем реальный тач, не эмуляцию. */
    if (HAL_GPIO_ReadPin(T_IRQ_GPIO_Port, T_IRQ_Pin) == GPIO_PIN_RESET) {
        demo_log("exit by touch");
        demo_running = 0;
        ui_demo_stop();
        ui_show_menu();
        return;
    }

    if (demo_idx == 0) return;                 /* ещё ничего не выполняли */

    uint32_t wait = demo_steps[demo_idx - 1].wait_ms;
    if (HAL_GetTick() - demo_ts >= wait) demo_execute_next();
}

void ui_demo_start(void)
{
    ui_demo_stop();
    demo_paused = 0;
    demo_idx = 0;
    demo_ts = HAL_GetTick();
    demo_running = 1;
    demo_log("start");
    demo_execute_next();      /* первый шаг - сразу */
    demo_timer = lv_timer_create(demo_tick_cb, DEMO_TICK_MS, NULL);
}

/**
 * @file uart_chat.c
 * @brief Приём строк по USART1 и вывод в поле ввода LVGL.
 */

#include "uart_chat.h"
#include "usart.h"
#include "ui_menu.h"
#include "lvgl_touchscreen.h"
#include "lvgl_port.h"   /* clock_set_time/date */
#include "ui_demo.h"
#include "audio_screen.h"
#include "touchscreen.h"
#include "config_store.h"
#include "mic_i2s.h"
#include "link_peer.h"
#include "cmd_bin.h"
#include "ui_image.h"
#include "config.h"
#include "es8311.h"

#if ENABLE_USB_CDC
#include "usbd_cdc_if.h"
#endif

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* 512000 бод = ~51200 байт/с, а полная перерисовка экрана занимает ~37 мс.
 * На 256 байтах буфер переполнялся за 5 мс, и при выводе текста во время
 * отрисовки терялись байты (в логе появлялись битые символы). */
#define RX_RING           8192

static volatile uint8_t  ring[RX_RING];
static volatile uint16_t ring_head;
static volatile uint16_t ring_tail;
static uint8_t           rx_byte;

static lv_obj_t *sink_ta;
static uint8_t  mic_mark_active;     /* временная строка-приглашение */
static uint32_t mic_mark_prefix_len; /* байт текста до приглашения */
static volatile uint32_t rx_total;   /* принято байт */
static volatile uint32_t rx_errors;  /* ошибки UART (ORE/FE/NE) */
static volatile uint32_t rx_dropped; /* потеряно при переполнении кольца */

void chat_init(void)
{
    ring_head = ring_tail = 0;
#if ENABLE_UART_RX
    HAL_UART_Receive_IT(&huart1, &rx_byte, 1);
#endif
}

void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)
{
#if ENABLE_PEER_UART
    /* USART2 — линк со вторым МК, у него свой разбор кадров */
    if (huart->Instance == USART2) {
        extern void PEER_OnRxByte(uint8_t b);
        PEER_OnRxByte(rx_byte);
        return;
    }
#endif
    if (huart->Instance == USART1) {
        uint16_t next = (uint16_t)((ring_head + 1) % RX_RING);
        if (next != ring_tail) {          /* при переполнении байт теряем */
            ring[ring_head] = rx_byte;
            ring_head = next;
        }
        rx_total++;
        HAL_UART_Receive_IT(&huart1, &rx_byte, 1);
    }
}

/* Ошибки приёма (переполнение/кадрирование/шум): без этой обработки HAL
 * после первой же ошибки перестаёт принимать, и RX «умирает» молча. */
void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart)
{
    if (huart->Instance == USART1) {
        rx_errors++;
        __HAL_UART_CLEAR_OREFLAG(huart);
        huart->ErrorCode = HAL_UART_ERROR_NONE;
        HAL_UART_Receive_IT(&huart1, &rx_byte, 1);
    }
}

/* Положить принятые байты в кольцо. Вызывается из CDC-колбэка (контекст
 * прерывания USB), поэтому только буферизация — разбор делает chat_poll
 * в главном цикле, LVGL из прерывания трогать нельзя. */
void chat_feed(const uint8_t *data, uint32_t len)
{
    for (uint32_t i = 0; i < len; i++) {
        uint16_t next = (uint16_t)((ring_head + 1) % RX_RING);
        if (next != ring_tail) {
            ring[ring_head] = data[i];
            ring_head = next;
            rx_total++;
        } else {
            rx_dropped++;
        }
    }
}

static void chat_remove_mic_mark(void)
{
    if (!mic_mark_active || !sink_ta) return;
    const char *cur = lv_textarea_get_text(sink_ta);
    while (cur && strlen(cur) > mic_mark_prefix_len) {
        lv_textarea_delete_char(sink_ta);
        cur = lv_textarea_get_text(sink_ta);
    }
    mic_mark_active = 0;
    mic_mark_prefix_len = 0;
}

/* Временная строка-приглашение (например «.»): следующая обычная строка
 * удалит её и встанет на её место. */
void chat_text_mic_marker(const char *text)
{
    if (!text || !*text || !sink_ta) return;
    chat_remove_mic_mark();
    const char *cur = lv_textarea_get_text(sink_ta);
    mic_mark_prefix_len = cur ? (uint32_t)strlen(cur) : 0;
    lv_textarea_add_text(sink_ta, text);
    lv_textarea_add_char(sink_ta, '\n');
    lv_textarea_set_cursor_pos(sink_ta, LV_TEXTAREA_CURSOR_LAST);
    mic_mark_active = 1;
}

void chat_set_sink(lv_obj_t *ta)
{
    sink_ta = ta;
    mic_mark_active = 0;
    mic_mark_prefix_len = 0;
}

/* Команды по UART: строка "CMD:<режим>" переключает экран.
 * Пишем в лог, чтобы было видно, что команда принята. */
static void chat_poll_body(void);

static void handle_cmd(const char *cmd)
{
    const char *name = "?";

    /* Любая команда хоста означает внешнее управление — автономное демо
     * уступает (кроме команды запуска самого демо). */
    if (ui_demo_active() && strncmp(cmd, "demo", 4) != 0) {
        ui_demo_stop();
    }

    /* Идентификация платы для выбора порта на хосте. */
    if (strcmp(cmd, "id") == 0) {
        static const char bid[] = "BOARD:STM32F411\r\n";
        chat_send_raw((const uint8_t *)bid, (uint32_t)sizeof(bid) - 1);
        return;
    }
    if (strcmp(cmd, "es8311") == 0) {
        char b[96];
        int n = snprintf(b, sizeof(b), "[ES8311] ready=%d\r\n",
                         ES8311_IsReady());
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }
    if (strcmp(cmd, "esregs") == 0) {
        ES8311_ReportRegs();
        return;
    }
    if (strncmp(cmd, "espga", 5) == 0) {
        int pga = atoi(cmd + 5);
        if (ES8311_SetPGA(pga) != 0) chat_send("[ES8311] PGA: ошибка (0..10)");
        else ES8311_ReportRegs();
        return;
    }
    if (strncmp(cmd, "esadc", 5) == 0) {
        int sc = atoi(cmd + 5);
        if (ES8311_SetAdcScale(sc) != 0) chat_send("[ES8311] ADC: ошибка (0..7)");
        else ES8311_ReportRegs();
        return;
    }
    if (strncmp(cmd, "esreg", 5) == 0) {
        char *p = cmd + 5;
        while (*p == ' ') p++;
        char *end = NULL;
        long reg = strtol(p, &end, 0);
        if (end == p || reg < 0 || reg > 0xFF) {
            chat_send("[ES8311] esreg: нужен адрес 0..0xFF");
            return;
        }
        while (*end == ' ') end++;
        if (*end == '\0') {
            uint8_t v = 0;
            if (ES8311_ReadReg((uint8_t)reg, &v) == 0) {
                char b[64];
                int n = snprintf(b, sizeof(b), "ES8311:REG 0x%02lX=0x%02X\r\n", reg, v);
                if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
            } else chat_send("[ES8311] чтение не удалось");
            return;
        }
        char *end2 = NULL;
        long val = strtol(end, &end2, 0);
        if (end2 == end || val < 0 || val > 0xFF) {
            chat_send("[ES8311] esreg: значение 0..0xFF");
            return;
        }
        if (ES8311_WriteReg((uint8_t)reg, (uint8_t)val) != 0)
            chat_send("[ES8311] запись не удалась");
        else {
            char b[64];
            int n = snprintf(b, sizeof(b), "ES8311:REG 0x%02lX=0x%02X\r\n", reg, val);
            if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        }
        return;
    }
    if (strncmp(cmd, "tonevol", 7) == 0) {
        MIC_ToneSetVol(atoi(cmd + 7));
        return;
    }
    if (strncmp(cmd, "tone", 4) == 0) {
        const char *a = cmd + 4;
        while (*a == ' ') a++;
        if (strncmp(a, "off", 3) == 0) {
            MIC_ToneOff();
            return;
        }
        if (strncmp(a, "on", 2) == 0) {
            int freq = 1000, vol = 0;
            if (sscanf(a + 2, "%d %d", &freq, &vol) < 1) freq = 1000;
            MIC_ToneOn(freq, vol > 0 ? vol : -1);
            return;
        }
        int freq = 1000, ms = 500;
        if (sscanf(a, "%d %d", &freq, &ms) < 1) { freq = 1000; ms = 500; }
        MIC_PlayTone(freq, ms);
        return;
    }
    if (strcmp(cmd, "audioparams") == 0) {
        char b[80];
        int n = snprintf(b, sizeof(b), "[AUDIO] rate=%d notch=0 vol=%d\r\n",
                         BOARD_SAMPLE_RATE, MIC_AudioGetVol());
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }
    if (strncmp(cmd, "audiosave", 9) == 0) {
        int vol = MIC_AudioGetVol(), gain = 5, pga = 6, adc = 4, chan = 0x18;
        int n = sscanf(cmd + 9, "%d %d %d %d %d", &vol, &gain, &pga, &adc, &chan);
        if (n < 4) {
            chat_send("[AUDIO] audiosave: нужна строка vol gain pga adc [chan]\r\n");
            return;
        }
        if (vol < 0) vol = 0; if (vol > 100) vol = 100;
        if (gain < 0) gain = 0; if (gain > 6) gain = 6;
        if (pga < 0) pga = 0; if (pga > 10) pga = 10;
        if (adc < 0) adc = 0; if (adc > 7) adc = 7;
        if (chan < 0) chan = 0; if (chan > 0x3F) chan = 0x18;
        MIC_AudioSetVol(vol);
        MIC_SetGainShift(gain);
        ES8311_SetPGA(pga);
        ES8311_SetAdcScale(adc);
        ES8311_WriteReg(0x44, (uint8_t)chan);
        int saved = cfg_audio_save_all((uint8_t)vol, (uint8_t)gain,
                                       (uint8_t)pga, (uint8_t)adc, (uint8_t)chan);
        char b[128];
        int k = snprintf(b, sizeof(b),
                         "[AUDIO] saved=%d vol=%d gain=%d pga=%d adc=%d chan=0x%02X\r\n",
                         saved, vol, gain, pga, adc, (unsigned)chan);
        if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
        return;
    }
    if (strncmp(cmd, "audiovol", 8) == 0) {
        const char *arg = cmd + 8;
        while (*arg == ' ') arg++;
        int vol = MIC_AudioGetVol();
        char flags[16] = {0};
        int parsed = sscanf(arg, "%d %15s", &vol, flags);
        int save = 0;
        if (parsed < 1 && strncmp(arg, "save", 4) == 0) {
            save = 1;
        } else if (parsed >= 1 && strcmp(flags, "save") == 0) {
            save = 1;
        }
        if (vol < 0) vol = 0;
        if (vol > 100) vol = 100;
        MIC_AudioSetVol(vol);
        int saved = -1;
        if (save) saved = cfg_audio_vol_save((uint8_t)vol);
        char b[96];
        int n = snprintf(b, sizeof(b), "[AUDIO] vol=%d saved=%d\r\n",
                         MIC_AudioGetVol(), saved);
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }
    if (strcmp(cmd, "info") == 0) {
        char b[256];
        int n = snprintf(b, sizeof(b),
            "INFO:{\"board\":\"STM32F411\",\"name\":\"%s\","
            "\"hw\":\"%s\",\"fw\":\"%s\","
            "\"uid\":\"%08lX%08lX%08lX\",\"rate\":%d}\r\n",
            BOARD_NAME, BOARD_HW, FW_VERSION,
            (unsigned long)HAL_GetUIDw0(),
            (unsigned long)HAL_GetUIDw1(),
            (unsigned long)HAL_GetUIDw2(), BOARD_SAMPLE_RATE);
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }
    if (strncmp(cmd, "micmark", 7) == 0) {
        const char *arg = cmd + 7;
        while (*arg == ' ') arg++;
        chat_text_mic_marker(arg);
        return;
    }

    /* эмуляция тачскрина: tap X Y | down X Y | up */
    if (strncmp(cmd, "tap ", 4) == 0 || strncmp(cmd, "down ", 5) == 0) {
        int is_down = (cmd[0] == 'd');
        const char *args = cmd + (is_down ? 5 : 4);
        int x = 0, y = 0;
        if (sscanf(args, "%d %d", &x, &y) != 2) {
            static const char bad[] = "[CMD] touch: нужно X Y\r\n";
            chat_send_raw((const uint8_t *)bad, (uint32_t)sizeof(bad) - 1);
            return;
        }
        lvgl_touch_sim_press(x, y, is_down ? 0 : 120);
        char b[64];
        int n = snprintf(b, sizeof(b), "[CMD] touch %s %d,%d\r\n",
                         is_down ? "down" : "tap", x, y);
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }
    if (strcmp(cmd, "up") == 0) {
        lvgl_touch_sim_release();
        static const char ok[] = "[CMD] touch up\r\n";
        chat_send_raw((const uint8_t *)ok, (uint32_t)sizeof(ok) - 1);
        return;
    }

    /* время и дата часов: CMD:time 12:34:56 | CMD:date 01.12.2026
     * без аргумента — отдать текущее состояние */
    if (strncmp(cmd, "time", 4) == 0) {
        const char *arg = cmd + 4;
        while (*arg == ' ') arg++;
        int hh, mm, ss = 0;
        char b[64];
        int n;
        if (sscanf(arg, "%d:%d:%d", &hh, &mm, &ss) >= 2) {
            clock_set_time(hh, mm, ss);
            clock_get_datetime(&hh, &mm, &ss, NULL, NULL, NULL);
            n = snprintf(b, sizeof(b), "[CMD] time %02d:%02d:%02d\r\n", hh, mm, ss);
        } else {
            clock_get_datetime(&hh, &mm, &ss, NULL, NULL, NULL);
            n = snprintf(b, sizeof(b), "[CMD] time is %02d:%02d:%02d\r\n", hh, mm, ss);
        }
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }

    if (strncmp(cmd, "date", 4) == 0) {
        const char *arg = cmd + 4;
        while (*arg == ' ') arg++;
        int dd, mo, yy;
        char b[64];
        int n;
        if (sscanf(arg, "%d.%d.%d", &dd, &mo, &yy) == 3) {
            clock_set_date(dd, mo, yy);
            clock_get_datetime(NULL, NULL, NULL, &dd, &mo, &yy);
            n = snprintf(b, sizeof(b), "[CMD] date %02d.%02d.%04d\r\n", dd, mo, yy);
        } else {
            clock_get_datetime(NULL, NULL, NULL, &dd, &mo, &yy);
            n = snprintf(b, sizeof(b), "[CMD] date is %02d.%02d.%04d\r\n", dd, mo, yy);
        }
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }

    /* Диагностика энергонезависимой калибровки:
     *   calsave  — записать текущую таблицу во флеш (проверка записи)
     *   calreset — стереть пользовательскую, вернуть заводскую
     *   calinfo  — что сейчас действует и есть ли запись во флеше */
    if (strcmp(cmd, "calsave") == 0) {
        float rx[TG_NY][TG_NX], ry[TG_NY][TG_NX];
        Touchscreen_GetCalGrid(rx, ry);
        int ok = Touchscreen_SaveCalGrid(rx, ry);
        char b[80];
        int n = snprintf(b, sizeof(b), "[CMD] calsave %s (%d байт, сектор 7)\r\n",
                         ok ? "ok" : "FAIL", CFG_CAL_BYTES);
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }
    if (strcmp(cmd, "calreset") == 0) {
        cfg_cal_erase();
        Touchscreen_CalUseDefault();
        static const char ok[] = "[CMD] calreset ok, снова заводская\r\n";
        chat_send_raw((const uint8_t *)ok, (uint32_t)sizeof(ok) - 1);
        return;
    }
    if (strcmp(cmd, "micrun") == 0) {
        MIC_Run(1);
        return;
    }
    if (strcmp(cmd, "micstop") == 0) {
        MIC_Run(0);
        return;
    }
    if (strncmp(cmd, "micdiv", 6) == 0) {
        int div = 75, odd = 0;
        sscanf(cmd + 6, "%d %d", &div, &odd);
        MIC_SetDiv((uint32_t)div, (uint32_t)odd);
        return;
    }
    if (strncmp(cmd, "micstream", 9) == 0) {
        const char *arg = cmd + 9;
        while (*arg == ' ') arg++;
        MIC_SetStream((*arg && *arg != '0') ? 1 : 0);
        return;
    }
    if (strncmp(cmd, "miccomb", 7) == 0) {
        const char *arg = cmd + 7;
        while (*arg == ' ') arg++;
        MIC_SetComb((*arg && *arg != '0') ? 1 : 0);
        return;
    }
    if (strcmp(cmd, "micseq") == 0) {
        MIC_ReportSeq();
        return;
    }
    if (strncmp(cmd, "micdma", 6) == 0) {
        MIC_DumpDma((uint32_t)atoi(cmd + 6));
        return;
    }
    if (strncmp(cmd, "micrawall", 9) == 0) {
        MIC_SetRawAll(atoi(cmd + 9));
        chat_send("[MIC] режим сырых кусков");
        return;
    }
    if (strncmp(cmd, "micraw", 6) == 0) {
        MIC_RawChunk((uint32_t)atoi(cmd + 6));
        return;
    }
    if (strncmp(cmd, "micrec", 6) == 0) {
        MIC_RecordHex((uint32_t)atoi(cmd + 6));
        return;
    }
    if (strcmp(cmd, "micdump") == 0) {
        MIC_DumpStream();
        return;
    }
    if (strncmp(cmd, "micgain", 7) == 0) {
        MIC_SetGainShift(atoi(cmd + 7));
        return;
    }
    if (strncmp(cmd, "michalf", 7) == 0) {
        MIC_SetHalf(atoi(cmd + 7));
        return;
    }
    if (strcmp(cmd, "micpoll") == 0) {
        MIC_PollCapture();
        return;
    }
    if (strcmp(cmd, "micfreq") == 0) {
        MIC_MeasureFreq();
        return;
    }
    if (strcmp(cmd, "micpins") == 0) {
        MIC_PinActivity();
        return;
    }
    if (strncmp(cmd, "micpol", 6) == 0) {
        int edge = 0, bits = 16;
        sscanf(cmd + 6, "%d %d", &edge, &bits);
        MIC_Reinit(edge, bits);
        chat_send("[MIC] переинициализирован");
        return;
    }
    if (strcmp(cmd, "mic") == 0) {
        MIC_Report();
        return;
    }
    if (strcmp(cmd, "asr") == 0) {
        ui_show_asr();
        chat_send("[CMD] ассистент");
        return;
    }
    if (strcmp(cmd, "audio") == 0) {
        ui_show_audio();
        chat_send("[CMD] аудио");
        return;
    }
    if (strcmp(cmd, "ticktest") == 0) {
        ui_tick_report();
        return;
    }
    if (strcmp(cmd, "uitime") == 0) {
        ui_perf_report();
        return;
    }
    if (strcmp(cmd, "demopause") == 0 || strncmp(cmd, "demopause ", 10) == 0) {
        int on = (cmd[9] == '\0') ? 1 : atoi(cmd + 10);
        ui_demo_pause(on);
        chat_send(on ? "[CMD] демо на паузе" : "[CMD] демо продолжено");
        return;
    }
    if (strcmp(cmd, "demorestart") == 0) {
        ui_demo_restart();
        chat_send("[CMD] демо заново");
        return;
    }
    if (strncmp(cmd, "textfont", 8) == 0) {
        ui_host_set_font(atoi(cmd + 8));
        char b[64];
        int n = snprintf(b, sizeof(b), "[CMD] шрифт экрана: %d px\r\n",
                         ui_host_get_font() ? 18 : 14);
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }
    if (strncmp(cmd, "led", 3) == 0) {
        MIC_LedTest(atoi(cmd + 3));
        return;
    }
    if (strncmp(cmd, "audioperiod", 11) == 0) {
        ui_audio_set_period(atoi(cmd + 11));
        char b[64];
        int n = snprintf(b, sizeof(b), "[CMD] аудио: период %d мс\r\n",
                         ui_audio_get_period());
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }
    if (strcmp(cmd, "audiotime") == 0) {
        ui_audio_report();
        return;
    }
    if (strncmp(cmd, "audioviz", 8) == 0) {
        int m = atoi(cmd + 8);
        ui_audio_set_mode(m);
        char b[64];
        int n = snprintf(b, sizeof(b), "[CMD] аудио: вариант %d\r\n",
                         ui_audio_get_mode());
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }
    if (strcmp(cmd, "peer") == 0) {
        peer_stats_t st;
        PEER_GetStats(&st);
        char b[160];
        int n = snprintf(b, sizeof(b),
                         "[PEER] USART2 %u бод: принято %lu, отправлено %lu, "
                         "ошибок rx %lu / tx %lu\r\n",
                         (unsigned)PEER_UART_BAUD,
                         (unsigned long)st.rx_frames, (unsigned long)st.tx_frames,
                         (unsigned long)st.rx_errors, (unsigned long)st.tx_errors);
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }
    if (strcmp(cmd, "peerping") == 0) {
        int rc = PEER_Send(PEER_OP_PING, NULL, 0);
        chat_send(rc == 0 ? "[PEER] PING отправлен" : "[PEER] не отправилось");
        return;
    }
    if (strcmp(cmd, "mem") == 0) {
        lv_mem_monitor_t m;
        lv_mem_monitor(&m);
        char b[160];
        int n = snprintf(b, sizeof(b),
                         "[MEM] total=%lu free=%lu biggest=%lu used=%lu%% frag=%lu%% "
                         "max_used=%lu free_blocks=%lu\r\n",
                         (unsigned long)m.total_size, (unsigned long)m.free_size,
                         (unsigned long)m.free_biggest_size, (unsigned long)m.used_pct,
                         (unsigned long)m.frag_pct, (unsigned long)m.max_used,
                         (unsigned long)m.free_cnt);
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }

    /* --- картинка: текстовые обёртки (hex, медленно; основной путь — COBS) --- */
    if (strncmp(cmd, "fillcolor", 9) == 0) {
        int v = 0;
        if (sscanf(cmd + 9, "%x", &v) == 1) {
            ui_image_fill_screen((uint16_t)v);
            chat_send("[IMG] fill ok\r\n");
        }
        return;
    }
    if (strncmp(cmd, "imgbegin", 8) == 0) {
        int w = 0, h = 0;
        if (sscanf(cmd + 8, "%d %d", &w, &h) == 2) {
            ui_image_begin(w, h);
            { char b[40]; int n = snprintf(b, sizeof(b), "[IMG] begin %dx%d\r\n", w, h); if (n > 0) chat_send(b); }
        } else {
            chat_send("[IMG] нужно: CMD:imgbegin W H\r\n");
        }
        return;
    }
    if (strncmp(cmd, "imghex", 6) == 0) {
        const char *q = cmd + 6;
        uint8_t buf[64];
        int n = 0, hi = -1;
        for (; *q && n < (int)sizeof(buf); q++) {
            int v;
            char ch = *q;
            if (ch >= '0' && ch <= '9') v = ch - '0';
            else if (ch >= 'a' && ch <= 'f') v = ch - 'a' + 10;
            else if (ch >= 'A' && ch <= 'F') v = ch - 'A' + 10;
            else continue;
            if (hi < 0) hi = v;
            else { buf[n++] = (uint8_t)((hi << 4) | v); hi = -1; }
        }
        if (n > 0) ui_image_feed(buf, n);
        return;
    }
    if (strcmp(cmd, "imgend") == 0) {
        ui_image_end();
        chat_send("[IMG] end\r\n");
        return;
    }

    if (strcmp(cmd, "calinfo") == 0) {
        char b[96];
        int n = snprintf(b, sizeof(b), "[CMD] calib: %s, флеш: %s\r\n",
                         Touchscreen_CalIsUser() ? "пользовательская" : "заводская",
                         cfg_cal_present() ? "есть запись" : "пусто");
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }

    /* визуализация эмулированного касания: dot on|off */
    if (strncmp(cmd, "dot", 3) == 0) {
        const char *arg = cmd + 3;
        while (*arg == ' ') arg++;
        int on = (strcmp(arg, "on") == 0 || strcmp(arg, "1") == 0);
        ui_touch_vis_enable(on);
        char b[48];
        int n = snprintf(b, sizeof(b), "[CMD] dot %s\r\n", on ? "on" : "off");
        if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        return;
    }

    if (strcmp(cmd, "menu") == 0)          { name = "menu";     ui_show_menu(); }
    else if (strcmp(cmd, "clock") == 0)    { name = "clock";    ui_show_clock(); }
    else if (strcmp(cmd, "cube") == 0)     { name = "cube";     ui_show_cube(); }
    else if (strcmp(cmd, "keyboard") == 0) { name = "keyboard"; ui_show_keyboard(); }
    else if (strcmp(cmd, "calib") == 0)    { name = "calibmenu"; ui_show_calib_menu(); }
    else if (strcmp(cmd, "calibrun") == 0) { name = "calib";    ui_show_touch_calib(); }
    else if (strcmp(cmd, "caltest") == 0)  { name = "caltest";  ui_show_touch_test(); }
    else if (strcmp(cmd, "text") == 0)     { name = "bigtext";  ui_show_bigtext(); }
    else if (strcmp(cmd, "colors") == 0)   { name = "colors";   ui_show_colors(); }
    else if (strcmp(cmd, "demo") == 0)     { name = "demo";     ui_demo_start(); }
    else if (strcmp(cmd, "stopdemo") == 0) { name = "stopdemo"; ui_demo_stop(); ui_show_menu(); }
    else {
        static const char bad[] = "[CMD] unknown\r\n";
        chat_send_raw((const uint8_t *)bad, (uint32_t)sizeof(bad) - 1);
        return;
    }
    char b[48];
    int n = snprintf(b, sizeof(b), "[CMD] %s\r\n", name);
    if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
}

void chat_handle_cmd(const char *cmd)
{
    handle_cmd(cmd);
}

void chat_send_raw(const uint8_t *data, uint32_t len)
{
#if ENABLE_USB_CDC
    if (cdc_is_ready()) {
        /* CDC принимает одну посылку за раз: повторяем, пока не уйдёт,
         * но с ограничением, чтобы не залипнуть навсегда. */
        for (uint32_t i = 0; i < 4000U; i++) {
            if (cdc_send((const char *)data, len)) return;
        }
        return;
    }
#endif
#if ENABLE_UART_TX
    /* Раньше здесь стоял рекурсивный вызов chat_send_raw — бесконечная
     * рекурсия и переполнение стека, если CDC ещё не готов
     * (проявлялось как внезапные сбросы платы при потоке данных). */
    HAL_UART_Transmit(&huart1, data, (uint16_t)len, 100);
#else
    (void)data; (void)len;
#endif
}

void chat_poll(void)
{
    chat_poll_body();
    if (ui_image_pending()) ui_image_flush_pending();
    if (cmd_bin_carry_pending() && !ui_image_pending()) cmd_bin_resume();
}

static void chat_poll_body(void)
{
    static char line[128];
    static int  len;

#if UART_RX_DIAG
    /* диагностика приёма раз в 5 с: видно, доходят ли байты вообще */
    {
        static uint32_t diag_ts;
        uint32_t now = HAL_GetTick();
        if ((now - diag_ts) >= 5000U) {
            diag_ts = now;
            char b[80];
            int n = snprintf(b, sizeof(b), "[UART] rx=%lu err=%lu\r\n",
                             (unsigned long)rx_total, (unsigned long)rx_errors);
            if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
        }
    }
#endif

    while (ring_tail != ring_head) {
        char c = (char)ring[ring_tail];
        ring_tail = (uint16_t)((ring_tail + 1) % RX_RING);

        /* 0x00 в начале кадра — переход на бинарный протокол (COBS) */
        if (cmd_bin_active()) {
            cmd_bin_byte((uint8_t)c);
            len = 0;
            /* полоса набрана — сначала отрисуем, иначе кольцо переполнится */
            if (ui_image_pending()) break;
            continue;
        }
        if (c == '\0') {
            cmd_bin_start();
            len = 0;
            continue;
        }

        if (c == '\r') continue;

        if (c == '\n') {
            if (len > 0) {
                line[len] = '\0';
                if (strncmp(line, "CMD:", 4) == 0) {
                    handle_cmd(line + 4);
                    len = 0;
                    continue;
                }
                /* эхо принятого в лог: видно, что строка дошла и куда попала */
                {
                    char b[160];
                    int n = snprintf(b, sizeof(b), "[RX] t=%lu %s \"%s\"\r\n",
                                     (unsigned long)HAL_GetTick(),
                                     sink_ta ? "->ta" : "NO-SINK", line);
                    if (n > 0) chat_send_raw((const uint8_t *)b, (uint32_t)n);
                }
#if ENABLE_IMAGE_MODE && HOST_SCREEN_COMBINED
                /* «Экран хоста»: картинка и текст делят один экран.
                 * Пришёл текст — уходим из картинки в окно текста. */
                if (ui_image_active()) {
                    ui_image_close();
                    ui_show_bigtext();
                }
#endif
                if (sink_ta) {
                    chat_remove_mic_mark();
                    lv_textarea_add_text(sink_ta, line);
                    lv_textarea_add_char(sink_ta, '\n');
                    /* прокручиваем к концу, чтобы новые строки были видны */
                    lv_textarea_set_cursor_pos(sink_ta, LV_TEXTAREA_CURSOR_LAST);
                }
                len = 0;
            }
            continue;
        }

        if (len < (int)sizeof(line) - 1) line[len++] = c;
    }
}

void chat_show_text(const char *text)
{
#if ENABLE_IMAGE_MODE
    /* В совмещённом режиме «Экран хоста» текст и картинка делят один экран:
     * пришли текстовые данные — уходим из картинки и показываем окно текста. */
    if (ui_image_active()) {
        ui_image_close();
        ui_show_bigtext();
    }
#endif
    if (sink_ta == NULL || text == NULL) return;
    chat_remove_mic_mark();
    lv_textarea_add_text(sink_ta, text);
    lv_textarea_set_cursor_pos(sink_ta, LV_TEXTAREA_CURSOR_LAST);
}

int chat_send_nb(const uint8_t *data, uint32_t len)
{
#if ENABLE_USB_CDC
    if (!cdc_is_ready()) return 0;
    return cdc_send((const char *)data, len);
#else
    (void)data; (void)len;
    return 0;
#endif
}

void chat_send(const char *text)
{
    /* Ответ уходит в тот интерфейс, через который пришла команда: по USB —
     * в CDC (иначе ответы видит только UART, которого может не быть). */
    char buf[192];
    int n = snprintf(buf, sizeof(buf), "MSG: %s\r\n", text ? text : "");
    if (n > 0) chat_send_raw((const uint8_t *)buf, (uint32_t)n);
}

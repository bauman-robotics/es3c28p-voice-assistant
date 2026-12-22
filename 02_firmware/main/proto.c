#include "proto.h"
#include "app_config.h"
#include "cobs.h"
#include "ui.h"
#include "audio.h"
#include "display.h"

#include "driver/usb_serial_jtag.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_err.h"
#include "esp_mac.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/time.h>
#include <time.h>

static const char *TAG = "proto";

#define BIN_MAX_PAYLOAD 1088
#define TEXT_MAX        192

static SemaphoreHandle_t s_tx_mutex;

/* Состояние парсера: общее между текстом и COBS. */
static uint8_t s_bin_raw[BIN_MAX_PAYLOAD];
static uint8_t s_bin_out[BIN_MAX_PAYLOAD];
static int s_bin_len;
static int s_bin_active;
static int64_t s_last_rx_ms;   /* для сброса недополученного COBS-кадра */
static char s_line[TEXT_MAX];
static int s_line_len;

static int64_t now_ms(void)
{
    struct timeval tv;
    gettimeofday(&tv, NULL);
    return (int64_t)tv.tv_sec * 1000 + tv.tv_usec / 1000;
}

int proto_write(const void *data, size_t len, uint32_t timeout_ms)
{
    if (!data || len == 0) {
        return 1;
    }
    TickType_t wait = timeout_ms ? pdMS_TO_TICKS(timeout_ms) : 0;
    if (xSemaphoreTake(s_tx_mutex, wait) != pdTRUE) {
        return 0;
    }
    size_t off = 0;
    while (off < len) {
        int n = usb_serial_jtag_write_bytes((const uint8_t *)data + off, len - off,
                                            timeout_ms ? wait : 0);
        if (n <= 0) {
            break;
        }
        off += (size_t)n;
    }
    xSemaphoreGive(s_tx_mutex);
    return off == len;
}

void proto_send_line(const char *text)
{
    if (!text) {
        return;
    }
    size_t n = strlen(text);
    char buf[320];
    if (n + 2 > sizeof(buf)) {
        n = sizeof(buf) - 2;
    }
    memcpy(buf, text, n);
    buf[n++] = '\r';
    buf[n++] = '\n';
    proto_write(buf, n, 100);
}

/* ------------------------------------------------------------------ */
/* бинарный протокол                                                   */
/* ------------------------------------------------------------------ */
static void bin_reply(uint8_t op, uint8_t status, const uint8_t *data, int n)
{
    uint8_t payload[80];
    uint8_t frame[96];
    int plen = 0;
    payload[plen++] = (uint8_t)(op | 0x80);
    payload[plen++] = status;
    for (int i = 0; i < n && plen < (int)sizeof(payload); i++) {
        payload[plen++] = data[i];
    }
    size_t elen = cobs_encode(payload, (size_t)plen, frame + 1, sizeof(frame) - 2);
    if (elen == 0) {
        return;
    }
    frame[0] = 0;
    frame[1 + elen] = 0;
    proto_write(frame, elen + 2, 100);
}

static void handle_line(const char *line);
static void handle_cmd(const char *cmd);

static void bin_dispatch(const uint8_t *p, int n)
{
    if (n < 1) {
        return;
    }
    switch (p[0]) {
    case 0x01: /* PING */
        bin_reply(0x01, 0, NULL, 0);
        break;
    case 0x02: /* IMG_BEGIN */
        if (n >= 5) {
            int w = p[1] | (p[2] << 8);
            int h = p[3] | (p[4] << 8);
            ui_image_begin(w, h);
            bin_reply(0x02, 0, NULL, 0);
        } else {
            bin_reply(0x02, 2, NULL, 0);
        }
        break;
    case 0x03: /* IMG_DATA */
        ui_image_data(p + 1, n - 1);
        break;
    case 0x04: /* IMG_END */
        ui_image_end();
        bin_reply(0x04, 0, NULL, 0);
        break;
    case 0x05: { /* TEXT */
        char buf[BIN_MAX_PAYLOAD];
        int len = n - 1;
        if (len < 0) len = 0;
        if (len > (int)sizeof(buf) - 1) len = (int)sizeof(buf) - 1;
        memcpy(buf, p + 1, (size_t)len);
        buf[len] = '\0';
        ui_text_append(buf);
        break;
    }
    case 0x07: { /* AUDIO_BEGIN: u32 rate, u16 channels, u16 bits */ 
        if (n >= 9) {
            uint32_t rate = (uint32_t)p[1] | ((uint32_t)p[2] << 8) |
                            ((uint32_t)p[3] << 16) | ((uint32_t)p[4] << 24);
            int ch = p[5] | (p[6] << 8);
            int bits = p[7] | (p[8] << 8);
            if (ch == 1 && bits == 16 && audio_play_begin((int)rate)) {
                bin_reply(0x07, 0, NULL, 0);
            } else {
                bin_reply(0x07, 2, NULL, 0);
            }
        } else {
            bin_reply(0x07, 2, NULL, 0);
        }
        break;
    }
    case 0x08: { /* AUDIO_DATA: s16le mono */
        int count = (n - 1) / 2;
        if (count > 543) count = 543;
        if (count > 0) {
            int16_t pcm[544];
            for (int i = 0; i < count; i++) {
                uint16_t u = (uint16_t)p[1 + 2 * i] | ((uint16_t)p[2 + 2 * i] << 8);
                pcm[i] = (int16_t)u;
            }
            audio_play_queue(pcm, (size_t)count);
        }
        break;
    }
    case 0x09: /* AUDIO_END */
        audio_play_end();
        bin_reply(0x09, 0, NULL, 0);
        break;
    case 0x0A: /* AUDIO_STOP */
        audio_play_stop();
        bin_reply(0x0A, 0, NULL, 0);
        break;
    case 0x06: { /* CMD */
        char buf[192];
        int len = n - 1;
        if (len < 0) len = 0;
        if (len > (int)sizeof(buf) - 1) len = (int)sizeof(buf) - 1;
        memcpy(buf, p + 1, (size_t)len);
        buf[len] = '\0';
        handle_cmd(buf);
        bin_reply(0x06, 0, NULL, 0);
        break;
    }
    default:
        bin_reply(p[0], 3, NULL, 0);
        break;
    }
}

static int cobs_byte(uint8_t b)
{
    if (s_bin_len >= BIN_MAX_PAYLOAD) {
        s_bin_len = 0;
        s_bin_active = (b != 0);
        return 0;
    }
    if (b == 0) {
        int done = 0;
        if (s_bin_len > 0) {
            int n = cobs_decode(s_bin_raw, (size_t)s_bin_len, s_bin_out, sizeof(s_bin_out));
            if (n > 0) {
                bin_dispatch(s_bin_out, n);
                done = 1;
            }
        }
        s_bin_len = 0;
        s_bin_active = 0;
        return done;
    }
    s_bin_raw[s_bin_len++] = b;
    return 0;
}

/* ------------------------------------------------------------------ */
/* текстовые команды                                                   */
/* ------------------------------------------------------------------ */
static void cmd_time(const char *arg)
{
    const char *p = arg;
    while (*p == ' ') p++;
    int hh, mm, ss = 0;
    char b[96];
    time_t now;
    struct tm tm_now;
    if (sscanf(p, "%d:%d:%d", &hh, &mm, &ss) >= 2) {
        now = time(NULL);
        localtime_r(&now, &tm_now);
        tm_now.tm_hour = hh;
        tm_now.tm_min = mm;
        tm_now.tm_sec = ss;
        struct timeval tv = { .tv_sec = mktime(&tm_now), .tv_usec = 0 };
        settimeofday(&tv, NULL);
        snprintf(b, sizeof(b), "[CMD] time %02d:%02d:%02d", hh, mm, ss);
    } else {
        now = time(NULL);
        localtime_r(&now, &tm_now);
        snprintf(b, sizeof(b), "[CMD] time is %02d:%02d:%02d",
                 tm_now.tm_hour, tm_now.tm_min, tm_now.tm_sec);
    }
    proto_send_line(b);
}

static void cmd_date(const char *arg)
{
    const char *p = arg;
    while (*p == ' ') p++;
    int dd, mo, yy;
    char b[96];
    time_t now;
    struct tm tm_now;
    if (sscanf(p, "%d.%d.%d", &dd, &mo, &yy) == 3) {
        now = time(NULL);
        localtime_r(&now, &tm_now);
        tm_now.tm_mday = dd;
        tm_now.tm_mon = mo - 1;
        tm_now.tm_year = yy - 1900;
        struct timeval tv = { .tv_sec = mktime(&tm_now), .tv_usec = 0 };
        settimeofday(&tv, NULL);
        snprintf(b, sizeof(b), "[CMD] date %02d.%02d.%04d", dd, mo, yy);
    } else {
        now = time(NULL);
        localtime_r(&now, &tm_now);
        snprintf(b, sizeof(b), "[CMD] date is %02d.%02d.%04d",
                 tm_now.tm_mday, tm_now.tm_mon + 1, tm_now.tm_year + 1900);
    }
    proto_send_line(b);
}

static void handle_cmd(const char *cmd)
{
    char b[256];

    /* Идентификация платы для выбора порта на хосте. */
    if (strcmp(cmd, "id") == 0) {
        proto_send_line("BOARD:ESP32S3");
        return;
    }
    if (strcmp(cmd, "info") == 0) {
        uint8_t mac[6] = {0};
        esp_read_mac(mac, ESP_MAC_WIFI_STA);
        char b[256];
        int n = snprintf(b, sizeof(b),
            "INFO:{\"board\":\"ESP32S3\",\"hw\":\"%s\",\"fw\":\"%s\","
            "\"uid\":\"%02X%02X%02X%02X%02X%02X\",\"rate\":16740}",
            BOARD_HW, FW_VERSION,
            mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
        if (n > 0) proto_send_line(b);
        return;
    }

    /* ---- микрофон ---- */
    if (strcmp(cmd, "micrun") == 0) {
        audio_mic_run(true);
        return;
    }
    if (strcmp(cmd, "micstop") == 0) {
        audio_mic_run(false);
        return;
    }
    if (strncmp(cmd, "micgain", 7) == 0) {
        audio_mic_set_gain(atoi(cmd + 7));
        return;
    }
    if (strncmp(cmd, "micstream", 9) == 0) {
        const char *arg = cmd + 9;
        while (*arg == ' ') arg++;
        audio_mic_set_stream(*arg && *arg != '0');
        return;
    }
    if (strncmp(cmd, "micmark", 7) == 0) {
        const char *arg = cmd + 7;
        while (*arg == ' ') arg++;
        ui_text_mic_marker(arg);
        return;
    }
    if (strcmp(cmd, "micseq") == 0) {
        audio_mic_report_seq();
        return;
    }
    if (strcmp(cmd, "mic") == 0) {
        audio_mic_report_level();
        return;
    }
    if (strncmp(cmd, "miccomb", 7) == 0) {
        proto_send_line("[MIC] гребёнка выключена");
        return;
    }
    if (strncmp(cmd, "micdiv", 6) == 0 ||
        strncmp(cmd, "michalf", 7) == 0 ||
        strncmp(cmd, "micraw", 6) == 0 ||
        strncmp(cmd, "micdma", 6) == 0 ||
        strncmp(cmd, "micdump", 7) == 0 ||
        strncmp(cmd, "micpoll", 7) == 0 ||
        strncmp(cmd, "micfreq", 7) == 0 ||
        strncmp(cmd, "micpins", 7) == 0 ||
        strncmp(cmd, "micpol", 6) == 0) {
        proto_send_line("[MIC] диагностическая команда в ESP32-порте не поддерживается");
        return;
    }

    /* ---- экраны ---- */
    if (strcmp(cmd, "menu") == 0) { ui_show_menu(); proto_send_line("[CMD] menu"); return; }
    if (strcmp(cmd, "clock") == 0) { ui_show_clock(); proto_send_line("[CMD] clock"); return; }
    if (strcmp(cmd, "cube") == 0) { ui_show_cube(); proto_send_line("[CMD] cube"); return; }
    if (strcmp(cmd, "keyboard") == 0) { ui_show_keyboard(); proto_send_line("[CMD] keyboard"); return; }
    if (strcmp(cmd, "calib") == 0) { ui_show_calib_menu(); proto_send_line("[CMD] calibmenu"); return; }
    if (strcmp(cmd, "calibrun") == 0) { ui_show_touch_calib(); proto_send_line("[CMD] calib"); return; }
    if (strcmp(cmd, "caltest") == 0) { ui_show_touch_test(); proto_send_line("[CMD] caltest"); return; }
    if (strcmp(cmd, "text") == 0) { ui_show_bigtext(); proto_send_line("[CMD] bigtext"); return; }
    if (strcmp(cmd, "asr") == 0) { ui_show_asr(); proto_send_line("[CMD] ассистент"); return; }
    if (strcmp(cmd, "audio") == 0) { ui_show_audio(); proto_send_line("[CMD] аудио"); return; }
    if (strcmp(cmd, "audioparams") == 0) {
        audio_report_params();
        return;
    }
    if (strncmp(cmd, "audiorate", 9) == 0) {
        const char *arg = cmd + 9;
        while (*arg == ' ') arg++;
        if (!*arg) {
            audio_report_params();
            return;
        }
        int rate = atoi(arg);
        if (rate != 16000 && rate != 24000) {
            proto_send_line("[AUDIO] rate: нужно 16000 или 24000");
            return;
        }
        if (audio_set_input_rate(rate)) {
            audio_report_params();
        } else {
            proto_send_line("[AUDIO] не удалось сменить частоту");
        }
        return;
    }
    if (strncmp(cmd, "audionotch", 10) == 0) {
        const char *arg = cmd + 10;
        while (*arg == ' ') arg++;
        if (!*arg) {
            audio_report_params();
            return;
        }
        int on = atoi(arg) ? 1 : 0;
        if (audio_set_notch(on)) {
            audio_report_params();
        } else {
            proto_send_line("[AUDIO] notch доступен только на 24 кГц");
        }
        return;
    }
    if (strncmp(cmd, "audiovol", 8) == 0) {
        const char *arg = cmd + 8;
        while (*arg == ' ') arg++;
        if (!*arg) {
            audio_report_params();
            return;
        }
        int volume = atoi(arg);
        if (volume < 0 || volume > 100) {
            proto_send_line("[AUDIO] volume: нужно 0..100");
            return;
        }
        audio_set_volume(volume);
        audio_report_params();
        return;
    }
    if (strncmp(cmd, "sine", 4) == 0) {
        const char *arg = cmd + 4;
        while (*arg == ' ') arg++;
        int freq = 1000;
        int ms = 2000;
        if (*arg) {
            freq = atoi(arg);
            const char *p = strchr(arg, ' ');
            if (p) ms = atoi(p + 1);
        }
        if (freq < 20 || freq > 12000 || ms < 50 || ms > 10000) {
            proto_send_line("[AUDIO] sine: freq 20..12000, ms 50..10000");
            return;
        }
        audio_tone_start(freq, ms);
        char b[96];
        snprintf(b, sizeof(b), "[AUDIO] синус %d Гц, %d мс (генерация на плате)", freq, ms);
        proto_send_line(b);
        return;
    }
    if (strncmp(cmd, "audioviz", 8) == 0) {
        int mode = atoi(cmd + 8);
        ui_audio_set_mode(mode);
        snprintf(b, sizeof(b), "[CMD] audioviz %d", ui_audio_get_mode());
        proto_send_line(b);
        return;
    }
    if (strncmp(cmd, "audioperiod", 11) == 0) {
        int ms = atoi(cmd + 11);
        ui_audio_set_period(ms);
        snprintf(b, sizeof(b), "[CMD] audioperiod %d", ui_audio_get_period());
        proto_send_line(b);
        return;
    }
    if (strcmp(cmd, "audiotime") == 0) {
        ui_audio_report();
        return;
    }
    if (strcmp(cmd, "colors") == 0) { ui_show_colors(); proto_send_line("[CMD] colors"); return; }
    if (strcmp(cmd, "demo") == 0) { proto_send_line("[CMD] demo в ESP32-порте пока не перенесено"); return; }
    if (strcmp(cmd, "stopdemo") == 0) { proto_send_line("[CMD] stopdemo"); return; }

    /* ---- время/дата ---- */
    if (strncmp(cmd, "time", 4) == 0) { cmd_time(cmd + 4); return; }
    if (strncmp(cmd, "date", 4) == 0) { cmd_date(cmd + 4); return; }

    /* ---- эмуляция касания ---- */
    if (strncmp(cmd, "tap ", 4) == 0 || strncmp(cmd, "down ", 5) == 0) {
        int is_down = (cmd[0] == 'd');
        const char *args = cmd + (is_down ? 5 : 4);
        int x = 0, y = 0;
        if (sscanf(args, "%d %d", &x, &y) != 2) {
            proto_send_line("[CMD] touch: нужно X Y");
            return;
        }
        display_touch_sim_press(x, y, is_down ? 0 : 120);
        snprintf(b, sizeof(b), "[CMD] touch %s %d,%d", is_down ? "down" : "tap", x, y);
        proto_send_line(b);
        return;
    }
    if (strcmp(cmd, "up") == 0) {
        display_touch_sim_release();
        proto_send_line("[CMD] touch up");
        return;
    }
    if (strncmp(cmd, "dot", 3) == 0) {
        proto_send_line("[CMD] dot");
        return;
    }

    /* ---- картинка по текстовому пути ---- */
    if (strncmp(cmd, "imgbegin", 8) == 0 ||
        strncmp(cmd, "imghex", 6) == 0 ||
        strcmp(cmd, "imgend") == 0) {
#if !ENABLE_IMAGE_MODE
        proto_send_line("[IMG] приём картинки выключен");
        return;
#endif
    }
    if (strncmp(cmd, "imgbegin", 8) == 0) {
        int w = 0, h = 0;
        if (sscanf(cmd + 8, "%d %d", &w, &h) == 2) {
            ui_image_begin(w, h);
            snprintf(b, sizeof(b), "[IMG] begin %dx%d", w, h);
            proto_send_line(b);
        } else {
            proto_send_line("[IMG] нужно: CMD:imgbegin W H");
        }
        return;
    }
    if (strncmp(cmd, "imghex", 6) == 0) {
        const char *hex = cmd + 6;
        while (*hex == ' ') hex++;
        size_t len = strlen(hex);
        uint8_t buf[128];
        int n = 0;
        for (size_t i = 0; i + 1 < len && n < (int)sizeof(buf); i += 2) {
            char hs[3] = { hex[i], hex[i + 1], 0 };
            buf[n++] = (uint8_t)strtol(hs, NULL, 16);
        }
        if (n > 0) {
            ui_image_data(buf, n);
        }
        return;
    }
    if (strcmp(cmd, "imgend") == 0) {
        ui_image_end();
        proto_send_line("[IMG] end");
        return;
    }
    if (strncmp(cmd, "fillcolor", 9) == 0) {
        proto_send_line("[IMG] fill ok");
        return;
    }

    /* ---- калибровка (пока заглушки) ---- */
    if (strcmp(cmd, "calsave") == 0 || strcmp(cmd, "calreset") == 0 ||
        strcmp(cmd, "calinfo") == 0) {
        proto_send_line("[CMD] калибровка тача в ESP32-порте пока не перенесена");
        return;
    }

    /* ---- прочие диагностические команды STM32-проекта ---- */
    if (strcmp(cmd, "mem") == 0 || strcmp(cmd, "uitime") == 0 ||
        strcmp(cmd, "ticktest") == 0 || strcmp(cmd, "led") == 0 ||
        strcmp(cmd, "peer") == 0 || strcmp(cmd, "peerping") == 0 ||
        strncmp(cmd, "textfont", 8) == 0 || strncmp(cmd, "led", 3) == 0) {
        proto_send_line("[CMD] команда пока не перенесена");
        return;
    }

    snprintf(b, sizeof(b), "[CMD] unknown: %.120s", cmd);
    proto_send_line(b);
}

static void handle_line(const char *line)
{
    if (strncmp(line, "CMD:", 4) == 0) {
        handle_cmd(line + 4);
        return;
    }

    /* Строки от хоста без CMD: — это распознанный текст и т.п. */
    char b[256];
    snprintf(b, sizeof(b), "[RX] t=%lld \"%.180s\"", (long long)now_ms(), line);
    proto_send_line(b);
    ui_text_append(line);
}

static void rx_task(void *arg)
{
    (void)arg;
    uint8_t buf[1024];
    while (1) {
        int n = usb_serial_jtag_read_bytes(buf, sizeof(buf), pdMS_TO_TICKS(100));
        if (n <= 0) {
            /* Если хост оборвал AUDIO_DATA/другой бинарный кадр и оставил
               парсер в s_bin_active, все последующие CMD:... игнорируются.
               Через 300 мс тишины возвращаемся в текстовый режим. */
            if (s_bin_active && now_ms() - s_last_rx_ms > 300) {
                s_bin_active = 0;
                s_bin_len = 0;
                s_line_len = 0;
            }
            continue;
        }
        s_last_rx_ms = now_ms();
        for (int i = 0; i < n; i++) {
            uint8_t c = buf[i];
            if (s_bin_active) {
                cobs_byte(c);
                s_line_len = 0;
                continue;
            }
            if (c == 0) {
                s_bin_active = 1;
                s_bin_len = 0;
                s_line_len = 0;
                continue;
            }
            if (c == '\r') {
                continue;
            }
            if (c == '\n') {
                if (s_line_len > 0) {
                    s_line[s_line_len] = '\0';
                    handle_line(s_line);
                    s_line_len = 0;
                }
                continue;
            }
            if (s_line_len < (int)sizeof(s_line) - 1) {
                s_line[s_line_len++] = (char)c;
            }
        }
    }
}

void proto_init(void)
{
    s_tx_mutex = xSemaphoreCreateMutex();
    usb_serial_jtag_driver_config_t cfg = {
        /* Хост присылает AUDIO_DATA пачками по 4 КБ, а COBS добавляет
           служебные байты. При rx_buffer_size=4096 пачка не помещалась
           в приёмное кольцо, и на длинных фразах терялись куски звука. */
        .rx_buffer_size = 16384,
        .tx_buffer_size = 8192,
    };
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&cfg));
    s_bin_len = 0;
    s_bin_active = 0;
    s_line_len = 0;
    s_last_rx_ms = now_ms();

    proto_send_line("[CDC] ES3C28P: порт готов");
    xTaskCreate(rx_task, "proto_rx", 8192, NULL, 6, NULL);
    ESP_LOGI(TAG, "USB Serial/JTAG protocol started");
}

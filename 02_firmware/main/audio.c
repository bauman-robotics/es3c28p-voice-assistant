#include "audio.h"
#include "board.h"
#include "proto.h"
#include "app_config.h"

#include "driver/i2s_std.h"
#include "esp_codec_dev.h"
#include "esp_codec_dev_defaults.h"
#include "esp_codec_dev_vol.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

static const char *TAG = "audio";

#define STREAM_RATE         16740.0
#define MIC_BLOCK           512
#define MIC_LINE_SAMPLES    64
#define LEVEL_BUF_SIZE      4096
#define PLAY_BUF_SAMPLES    16384

static i2s_chan_handle_t s_tx;
static i2s_chan_handle_t s_rx;
static esp_codec_dev_handle_t s_codec;
static SemaphoreHandle_t s_codec_lock;

static volatile bool s_mic_run;
static volatile bool s_stream_on;
static volatile bool s_restart;
static volatile int s_gain_shift = 5;     /* x32, как в STM32-протоколе */
static volatile int s_in_rate = AUDIO_IN_RATE;
static double s_stream_step = (double)AUDIO_IN_RATE / STREAM_RATE;
static volatile bool s_notch_enable = (MIC_NOTCH_8K != 0);
static int s_volume = 70;
static esp_timer_handle_t s_pa_timer;
static volatile bool s_play_active;
static volatile uint32_t s_tone_seq;
static volatile int s_tone_freq;
static volatile int s_tone_ms;
static int16_t s_play_buf[PLAY_BUF_SAMPLES];
static int s_play_head, s_play_tail, s_play_count;
static SemaphoreHandle_t s_play_lock;
static volatile bool s_play_eof;

static volatile uint32_t s_ht;
static volatile uint32_t s_tc;
static volatile uint32_t s_frames_sent;
static volatile uint32_t s_frames_dropped;
static volatile uint32_t s_play_underruns;

static int16_t s_level_buf[LEVEL_BUF_SIZE];
static volatile int s_level_pos;
static volatile int s_last_level;

static double s_frac;
static int16_t s_prev;
static bool s_have_prev;
static int16_t s_out[MIC_LINE_SAMPLES];
static int s_out_n;

static void stream_task(void *arg);

static void send_mic_line(void)
{
    static char line[1 + MIC_LINE_SAMPLES * 4 + 2];
    static const char hex[] = "0123456789ABCDEF";
    size_t k = 0;
    line[k++] = 'M';
    for (int i = 0; i < MIC_LINE_SAMPLES; i++) {
        uint16_t u = (uint16_t)s_out[i];
        line[k++] = hex[(u >> 12) & 0x0F];
        line[k++] = hex[(u >> 8) & 0x0F];
        line[k++] = hex[(u >> 4) & 0x0F];
        line[k++] = hex[u & 0x0F];
    }
    line[k++] = '\r';
    line[k++] = '\n';
    if (proto_write(line, k, 0)) {
        s_frames_sent++;
    } else {
        s_frames_dropped++;
    }
}

static void emit_sample(int16_t v)
{
    s_level_buf[s_level_pos] = v;
    s_level_pos = (s_level_pos + 1) % LEVEL_BUF_SIZE;
    s_out[s_out_n++] = v;
    if (s_out_n >= MIC_LINE_SAMPLES) {
        if (s_stream_on) {
            send_mic_line();
        }
        s_out_n = 0;
    }
}

/* Узкий notch на 8 кГц: на плате ES3C28P в спектре ES8311 видна
 * постоянная составляющая 8 кГц. При 24 кГц её ещё можно вырезать
 * биквадом; при 16 кГц 8 кГц — это уже Найквист, фильтр невозможен. */
static float notch_b0 = 1.0f, notch_b1, notch_b2, notch_a1, notch_a2;
static float notch_x1, notch_x2, notch_y1, notch_y2;

static void notch_init(void)
{
    if (s_in_rate <= 16000) {
        notch_b0 = 1.0f;
        notch_b1 = notch_b2 = notch_a1 = notch_a2 = 0.0f;
        return;
    }
    const float fs = (float)s_in_rate;
    const float f0 = 8000.0f;
    const float q = 8.0f;
    const float w0 = 2.0f * (float)M_PI * f0 / fs;
    const float alpha = sinf(w0) / (2.0f * q);
    const float a0 = 1.0f + alpha;
    notch_b0 = 1.0f / a0;
    notch_b1 = -2.0f * cosf(w0) / a0;
    notch_b2 = 1.0f / a0;
    notch_a1 = notch_b1;
    notch_a2 = (1.0f - alpha) / a0;
    notch_x1 = notch_x2 = notch_y1 = notch_y2 = 0.0f;
}

static inline int16_t notch_apply(int16_t x)
{
    float y = notch_b0 * (float)x + notch_b1 * notch_x1 + notch_b2 * notch_x2
              - notch_a1 * notch_y1 - notch_a2 * notch_y2;
    notch_x2 = notch_x1;
    notch_x1 = (float)x;
    notch_y2 = notch_y1;
    notch_y1 = y;
    if (y > 32767.0f) y = 32767.0f;
    if (y < -32768.0f) y = -32768.0f;
    return (int16_t)y;
}

static void feed_input(int16_t sample)
{
    /* ES8311 даёт +30 дБ аппаратного усиления микрофона (как в
     * референсе xiaozhi для ES3C28P) — это поднимает «сырой» уровень
     * ES8311 примерно до уровня INMP441 у STM32. Протокольный
     * CMD:micgain 0..6 по-прежнему задаёт software shift 0..6
     * (x1..x64), поэтому gain=5 у обеих плат означает x32. */
    int32_t v = sample;
    int shift = s_gain_shift;
    if (shift > 0) {
        v <<= shift;
    } else if (shift < 0) {
        v >>= -shift;
    }
    if (v > 32767) {
        v = 32767;
    } else if (v < -32768) {
        v = -32768;
    }
    int16_t cur = (int16_t)v;
    if (s_notch_enable) {
        cur = notch_apply(cur);
    }

    if (!s_have_prev) {
        s_prev = cur;
        s_have_prev = true;
        return;
    }
    while (s_frac < 1.0) {
        int32_t a = s_prev;
        int32_t b = cur;
        int32_t out = a + (int32_t)((b - a) * s_frac);
        if (out > 32767) out = 32767;
        if (out < -32768) out = -32768;
        emit_sample((int16_t)out);
        s_frac += s_stream_step;
    }
    s_frac -= 1.0;
    s_prev = cur;
}

static void reset_mic_state(void)
{
    s_frac = 0.0;
    s_have_prev = false;
    s_out_n = 0;
    s_ht = 0;
    s_tc = 0;
    s_frames_sent = 0;
    s_frames_dropped = 0;
    memset(s_level_buf, 0, sizeof(s_level_buf));
    s_level_pos = 0;
    s_last_level = 0;
}

static void mic_task(void *arg)
{
    (void)arg;
    int16_t in[MIC_BLOCK];
    while (1) {
        if (!s_mic_run) {
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }
        if (s_restart) {
            s_restart = false;
            reset_mic_state();
        }
        if (!s_codec) {
            vTaskDelay(pdMS_TO_TICKS(100));
            continue;
        }
        xSemaphoreTake(s_codec_lock, portMAX_DELAY);
        int ret = esp_codec_dev_read(s_codec, in, (int)sizeof(in));
        if (ret != ESP_CODEC_DEV_OK) {
            xSemaphoreGive(s_codec_lock);
            ESP_LOGW(TAG, "codec read: %d", ret);
            vTaskDelay(pdMS_TO_TICKS(20));
            continue;
        }
        s_ht++;
        s_tc++;
        for (int i = 0; i < MIC_BLOCK; i++) {
            feed_input(in[i]);
        }
        /* уровень обновляем редко и дёшево */
        int32_t sum = 0;
        int n = 256;
        for (int i = 0; i < n; i++) {
            int idx = (s_level_pos - 1 - i + LEVEL_BUF_SIZE) % LEVEL_BUF_SIZE;
            int32_t v = s_level_buf[idx];
            sum += v * v;
        }
        s_last_level = (int)sqrt((double)sum / n);
        xSemaphoreGive(s_codec_lock);
    }
}

static void pa_off_cb(void *arg)
{
    (void)arg;
    if (!s_play_active) {
        board_pa_set(false);
    }
}

void audio_init(void)
{
    board_pa_set(false);
    s_in_rate = AUDIO_IN_RATE;
    s_stream_step = (double)AUDIO_IN_RATE / STREAM_RATE;
    s_notch_enable = (MIC_NOTCH_8K != 0);
    s_volume = 70;
    s_play_active = false;
    s_codec_lock = xSemaphoreCreateMutex();
    if (!s_codec_lock) {
        ESP_LOGE(TAG, "нет мьютекса кодека");
        return;
    }
    s_play_lock = xSemaphoreCreateMutex();
    if (!s_play_lock) {
        ESP_LOGE(TAG, "нет мьютекса очереди звука");
        return;
    }
    const esp_timer_create_args_t pa_args = {
        .callback = pa_off_cb,
        .arg = NULL,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "pa_off",
    };
    if (esp_timer_create(&pa_args, &s_pa_timer) != ESP_OK) {
        s_pa_timer = NULL;
    }

    i2s_chan_config_t chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    chan_cfg.auto_clear = true;
    ESP_ERROR_CHECK(i2s_new_channel(&chan_cfg, &s_tx, &s_rx));

    i2s_std_config_t std_cfg = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(s_in_rate),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT,
                                                       I2S_SLOT_MODE_STEREO),
        .gpio_cfg = {
            .mclk = BOARD_I2S_MCLK,
            .bclk = BOARD_I2S_BCLK,
            .ws = BOARD_I2S_WS,
            .dout = BOARD_I2S_DOUT,
            .din = BOARD_I2S_DIN,
            .invert_flags = {
                .mclk_inv = false,
                .bclk_inv = false,
                .ws_inv = false,
            },
        },
    };
    std_cfg.clk_cfg.mclk_multiple = I2S_MCLK_MULTIPLE_256;
    ESP_ERROR_CHECK(i2s_channel_init_std_mode(s_tx, &std_cfg));
    ESP_ERROR_CHECK(i2s_channel_init_std_mode(s_rx, &std_cfg));

    audio_codec_i2s_cfg_t i2s_cfg = {
        .port = I2S_NUM_0,
        .rx_handle = s_rx,
        .tx_handle = s_tx,
    };
    const audio_codec_data_if_t *data_if = audio_codec_new_i2s_data(&i2s_cfg);
    if (!data_if) {
        ESP_LOGE(TAG, "audio_codec_new_i2s_data failed");
        return;
    }

    audio_codec_i2c_cfg_t i2c_cfg = {
        .port = BOARD_I2C_PORT,
        .addr = ES8311_CODEC_DEFAULT_ADDR,
        .bus_handle = board_i2c_bus(),
    };
    const audio_codec_ctrl_if_t *ctrl_if = audio_codec_new_i2c_ctrl(&i2c_cfg);
    if (!ctrl_if) {
        ESP_LOGE(TAG, "audio_codec_new_i2c_ctrl failed");
        return;
    }
    const audio_codec_gpio_if_t *gpio_if = audio_codec_new_gpio();
    if (!gpio_if) {
        ESP_LOGE(TAG, "audio_codec_new_gpio failed");
        return;
    }

    /* Как в референсе платы: удерживаем цифровые блоки ES8311 в сбросе
     * перед инициализацией, иначе первый I2C-обмен бывает нестабилен. */
    uint8_t reset_val = 0x1F;
    ctrl_if->write_reg(ctrl_if, 0x00, 1, &reset_val, 1);
    vTaskDelay(pdMS_TO_TICKS(5));

    es8311_codec_cfg_t es_cfg = {
        .ctrl_if = ctrl_if,
        .gpio_if = gpio_if,
        .codec_mode = ESP_CODEC_DEV_WORK_MODE_BOTH,
        .master_mode = false,
        .use_mclk = true,
        .pa_pin = GPIO_NUM_NC,       /* GPIO1 управляем сами: низкий = вкл */
        .pa_reverted = false,
        .hw_gain = {
            .pa_voltage = 5.0,
            .codec_dac_voltage = 3.3,
        },
        .mclk_div = 256,
    };
    const audio_codec_if_t *codec_if = es8311_codec_new(&es_cfg);
    if (!codec_if) {
        ESP_LOGE(TAG, "es8311_codec_new failed");
        return;
    }
    esp_codec_dev_cfg_t dev_cfg = {
        .dev_type = ESP_CODEC_DEV_TYPE_IN_OUT,
        .codec_if = codec_if,
        .data_if = data_if,
    };
    s_codec = esp_codec_dev_new(&dev_cfg);
    if (!s_codec) {
        ESP_LOGE(TAG, "esp_codec_dev_new failed");
        return;
    }

    esp_codec_dev_sample_info_t fs = {
        .bits_per_sample = 16,
        .channel = 1,
        .channel_mask = 0,
        .sample_rate = s_in_rate,
        .mclk_multiple = 0,
    };
    int ret = esp_codec_dev_open(s_codec, &fs);
    if (ret != ESP_CODEC_DEV_OK) {
        ESP_LOGE(TAG, "codec open: %d", ret);
        return;
    }
    esp_codec_dev_set_in_gain(s_codec, (float)MIC_HW_GAIN_DB);
    esp_codec_dev_set_out_vol(s_codec, s_volume);

    /* esp_codec_dev_open() уже включает оба I2S-канала (TX и RX),
     * повторный i2s_channel_enable() возвращает ESP_ERR_INVALID_STATE. */
    if (s_in_rate <= 16000) {
        s_notch_enable = false;
    }
    notch_init();

    xTaskCreate(mic_task, "mic", 8192, NULL, 5, NULL);
    xTaskCreate(stream_task, "stream", 4096, NULL, 6, NULL);
    ESP_LOGI(TAG, "ES8311/I2S init ok (%d Hz, stream %.0f Hz)", s_in_rate, STREAM_RATE);
}

void audio_mic_run(bool on)
{
    if (on) {
        if (s_mic_run) {
            proto_send_line("[MIC] приём уже идёт, такт идёт (перезапуск не нужен)");
            return;
        }
        s_mic_run = true;
        s_restart = true;
        char b[96];
        snprintf(b, sizeof(b), "[MIC] приём по DMA идёт: I2S %d Гц, такт идёт. Стоп: CMD:micstop", s_in_rate);
        proto_send_line(b);
    } else {
        s_mic_run = false;
        s_stream_on = false;
        proto_send_line("[MIC] такт выключен");
    }
}

bool audio_mic_run_active(void)
{
    return s_mic_run;
}

bool audio_mic_stream_active(void)
{
    return s_stream_on;
}

void audio_mic_set_stream(bool on)
{
    s_stream_on = on;
    proto_send_line(on ? "[MIC] поток на хост: включён"
                       : "[MIC] поток на хост: выключен");
}

void audio_mic_set_gain(int shift)
{
    if (shift < -4) shift = -4;
    if (shift > 6) shift = 6;
    s_gain_shift = shift;
    char b[96];
    if (shift >= 0) {
        snprintf(b, sizeof(b), "[MIC] усиление: x%d (shift=%d)", 1 << shift, shift);
    } else {
        snprintf(b, sizeof(b), "[MIC] усиление: x1/%d (shift=%d)", 1 << -shift, shift);
    }
    proto_send_line(b);
}

int audio_mic_get_gain(void)
{
    return s_gain_shift;
}

int audio_get_input_rate(void)
{
    return s_in_rate;
}

bool audio_get_notch(void)
{
    return s_notch_enable;
}

bool audio_set_input_rate(int rate)
{
    if (rate != 16000 && rate != 24000) {
        return false;
    }
    if (!s_codec || !s_codec_lock) {
        return false;
    }
    if (rate == s_in_rate) {
        return true;
    }
    audio_play_stop();
    xSemaphoreTake(s_codec_lock, portMAX_DELAY);
    int old_rate = s_in_rate;
    esp_codec_dev_close(s_codec);
    esp_codec_dev_sample_info_t fs = {
        .bits_per_sample = 16,
        .channel = 1,
        .channel_mask = 0,
        .sample_rate = rate,
        .mclk_multiple = 0,
    };
    int ret = esp_codec_dev_open(s_codec, &fs);
    if (ret != ESP_CODEC_DEV_OK) {
        ESP_LOGE(TAG, "codec open %d Hz: %d", rate, ret);
        /* Попробовать вернуть старую частоту, чтобы микрофон не остался мёртвым. */
        fs.sample_rate = old_rate;
        if (esp_codec_dev_open(s_codec, &fs) == ESP_CODEC_DEV_OK) {
            esp_codec_dev_set_in_gain(s_codec, (float)MIC_HW_GAIN_DB);
            esp_codec_dev_set_out_vol(s_codec, s_volume);
        }
        xSemaphoreGive(s_codec_lock);
        return false;
    }
    esp_codec_dev_set_in_gain(s_codec, (float)MIC_HW_GAIN_DB);
    esp_codec_dev_set_out_vol(s_codec, s_volume);
    s_in_rate = rate;
    s_stream_step = (double)rate / STREAM_RATE;
    if (rate <= 16000) {
        s_notch_enable = false;
    }
    s_restart = true;
    notch_init();
    xSemaphoreGive(s_codec_lock);
    return true;
}

bool audio_set_notch(bool on)
{
    if (on && s_in_rate <= 16000) {
        return false;
    }
    if (!s_codec_lock) {
        return false;
    }
    xSemaphoreTake(s_codec_lock, portMAX_DELAY);
    s_notch_enable = on;
    if (on) {
        notch_init();
    }
    xSemaphoreGive(s_codec_lock);
    return true;
}

void audio_report_params(void)
{
    char b[80];
    snprintf(b, sizeof(b), "[AUDIO] rate=%d notch=%d vol=%d", s_in_rate,
             s_notch_enable ? 1 : 0, s_volume);
    proto_send_line(b);
}

void audio_mic_report_seq(void)
{
    char b[192];
    snprintf(b, sizeof(b),
             "[MIC] seq: HT=%lu TC=%lu | half=0 last=0 | фаза=0 | усиление=%d | "
             "отправлено=%lu пропущено=%lu | гребёнка=выкл | переполнение буфера=нет",
             (unsigned long)s_ht, (unsigned long)s_tc, s_gain_shift,
             (unsigned long)s_frames_sent, (unsigned long)s_frames_dropped);
    proto_send_line(b);
}

static int16_t level_window[LEVEL_BUF_SIZE];

void audio_mic_report_level(void)
{
    int n = LEVEL_BUF_SIZE;
    if (n > s_level_pos) {
        n = s_level_pos;
    }
    if (n <= 0) {
        proto_send_line("[MIC] x32 | пик=1 (-90.3 dBFS) | AC rms=0.0 | размах=0");
        return;
    }
    int pos = s_level_pos;
    int32_t sum = 0;
    for (int i = 0; i < n; i++) {
        int idx = (pos - n + i + LEVEL_BUF_SIZE) % LEVEL_BUF_SIZE;
        level_window[i] = s_level_buf[idx];
        sum += level_window[i];
    }
    double mean = (double)sum / n;
    double sq = 0.0;
    int32_t peak = 0;
    int32_t mn = 32767, mx = -32768;
    for (int i = 0; i < n; i++) {
        double d = (double)level_window[i] - mean;
        sq += d * d;
        int32_t a = level_window[i] < 0 ? -level_window[i] : level_window[i];
        if (a > peak) peak = a;
        if (level_window[i] < mn) mn = level_window[i];
        if (level_window[i] > mx) mx = level_window[i];
    }
    double rms = sqrt(sq / n);
    if (peak < 1) peak = 1;
    double dbfs = 20.0 * log10((double)peak / 32768.0);
    char b[160];
    int sh = s_gain_shift;
    int x = sh >= 0 ? (1 << sh) : 1;
    snprintf(b, sizeof(b),
             "[MIC] x%d | пик=%ld (%.1f dBFS) | AC rms=%.1f | размах=%ld",
             x, (long)peak, dbfs, rms, (long)(mx - mn));
    proto_send_line(b);
}

int audio_get_level(void)
{
    return s_last_level;
}

size_t audio_get_waveform(int16_t *out, size_t n)
{
    if (!out || n == 0) {
        return 0;
    }
    if (n > LEVEL_BUF_SIZE) {
        n = LEVEL_BUF_SIZE;
    }
    int pos = s_level_pos;
    for (size_t i = 0; i < n; i++) {
        int idx = (pos - (int)n + (int)i + LEVEL_BUF_SIZE) % LEVEL_BUF_SIZE;
        out[i] = s_level_buf[idx];
    }
    return n;
}

void audio_set_volume(int volume)
{
    if (volume < 0) volume = 0;
    if (volume > 100) volume = 100;
    s_volume = volume;
    if (!s_codec || !s_codec_lock) {
        return;
    }
    xSemaphoreTake(s_codec_lock, portMAX_DELAY);
    if (s_codec) {
        esp_codec_dev_set_out_vol(s_codec, s_volume);
    }
    xSemaphoreGive(s_codec_lock);
}

int audio_get_volume(void)
{
    return s_volume;
}

bool audio_play_begin(int rate)
{
    if (rate != s_in_rate) {
        return false;
    }
    audio_play_stop();
    if (!s_play_lock) {
        return false;
    }
    xSemaphoreTake(s_play_lock, portMAX_DELAY);
    s_play_head = 0;
    s_play_tail = 0;
    s_play_count = 0;
    s_play_eof = false;
    s_play_active = true;
    s_play_underruns = 0;
    xSemaphoreGive(s_play_lock);
    return true;
}

int audio_play_queue(const int16_t *samples, size_t count)
{
    if (!samples || count == 0 || !s_play_lock) {
        return 0;
    }
    int done = 0;
    while ((size_t)done < count) {
        xSemaphoreTake(s_play_lock, portMAX_DELAY);
        if (!s_play_active) {
            xSemaphoreGive(s_play_lock);
            break;
        }
        int space = PLAY_BUF_SAMPLES - s_play_count;
        int n = (int)count - done;
        if (n > space) n = space;
        for (int i = 0; i < n; i++) {
            s_play_buf[(s_play_head + i) % PLAY_BUF_SAMPLES] = samples[done + i];
        }
        s_play_head = (s_play_head + n) % PLAY_BUF_SAMPLES;
        s_play_count += n;
        done += n;
        xSemaphoreGive(s_play_lock);
        if (n == 0) {
            vTaskDelay(pdMS_TO_TICKS(2));
        }
    }
    return done;
}

void audio_play_end(void)
{
    if (!s_play_lock) return;
    xSemaphoreTake(s_play_lock, portMAX_DELAY);
    s_play_eof = true;
    xSemaphoreGive(s_play_lock);
}

void audio_play_stop(void)
{
    s_play_active = false;
    s_play_eof = false;
    s_tone_seq++;
    if (s_play_lock) {
        xSemaphoreTake(s_play_lock, portMAX_DELAY);
        s_play_head = 0;
        s_play_tail = 0;
        s_play_count = 0;
        xSemaphoreGive(s_play_lock);
    }
    if (s_pa_timer) {
        esp_timer_stop(s_pa_timer);
    }
    board_pa_set(false);
}

static void stream_task(void *arg)
{
    (void)arg;
    int16_t block[256];
    while (1) {
        int n = 0;
        bool finished = false;
        xSemaphoreTake(s_play_lock, portMAX_DELAY);
        if (s_play_active) {
            n = s_play_count > 256 ? 256 : s_play_count;
            for (int i = 0; i < n; i++) {
                block[i] = s_play_buf[(s_play_tail + i) % PLAY_BUF_SAMPLES];
            }
            s_play_tail = (s_play_tail + n) % PLAY_BUF_SAMPLES;
            s_play_count -= n;
            if (n == 0 && s_play_eof) {
                s_play_active = false;
                s_play_eof = false;
                finished = true;
            } else if (n == 0 && !s_play_eof) {
                s_play_underruns++;
            }
        }
        xSemaphoreGive(s_play_lock);
        if (finished) {
            if (s_play_underruns) {
                ESP_LOGW(TAG, "play underruns=%lu", (unsigned long)s_play_underruns);
            }
            if (s_pa_timer) {
                esp_timer_stop(s_pa_timer);
            }
            board_pa_set(false);
            vTaskDelay(pdMS_TO_TICKS(5));
            continue;
        }
        if (n > 0) {
            audio_write(block, (size_t)n);
        } else {
            vTaskDelay(pdMS_TO_TICKS(2));
        }
    }
}

int audio_write(const int16_t *samples, size_t count)
{
    if (!s_codec || !samples || count == 0) {
        return -1;
    }
    if (!s_codec_lock) {
        return -1;
    }
    xSemaphoreTake(s_codec_lock, portMAX_DELAY);
    board_pa_set(true);
    int ret = esp_codec_dev_write(s_codec, (void *)samples, (int)(count * sizeof(int16_t)));
    if (s_pa_timer) {
        esp_timer_stop(s_pa_timer);
        esp_timer_start_once(s_pa_timer, 400 * 1000);
    }
    xSemaphoreGive(s_codec_lock);
    return ret == ESP_CODEC_DEV_OK ? (int)count : -1;
}


static void tone_task(void *arg)
{
    uint32_t seq = (uint32_t)(uintptr_t)arg;
    int rate = s_in_rate;
    int freq = s_tone_freq;
    int ms = s_tone_ms;
    long total = (long)rate * ms / 1000;
    int16_t block[256];
    double phase = 0.0;
    const double inc = 2.0 * M_PI * (double)freq / (double)rate;
    while (seq == s_tone_seq && total > 0) {
        int n = total > 256 ? 256 : (int)total;
        for (int i = 0; i < n; i++) {
            phase += inc;
            if (phase > 2.0 * M_PI) phase -= 2.0 * M_PI;
            block[i] = (int16_t)(sin(phase) * 0.28 * 32767.0);
        }
        if (audio_write(block, (size_t)n) < 0) {
            break;
        }
        total -= n;
    }
    vTaskDelete(NULL);
}

void audio_tone_stop(void)
{
    s_tone_seq++;
    if (s_pa_timer) {
        esp_timer_stop(s_pa_timer);
    }
    board_pa_set(false);
}

void audio_tone_start(int freq, int ms)
{
    if (!s_codec || !s_codec_lock) {
        return;
    }
    if (freq < 20) freq = 20;
    if (freq > s_in_rate / 2 - 1) freq = s_in_rate / 2 - 1;
    if (ms < 50) ms = 50;
    if (ms > 10000) ms = 10000;
    audio_play_stop();
    s_tone_seq++;
    s_tone_freq = freq;
    s_tone_ms = ms;
    uint32_t seq = s_tone_seq;
    xTaskCreate(tone_task, "tone", 4096, (void *)(uintptr_t)seq, 5, NULL);
}

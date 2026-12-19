#ifndef AUDIO_H
#define AUDIO_H

#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

void audio_init(void);

/* Команды протокола CMD:micrun / CMD:micstop / CMD:micstream / CMD:micgain. */
void audio_mic_run(bool on);
bool audio_mic_run_active(void);
bool audio_mic_stream_active(void);
void audio_mic_set_stream(bool on);
void audio_mic_set_gain(int shift);
int audio_mic_get_gain(void);

/* Runtime-настройки тракта (команды audiorate/audionotch/audioparams). */
int audio_get_input_rate(void);
bool audio_set_input_rate(int rate);
bool audio_get_notch(void);
bool audio_set_notch(bool on);
void audio_report_params(void);

void audio_mic_report_seq(void);
void audio_mic_report_level(void);

/* Текущий уровень для экрана визуализации. */
int audio_get_level(void);

/* Буфер последних отсчётов для будущей визуализации. */
size_t audio_get_waveform(int16_t *out, size_t n);

/* Выход на динамик (TTS-фразы, подсказки). */
void audio_set_volume(int volume);
int audio_get_volume(void);
int audio_write(const int16_t *samples, size_t count);
bool audio_play_begin(int rate);
int audio_play_queue(const int16_t *samples, size_t count);
void audio_play_end(void);
void audio_play_stop(void);
void audio_tone_start(int freq, int ms);
void audio_tone_stop(void);

#endif

#ifndef AUDIO_SCREEN_H
#define AUDIO_SCREEN_H

void create_audio_screen(void);
void ui_audio_stop(void);
void ui_audio_set_mode(int mode);
int ui_audio_get_mode(void);
void ui_audio_report(void);
void ui_audio_set_period(int ms);
int ui_audio_get_period(void);

#endif

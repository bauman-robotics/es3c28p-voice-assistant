/**
 * @file config_store.h
 * @brief Энергонезависимое хранение пользовательской калибровки тача.
 *
 * Калибровочная таблица лежит в отдельном секторе флеша (сектор 7,
 * 0x08060000), который не занят прошивкой. Заводская таблица остаётся
 * в коде (touchscreen.c) и используется, если пользовательской нет.
 */

#ifndef CONFIG_STORE_H
#define CONFIG_STORE_H

#include <stdint.h>
#include "touch_grid.h"

/* Сколько байт занимает запись калибровки (для отчёта в лог). */
#define CFG_CAL_BYTES  (4 + 2 + 2 + TG_NY * TG_NX * 4 * 2 + 4)

/** Прочитать пользовательскую калибровку.
 *  @return 1 — прочитана и проверена, 0 — нет или повреждена. */
int cfg_cal_load(float rx[TG_NY][TG_NX], float ry[TG_NY][TG_NX]);

/** Записать калибровку во флеш (сектор стирается).
 *  @return 1 — успех. */
int cfg_cal_save(const float rx[TG_NY][TG_NX], const float ry[TG_NY][TG_NX]);

/** Стереть пользовательскую калибровку (возврат к заводской). */
void cfg_cal_erase(void);

/* Аудио-профиль STM32 хранится в том же секторе 7 отдельной записью
 * ПОСЛЕ калибровки; калибровка при этом сохраняется. */
#define CFG_AUDIO_VOL_DEFAULT  10
#define CFG_AUDIO_GAIN_DEFAULT 5    /* x32, gain_shift=5 */
#define CFG_AUDIO_PGA_DEFAULT  6    /* 18 дБ */
#define CFG_AUDIO_ADC_DEFAULT  4    /* 24 дБ */
#define CFG_AUDIO_CHAN_DEFAULT 0x18 /* 0x44: только левый канал */

/** Загрузить все сохранённые аудио-параметры; при отсутствии записи —
 *  дефолты. */
void cfg_audio_load_all(uint8_t *vol, uint8_t *gain, uint8_t *pga,
                        uint8_t *adc, uint8_t *chan);

/** Записать весь аудио-профиль во flash, сохранив калибровку тача. */
int cfg_audio_save_all(uint8_t vol, uint8_t gain, uint8_t pga,
                       uint8_t adc, uint8_t chan);

/** Совместимость со старыми вызовами: только громкость. */
uint8_t cfg_audio_vol_load(void);
int cfg_audio_vol_save(uint8_t vol);

/** Есть ли во флеше пользовательская калибровка (без загрузки таблицы). */
int cfg_cal_present(void);

#endif /* CONFIG_STORE_H */

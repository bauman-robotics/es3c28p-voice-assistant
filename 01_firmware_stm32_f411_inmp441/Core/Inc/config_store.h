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

/** Есть ли во флеше пользовательская калибровка (без загрузки таблицы). */
int cfg_cal_present(void);

#endif /* CONFIG_STORE_H */

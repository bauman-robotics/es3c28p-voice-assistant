#pragma once

/* Флаги, которыми управляет веб-интерфейс (вкладка «Конфиг»).
 * Значения должны быть вида `#define NAME value` — их читает webui/app.py.
 * Меняются без правки кода; после изменения нужна пересборка. */

#define APP_IFACE_CDC 0
#define APP_IFACE_UART 1
#define APP_IFACE_NONE 2

#define APP_IFACE APP_IFACE_CDC

/* Аудиотракт: 16 кГц — исходный вариант, 24 кГц — референс платы xiaozhi. */
#define AUDIO_IN_RATE 24000
#define MIC_HW_GAIN_DB 30
/* Узкий notch на 8 кГц (имеет смысл только при AUDIO_IN_RATE > 16 кГц). */
#define MIC_NOTCH_8K 1

#define ENABLE_IMAGE_MODE 1
#define ENABLE_UI_MENU 1
#define HOST_SCREEN_COMBINED 0
#define HOST_TEXT_DARK 1
#define KEYBOARD_DARK 1

/* Эти поля оставлены для совместимости с разметкой GUI; на ESP32
 * калибровка/демо пока не перенесены. */
#define TOUCH_LONG_PRESS_MS 800
#define TOUCH_CALIB_EXIT_IDLE_MS 15000
#define DEMO_CUBE_MS 7000
#define DEMO_KEYBOARD_MS 9000
#define UART_RX_DIAG 0

/* Идентификация платы и прошивки для CMD:info. */
#define BOARD_HW   "ES3C28P"
#define FW_VERSION "2026.12.22"

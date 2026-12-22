/**
  *******************************************************************************
  * @file    config.h
  * @brief   Configuration file for display screens and features
  *******************************************************************************
  */

#ifndef CONFIG_H
#define CONFIG_H

/* Screen Selection Macros */
/* Define only ONE of these macros to select the active screen */

// #define ACTIVE_SCREEN_COUNTER       // Counter screen with incrementing number
// #define ACTIVE_SCREEN_HELLO_WORLD    // Hello World screen with different fonts
// #define ACTIVE_SCREEN_KEYBOARD      // Touch keyboard screen
//#define ACTIVE_SCREEN_TOUCHGFX_GUI   // TouchGFX Designer generated screens
// #define ACTIVE_SCREEN_TEST_TOUCHSCREEN  // Test touchscreen screen
// #define ACTIVE_SCREEN_TOUCHSCREEN_CALIBRATION  // Touchscreen calibration screen
// #define ACTIVE_SCREEN_CLOCK         // Digital clock screen (create_clock_screen)
#define ACTIVE_SCREEN_KEYBOARD      // Touch keyboard screen
// #define ACTIVE_SCREEN_COLOR_TEST    // Диагностика цветов: 8 эталонных полос
// #define ACTIVE_SCREEN_TOUCH_CALIB   // калибровка тачскрина (сетка 5x4)

/* Screen IDs for internal use */
#define SCREEN_ID_COUNTER      0
#define SCREEN_ID_HELLO_WORLD  1
#define SCREEN_ID_KEYBOARD     2
#define SCREEN_ID_TEST_TOUCHSCREEN 3  // Test touchscreen screen
#define SCREEN_ID_TOUCHSCREEN_CALIBRATION 4  // Touchscreen calibration screen
#define SCREEN_ID_CLOCK        5  // Digital clock screen
#define SCREEN_ID_COLOR_TEST   6  // Color test screen
#define SCREEN_ID_TOUCH_CALIB  7  // 4-точечная калибровка тача

/* Current active screen determination */
#if defined(ACTIVE_SCREEN_COUNTER)
    #define CURRENT_SCREEN_ID    SCREEN_ID_COUNTER
    #define CURRENT_SCREEN_NAME  "Counter Screen"

#elif defined(ACTIVE_SCREEN_HELLO_WORLD)
    #define CURRENT_SCREEN_ID    SCREEN_ID_HELLO_WORLD
    #define CURRENT_SCREEN_NAME  "Hello World Screen"

#elif defined(ACTIVE_SCREEN_KEYBOARD)
    #define CURRENT_SCREEN_ID    SCREEN_ID_KEYBOARD
    #define CURRENT_SCREEN_NAME  "Keyboard Screen"

#elif defined(ACTIVE_SCREEN_TOUCHGFX_GUI)
    #define CURRENT_SCREEN_ID    SCREEN_ID_TOUCHGFX_GUI
    #define CURRENT_SCREEN_NAME  "TouchGFX GUI Screens"

#elif defined(ACTIVE_SCREEN_TEST_TOUCHSCREEN)
    #define CURRENT_SCREEN_ID    SCREEN_ID_TEST_TOUCHSCREEN
    #define CURRENT_SCREEN_NAME  "Test Touchscreen Screen"

#elif defined(ACTIVE_SCREEN_TOUCHSCREEN_CALIBRATION)
    #define CURRENT_SCREEN_ID    SCREEN_ID_TOUCHSCREEN_CALIBRATION
    #define CURRENT_SCREEN_NAME  "Touchscreen Calibration Screen"

#elif defined(ACTIVE_SCREEN_CLOCK)
    #define CURRENT_SCREEN_ID    SCREEN_ID_CLOCK
    #define CURRENT_SCREEN_NAME  "Clock Screen"

#elif defined(ACTIVE_SCREEN_COLOR_TEST)
    #define CURRENT_SCREEN_ID    SCREEN_ID_COLOR_TEST
    #define CURRENT_SCREEN_NAME  "Color Test Screen"

#elif defined(ACTIVE_SCREEN_TOUCH_CALIB)
    #define CURRENT_SCREEN_ID    SCREEN_ID_TOUCH_CALIB
    #define CURRENT_SCREEN_NAME  "Touch Calibration Screen"

#else
    #error "No active screen defined! Define one of ACTIVE_SCREEN_* macros"
#endif

/* ---- Автономное демо (пункт меню «Демо», команда CMD:demo) ----
 * Длительности сцен в миллисекундах: правится без переписывания кода.
 * Демо идёт само по таймеру 100 мс; касание экрана пальцем — выход в меню. */
#define DEMO_CAPTION_MS    2500   /* сколько держать подпись перед сценой */
#define DEMO_TITLE_MS      4000   /* титул */
#define DEMO_MENU_MS       3000   /* меню */
#define DEMO_CLOCK_MS      5000   /* часы */
#define DEMO_CUBE_MS       5000   /* куб */
#define DEMO_COLORS_MS     4000   /* цветовые полосы (сцена убрана из сценария) */
#define DEMO_AUDIO_MS      6000   /* визуализация звука */
#define DEMO_REPLY_MS      2200   /* строка в окно ассистента/экрана хоста */
#define DEMO_IMG_MS        4500   /* картинка с ПК: запрос + приём + показ */
#define DEMO_TTS_MS        16000  /* фразы с ПК: запрос + произнесение + распознавание */
#define DEMO_KEYBOARD_MS   9000   /* клавиатура: набор слова и ответ */
#define DEMO_CALIB_MS      4000   /* калибровка */
#define DEMO_UART_MS       6000   /* эмуляция касаний по «командам» */
#define DEMO_FINAL_MS      4000   /* финал */
#define DEMO_TAP_GAP_MS     700   /* пауза между касаниями */
#define DEMO_TICK_MS        100   /* шаг планировщика демо */

/* ---- Интерфейс управления с хостом ----
 * APP_IFACE_UART — только UART (512000 бод): приём команд и логи.
 * APP_IFACE_CDC  — USB CDC (виртуальный COM): команды по USB, UART остаётся
 *                  на передачу логов.
 * APP_IFACE_NONE — интерфейс выключен: автономный показ, USART1 и USB не
 *                  инициализируются (минимальное энергопотребление). */
#define APP_IFACE_UART     0
#define APP_IFACE_CDC      1
#define APP_IFACE_NONE     2

#ifndef APP_IFACE
#define APP_IFACE          APP_IFACE_CDC
#endif

#define ENABLE_USB_CDC     (APP_IFACE == APP_IFACE_CDC)

/* Режим «Картинка»: приём изображения по COBS и вывод полосами в панель.
 * 0 — код не собирается: экономит 5 КБ RAM (буфер полосы) и меню короче. */
#ifndef ENABLE_IMAGE_MODE
#define ENABLE_IMAGE_MODE  1

/* I2S-микрофон на I2S3 + I2S3ext: PB3=BCLK, PA15=WS, PB4=вход.
 * 0 — код не собирается. Требует PLLI2S, поэтому влияет на тактирование. */
/* Куда подключены данные микрофона:
 *   1 — PB5 (I2S3_SD, около основного блока, DMA работает штатно)  ← рекомендуется
 *   0 — PB4 (I2S3ext_SD, полный дуплекс; DMA у расширенного блока не работает,
 *       приходится опрашивать DR и терять отсчёты — звук выходит «шумным») */
#if defined(BOARD_VARIANT_ES8311)
/* Вариант ES8311: PB5 — выход к DAC (DI), PB4 — вход от ADC (DO).
 * Тот же I2S3, но full-duplex. */
#define MIC_USE_SD_PB5     0
#else
#ifndef MIC_USE_SD_PB5
#define MIC_USE_SD_PB5     1
#endif
#endif

/* Подавление сетевой наводки гребёнкой y[n]=x[n]-x[n-D], D = fs/частота.
 * В помещении измерен гул с сеткой ровно 100/200/300... Гц (до -32 dBFS):
 * гребёнка на 100 Гц даёт на нём -36.7 дБ (проверено на плате).
 *
 * ВАЖНО: гребёнка вырезает ВСЕ кратные частоты, в том числе 500 Гц, поэтому
 * по умолчанию она ВЫКЛЮЧЕНА (иначе пропадёт и полезный тон на 500 Гц).
 * Включается на ходу: CMD:miccomb 1. 0 — не использовать вовсе. */
#ifndef MIC_HUM_HZ
#define MIC_HUM_HZ        100
#endif
#ifndef MIC_COMB_DEFAULT
#define MIC_COMB_DEFAULT  0
#endif

/* Максимальное программное усиление. INMP441 отдаёт сигнал в старших
 * битах 32-битного слота, ему нужен x64; ES8311 отдаёт уже нормальный
 * 16-битный сигнал, и x64 клипует в шум/иглы. Для ES8311 ограничиваем x8. */
/* ES8311 теперь тоже с полным диапазоном 0..6 (x1..x64); за перегруз
 * отвечает пользователь (PGA/ADC gain настраиваются отдельно). */
#define MIC_GAIN_SHIFT_MAX 6

/* Вариант визуализации на экране «Аудио» (CMD:audio):
 *   0 — осциллограф (форма сигнала)        3 — осциллограф + спектр
 *   1 — спектр столбиками                   (на ходу: CMD:audioviz 0..3)
 *   2 — спектр зеркальный
 *   3 — осциллограф + спектр
 *   4 — визуализация ВЫКЛЮЧЕНА (статичный экран): отрисовка области съедает
 *       главный цикл, и при стриме на ПК поток микрофона падает
 *       (25 кадров/с -> 6 половин/с из 261, замерено)
 * В духе Winamp: Oscilloscope / Spectrum Analyzer. */
/* Оформление экранов (0 — как раньше, светлое; 1 — тёмное в стиле меню/часов:
 * чёрный фон, зелёный текст). */
#ifndef HOST_TEXT_DARK
#define HOST_TEXT_DARK     1     /* «Экран хоста» / большое текстовое окно */
#endif
#ifndef KEYBOARD_DARK
#define KEYBOARD_DARK      1     /* «Клавиатура» */
#endif

/* Шрифт окна «Экран хоста»: 0 — 14 px (cyr14), 1 — 18 px (menu18, как меню).
 * По умолчанию 18 px — крупнее и читается лучше.
 * На ходу переключается командой CMD:textfont 0|1. */
#ifndef HOST_TEXT_FONT
#define HOST_TEXT_FONT     1
#endif

#ifndef AUDIO_VIZ_MODE
#define AUDIO_VIZ_MODE     0
#endif

#ifndef ENABLE_I2S_MIC
#define ENABLE_I2S_MIC     1
#endif
#endif

/* Один пункт меню «Экран хоста» вместо «Большой текст» + «Картинка»:
 * текст и картинка занимают весь экран, поэтому живут в одном режиме.
 * Хост сам выбирает: пришёл текст — окно текста, пришли пиксели — картинка. */
#ifndef HOST_SCREEN_COMBINED
#define HOST_SCREEN_COMBINED 1
#endif
/* Отдельный UART-линк со вторым МК (COBS-кадры). Не путать с интерфейсом
 * хоста: хост у нас по USB CDC, а это отдельная шина для плата-плата.
 * Пины USART1: PA9 — TX, PA10 — RX. */
#ifndef ENABLE_PEER_UART
#define ENABLE_PEER_UART   1
#endif
#ifndef PEER_UART_BAUD
#define PEER_UART_BAUD     921600U
#endif

#define ENABLE_UART_RX     (APP_IFACE == APP_IFACE_UART)
/* UART только в режиме UART: в CDC-режиме он не нужен (переходник отключён),
 * а раньше оставался запасным каналом — именно в нём жила бесконечная
 * рекурсия в chat_send_raw, которая сбрасывала плату, пока не открыт CDC. */
#define ENABLE_UART_TX     (APP_IFACE == APP_IFACE_UART)

/* 1 — печатать раз в 5 с счётчики приёма UART ([UART] rx=/err=).
 * Полезно при отладке проводки, в обычной работе засоряет лог. */
#define UART_RX_DIAG       0

/* Калибровка тача ничего не сохраняет во флеш (отсчёты только печатаются
 * в UART), поэтому выход безопасен: возврат в меню по бездействию. */
#define TOUCH_CALIB_EXIT_IDLE_MS  15000

/* Меню выбора режима: при старте открывается список (часы, куб, клавиатура,
 * калибровка). Переход в меню также по «галочке» на клавиатуре.
 * 1 — меню, 0 — сразу экран, выбранный ниже через ACTIVE_SCREEN_*. */
#define ENABLE_UI_MENU     1

/* Demo-анимация: вращающийся 3D-куб с полной перерисовкой экрана каждый кадр.
 * 1 — вместо выбранного ниже экрана запускается анимация (замер FPS),
 * 0 — обычный экран. Период кадра: 16 мс -> до ~60 FPS, 33 мс -> до ~30 FPS. */
#define ENABLE_ANIM_CUBE   0
#define ANIM_PERIOD_MS     16
/* 1 — инвалидировать весь экран каждый кадр (худший случай для тракта),
 * 0 — только объект куба (он и так на весь экран, разница минимальна) */
#define ANIM_FULL_REDRAW   1
/* Толщина рёбер: софт-рендер линий заметно дороже самой передачи,
 * 1 px — самый быстрый вариант (замерено: 3 px даёт ~-2 FPS). */
#define ANIM_LINE_WIDTH    3
/* Скругления на концах рёбер: внутри LVGL это две заливки круга на каждую
 * линию, то есть заметно дороже самой толщины. */
#define ANIM_LINE_ROUNDED  1
/* На сколько отрезков дробить ребро: 1 — целиком (быстрее всего, каждый
 * lv_draw_line в LVGL v9 стоит ~0.36 мс накладных, дробление невыгодно). */
#define ANIM_SEGMENTS      1
/* «Фокусное расстояние»: задаёт размер куба на экране. Стоимость рендера
 * линий ~ площадь их bounding box, поэтому маленький куб заметно быстрее. */
#define ANIM_FOCAL_PX      170

/* Автоповтор при удержании клавиши (LVGL: LV_EVENT_LONG_PRESSED_REPEAT).
 * 400/100 — штатные значения LVGL, проверены на плате: удержание даёт
 * ровную серию символов (замер: повторы с шагом ~115 мс).
 * Увеличивать, если обычные нажатия начнут «сыпать» символами. */
#define TOUCH_LONG_PRESS_MS        400
#define TOUCH_LONG_PRESS_REPEAT_MS 100

/* 1 — рисовать точки тача в главном цикле (отладка), 0 — не рисовать.
 * Для настоящих экранов (клавиатура, часы) точки мешают: LVGL их затирает. */
#define TOUCH_DRAW_DOTS   0

/* В режиме калибровки обработка тача из main.c отключается: иначе она
 * рисует точки по старой (неверной) формуле и мешает сбору отсчётов. */
#if defined(ACTIVE_SCREEN_TOUCH_CALIB)
    #define TOUCH_CALIB_MODE  1
#else
    #define TOUCH_CALIB_MODE  0
#endif

/* Feature Enable Macros */
#define ENABLE_COUNTER_UPDATE     1  // Enable counter increment in SysTick
#define ENABLE_LED_BLINK         1  // Enable LED blinking
#define ENABLE_PARTIAL_UPDATE    1  // Enable partial screen updates

/* Timing Configuration */
#define COUNTER_UPDATE_INTERVAL_MS   1000  // Counter update interval (1 second)
#define LED_BLINK_INTERVAL_MS        500   // LED blink interval (0.5 second)

/* Display Configuration */
#define DISPLAY_WIDTH   320
#define DISPLAY_HEIGHT  240
#define DISPLAY_FORMAT  "RGB565"

/* Font Configuration */
#define USE_LARGE_FONTS         0  // 0 = 8x16, 1 = 16x22 fonts
#define FONT_SCALE_X1           1  // Normal size (8x16)
#define FONT_SCALE_X2           2  // Double size (16x32)
#define FONT_SCALE_X4           4  // Quadruple size (32x64)
#define DEFAULT_FONT_COLOR      0x0000  // Black
#define DEFAULT_BACKGROUND_COLOR 0xFFFF // White

/* Font Spacing Configuration */
#define FONT_SPACING_X1         1  // Pixels between characters for x1
#define FONT_SPACING_X2         2  // Pixels between characters for x2
#define FONT_SPACING_X4         4  // Pixels between characters for x4

/* Display Orientation Configuration */
/* Define only ONE of these macros to select display orientation */

//#define DISPLAY_ORIENTATION_0        // Normal orientation (0°)
// #define DISPLAY_ORIENTATION_180      // Rotated 180° (landscape, upside down)
#define DISPLAY_ORIENTATION_90       // Rotated 90° clockwise (landscape)
//#define DISPLAY_ORIENTATION_270      // Rotated 270° counterclockwise

/* Orientation IDs for internal use */
#define ORIENTATION_0       0
#define ORIENTATION_90      1
#define ORIENTATION_180     2
#define ORIENTATION_270     3

/* Current display orientation determination */
#if defined(DISPLAY_ORIENTATION_0)
    #define CURRENT_ORIENTATION_ID     ORIENTATION_0
    #define CURRENT_ORIENTATION_NAME   "Normal (0°)"
    #define DISPLAY_MADCTL_VALUE       0x48  // BGR, MY=0, MX=0, MV=0

#elif defined(DISPLAY_ORIENTATION_180)
    #define CURRENT_ORIENTATION_ID     ORIENTATION_180
    #define CURRENT_ORIENTATION_NAME   "Rotated 180°"
    #define DISPLAY_MADCTL_VALUE       0x88  // BGR, MY=1, MX=1, MV=0

#elif defined(DISPLAY_ORIENTATION_90)
    #define CURRENT_ORIENTATION_ID     ORIENTATION_90
    #define CURRENT_ORIENTATION_NAME   "Rotated 90°"
    #define DISPLAY_MADCTL_VALUE       0x28  // BGR, MY=0, MX=1, MV=1

#elif defined(DISPLAY_ORIENTATION_270)
    #define CURRENT_ORIENTATION_ID     ORIENTATION_270
    #define CURRENT_ORIENTATION_NAME   "Rotated 270°"
    #define DISPLAY_MADCTL_VALUE       0xE8  // BGR, MY=1, MX=0, MV=1

#else
    #error "No display orientation defined! Define one of DISPLAY_ORIENTATION_* macros"
#endif

/* Orientation transformation functions */
#define ROTATE_X(x, y)   ((CURRENT_ORIENTATION_ID == ORIENTATION_180) ? (DISPLAY_WIDTH - 1 - (x)) : (x))

#define ROTATE_Y(x, y)   ((CURRENT_ORIENTATION_ID == ORIENTATION_180) ? (DISPLAY_HEIGHT - 1 - (y)) : (y))

/* Debug Configuration */
#define ENABLE_DEBUG_PRINTS     0  // Enable debug prints (if UART available)
#define ENABLE_PERFORMANCE_MONITORING 0  // Enable performance monitoring

// Touchscreen debug logging
#define TOUCHSCREEN_DEBUG_SPI  1  // Enable detailed SPI transaction logging
#define TOUCHSCREEN_DEBUG_RAW  1  // Enable raw/calibrated coordinates logging

/* SPI Buffering Configuration */
#define SPI_BUFFER_SIZE         1024 //4096  // SPI buffer size in bytes (2048, 4096, 8192)
#define SPI_BUFFER_AUTO_FLUSH_THRESHOLD  512  // Bytes left before auto-flush (64 = 90% of 4096)

#endif /* CONFIG_H */

/* Идентификация платы и прошивки для CMD:info. */
#if defined(BOARD_VARIANT_ES8311)
#if defined(BOARD_NO_ES8311)
#define BOARD_HW   "F411-ILI9341-INMP441-PB4-NOES8311"
#elif defined(BOARD_INMP441_INPUT)
#define BOARD_HW   "F411-ILI9341-ES8311-NS4150B-INMP441"
#else
#define BOARD_HW   "F411-ILI9341-ES8311-NS4150B"
#endif
#define BOARD_NAME "stm32f411_maket-board"
#else
#define BOARD_HW   "F411-ILI9341-INMP441"
#define BOARD_NAME "stm32f411_inmp441"
#endif
#define FW_VERSION "2026.12.22"

/* Фактическая частота I2S WS (измерена): 16740 Гц у обоих вариантов.
 * Для ES8311 это значит, что host должен ресемплировать TTS/микрофон
 * с 16740, а не с 16000; иначе голос «мультяшный». */
#define BOARD_SAMPLE_RATE 16740

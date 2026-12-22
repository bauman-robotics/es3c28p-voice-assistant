/**
 * @file config_clock.h
 * @brief Configuration file for digital clock demo
 */

#ifndef CONFIG_CLOCK_H
#define CONFIG_CLOCK_H

#include "lvgl.h"

// ============================================================================
// CLOCK DISPLAY CONFIGURATION
// ============================================================================

// Clock position and size
#define CLOCK_POS_X              LV_PCT(5)    // Center horizontally (50%)
#define CLOCK_POS_Y              LV_PCT(30)    // Center vertically (50%)
#define CLOCK_WIDTH              LV_SIZE_CONTENT  // Auto size
#define CLOCK_HEIGHT             LV_SIZE_CONTENT  // Auto size

// Clock colors                            RGB  //BGR=1
// #define CLOCK_BG_COLOR           lv_color_make(0, 0, 64)     // Dark blue background
// #define CLOCK_TEXT_COLOR         lv_color_make(255, 255, 0)  // Yellow text
// #define CLOCK_SECONDARY_COLOR    lv_color_make(255, 255, 255) // White for additional elements

//#define CLOCK_BG_COLOR           lv_color_make(0, 0, 64)     // Dark blue background
//#define CLOCK_BG_COLOR           lv_color_make(248, 00, 00)
//#define CLOCK_BG_COLOR           lv_color_make(00, 248, 31)

//#define CLOCK_BG_COLOR           lv_color_make(00, 31, 248)  // Желтый 
//#define CLOCK_TEXT_COLOR         lv_color_make(0, 255, 0)  // Yellow text

// BRG
#define CLOCK_BG_COLOR           lv_color_make(0, 0, 0)        // Черный фон
//#define CLOCK_TEXT_COLOR         lv_color_make(0, 255, 0)   // красный 
//#define CLOCK_TEXT_COLOR         lv_color_make(255, 0, 0)   // синий    
#define CLOCK_TEXT_COLOR         lv_color_make(0, 255, 0)     // зелёный (обычный RGB)
#define CLOCK_SECONDARY_COLOR    lv_color_make(0, 0, 255)      //


//#define CLOCK_BG_COLOR           lv_color_make(0, 0, 0)        // Черный фон
//#define CLOCK_TEXT_COLOR         lv_color_make(0, 255, 0)      // Зеленый текст

// #define CLOCK_BG_COLOR           lv_color_make(30, 30, 46)     // Темно-синий фон (VSCode dark)
// #define CLOCK_TEXT_COLOR         lv_color_make(166, 227, 161)  // Светло-зеленый текст (VSCode green)

// #define CLOCK_SECONDARY_COLOR    lv_color_make(255, 255, 255) // White for additional elements

// Font settings
#define CLOCK_FONT_SIZE          48 //30 //    // Montserrat 30pt (confirmed available)
#define CLOCK_FONT               &lv_font_clock48  /* DejaVu 48: только цифры и двоеточие */

// Clock update settings
#define CLOCK_UPDATE_INTERVAL_MS 1000  // Update every 1 second

// Clock scaling settings
#define CLOCK_SCALE_FACTOR       256 //512   // 256 = 1.0x, 512 = 2.0x, 1024 = 4.0x

// Clock format settings
#define CLOCK_FORMAT_24H         1     // 1 = 24-hour format, 0 = 12-hour format
#define CLOCK_SHOW_SECONDS       1     // 1 = show seconds, 0 = hide seconds
#define CLOCK_SHOW_LEADING_ZERO  1     // 1 = show leading zeros (01:02:03), 0 = no leading zeros (1:2:3)

// ============================================================================
// PERFORMANCE MONITORING CONFIGURATION
// ============================================================================

#define CLOCK_ENABLE_FPS_MONITOR 1     // 1 = show FPS counter, 0 = hide
#define CLOCK_FPS_UPDATE_MS      1000  // Update FPS every 1 second
#define CLOCK_FPS_POS_X          10    // FPS position X
#define CLOCK_FPS_POS_Y          10    // FPS position Y
#define CLOCK_FPS_FONT_SIZE      12    // FPS font size

// ============================================================================
// ANIMATION AND EFFECTS CONFIGURATION
// ============================================================================

#define CLOCK_ENABLE_ANIMATIONS  1     // 1 = enable digit change animations, 0 = disable
#define CLOCK_ANIMATION_DURATION 300   // Animation duration in ms
#define CLOCK_FADE_IN_DURATION   500   // Fade in duration for new digits

// ============================================================================
// DEBUG AND DEVELOPMENT CONFIGURATION
// ============================================================================

#define CLOCK_DEBUG_MODE         0     // 1 = enable debug output, 0 = disable
#define CLOCK_START_TIME_HOURS   0     // Initial hours (0-23)
#define CLOCK_START_TIME_MINUTES 0     // Initial minutes (0-59)
#define CLOCK_START_TIME_SECONDS 0     // Initial seconds (0-59)

// ============================================================================
// ADVANCED FEATURES CONFIGURATION
// ============================================================================

#define CLOCK_ENABLE_FAST_MODE   1     // 1 = allow fast update modes for FPS demo, 0 = disable
#define CLOCK_FAST_MODE_INTERVAL 100   // Fast mode update interval (ms)
#define CLOCK_STRESS_TEST_MODE   1     // 1 = allow stress test mode, 0 = disable
#define CLOCK_STRESS_INTERVAL    10    // Stress test update interval (ms)

// ============================================================================
// DISPLAY SPECIFIC CONFIGURATION
// ============================================================================

#define CLOCK_DISPLAY_WIDTH      320   // Display width in pixels
#define CLOCK_DISPLAY_HEIGHT     240   // Display height in pixels
#define CLOCK_DISPLAY_ORIENTATION 90   // Display orientation (0, 90, 180, 270)

// ============================================================================
// COLOR THEMES (PRESETS)
// ============================================================================

// Classic digital clock theme
#define THEME_CLASSIC_BG         lv_color_make(0, 0, 64)
#define THEME_CLASSIC_TEXT       lv_color_make(255, 255, 0)

// Modern dark theme
#define THEME_DARK_BG            lv_color_make(32, 32, 32)
#define THEME_DARK_TEXT          lv_color_make(255, 255, 255)

// Matrix theme
#define THEME_MATRIX_BG          lv_color_make(0, 0, 0)
#define THEME_MATRIX_TEXT        lv_color_make(0, 255, 0)

// Red LED theme
#define THEME_RED_LED_BG         lv_color_make(64, 0, 0)
#define THEME_RED_LED_TEXT       lv_color_make(255, 0, 0)

// Current theme selection
#define CURRENT_THEME            THEME_DARK// THEME_CLASSIC

#endif /* CONFIG_CLOCK_H */

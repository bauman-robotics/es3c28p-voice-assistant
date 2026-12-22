/**
 * @file touchscreen_calibration_screen.h
 * @brief Header for touchscreen calibration screen
 */

#ifndef TOUCHSCREEN_CALIBRATION_SCREEN_H
#define TOUCHSCREEN_CALIBRATION_SCREEN_H

#ifdef __cplusplus
extern "C" {
#endif

/* Touchscreen calibration screen configuration */

// Colors (BGR565 format - Blue, Green, Red order as per project standard)
#define CALIBRATION_BG_COLOR_B         200  // Blue component
#define CALIBRATION_BG_COLOR_G         200  // Green component
#define CALIBRATION_BG_COLOR_R         200  // Red component

#define CALIBRATION_TITLE_COLOR_B      0    // Blue component
#define CALIBRATION_TITLE_COLOR_G      255    // Green component
#define CALIBRATION_TITLE_COLOR_R      0    // Red component

#define CALIBRATION_TEXT_COLOR_B       100  // Blue component
#define CALIBRATION_TEXT_COLOR_G       100  // Green component
#define CALIBRATION_TEXT_COLOR_R       100  // Red component

#define CALIBRATION_DOT_COLOR_B        0    // Blue component (0x07E0 = red in project)
#define CALIBRATION_DOT_COLOR_G        0  // Green component (0x07E0 >> 5 & 0x3F)
#define CALIBRATION_DOT_COLOR_R        255    // Red component

// Reference marks colors (black)
#define CALIBRATION_MARK_COLOR_B       0    // Blue component
#define CALIBRATION_MARK_COLOR_G       0    // Green component
#define CALIBRATION_MARK_COLOR_R       0    // Red component

// Dot size configuration
#define CALIBRATION_DOT_SIZE_SMALL     2   // Small dots (2x2 pixels)
#define CALIBRATION_DOT_SIZE_MEDIUM    3   // Medium dots (3x3 pixels)
#define CALIBRATION_DOT_SIZE_LARGE     5   // Large dots (5x5 pixels)

// Current dot size selection
#define CALIBRATION_CURRENT_DOT_SIZE   CALIBRATION_DOT_SIZE_LARGE

/**
 * @brief Create touchscreen calibration screen
 * Simple screen with solid background that draws dots on touch
 */
void create_touchscreen_calibration_screen(void);

#ifdef __cplusplus
}
#endif

#endif /* TOUCHSCREEN_CALIBRATION_SCREEN_H */

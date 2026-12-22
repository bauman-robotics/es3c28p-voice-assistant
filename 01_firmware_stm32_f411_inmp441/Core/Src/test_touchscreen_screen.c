/**
 * @file test_touchscreen_screen.c
 * @brief Test screen for touchscreen functionality
 */

#include "lvgl.h"
#include "uart_chat.h"
#include "config.h"
#include <stdio.h>
#include <string.h>
#include "usart.h"  // For UART_HandleTypeDef and HAL_UART_Transmit

// Global objects for event handling
static lv_obj_t *btn1, *btn2, *btn3;
static lv_obj_t *label1, *label2, *label3;
static lv_obj_t *textarea;

// Button event handler
static void btn_event_handler(lv_event_t *e) {
    lv_event_code_t code = lv_event_get_code(e);
    lv_obj_t *btn = lv_event_get_target(e);

    // Log all events
    char uart_buf[32];
    if (code == LV_EVENT_PRESSED) {
        if (btn == btn1) {
            lv_textarea_add_text(textarea, "[PRESSED-BTN1] ");
            lv_label_set_text(label1, "Btn1 PRESSED");
            lv_obj_set_style_bg_color(btn1, lv_color_make(255, 255, 0), 0); // Yellow
            sprintf(uart_buf, "[TEST_SCREEN] Button 1 PRESSED\r\n");
            chat_send_raw((const uint8_t *)uart_buf, (uint32_t)strlen(uart_buf));
        } else if (btn == btn2) {
            lv_textarea_add_text(textarea, "[PRESSED-BTN2] ");
            lv_label_set_text(label2, "Btn2 PRESSED");
            lv_obj_set_style_bg_color(btn2, lv_color_make(255, 255, 0), 0); // Yellow
            sprintf(uart_buf, "[TEST_SCREEN] Button 2 PRESSED\r\n");
            chat_send_raw((const uint8_t *)uart_buf, (uint32_t)strlen(uart_buf));
        } else if (btn == btn3) {
            lv_textarea_add_text(textarea, "[PRESSED-BTN3] ");
            lv_label_set_text(label3, "Btn3 PRESSED");
            lv_obj_set_style_bg_color(btn3, lv_color_make(255, 255, 0), 0); // Yellow
            sprintf(uart_buf, "[TEST_SCREEN] Button 3 PRESSED\r\n");
            chat_send_raw((const uint8_t *)uart_buf, (uint32_t)strlen(uart_buf));
        }
    } else if (code == LV_EVENT_CLICKED) {
        if (btn == btn1) {
            lv_textarea_add_text(textarea, "[CLICKED-BTN1] ");
            lv_label_set_text(label1, "Btn1 CLICKED!");
            lv_obj_set_style_bg_color(btn1, lv_color_make(0, 255, 255), 0); // Cyan
            sprintf(uart_buf, "[TEST_SCREEN] Button 1 CLICKED!\r\n");
            chat_send_raw((const uint8_t *)uart_buf, (uint32_t)strlen(uart_buf));
        } else if (btn == btn2) {
            lv_textarea_add_text(textarea, "[CLICKED-BTN2] ");
            lv_label_set_text(label2, "Btn2 CLICKED!");
            lv_obj_set_style_bg_color(btn2, lv_color_make(0, 255, 255), 0); // Cyan
            sprintf(uart_buf, "[TEST_SCREEN] Button 2 CLICKED!\r\n");
            chat_send_raw((const uint8_t *)uart_buf, (uint32_t)strlen(uart_buf));
        } else if (btn == btn3) {
            lv_textarea_add_text(textarea, "[CLICKED-BTN3] ");
            lv_label_set_text(label3, "Btn3 CLICKED!");
            lv_obj_set_style_bg_color(btn3, lv_color_make(0, 255, 255), 0); // Cyan
            sprintf(uart_buf, "[TEST_SCREEN] Button 3 CLICKED!\r\n");
            chat_send_raw((const uint8_t *)uart_buf, (uint32_t)strlen(uart_buf));
        }
    } else if (code == LV_EVENT_RELEASED) {
        if (btn == btn1) {
            lv_textarea_add_text(textarea, "[RELEASED-BTN1] ");
            lv_label_set_text(label1, "Btn1");
            lv_obj_set_style_bg_color(btn1, lv_color_make(255, 0, 0), 0); // Back to red
            sprintf(uart_buf, "[TEST_SCREEN] Button 1 RELEASED\r\n");
            chat_send_raw((const uint8_t *)uart_buf, (uint32_t)strlen(uart_buf));
        } else if (btn == btn2) {
            lv_textarea_add_text(textarea, "[RELEASED-BTN2] ");
            lv_label_set_text(label2, "Btn2");
            lv_obj_set_style_bg_color(btn2, lv_color_make(0, 255, 0), 0); // Back to green
            sprintf(uart_buf, "[TEST_SCREEN] Button 2 RELEASED\r\n");
            chat_send_raw((const uint8_t *)uart_buf, (uint32_t)strlen(uart_buf));
        } else if (btn == btn3) {
            lv_textarea_add_text(textarea, "[RELEASED-BTN3] ");
            lv_label_set_text(label3, "Btn3");
            lv_obj_set_style_bg_color(btn3, lv_color_make(0, 0, 255), 0); // Back to blue
            sprintf(uart_buf, "[TEST_SCREEN] Button 3 RELEASED\r\n");
            chat_send_raw((const uint8_t *)uart_buf, (uint32_t)strlen(uart_buf));
        }
    }
}

// Create test touchscreen screen
void create_test_touchscreen_screen(void) {
    lv_obj_t *scr = lv_screen_active();

    // Set background color
    lv_obj_set_style_bg_color(scr, lv_color_white(), 0);

    // Create title label
    lv_obj_t *title = lv_label_create(scr);
    lv_label_set_text(title, "Touchscreen Test");
    lv_obj_set_style_text_font(title, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(title, lv_color_black(), 0);
    lv_obj_align(title, LV_ALIGN_TOP_MID, 0, 10);

    // Create textarea for logging button presses
    textarea = lv_textarea_create(scr);
    lv_textarea_set_placeholder_text(textarea, "Button presses will appear here...");
    lv_obj_set_size(textarea, 300, 60);
    lv_obj_align(textarea, LV_ALIGN_BOTTOM_MID, 0, -10);

    // Button 1 (top-left area) - simple colored rectangle
    btn1 = lv_obj_create(scr);
    lv_obj_set_size(btn1, 80, 60);
    lv_obj_align(btn1, LV_ALIGN_TOP_LEFT, 20, 50);
    lv_obj_set_style_bg_color(btn1, lv_color_make(255, 0, 0), 0); // Red
    lv_obj_add_event_cb(btn1, btn_event_handler, LV_EVENT_ALL, NULL);

    label1 = lv_label_create(btn1);
    lv_label_set_text(label1, "Btn1");
    lv_obj_center(label1);

    // Button 2 (top-right area) - simple colored rectangle
    btn2 = lv_obj_create(scr);
    lv_obj_set_size(btn2, 80, 60);
    lv_obj_align(btn2, LV_ALIGN_TOP_RIGHT, -20, 50);
    lv_obj_set_style_bg_color(btn2, lv_color_make(0, 255, 0), 0); // Green
    lv_obj_add_event_cb(btn2, btn_event_handler, LV_EVENT_ALL, NULL);

    label2 = lv_label_create(btn2);
    lv_label_set_text(label2, "Btn2");
    lv_obj_center(label2);

    // Button 3 (center area) - simple colored rectangle
    btn3 = lv_obj_create(scr);
    lv_obj_set_size(btn3, 80, 60);
    lv_obj_align(btn3, LV_ALIGN_CENTER, 0, 0);
    lv_obj_set_style_bg_color(btn3, lv_color_make(0, 0, 255), 0); // Blue
    lv_obj_add_event_cb(btn3, btn_event_handler, LV_EVENT_ALL, NULL);

    label3 = lv_label_create(btn3);
    lv_label_set_text(label3, "Btn3");
    lv_obj_center(label3);

    // Instructions label
    lv_obj_t *instr = lv_label_create(scr);
    lv_label_set_text(instr, "Tap buttons to test touchscreen");
    lv_obj_set_style_text_font(instr, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(instr, lv_color_make(100, 100, 100), 0);
    lv_obj_align(instr, LV_ALIGN_BOTTOM_MID, 0, -80);
}

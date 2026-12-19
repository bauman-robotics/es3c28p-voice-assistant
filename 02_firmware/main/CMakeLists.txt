idf_component_register(
    SRCS
        "main.c"
        "board.c"
        "cobs.c"
        "display.c"
        "audio.c"
        "ui.c"
        "keyboard.c"
        "cube.c"
        "audio_screen.c"
        "proto.c"
        "fonts/lv_font_cyr14.c"
        "fonts/lv_font_menu18.c"
        "fonts/lv_font_clock48.c"
        "fonts/lv_font_week30.c"
    INCLUDE_DIRS "."
    PRIV_REQUIRES
        esp_driver_gpio
        esp_driver_i2c
        esp_driver_i2s
        esp_driver_spi
        esp_driver_usb_serial_jtag
        esp_lcd
        esp_timer
        nvs_flash
)

target_compile_definitions(${COMPONENT_LIB} PRIVATE LV_LVGL_H_INCLUDE_SIMPLE=1)

#ifndef BOARD_H
#define BOARD_H

#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "esp_err.h"

/* ES3C28P / ESP32-S3R8 */
#define BOARD_I2C_PORT      I2C_NUM_0
#define BOARD_I2C_SCL       GPIO_NUM_15
#define BOARD_I2C_SDA       GPIO_NUM_16

#define BOARD_I2S_MCLK      GPIO_NUM_4
#define BOARD_I2S_BCLK      GPIO_NUM_5
#define BOARD_I2S_DIN       GPIO_NUM_6   /* ES8311 ADC -> ESP32 */
#define BOARD_I2S_WS        GPIO_NUM_7
#define BOARD_I2S_DOUT      GPIO_NUM_8   /* ESP32 -> ES8311 DAC */
#define BOARD_PA_EN         GPIO_NUM_1   /* низкий уровень = усилитель включён */

#define BOARD_LCD_SCK       GPIO_NUM_12
#define BOARD_LCD_MOSI      GPIO_NUM_11
#define BOARD_LCD_MISO      GPIO_NUM_13
#define BOARD_LCD_CS        GPIO_NUM_10
#define BOARD_LCD_DC        GPIO_NUM_46
#define BOARD_LCD_BL        GPIO_NUM_45
#define BOARD_LCD_HOST      SPI2_HOST

#define BOARD_TOUCH_SCL     BOARD_I2C_SCL
#define BOARD_TOUCH_SDA     BOARD_I2C_SDA
#define BOARD_TOUCH_INT     GPIO_NUM_17
#define BOARD_TOUCH_RST     GPIO_NUM_18
#define BOARD_TOUCH_ADDR    0x38

#define BOARD_BOOT_BUTTON   GPIO_NUM_0
#define BOARD_RGB_LED       GPIO_NUM_42

esp_err_t board_i2c_init(void);
i2c_master_bus_handle_t board_i2c_bus(void);

/* Усилитель: true — включить (GPIO1 = 0), false — выключить. */
void board_pa_set(bool on);

#endif

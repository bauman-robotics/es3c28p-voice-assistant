#include "esp_err.h"
#include "esp_log.h"
#include "nvs_flash.h"

#include "board.h"
#include "display.h"
#include "audio.h"
#include "ui.h"
#include "proto.h"

static const char *TAG = "es3c28p";

void app_main(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);

    ESP_ERROR_CHECK(board_i2c_init());
    board_pa_set(false);

    display_init();
    audio_init();
    ui_init();
    proto_init();

    ESP_LOGI(TAG, "ES3C28P: готов");
}

/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : Main program body
  ******************************************************************************
  * @attention
  *
  * Copyright (c) 2025 STMicroelectronics.
  * All rights reserved.
  *
  * This software is licensed under terms that can be found in the LICENSE file
  * in the root directory of this software component.
  * If no LICENSE file comes with this software, it is provided AS-IS.
  *
  ******************************************************************************
  */
/* USER CODE END Header */
/* Includes ------------------------------------------------------------------*/
#include "main.h"
#include "dma.h"
#include "spi.h"
#include "usart.h"
#include "usb_otg.h"
#include "gpio.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
#include "lvgl_port.h"
#include "ili9341.h"
#include <stdio.h>  // For sprintf in clock
#include <string.h> // For strlen
#include "keyboard_screen.h"
#include "touchscreen.h"
#include "lvgl_touchscreen.h"
#include "test_touchscreen_screen.h"
#include "touchscreen_calibration_screen.h"
#include "color_test_screen.h"
#include "anim_test_screen.h"
#include "touch_calib.h"
#include "ui_menu.h"
#include "uart_chat.h"
#include "ui_image.h"
#include "mic_i2s.h"
#include "link_peer.h"
#include "link_peer.h"
#include "usb_device.h"
#include "config.h"
#include "config_store.h"
#include "es8311.h"

// Include touchscreen calibration config for dot size and colors
#include "touchscreen_calibration_screen.h"
/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */

/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/

/* USER CODE BEGIN PV */

/* USER CODE END PV */

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
/* USER CODE BEGIN PFP */

/* USER CODE END PFP */

/* Private user code ---------------------------------------------------------*/
/* USER CODE BEGIN 0 */

/* USER CODE END 0 */

/**
  * @brief  The application entry point.
  * @retval int
  */
volatile uint32_t main_loop_count;
extern volatile uint32_t dbg_primask, dbg_basepri, dbg_ipsr;

int main(void)
{
  /* USER CODE BEGIN 1 */

  /* USER CODE END 1 */

  /* MCU Configuration--------------------------------------------------------*/

  /* Reset of all peripherals, Initializes the Flash interface and the Systick. */
  HAL_Init();

  /* USER CODE BEGIN Init */

  /* USER CODE END Init */

  /* Configure the system clock */
  SystemClock_Config();

  /* USER CODE BEGIN SysInit */

  /* USER CODE END SysInit */

  /* Initialize all configured peripherals */
  MX_GPIO_Init();
  MX_DMA_Init();
  MX_SPI1_Init();
  MX_SPI2_Init();
#if ENABLE_UART_TX
  MX_USART1_UART_Init();
#endif
#if ENABLE_UART_RX
  chat_init();   /* приём команд от хоста по UART */
#endif
#if ENABLE_USB_CDC
  /* USB-периферию инициализирует USBD_LL_Init (см. usbd_conf.c) */
  MX_USB_DEVICE_Init();
#endif
#if ENABLE_I2S_MIC
  MIC_Init();   /* audio optional: after USB so CDC is not blocked */
  uint8_t a_vol, a_gain, a_pga, a_adc, a_chan;
  cfg_audio_load_all(&a_vol, &a_gain, &a_pga, &a_adc, &a_chan);
  MIC_AudioSetVol(a_vol);
  MIC_SetGainShift(a_gain);
  ES8311_SetPGA(a_pga);
  ES8311_SetAdcScale(a_adc);
  ES8311_WriteReg(0x44, a_chan);
#endif
#if ENABLE_PEER_UART
  PEER_Init();   /* линк со вторым МК (USART2) */
#endif

  // Initialize display
  ILI9341_Init();
  SPI_BufferInit();

  // Initialize touchscreen
  Touchscreen_Init();

  // Initialize LVGL
  lvgl_init();
  lvgl_perf_init();   // счётчики перерисовки (DWT->CYCCNT)

  // Initialize LVGL touchscreen driver
  lvgl_touchscreen_init();

  // Create screen based on configuration
#if ENABLE_UI_MENU
  ui_show_menu();
#elif ENABLE_ANIM_CUBE
  create_anim_cube_screen();
#elif CURRENT_SCREEN_ID == SCREEN_ID_HELLO_WORLD
  create_hello_world_screen();
#elif CURRENT_SCREEN_ID == SCREEN_ID_KEYBOARD
  create_keyboard_screen();
#elif CURRENT_SCREEN_ID == SCREEN_ID_TEST_TOUCHSCREEN
  create_test_touchscreen_screen();
#elif CURRENT_SCREEN_ID == SCREEN_ID_TOUCHSCREEN_CALIBRATION
  create_touchscreen_calibration_screen();
#elif CURRENT_SCREEN_ID == SCREEN_ID_COLOR_TEST
  create_color_test_screen();
  color_test_report();
#elif CURRENT_SCREEN_ID == SCREEN_ID_TOUCH_CALIB
  create_touch_calib_screen();
#else
  create_clock_screen();
#endif

char uart_buf_1[80];
#if ENABLE_UI_MENU
sprintf(uart_buf_1, "Hello_UART\r\nUI: menu (modes: clock/cube/keyboard/calib)\r\n");
#else
sprintf(uart_buf_1, "Hello_UART\r\nActive Screen: %s (ID: %d)\r\n", CURRENT_SCREEN_NAME, CURRENT_SCREEN_ID);
#endif
chat_send_raw((const uint8_t *)uart_buf_1, (uint32_t)strlen(uart_buf_1));

  /* USER CODE END 2 */

  /* Infinite loop */
  /* USER CODE BEGIN WHILE */
  while (1)
  {
    /* Handle LVGL tasks */
    chat_poll();   /* принятый по UART текст -> в поле ввода */
#if ENABLE_I2S_MIC
    if (MIC_RunActive()) MIC_RunStep();
#endif
#if ENABLE_PEER_UART
    PEER_Poll();
#endif
    /* Пока идёт вывод картинки, LVGL не трогаем: любая его перерисовка
     * закрасит полосы, которые пишутся прямо в панель. */
    if (!ui_image_active()) {
      /* Замер отрисовки LVGL: сколько тактов уходит на кадр. Счётчик DWT
       * считает такты ядра (96 МГц). См. CMD:audiotime / CMD:uitime. */
      static uint8_t dwt_on;
      static uint32_t t_sum, t_max, t_cnt;
      if (!dwt_on) {
        CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
        DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
        dwt_on = 1;
      }
      uint32_t c0 = DWT->CYCCNT;
      lv_timer_handler();
      uint32_t dt = DWT->CYCCNT - c0;
      t_sum += dt; t_cnt++;
      if (dt > t_max) t_max = dt;
      ui_perf_set(t_sum, t_max, t_cnt);
    }

#if !TOUCH_CALIB_MODE
    // Touchscreen testing - LED по T_IRQ (PB9)
    // T_IRQ низкий = касание (инвертированная логика)
    if (HAL_GPIO_ReadPin(GPIOB, GPIO_PIN_9) == GPIO_PIN_RESET) {
      /* выход из режима картинки по касанию */
      if (ui_image_active()) {
        ui_image_close();
        ui_show_menu();
      }

      /* Лампа PC13 отдана индикации микрофона (см. mic_i2s.c): мигать ею
       * на касание нельзя — главный цикл перекрывал состояние каждые 1 мс. */

      // Чтение всех данных: координаты + давление + тип нажатия
      int32_t x, y;
      uint16_t pressure;
      uint8_t touch_type;
      uint16_t x_raw = 0, y_raw = 0;

      // Получаем сырые и калиброванные координаты + давление
      Touchscreen_TestReadRaw(&x_raw, &y_raw);

      if (Touchscreen_ReadAllData(&x, &y, &pressure, &touch_type)) {
        // Обычный RGB565: байтовый порядок и BGR больше не требуют костылей
        uint16_t dot_color = (uint16_t)(((CALIBRATION_DOT_COLOR_R & 0xF8) << 8) |
                                        ((CALIBRATION_DOT_COLOR_G & 0xFC) << 3) |
                                        ((CALIBRATION_DOT_COLOR_B & 0xF8) >> 3));

        // Прямая запись в панель допустима только когда SPI1 свободен:
        // во время DMA-передачи полосы кадра она испортила бы поток.
#if TOUCH_DRAW_DOTS
        if (!lvgl_flush_busy()) {
          for (int dy = 0; dy < CALIBRATION_CURRENT_DOT_SIZE; dy++) {
            for (int dx = 0; dx < CALIBRATION_CURRENT_DOT_SIZE; dx++) {
              int draw_x = x + dx - CALIBRATION_CURRENT_DOT_SIZE/2;
              int draw_y = y + dy - CALIBRATION_CURRENT_DOT_SIZE/2;
              if (draw_x >= 0 && draw_x < DISPLAY_WIDTH &&
                  draw_y >= 0 && draw_y < DISPLAY_HEIGHT) {
                ILI9341_WritePixelRotated(draw_x, draw_y, dot_color);
              }
            }
          }
        }

#endif
        // Send coordinates + pressure via UART (with tick)
        char uart_buf[128];
        sprintf(uart_buf, "RAW: t=%lu X=%u, Y=%u | CAL: X=%ld, Y=%ld | PRESS=%u\r\n",
                (unsigned long)HAL_GetTick(), x_raw, y_raw, x, y, pressure);
        chat_send_raw((const uint8_t *)uart_buf, (uint32_t)strlen(uart_buf));
      }
    }
#endif /* !TOUCH_CALIB_MODE */

    lvgl_perf_tick();   // телеметрия раз в секунду + замер полного кадра
    /* 1 мс вместо прежних 5: замер показал, что полный кадр при 1 мс — 38 мс,
     * а без паузы вовсе 43 мс (LVGL успевает лишний раз зайти в refresh).
     * Тестовые цветные пиксели убраны — они писали в SPI1 каждые 5 мс
     * и мешали DMA-передаче кадров. */
    HAL_Delay(1);

    /* USER CODE END WHILE */

    /* USER CODE BEGIN 3 */
  }
  /* USER CODE END 3 */
}

/**
  * @brief System Clock Configuration
  * @retval None
  */
void SystemClock_Config(void)
{
  RCC_OscInitTypeDef RCC_OscInitStruct = {0};
  RCC_ClkInitTypeDef RCC_ClkInitStruct = {0};

  /** Configure the main internal regulator output voltage
  */
  __HAL_RCC_PWR_CLK_ENABLE();
  __HAL_PWR_VOLTAGESCALING_CONFIG(PWR_REGULATOR_VOLTAGE_SCALE1);

  /** Initializes the RCC Oscillators according to the specified parameters
  * in the RCC_OscInitTypeDef structure.
  */
  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSE;
  RCC_OscInitStruct.HSEState = RCC_HSE_ON;
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_ON;
  RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSE;
  RCC_OscInitStruct.PLL.PLLM = 25;
  RCC_OscInitStruct.PLL.PLLN = 192;
  RCC_OscInitStruct.PLL.PLLP = RCC_PLLP_DIV2;
  RCC_OscInitStruct.PLL.PLLQ = 4;
  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)
  {
    Error_Handler();
  }

  /** Initializes the CPU, AHB and APB buses clocks
  */
  RCC_ClkInitStruct.ClockType = RCC_CLOCKTYPE_HCLK|RCC_CLOCKTYPE_SYSCLK
                              |RCC_CLOCKTYPE_PCLK1|RCC_CLOCKTYPE_PCLK2;
  RCC_ClkInitStruct.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
  RCC_ClkInitStruct.AHBCLKDivider = RCC_SYSCLK_DIV1;
  RCC_ClkInitStruct.APB1CLKDivider = RCC_HCLK_DIV2;
  RCC_ClkInitStruct.APB2CLKDivider = RCC_HCLK_DIV1;

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_3) != HAL_OK)
  {
    Error_Handler();
  }
}

/* USER CODE BEGIN 4 */

/* USER CODE END 4 */

/**
  * @brief  Period elapsed callback in non blocking mode
  * @note   This function is called  when TIM2 interrupt took place, inside
  * HAL_TIM_IRQHandler(). It makes a direct call to HAL_IncTick() to increment
  * a global variable "uwTick" used as application time base.
  * @param  htim : TIM handle
  * @retval None
  */
void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim)
{
  /* USER CODE BEGIN Callback 0 */

  /* USER CODE END Callback 0 */
  if (htim->Instance == TIM2) {
    HAL_IncTick();
    lv_tick_inc(1);  // Increment LVGL tick by 1ms
  }
  /* USER CODE BEGIN Callback 1 */

  /* USER CODE END Callback 1 */
}

/**
  * @brief  This function is executed in case of error occurrence.
  * @retval None
  */
void Error_Handler(void)
{
  /* USER CODE BEGIN Error_Handler_Debug */
  /* User can add his own implementation to report the HAL error return state */
  __disable_irq();
  while (1)
  {
  }
  /* USER CODE END Error_Handler_Debug */
}

#ifdef  USE_FULL_ASSERT
/**
  * @brief  Reports the name of the source file and the source line number
  *         where the assert_param error has occurred.
  * @param  file: pointer to the source file name
  * @param  line: assert_param error line source number
  * @retval None
  */
void assert_failed(uint8_t *file, uint32_t line)
{
  /* USER CODE BEGIN 6 */
  /* User can add his own implementation to report the file name and line number,
     ex: printf("Wrong parameters value: file %s on line %d\r\n", file, line) */
  /* USER CODE END 6 */
}
#endif /* USE_FULL_ASSERT */

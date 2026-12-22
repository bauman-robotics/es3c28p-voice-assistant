/*
 * ili9341.c
 *
 *  Created on: 2019/12/26
 *      Author: Kotetsu Yamamoto
 *      Copyright [Kotetsu Yamamoto]

I refer https://github.com/dtnghia2206/TFTLCD/blob/master/TFTLCD/ILI9341/ILI9341_Driver.c

from Original source:

MIT License

Copyright (c) 2019 NghiaDT

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

 */

#include "ili9341.h"
#include "main.h" // Hardware setting
#include "config.h" // Configuration settings

// TouchGFX partial framebuffer callback
extern void touchgfx_startNewTransfer(void);

// This function is for compatible HiLetgo ILI9341

typedef enum {
	ROTATE_0,
	ROTATE_90,
	ROTATE_180,
	ROTATE_270
} LCD_Horizontal_t;

extern void Error_Handler(void);
extern SPI_HandleTypeDef hspi1;
static __IO uint8_t spiDmaTransferComplete;

// SPI buffering system for high-performance data transfer
static uint8_t spi_buffer[SPI_BUFFER_SIZE];
static uint32_t spi_buffer_index = 0;
static uint8_t spi_buffering_enabled = 0;

void ILI9341_Reset(void);
void ILI9341_SoftReset(void);

void LCD_WR_REG(uint8_t data);
static void LCD_WR_DATA(uint8_t data);
static void LCD_direction(LCD_Horizontal_t direction);
static void RESET_L(void);
static void RESET_H(void);
 void CS_L(void);
static void DC_L(void);
static void DC_H(void);
static void LED_H(void);

// Initialization
void ILI9341_Init(void)
{
	ILI9341_Reset();
	ILI9341_SoftReset();

	/* Power Control A */
	LCD_WR_REG(0xCB);
	LCD_WR_DATA(0x39);
	LCD_WR_DATA(0x2C);
	LCD_WR_DATA(0x00);
	LCD_WR_DATA(0x34);
	LCD_WR_DATA(0x02);
	/* Power Control B */
	LCD_WR_REG(0xCF);
	LCD_WR_DATA(0x00);
	LCD_WR_DATA(0xC1);
	LCD_WR_DATA(0x30);
	/* Driver timing control A */
	LCD_WR_REG(0xE8);
	LCD_WR_DATA(0x85);
	LCD_WR_DATA(0x00);
	LCD_WR_DATA(0x78);
	/* Driver timing control B */
	LCD_WR_REG(0xEA);
	LCD_WR_DATA(0x00);
	LCD_WR_DATA(0x00);
	/* Power on Sequence control */
	LCD_WR_REG(0xED);
	LCD_WR_DATA(0x64);
	LCD_WR_DATA(0x03);
	LCD_WR_DATA(0x12);
	LCD_WR_DATA(0x81);
	/* Pump ratio control */
	LCD_WR_REG(0xF7);
	LCD_WR_DATA(0x20);
	/* Power Control 1 */
	LCD_WR_REG(0xC0);
	LCD_WR_DATA(0x10);
	/* Power Control 2 */
	LCD_WR_REG(0xC1);
	LCD_WR_DATA(0x10);
	/* VCOM Control 1 */
	LCD_WR_REG(0xC5);
	LCD_WR_DATA(0x3E);
	LCD_WR_DATA(0x28);
	/* VCOM Control 2 */
	LCD_WR_REG(0xC7);
	LCD_WR_DATA(0x86);
	/* VCOM Control 2 */
	LCD_WR_REG(0x36);
	LCD_WR_DATA(0x48);
	/* Pixel Format Set */
	LCD_WR_REG(0x3A);
	LCD_WR_DATA(0x55);    //16bit
	LCD_WR_REG(0xB1);
	LCD_WR_DATA(0x00);
	LCD_WR_DATA(0x18);
#if 0
	// Little Endian for TouchGFX
	LCD_WR_REG(0xF6);
	LCD_WR_DATA(0x01);
	LCD_WR_DATA(0x00);
	LCD_WR_DATA(0x20); // Little Endian	
#endif
	/* Display Function Control */
	LCD_WR_REG(0xB6);
	LCD_WR_DATA(0x08);
	LCD_WR_DATA(0x82);
	LCD_WR_DATA(0x27);
	/* 3GAMMA FUNCTION DISABLE */
	LCD_WR_REG(0xF2);
	LCD_WR_DATA(0x00);
	/* GAMMA CURVE SELECTED */
	LCD_WR_REG(0x26); //Gamma set
	LCD_WR_DATA(0x04); 	//Gamma Curve (G1.0) - more neutral white
	//Positive Gamma  Correction
	LCD_WR_REG(0xE0);
	LCD_WR_DATA(0x0F);
	LCD_WR_DATA(0x31);
	LCD_WR_DATA(0x2B);
	LCD_WR_DATA(0x0C);
	LCD_WR_DATA(0x0E);
	LCD_WR_DATA(0x08);
	LCD_WR_DATA(0x4E);
	LCD_WR_DATA(0xF1);
	LCD_WR_DATA(0x37);
	LCD_WR_DATA(0x07);
	LCD_WR_DATA(0x10);
	LCD_WR_DATA(0x03);
	LCD_WR_DATA(0x0E);
	LCD_WR_DATA(0x09);
	LCD_WR_DATA(0x00);
	//Negative Gamma  Correction
	LCD_WR_REG(0xE1);
	LCD_WR_DATA(0x00);
	LCD_WR_DATA(0x0E);
	LCD_WR_DATA(0x14);
	LCD_WR_DATA(0x03);
	LCD_WR_DATA(0x11);
	LCD_WR_DATA(0x07);
	LCD_WR_DATA(0x31);
	LCD_WR_DATA(0xC1);
	LCD_WR_DATA(0x48);
	LCD_WR_DATA(0x08);
	LCD_WR_DATA(0x0F);
	LCD_WR_DATA(0x0C);
	LCD_WR_DATA(0x31);
	LCD_WR_DATA(0x36);
	LCD_WR_DATA(0x0F);
	//EXIT SLEEP
	LCD_WR_REG(0x11);

	HAL_Delay(120);

	//TURN ON DISPLAY
	LCD_WR_REG(0x29);
	LCD_WR_DATA(0x2C);

	// Set orientation according to config.h
	#if defined(DISPLAY_ORIENTATION_0)
		LCD_direction(ROTATE_0);
	#elif defined(DISPLAY_ORIENTATION_90)
		LCD_direction(ROTATE_90);
	#elif defined(DISPLAY_ORIENTATION_180)
		LCD_direction(ROTATE_180);
	#elif defined(DISPLAY_ORIENTATION_270)
		LCD_direction(ROTATE_270);
	#else
		LCD_direction(ROTATE_0);  // Default
	#endif

}

void ILI9341_SetWindow(uint16_t start_x, uint16_t start_y, uint16_t end_x, uint16_t end_y)
{
	// Set Window
	LCD_WR_REG(0x2a);
	LCD_WR_DATA(start_x >> 8);
	LCD_WR_DATA(0xFF & start_x);
	LCD_WR_DATA(end_x >> 8);
	LCD_WR_DATA(0xFF & end_x);

	LCD_WR_REG(0x2b);
	LCD_WR_DATA(start_y >> 8);
	LCD_WR_DATA(0xFF & start_y);
	LCD_WR_DATA(end_y >> 8);
	LCD_WR_DATA(0xFF & end_y);

}

void ILI9341_WritePixel(uint16_t x, uint16_t y, uint16_t color)
{
	uint8_t data[2];
	data[0] = color >> 8;
	data[1] = color;
	ILI9341_SetWindow(x, y, x, y);
	// Enable to access GRAM
	LCD_WR_REG(0x2c);
	DC_H();
	// Use SPI buffer instead of direct HAL_SPI_Transmit
	SPI_BufferAddData(data, 2);
	SPI_BufferFlush(); // Flush immediately for single pixels
}

void ILI9341_WritePixelRotated(uint16_t x, uint16_t y, uint16_t color)
{
	// Apply rotation transformation based on config
	uint16_t rotated_x = ROTATE_X(x, y);
	uint16_t rotated_y = ROTATE_Y(x, y);

	uint8_t data[2];
	data[0] = color >> 8;
	data[1] = color;

	// Apply same endianess conversion as LCD_IO_WriteMultipleData
	//ConvHL(data, 2);

	ILI9341_SetWindow(rotated_x, rotated_y, rotated_x, rotated_y);
	// Enable to access GRAM
	LCD_WR_REG(0x2c);
	DC_H();
	// Use SPI buffer instead of direct HAL_SPI_Transmit
	SPI_BufferAddData(data, 2);
	SPI_BufferFlush(); // Flush for single pixels to maintain compatibility
}

void ILI9341_WriteRectangleRotated(uint16_t x, uint16_t y, uint16_t width, uint16_t height, uint16_t color)
{
	// Apply rotation transformation based on config
	uint16_t rotated_x = ROTATE_X(x, y);
	uint16_t rotated_y = ROTATE_Y(x, y);

	uint32_t total_pixels = width * height;
	uint32_t total_bytes = total_pixels * 2;

	// Set window for the rectangle
	ILI9341_SetWindow(rotated_x, rotated_y, rotated_x + width - 1, rotated_y + height - 1);

	// Enable to access GRAM
	LCD_WR_REG(0x2c);

	// Use SPI buffering for large data blocks (> 64 bytes)
	if (total_bytes > 64 && spi_buffering_enabled) {
		// Fill buffer with color data
		for (uint32_t i = 0; i < total_pixels; i++) {
			uint8_t msb = color >> 8;
			uint8_t lsb = color & 0xFF;
			SPI_BufferAddData(&msb, 1);
			SPI_BufferAddData(&lsb, 1);
		}
		// Flush the buffer (will apply ConvHL and send via SPI)
		SPI_BufferFlush();
	} else {
		// For small areas or when buffering disabled, use direct DMA
		if (total_pixels <= 512) {
			// Use LCD_IO_WriteMultipleData for small blocks
			static uint8_t dma_buffer[1024]; // 512 pixels * 2 bytes
			for (uint32_t i = 0; i < total_pixels; i++) {
				dma_buffer[i * 2] = color >> 8;
				dma_buffer[i * 2 + 1] = color & 0xFF;
			}
			LCD_IO_WriteMultipleData(dma_buffer, total_pixels);
		} else {
			// For very large areas, fallback to pixel-by-pixel
			for (uint16_t py = 0; py < height; py++) {
				for (uint16_t px = 0; px < width; px++) {
					ILI9341_WritePixelRotated(x + px, y + py, color);
				}
			}
		}
	}
}

void ILI9341_SetOrientation(uint8_t madctl_value)
{
	LCD_WR_REG(0x36);  // MADCTL register
	LCD_WR_DATA(madctl_value);
}

void ConvHL(uint8_t *s, int32_t l);

// Call this function after ILI9341_SetWindow
// This function is non blocked
// The variable for Callback is open. User should set by himself
void ILI9341_DrawBitmap(uint16_t w, uint16_t h, uint8_t *s)
{
	// Enable to access GRAM
	LCD_WR_REG(0x2c);

	DC_H();
#if 0
	__HAL_SPI_DISABLE(&hspi1);
	hspi1.Instance->CR2 |= SPI_DATASIZE_16BIT; // Set 16 bit mode
	__HAL_SPI_ENABLE(&hspi1);
#endif
	/* данные источника уже MSB первым — перестановка не нужна */
	HAL_SPI_Transmit_DMA(&hspi1, (uint8_t*)s, w * h *2);
#if 0
	__HAL_SPI_DISABLE(&hspi1);
	hspi1.Instance->CR2 &= ~(SPI_DATASIZE_16BIT); // Set 8 bit mode
	__HAL_SPI_ENABLE(&hspi1);
#endif
}

// User should call it at callback
void ILI9341_EndOfDrawBitmap(void)
{
#if 0
	__HAL_SPI_DISABLE(&hspi1);
	hspi1.Instance->CR2 &= ~(SPI_DATASIZE_16BIT); // Set 8 bit mode
	__HAL_SPI_ENABLE(&hspi1);
#endif
}

void ILI9341_Reset(void)
{
	RESET_L();
	HAL_Delay(100);
	RESET_H();
	HAL_Delay(100);
	CS_L();
	LED_H();
}

void ILI9341_SoftReset(void)
{
	uint8_t cmd;
	cmd = 0x01; //Software reset
	DC_L();
	// Use SPI buffer for reset command
	SPI_BufferAddData(&cmd, 1);
	SPI_BufferFlush(); // Reset command needs immediate execution
}


void LCD_WR_REG(uint8_t data)
{
	DC_L();
	// Use direct SPI transmission for commands (no buffering needed)
	// Remove error handler to prevent hangs - just retry if needed
	HAL_SPI_Transmit(&hspi1, &data, 1, 10);
}

static void LCD_WR_DATA(uint8_t data)
{
	DC_H();
	// Use direct SPI transmission for single data bytes (no buffering needed)
	// Remove error handler to prevent hangs - just retry if needed
	HAL_SPI_Transmit(&hspi1, &data, 1, 10);
}

void LCD_IO_WriteMultipleData(uint8_t *pData, uint32_t Size)
{
	/* данные источника уже MSB первым */

	DC_H();
//	HAL_SPI_Transmit(&hspi1, (uint8_t*)pData, Size * 2, HAL_MAX_DELAY);
	spiDmaTransferComplete = 0;
	HAL_SPI_Transmit_DMA(&hspi1, pData, Size*2 );
	//HAL_SPI_Transmit_DMA(&hspi1, (uint8_t*)pData, Size );
	while(spiDmaTransferComplete == 0);
}
/* Слабая заглушка: драйвер дисплея не зависит от LVGL. Если lvgl_port.c
 * слинкован, его сильное определение перекроет эту. */
__attribute__((weak)) void lvgl_dma_tx_complete(void) { }

void HAL_SPI_TxCpltCallback(SPI_HandleTypeDef *hspi)
{
	if (hspi->Instance == SPI1) {
		spiDmaTransferComplete = 1;
		lvgl_dma_tx_complete();   // сообщаем LVGL, что полоса ушла в панель
	}
}

// Stub functions to satisfy linker (originally for TouchGFX)
void DisplayDriver_TransferCompleteCallback(void) {
    // Empty implementation
}

void touchgfx_startNewTransfer(void) {
    // Empty implementation
}

static void LCD_direction(LCD_Horizontal_t direction)
{
	switch (direction) {
	case ROTATE_0:
		LCD_WR_REG(0x36);
		LCD_WR_DATA(0x48);
		break;
	case ROTATE_90:
		LCD_WR_REG(0x36);
		//LCD_WR_DATA(0x08);  // красн портретный режим зеркало
		//LCD_WR_DATA(0x20);  //синий 
		//LCD_WR_DATA(0x30);  // синий  
		//LCD_WR_DATA(0x60);  // синий вверх ногами и зекально отражено
		//LCD_WR_DATA(0x28); // красн
		LCD_WR_DATA(0x38); // красн
		//LCD_WR_DATA(0x68); //красный вверх ногами и зеркало 
		//LCD_WR_DATA(0xA8);  // красный, зеркало
		///LCD_WR_DATA(0xA0);    // синий зеркало
		//LCD_WR_DATA(0xE8);   //красный вверх ногами 
		//LCD_WR_DATA(0xE0);  // синий вверх ногами
		//LCD_WR_DATA(0x48);   // красный портретный режим
		 // Установить правильный MADCTL с BGR=1
		break;
	case ROTATE_180:
		LCD_WR_REG(0x36);
		LCD_WR_DATA(0x88);
		break;
	case ROTATE_270:
		LCD_WR_REG(0x36);
		LCD_WR_DATA(0xE8);
		break;
	}
}

static void RESET_L(void)
{
	HAL_GPIO_WritePin(RESET_GPIO_Port, RESET_Pin, GPIO_PIN_RESET);
}

static void RESET_H(void)
{
	HAL_GPIO_WritePin(RESET_GPIO_Port, RESET_Pin, GPIO_PIN_SET);
}

 void CS_L(void)
{
	HAL_GPIO_WritePin(SPI1_NSS_GPIO_Port, SPI1_NSS_Pin, GPIO_PIN_RESET);
}

void CS_H(void)
{
	HAL_GPIO_WritePin(SPI1_NSS_GPIO_Port, SPI1_NSS_Pin, GPIO_PIN_SET);
}

static void DC_L(void)
{
	HAL_GPIO_WritePin(DC_GPIO_Port, DC_Pin, GPIO_PIN_RESET);
}

static void DC_H(void)
{
	HAL_GPIO_WritePin(DC_GPIO_Port, DC_Pin, GPIO_PIN_SET);
}

static void LED_H(void)
{
	HAL_GPIO_WritePin(BACK_LIGHT_GPIO_Port, BACK_LIGHT_Pin, GPIO_PIN_SET);
}

void ConvHL(uint8_t *s, int32_t l)
{
	uint8_t v;
	while (l > 0) {
		v = *(s+1);
		*(s+1) = *s;
		*s = v;
		s += 2;
		l -= 2;
	}
}

// SPI Buffer Management Functions for High-Performance Data Transfer

/**
 * @brief Initialize SPI buffering system
 * @retval None
 */
void SPI_BufferInit(void)
{
	spi_buffer_index = 0;
	spi_buffering_enabled = 1;
}

/**
 * @brief Add data to SPI buffer, flush if buffer is full
 * @param data: Pointer to data to add
 * @param size: Size of data in bytes
 * @retval None
 */
void SPI_BufferAddData(uint8_t *data, uint32_t size)
{
	if (!spi_buffering_enabled) {
		// If buffering disabled, send directly
		DC_H();
		spiDmaTransferComplete = 0;
		HAL_SPI_Transmit_DMA(&hspi1, data, size);
		while(spiDmaTransferComplete == 0);
		return;
	}

	// Check if data fits in buffer
	if (spi_buffer_index + size > SPI_BUFFER_SIZE) {
		// Buffer will overflow, flush current buffer first
		SPI_BufferFlush();
	}

	// If single data chunk is larger than buffer, send directly
	if (size > SPI_BUFFER_SIZE) {
		DC_H();
		spiDmaTransferComplete = 0;
		HAL_SPI_Transmit_DMA(&hspi1, data, size);
		while(spiDmaTransferComplete == 0);
		return;
	}

	// Add data to buffer
	for (uint32_t i = 0; i < size; i++) {
		spi_buffer[spi_buffer_index++] = data[i];
	}

	// Auto-flush if buffer is getting full (leave some margin for safety)
	if (spi_buffer_index > SPI_BUFFER_SIZE - SPI_BUFFER_AUTO_FLUSH_THRESHOLD) {
		SPI_BufferFlush();
	}
}

/**
 * @brief Flush SPI buffer by sending all accumulated data via DMA
 * @retval None
 */
void SPI_BufferFlush(void)
{
	if (spi_buffer_index == 0) return;

	/* байтовый порядок уже правильный: источники кладут MSB первым */

	// Send buffer via blocking SPI transmission
	DC_H();
	// Remove error handling to prevent hangs - just transmit
	HAL_SPI_Transmit(&hspi1, spi_buffer, spi_buffer_index, 100);

	// Reset buffer
	spi_buffer_index = 0;
}

/**
 * @brief Get current buffer size
 * @retval Current number of bytes in buffer
 */
uint32_t SPI_BufferGetSize(void)
{
	return spi_buffer_index;
}

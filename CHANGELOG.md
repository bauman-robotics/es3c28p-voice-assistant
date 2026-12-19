# CHANGELOG — es3c28p-voice-assistant

## 2026-12-19

### Добавлено
- Перенесён веб-интерфейс из `31_Dsh_ili9341_stm32f411/webui/` без изменений
  (консоль, картинки, ассистент, поток микрофона, настройки).
- Перенесены голосовые утилиты: `mic_stream.py`, `mic_record.py`,
  `voice_bridge.py`, `tts.py`, `asr_test.py`, `count_test.py`.
- Локальная small-модель Vosk `data/models/vosk-model-small-ru-0.22` (88 МБ,
  в git не входит; большая модель намеренно не переносится).
- `.gitignore`, корневой `README.md`, `requirements.txt`.

### Правила
- Приняты конвенции из `09_agent_skills_36_I2c_T_sensor`: русский язык,
  CHANGELOG и коммит после каждой правки, отчёты с таблицами в `.txt`,
  без симлинков, зависимости проекта — в `.venv` внутри проекта.

### 2026-12-19 — каркас ESP-IDF
- Добавлен проект `02_firmware/` для ESP32-S3 (ESP-IDF v5.5.6):
  `CMakeLists.txt`, `partitions.csv`, `sdkconfig.defaults`.
- Зафиксированы пины ES3C28P, инициализация I2C, управление усилителем (GPIO1).
- Добавлены COBS-кодек и стартовый `main.c` с USB Serial/JTAG эхом.
- Целевые managed-компоненты: `lvgl 9.2`, `esp_lcd_ili9341`,
  `esp_lcd_touch_ft5x06`, `esp_codec_dev`.

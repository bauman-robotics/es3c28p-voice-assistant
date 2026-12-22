/**
 * @file touchscreen.c
 * @brief Touchscreen driver implementation for XPT2046/MSP2807
 */

#include "touchscreen.h"
#include "spi.h"
#include "touch_grid.h"
#include "config_store.h"

#include <string.h>

// XPT2046 команды
#define CMD_X_READ  0x90  // Чтение X координаты (12 бит)
#define CMD_Y_READ  0xD0  // Чтение Y координаты (12 бит)
#define CMD_Z1_READ 0xB0  // Чтение давления Z1
#define CMD_Z2_READ 0xC0  // Чтение давления Z2
#define CMD_TEMP0_READ 0x84 // Чтение температуры (опционально)

// Калибровочные коэффициенты (обновлены на основе реальных данных из логов)
#define X_MIN 3840   // Минимальное X из логов (0x0F*256 ≈ 3840)
#define X_MAX 29952  // Максимальное X из логов (0x75*256 ≈ 29952)
#define Y_MIN 3840   // Минимальное Y из логов
#define Y_MAX 29952  // Максимальное Y из логов
#define DISPLAY_WIDTH  320
#define DISPLAY_HEIGHT 240

/* ---------------------------------------------------------------------------
 * Фильтрация отсчётов АЦП.
 *
 * Одиночный отсчёт давал разброс до 4000 единиц (~35 px по Y): при
 * неподвижном пальце кластер точек разъезжался на 87 px. Берём медиану
 * из нескольких отсчётов и отбрасываем первый после переключения канала.
 * ------------------------------------------------------------------------- */
static uint16_t Touchscreen_ReadADC(uint8_t channel);   /* определена ниже */

static uint16_t touch_median(uint8_t channel)
{
    enum { N = 7 };
    uint16_t v[N];

    (void)Touchscreen_ReadADC(channel);      /* первый отсчёт — на прогрев */

    for (int i = 0; i < N; i++) {
        v[i] = Touchscreen_ReadADC(channel);
        for (volatile int d = 0; d < 60; d++) { }   /* пауза ~1-2 мкс между пробами */
    }

    for (int i = 1; i < N; i++) {            /* сортировка вставками */
        uint16_t k = v[i];
        int j = i - 1;
        while (j >= 0 && v[j] > k) { v[j + 1] = v[j]; j--; }
        v[j + 1] = k;
    }
    return v[N / 2];                          /* медиана */
}

/* ---------------------------------------------------------------------------
 * Калибровка: билинейная интерполяция по сетке 3x3.
 *
 * Аффинная модель (sx = a*xr + b*yr + c) давала RMS 10.5 px и заметный уход
 * на правой стороне, усиливающийся книзу: сырые отсчёты по Y гуляют вдоль
 * строки (+3434 сверху, -1074 снизу). Билинейная интерполяция по девяти
 * измеренным узлам проходит через них точно, а внутри ячеек линейна.
 *
 * Узлы измерены на этой панели экраном CAL (targets 3x3).
 * ------------------------------------------------------------------------- */
#define CAL_NX TG_NX
#define CAL_NY TG_NY

/* координаты узлов — из touch_grid.h (единый источник правды) */

/* Сырые отсчёты в узлах: cal_rx[j][i], cal_ry[j][i] (j — строка по Y).
 * Измерено на экране калибровки (сетка 5x4, 20 точек, targets из touch_grid.h). */
static float cal_rx[CAL_NY][CAL_NX] = {
    { 30584.0f, 23738.0f, 17002.0f,  9906.0f, 3178.0f },
    { 30173.0f, 23717.0f, 16845.0f,  9688.0f, 3008.0f },
    { 29941.0f, 23672.0f, 16770.0f,  9730.0f, 3181.0f },
    { 30658.0f, 23634.0f, 16677.0f,  9624.0f, 3045.0f },
};
static float cal_ry[CAL_NY][CAL_NX] = {
    { 29261.0f, 28845.0f, 29096.0f, 28930.0f, 29061.0f },
    { 20656.0f, 20642.0f, 20610.0f, 20429.0f, 20242.0f },
    { 12122.0f, 11989.0f, 11856.0f, 11568.0f, 11794.0f },
    {  3208.0f,  3728.0f,  3544.0f,  3501.0f,  3280.0f },
};

/* Заводская копия: к ней возвращаемся по «Сброс к дефолтной». */
static const float def_rx[CAL_NY][CAL_NX] = {
    { 30584.0f, 23738.0f, 17002.0f,  9906.0f, 3178.0f },
    { 30173.0f, 23717.0f, 16845.0f,  9688.0f, 3008.0f },
    { 29941.0f, 23672.0f, 16770.0f,  9730.0f, 3181.0f },
    { 30658.0f, 23634.0f, 16677.0f,  9624.0f, 3045.0f },
};
static const float def_ry[CAL_NY][CAL_NX] = {
    { 29261.0f, 28845.0f, 29096.0f, 28930.0f, 29061.0f },
    { 20656.0f, 20642.0f, 20610.0f, 20429.0f, 20242.0f },
    { 12122.0f, 11989.0f, 11856.0f, 11568.0f, 11794.0f },
    {  3208.0f,  3728.0f,  3544.0f,  3501.0f,  3280.0f },
};

static uint8_t cal_is_user;   /* 1 — работает пользовательская калибровка */

/* стартовое приближение для обратного преобразования (МНК-аффинность) */
#define CAL_A (-0.010958f)
#define CAL_B ( 0.000062f)
#define CAL_C (342.405f)
#define CAL_D ( 0.000079f)
#define CAL_E (-0.008580f)
#define CAL_F (257.589f)

/* экран -> сырые: точная билинейная интерполяция (за краями — линейное
 * продолжение, u/v выходят за [0,1]) */
static void cal_screen_to_raw(float sx, float sy, float *rx, float *ry)
{
    int i = 0, j = 0;
    while (i < CAL_NX - 2 && sx > (float)tg_x[i + 1]) i++;
    while (j < CAL_NY - 2 && sy > (float)tg_y[j + 1]) j++;

    float u = (sx - (float)tg_x[i]) / (float)(tg_x[i + 1] - tg_x[i]);
    float v = (sy - (float)tg_y[j]) / (float)(tg_y[j + 1] - tg_y[j]);

    *rx = (1.0f - u) * (1.0f - v) * cal_rx[j][i]
        + u * (1.0f - v) * cal_rx[j][i + 1]
        + (1.0f - u) * v * cal_rx[j + 1][i]
        + u * v * cal_rx[j + 1][i + 1];

    *ry = (1.0f - u) * (1.0f - v) * cal_ry[j][i]
        + u * (1.0f - v) * cal_ry[j][i + 1]
        + (1.0f - u) * v * cal_ry[j + 1][i]
        + u * v * cal_ry[j + 1][i + 1];
}

/* сырые -> экран: метод Ньютона по численному якобиану (2-3 итерации) */
static void cal_raw_to_screen(float rx, float ry, float *sx_out, float *sy_out)
{
    /* начальное приближение по аффинной модели */
    float sx = CAL_A * rx + CAL_B * ry + CAL_C;
    float sy = CAL_D * rx + CAL_E * ry + CAL_F;

    for (int it = 0; it < 4; it++) {
        float fx, fy, fx1, fy1, fx2, fy2;
        float h = 0.5f;

        cal_screen_to_raw(sx, sy, &fx, &fy);
        cal_screen_to_raw(sx + h, sy, &fx1, &fy1);
        cal_screen_to_raw(sx, sy + h, &fx2, &fy2);

        float j11 = (fx1 - fx) / h, j21 = (fy1 - fy) / h;   /* d/dsx */
        float j12 = (fx2 - fx) / h, j22 = (fy2 - fy) / h;   /* d/dsy */

        float ex = rx - fx, ey = ry - fy;
        float det = j11 * j22 - j12 * j21;
        if (det > -1e-6f && det < 1e-6f) break;

        float dsx = ( ex * j22 - ey * j12) / det;
        float dsy = (-ex * j21 + ey * j11) / det;

        sx += dsx;
        sy += dsy;

        if (dsx * dsx + dsy * dsy < 0.01f) break;
    }

    *sx_out = sx;
    *sy_out = sy;
}


// CS пин
#define TS_CS_PORT GPIOB
#define TS_CS_PIN  GPIO_PIN_13

// IRQ пин
#define TS_IRQ_PORT GPIOB
#define TS_IRQ_PIN  GPIO_PIN_9





int Touchscreen_CalIsUser(void)
{
    return cal_is_user;
}

void Touchscreen_CalUseDefault(void)
{
    memcpy(cal_rx, def_rx, sizeof(cal_rx));
    memcpy(cal_ry, def_ry, sizeof(cal_ry));
    cal_is_user = 0;
}

int Touchscreen_CalLoadUser(void)
{
    if (cfg_cal_load(cal_rx, cal_ry)) {
        cal_is_user = 1;
        return 1;
    }
    Touchscreen_CalUseDefault();
    return 0;
}

int Touchscreen_SaveCalGrid(const float rx[CAL_NY][CAL_NX], const float ry[CAL_NY][CAL_NX])
{
    if (!cfg_cal_save(rx, ry)) return 0;
    memcpy(cal_rx, rx, sizeof(cal_rx));
    memcpy(cal_ry, ry, sizeof(cal_ry));
    cal_is_user = 1;
    return 1;
}

void Touchscreen_GetCalGrid(float rx[CAL_NY][CAL_NX], float ry[CAL_NY][CAL_NX])
{
    memcpy(rx, cal_rx, sizeof(cal_rx));
    memcpy(ry, cal_ry, sizeof(cal_ry));
}

/**
 * @brief Чтение 16-битного значения ADC от XPT2046 (адаптировано из ILI9341_Touchscreen)
 * @param channel Команда канала (CMD_X_READ, CMD_Y_READ, etc.)
 * @return 16-битное значение
 */
static uint16_t Touchscreen_ReadADC(uint8_t channel) {
    // CS низкий для всей транзакции
    HAL_GPIO_WritePin(TS_CS_PORT, TS_CS_PIN, GPIO_PIN_RESET);

    // Отправляем команду
    uint8_t cmd_dummy;
    HAL_SPI_TransmitReceive(&hspi2, &channel, &cmd_dummy, 1, 10);

    // Читаем 2 байта данных (16 бит) как в ILI9341_Touchscreen
    uint8_t data_bytes[2] = {0x00, 0x00};
    uint8_t rx_bytes[2];
    HAL_SPI_TransmitReceive(&hspi2, data_bytes, rx_bytes, 2, 10);

    // CS высокий
    HAL_GPIO_WritePin(TS_CS_PORT, TS_CS_PIN, GPIO_PIN_SET);

    // Собираем 16-битное значение (старший байт первый)
    uint16_t result = (rx_bytes[0] << 8) | rx_bytes[1];

    return result;
}

/**
 * @brief Инициализация тачскрина
 */
void Touchscreen_Init(void) {
    // GPIO для CS уже настроен в spi.c для SPI2
    // IRQ пин уже настроен в spi.c как вход

    // Убедимся что CS в высоком состоянии
    HAL_GPIO_WritePin(TS_CS_PORT, TS_CS_PIN, GPIO_PIN_SET);

    /* Пользовательская калибровка из флеша важнее заводской; если её нет
     * или она повреждена — остаётся таблица из прошивки. */
    Touchscreen_CalLoadUser();
}

/**
 * @brief Проверка касания экрана
 * @return 1 если нажат, 0 если нет
 */
uint8_t Touchscreen_IsPressed(void) {
    // IRQ низкий = касание
    return (HAL_GPIO_ReadPin(TS_IRQ_PORT, TS_IRQ_PIN) == GPIO_PIN_RESET) ? 1 : 0;
}

/**
 * @brief Чтение координат с преобразованием
 * @param x Указатель на X координату (0-319)
 * @param y Указатель на Y координату (0-239)
 * @return 1 если успешно, 0 если ошибка
 */
uint8_t Touchscreen_ReadXY(int32_t *x, int32_t *y) {
    if (!Touchscreen_IsPressed()) {
        return 0; // Нет касания
    }

    // Чтение сырых значений (медиана из 7 отсчётов на канал)
    uint16_t x_raw = touch_median(CMD_X_READ);
    uint16_t y_raw = touch_median(CMD_Y_READ);

    // Билинейная калибровка по сетке 3x3 (см. cal_* выше)
    float sx, sy;
    cal_raw_to_screen((float)x_raw, (float)y_raw, &sx, &sy);
    *x = (int32_t)(sx + 0.5f);
    *y = (int32_t)(sy + 0.5f);

    // Ограничение диапазона
    if (*x < 0) *x = 0;
    if (*x >= DISPLAY_WIDTH) *x = DISPLAY_WIDTH - 1;
    if (*y < 0) *y = 0;
    if (*y >= DISPLAY_HEIGHT) *y = DISPLAY_HEIGHT - 1;

    return 1;
}

/**
 * @brief Чтение силы нажатия
 * @param pressure Указатель на значение давления (0-4095)
 * @param touch_type Указатель на тип нажатия (0=нет, 1=легкое, 2=среднее, 3=сильное)
 * @return 1 если успешно, 0 если ошибка
 */
uint8_t Touchscreen_ReadPressure(uint16_t *pressure, uint8_t *touch_type) {
    if (!Touchscreen_IsPressed()) {
        *pressure = 0;
        *touch_type = 0; // Нет касания
        return 0;
    }

    // Чтение значения Z1 (давление)
    uint16_t z1 = Touchscreen_ReadADC(CMD_Z1_READ);

    // Для простоты используем Z1 как показатель давления
    // Правильная формула: pressure = (Z1 - Z2) / (Z1 + Z2), но требует чтения Z2
    *pressure = z1;

    // Определение типа нажатия по силе
    if (z1 < 500) {
        *touch_type = 1; // Легкое нажатие
    } else if (z1 < 1500) {
        *touch_type = 2; // Среднее нажатие
    } else {
        *touch_type = 3; // Сильное нажатие
    }

    return 1;
}

/**
 * @brief Чтение всех данных: координаты + давление + тип нажатия
 * @param x Указатель на X координату (0-319)
 * @param y Указатель на Y координату (0-239)
 * @param pressure Указатель на значение давления (0-4095)
 * @param touch_type Указатель на тип нажатия (0=нет, 1=легкое, 2=среднее, 3=сильное)
 * @return 1 если успешно, 0 если ошибка
 */
uint8_t Touchscreen_ReadAllData(int32_t *x, int32_t *y, uint16_t *pressure, uint8_t *touch_type) {
    if (!Touchscreen_ReadXY(x, y)) {
        *pressure = 0;
        *touch_type = 0;
        return 0;
    }

    return Touchscreen_ReadPressure(pressure, touch_type);
}

/**
 * @brief Чтение сырых значений для отладки
 * @param x_raw Указатель на сырое X
 * @param y_raw Указатель на сырое Y
 */
void Touchscreen_TestReadRaw(uint16_t *x_raw, uint16_t *y_raw) {
    if (!Touchscreen_IsPressed()) {
        *x_raw = 0;
        *y_raw = 0;
        return;
    }

    /* ВАЖНО: тот же путь, что и в Touchscreen_ReadXY (медиана 7).
     * Раньше здесь были одиночные отсчёты, и калибровка снималась «грязными»
     * значениями, а применялась к «чистым» — отсюда систематический сдвиг
     * по диагонали (левый верх / правый низ). */
    *x_raw = touch_median(CMD_X_READ);
    *y_raw = touch_median(CMD_Y_READ);
}

#include "dc_lcd.h"

#include <string.h>

#include "dc_board.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_heap_caps.h"
#include "jpeg_decoder.h"
#include "esp_lcd_panel_io.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "dc_lcd";

#define LCD_HOST SPI2_HOST
#define LCD_SPI_HZ (10 * 1000 * 1000)
#define LCD_W DC_LCD_W
#define LCD_H DC_LCD_H
#define DEC_W 640
#define DEC_H 480

static esp_lcd_panel_io_handle_t s_io;
static bool s_ready;
static uint8_t *s_dec_buf;  // 320×240 RGB565
static size_t s_dec_size;
static uint8_t *s_disp_buf; // 240×240 RGB565

static void lcd_cmd(uint8_t c, const uint8_t *p, size_t n)
{
    esp_lcd_panel_io_tx_param(s_io, c, p, n);
}

static void lcd_cmd1(uint8_t c, uint8_t d)
{
    lcd_cmd(c, &d, 1);
}

static void lcd_window(uint16_t x1, uint16_t y1, uint16_t x2, uint16_t y2)
{
    uint8_t b[4];
    b[0] = x1 >> 8;
    b[1] = x1 & 0xFF;
    b[2] = x2 >> 8;
    b[3] = x2 & 0xFF;
    lcd_cmd(0x2A, b, 4);
    b[0] = y1 >> 8;
    b[1] = y1 & 0xFF;
    b[2] = y2 >> 8;
    b[3] = y2 & 0xFF;
    lcd_cmd(0x2B, b, 4);
    lcd_cmd(0x2C, NULL, 0);
}

esp_err_t dc_lcd_init(void)
{
    if (s_ready) {
        return ESP_OK;
    }

    // 复位
    gpio_config_t rst = {
        .pin_bit_mask = 1ULL << DC_LCD_RST,
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = 0,
        .pull_down_en = 0,
        .intr_type = GPIO_INTR_DISABLE,
    };
    gpio_config(&rst);
    gpio_set_level(DC_LCD_RST, 0);
    vTaskDelay(pdMS_TO_TICKS(100));
    gpio_set_level(DC_LCD_RST, 1);
    vTaskDelay(pdMS_TO_TICKS(100));

    s_dec_size = DEC_W * DEC_H * 2;
    s_dec_buf = heap_caps_malloc(s_dec_size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    s_disp_buf = heap_caps_malloc(LCD_W * LCD_H * 2, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!s_dec_buf || !s_disp_buf) {
        ESP_LOGE(TAG, "no PSRAM for LCD buffers");
        return ESP_ERR_NO_MEM;
    }
    memset(s_disp_buf, 0, LCD_W * LCD_H * 2);

    spi_bus_config_t buscfg = {
        .sclk_io_num = DC_LCD_SCLK,
        .mosi_io_num = DC_LCD_MOSI,
        .miso_io_num = -1,
        .quadwp_io_num = -1,
        .quadhd_io_num = -1,
        .max_transfer_sz = LCD_W * LCD_H * 2 + 64,
    };
    esp_err_t err = spi_bus_initialize(LCD_HOST, &buscfg, SPI_DMA_CH_AUTO);
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) {
        ESP_LOGE(TAG, "spi bus init: %s", esp_err_to_name(err));
        return err;
    }

    esp_lcd_panel_io_spi_config_t io_conf = {
        .dc_gpio_num = DC_LCD_DC,
        .cs_gpio_num = -1,
        .pclk_hz = LCD_SPI_HZ,
        .lcd_cmd_bits = 8,
        .lcd_param_bits = 8,
        .spi_mode = 0,
        .trans_queue_depth = 4,
    };
    err = esp_lcd_new_panel_io_spi((esp_lcd_spi_bus_handle_t)LCD_HOST, &io_conf, &s_io);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "panel io: %s", esp_err_to_name(err));
        return err;
    }

    // 厂家初始化序列（STC1.3-A，照抄 lcd_init.c）
    lcd_cmd(0x11, NULL, 0);
    vTaskDelay(pdMS_TO_TICKS(120));
    lcd_cmd1(0x36, 0x00);
    lcd_cmd1(0x3A, 0x05); // 16bit/pixel
    {
        uint8_t p[] = {0x0C, 0x0C, 0x00, 0x33, 0x33};
        lcd_cmd(0xB2, p, 5);
    }
    lcd_cmd1(0xB7, 0x35);
    lcd_cmd1(0xBB, 0x37);
    lcd_cmd1(0xC0, 0x2C);
    lcd_cmd1(0xC2, 0x01);
    lcd_cmd1(0xC3, 0x12);
    lcd_cmd1(0xC4, 0x20);
    lcd_cmd1(0xC6, 0x0F);
    {
        uint8_t p[] = {0xA4, 0xA1};
        lcd_cmd(0xD0, p, 2);
    }
    {
        uint8_t p[] = {0xD0, 0x04, 0x0D, 0x11, 0x13, 0x2B, 0x3F,
                       0x54, 0x4C, 0x18, 0x0D, 0x0B, 0x1F, 0x23};
        lcd_cmd(0xE0, p, 14);
    }
    {
        uint8_t p[] = {0xD0, 0x04, 0x0C, 0x11, 0x13, 0x2C, 0x3F,
                       0x44, 0x51, 0x2F, 0x1F, 0x1F, 0x20, 0x23};
        lcd_cmd(0xE1, p, 14);
    }
    lcd_cmd(0x21, NULL, 0);
    lcd_cmd(0x29, NULL, 0);
    vTaskDelay(pdMS_TO_TICKS(120));

    lcd_window(0, 0, LCD_W - 1, LCD_H - 1);
    esp_lcd_panel_io_tx_color(s_io, -1, s_disp_buf, LCD_W * LCD_H * 2);

    s_ready = true;
    ESP_LOGI(TAG, "ST7789 ready (%dx%d, SPI %dMHz)", LCD_W, LCD_H, LCD_SPI_HZ / 1000000);
    return ESP_OK;
}

bool dc_lcd_ready(void)
{
    return s_ready;
}

esp_err_t dc_lcd_show_jpeg(const uint8_t *jpeg, size_t len)
{
    if (!s_ready || !jpeg || len == 0) {
        return ESP_ERR_INVALID_STATE;
    }

    esp_jpeg_image_cfg_t cfg = {
        .indata = (uint8_t *)jpeg,
        .indata_size = (uint32_t)len,
        .outbuf = s_dec_buf,
        .outbuf_size = (uint32_t)s_dec_size,
        .out_format = JPEG_IMAGE_FORMAT_RGB565,
        .out_scale = JPEG_IMAGE_SCALE_0,
        .flags.swap_color_bytes = 1,
    };
    esp_jpeg_image_output_t img = {0};

    esp_err_t err = esp_jpeg_decode(&cfg, &img);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "jpeg decode failed: %s", esp_err_to_name(err));
        return err;
    }

    // 中心裁剪到 240×240
    int x0 = ((int)img.width - LCD_W) / 2;
    int y0 = ((int)img.height - LCD_H) / 2;
    if (x0 < 0) x0 = 0;
    if (y0 < 0) y0 = 0;

    for (int y = 0; y < LCD_H; y++) {
        const uint8_t *src = s_dec_buf + ((size_t)(y0 + y) * img.width + x0) * 2;
        memcpy(s_disp_buf + (size_t)y * LCD_W * 2, src, LCD_W * 2);
    }

    lcd_window(0, 0, LCD_W - 1, LCD_H - 1);
    err = esp_lcd_panel_io_tx_color(s_io, -1, s_disp_buf, LCD_W * LCD_H * 2);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "lcd tx failed: %s", esp_err_to_name(err));
    }
    return err;
}

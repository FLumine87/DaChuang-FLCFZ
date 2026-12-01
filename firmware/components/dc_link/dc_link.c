#include "dc_link.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "dc_board.h"
#include "driver/uart.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

static const char *TAG = "dc_link";

static dc_frame_cb_t s_cb;
static void *s_ctx;
static SemaphoreHandle_t s_tx_mutex;
static volatile bool s_tx_busy;
static uint8_t s_txbuf[DC_PROTO_MAX_FRAME];
static dc_parser_t s_parser;

/// 自定义日志输出：发送帧期间直接丢弃，避免文本插进二进制帧。
static int dc_log_vprintf(const char *fmt, va_list ap)
{
    if (s_tx_busy) {
        return 0;
    }

    char line[256];
    int n = vsnprintf(line, sizeof(line), fmt, ap);
    if (n <= 0) {
        return n;
    }

    size_t len = (size_t)n;
    if (len >= sizeof(line)) {
        len = sizeof(line) - 1;
    }
    if (s_tx_mutex &&
        xSemaphoreTake(s_tx_mutex, pdMS_TO_TICKS(50)) == pdTRUE) {
        uart_write_bytes(UART_NUM_0, line, len);
        xSemaphoreGive(s_tx_mutex);
    }
    return n;
}

static void rx_task(void *arg)
{
    (void)arg;
    uint8_t buf[256];

    for (;;) {
        int n = uart_read_bytes(UART_NUM_0, buf, sizeof(buf), pdMS_TO_TICKS(100));
        if (n > 0) {
            dc_parser_feed(&s_parser, buf, (size_t)n, s_cb, s_ctx);
        }
    }
}

esp_err_t dc_link_init(uint32_t baud)
{
    s_tx_mutex = xSemaphoreCreateMutex();
    if (!s_tx_mutex) {
        return ESP_ERR_NO_MEM;
    }
    dc_parser_init(&s_parser);

    uart_config_t cfg = {
        .baud_rate = (int)baud,
        .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };

    ESP_ERROR_CHECK(uart_param_config(DC_UART_NUM, &cfg));
    ESP_ERROR_CHECK(uart_set_pin(DC_UART_NUM, DC_UART_TX, DC_UART_RX,
                                 UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));
    ESP_ERROR_CHECK(uart_driver_install(DC_UART_NUM, 4096, 8192, 0, NULL, 0));

    esp_log_set_vprintf(dc_log_vprintf);

    BaseType_t ok = xTaskCreate(rx_task, "dc_link_rx", 4096, NULL, 10, NULL);
    if (ok != pdPASS) {
        return ESP_ERR_NO_MEM;
    }

    ESP_LOGI(TAG, "uart%d ready @%d (tx=%d rx=%d)", DC_UART_NUM, (int)baud,
             DC_UART_TX, DC_UART_RX);
    return ESP_OK;
}

void dc_link_set_callback(dc_frame_cb_t cb, void *ctx)
{
    s_cb = cb;
    s_ctx = ctx;
}

esp_err_t dc_link_send(uint8_t type, uint16_t seq, const uint8_t *payload, uint16_t len)
{
    if (len > DC_PROTO_MAX_PAYLOAD || !s_tx_mutex) {
        return ESP_ERR_INVALID_ARG;
    }

    if (xSemaphoreTake(s_tx_mutex, pdMS_TO_TICKS(1000)) != pdTRUE) {
        return ESP_ERR_TIMEOUT;
    }

    size_t n = dc_frame_encode(type, seq, payload, len, s_txbuf, sizeof(s_txbuf));
    if (n == 0) {
        xSemaphoreGive(s_tx_mutex);
        return ESP_ERR_INVALID_SIZE;
    }

    s_tx_busy = true;
    int written = uart_write_bytes(DC_UART_NUM, s_txbuf, n);
    s_tx_busy = false;
    xSemaphoreGive(s_tx_mutex);

    return (written == (int)n) ? ESP_OK : ESP_FAIL;
}

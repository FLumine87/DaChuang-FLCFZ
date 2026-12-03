#pragma once

#include <stdint.h>

#include "dc_proto.h"
#include "esp_err.h"

/// 初始化 UART0（CH343）+ 接收任务；会接管 ESP_LOG 输出以便发送帧时静音。
esp_err_t dc_link_init(uint32_t baud);

void dc_link_set_callback(dc_frame_cb_t cb, void *ctx);

/// 发送一帧；内部互斥，发送期间日志被丢弃。
esp_err_t dc_link_send(uint8_t type, uint16_t seq, const uint8_t *payload, uint16_t len);

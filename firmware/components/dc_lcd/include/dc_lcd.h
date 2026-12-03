#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

/// 初始化 ST7789（1.3" 240×240，U7 7 脚，背光常亮）。
esp_err_t dc_lcd_init(void);

bool dc_lcd_ready(void);

/// 解码 JPEG（QVGA），中心裁剪成 240×240，推到屏上。
esp_err_t dc_lcd_show_jpeg(const uint8_t *jpeg, size_t len);

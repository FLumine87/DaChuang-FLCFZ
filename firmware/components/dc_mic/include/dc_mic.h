#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

/// 初始化 INMP441 I2S RX（16 kHz / 单声道 / 左声道）。
esp_err_t dc_mic_init(void);
bool dc_mic_ready(void);

/// 读取 int16 PCM 采样，返回实际采样数（0 表示超时/未就绪）。
size_t dc_mic_read(int16_t *dst, size_t max_samples, uint32_t timeout_ms);

/// IMA ADPCM 编码（4:1，块 256 采样 / 132 字节）。返回写入字节数，0 表示容量不足。
size_t dc_mic_adpcm_encode(const int16_t *pcm, size_t samples, uint8_t *out, size_t cap);

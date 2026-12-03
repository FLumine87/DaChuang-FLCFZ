#pragma once

#include <stdbool.h>

#include "esp_camera.h"
#include "esp_err.h"

/// 初始化 OV2640（JPEG / QVGA / quality 12 / 2 帧 PSRAM）。只应调用一次。
esp_err_t dc_cam_init(void);
bool dc_cam_ready(void);

camera_fb_t *dc_cam_grab(void);
void dc_cam_return(camera_fb_t *fb);

/// 按请求宽度切分辨率并设 JPEG 质量（1–63，越大越糊）。
void dc_cam_set_format(int width, int quality);

framesize_t dc_cam_framesize_for_width(int width);

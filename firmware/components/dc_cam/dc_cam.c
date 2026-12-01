#include "dc_cam.h"

#include "dc_board.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "dc_cam";

static bool s_inited;
static bool s_ready;
static framesize_t s_fs = FRAMESIZE_QVGA;
static int s_quality = 12;

esp_err_t dc_cam_init(void)
{
    if (s_inited) {
        return s_ready ? ESP_OK : ESP_ERR_INVALID_STATE;
    }
    s_inited = true;

    camera_config_t cfg = {
        .pin_pwdn = DC_CAM_PIN_PWDN,
        .pin_reset = DC_CAM_PIN_RESET,
        .pin_xclk = DC_CAM_PIN_XCLK,
        .pin_sccb_sda = DC_CAM_PIN_SIOD,
        .pin_sccb_scl = DC_CAM_PIN_SIOC,
        .pin_d7 = DC_CAM_PIN_D7,
        .pin_d6 = DC_CAM_PIN_D6,
        .pin_d5 = DC_CAM_PIN_D5,
        .pin_d4 = DC_CAM_PIN_D4,
        .pin_d3 = DC_CAM_PIN_D3,
        .pin_d2 = DC_CAM_PIN_D2,
        .pin_d1 = DC_CAM_PIN_D1,
        .pin_d0 = DC_CAM_PIN_D0,
        .pin_vsync = DC_CAM_PIN_VSYNC,
        .pin_href = DC_CAM_PIN_HREF,
        .pin_pclk = DC_CAM_PIN_PCLK,
        .xclk_freq_hz = 20000000,
        .ledc_timer = LEDC_TIMER_0,
        .ledc_channel = LEDC_CHANNEL_0,
        .pixel_format = PIXFORMAT_JPEG,
        .frame_size = FRAMESIZE_QVGA,
        .jpeg_quality = 12,
        .fb_count = 2,
        .fb_location = CAMERA_FB_IN_PSRAM,
        .grab_mode = CAMERA_GRAB_WHEN_EMPTY,
    };

    esp_err_t err = esp_camera_init(&cfg);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "esp_camera_init failed: 0x%x (%s)", err, esp_err_to_name(err));
        s_ready = false;
        return err;
    }

    s_ready = true;

    // 模块安装方向是倒的：传感器内部 vflip + hmirror = 旋转 180°
    // 这样 JPEG 本身就正了，LCD 和浏览器都不需要再转
    sensor_t *sensor = esp_camera_sensor_get();
    if (sensor) {
        sensor->set_vflip(sensor, 1);
        sensor->set_hmirror(sensor, 1);
        ESP_LOGI(TAG, "sensor rotated 180 (vflip+hmirror)");
    }
    s_fs = FRAMESIZE_QVGA;
    s_quality = 12;
    ESP_LOGI(TAG, "OV2640 ready (QVGA JPEG q=12)");

    // 等自动曝光稳定；这段时间日志正常输出
    vTaskDelay(pdMS_TO_TICKS(1500));
    return ESP_OK;
}

bool dc_cam_ready(void)
{
    return s_ready;
}

camera_fb_t *dc_cam_grab(void)
{
    if (!s_ready) {
        return NULL;
    }
    return esp_camera_fb_get();
}

void dc_cam_return(camera_fb_t *fb)
{
    if (fb) {
        esp_camera_fb_return(fb);
    }
}

framesize_t dc_cam_framesize_for_width(int width)
{
    if (width <= 160) {
        return FRAMESIZE_QQVGA;
    }
    if (width <= 320) {
        return FRAMESIZE_QVGA;
    }
    if (width <= 640) {
        return FRAMESIZE_VGA;
    }
    return FRAMESIZE_QVGA;
}

void dc_cam_set_format(int width, int quality)
{
    if (!s_ready) {
        return;
    }
    sensor_t *sensor = esp_camera_sensor_get();
    if (!sensor) {
        return;
    }

    framesize_t fs = dc_cam_framesize_for_width(width);
    if (fs != s_fs) {
        if (sensor->set_framesize(sensor, fs) == 0) {
            s_fs = fs;
            ESP_LOGI(TAG, "framesize -> %d", (int)fs);
        }
    }

    if (quality >= 1 && quality <= 63 && quality != s_quality) {
        if (sensor->set_quality(sensor, quality) == 0) {
            s_quality = quality;
            ESP_LOGI(TAG, "quality -> %d", quality);
        }
    }
}

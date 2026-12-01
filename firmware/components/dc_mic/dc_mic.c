#include "dc_mic.h"

#include "dc_board.h"
#include "driver/i2s_std.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"

static const char *TAG = "dc_mic";

#define MIC_RATE 16000
#define MIC_RAW_MAX 1024

static i2s_chan_handle_t s_rx;
static bool s_ready;
static int32_t s_raw[MIC_RAW_MAX];

esp_err_t dc_mic_init(void)
{
    if (s_ready) {
        return ESP_OK;
    }

    i2s_chan_config_t chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    chan_cfg.dma_desc_num = 8;
    chan_cfg.dma_frame_num = 256;

    esp_err_t err = i2s_new_channel(&chan_cfg, NULL, &s_rx);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "i2s_new_channel: %s", esp_err_to_name(err));
        return err;
    }

    i2s_std_config_t std_cfg = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(MIC_RATE),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT,
                                                        I2S_SLOT_MODE_MONO),
        .gpio_cfg = {
            .mclk = I2S_GPIO_UNUSED,
            .bclk = DC_MIC_SCK,
            .ws = DC_MIC_WS,
            .dout = I2S_GPIO_UNUSED,
            .din = DC_MIC_SD,
            .invert_flags = {false, false, false},
        },
    };
    std_cfg.slot_cfg.slot_mask = I2S_STD_SLOT_LEFT;

    err = i2s_channel_init_std_mode(s_rx, &std_cfg);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "init std: %s", esp_err_to_name(err));
        return err;
    }
    err = i2s_channel_enable(s_rx);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "enable: %s", esp_err_to_name(err));
        return err;
    }

    s_ready = true;
    ESP_LOGI(TAG, "INMP441 ready: WS=%d SCK=%d SD=%d %dHz", DC_MIC_WS, DC_MIC_SCK,
             DC_MIC_SD, MIC_RATE);
    return ESP_OK;
}

bool dc_mic_ready(void)
{
    return s_ready;
}

size_t dc_mic_read(int16_t *dst, size_t max_samples, uint32_t timeout_ms)
{
    if (!s_ready || !dst || max_samples == 0) {
        return 0;
    }

    size_t want_samples = max_samples < MIC_RAW_MAX ? max_samples : MIC_RAW_MAX;
    size_t want_bytes = want_samples * sizeof(int32_t);
    size_t got_bytes = 0;

    esp_err_t err = i2s_channel_read(s_rx, s_raw, want_bytes, &got_bytes,
                                     pdMS_TO_TICKS(timeout_ms));
    if (err != ESP_OK || got_bytes == 0) {
        return 0;
    }

    size_t n = got_bytes / sizeof(int32_t);
    for (size_t i = 0; i < n; i++) {
        // INMP441 24-bit 左对齐，右移 16 位得到 int16 PCM
        dst[i] = (int16_t)(s_raw[i] >> 16);
    }
    return n;
}

/* ---------------- IMA ADPCM ---------------- */

#define ADPCM_BLOCK_SAMPLES 256
#define ADPCM_BLOCK_BYTES 132

static const int16_t s_step[89] = {
    7,     8,     9,     10,    11,    12,    13,    14,    16,    17,
    19,    21,    23,    25,    28,    31,    34,    37,    41,    45,
    50,    55,    60,    66,    73,    80,    88,    97,    107,   118,
    130,   143,   157,   173,   190,   209,   230,   253,   279,   307,
    337,   371,   408,   449,   494,   544,   598,   658,   724,   796,
    876,   963,   1060,  1166,  1282,  1411,  1552,  1707,  1878,  2066,
    2272,  2499,  2749,  3024,  3327,  3660,  4026,  4428,  4871,  5358,
    5894,  6484,  7132,  7845,  8630,  9493,  10442, 11487, 12635, 13899,
    15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
};

static const int8_t s_index_adjust[16] = {
    -1, -1, -1, -1, 2, 4, 6, 8,
    -1, -1, -1, -1, 2, 4, 6, 8,
};

size_t dc_mic_adpcm_encode(const int16_t *pcm, size_t samples, uint8_t *out, size_t cap)
{
    if (!pcm || !out || samples == 0) {
        return 0;
    }

    size_t written = 0;
    size_t pos = 0;

    while (pos < samples) {
        size_t n = samples - pos;
        if (n > ADPCM_BLOCK_SAMPLES) {
            n = ADPCM_BLOCK_SAMPLES;
        }

        size_t need = 4 + n / 2;
        if (written + need > cap) {
            break;
        }

        int pred = pcm[pos];
        int index = 0;

        out[written++] = (uint8_t)(pred & 0xFF);
        out[written++] = (uint8_t)((pred >> 8) & 0xFF);
        out[written++] = (uint8_t)index;
        out[written++] = 0;

        int half = 0;
        uint8_t byte = 0;

        for (size_t k = 1; k < n; k++) {
            int sample = pcm[pos + k];
            int step = s_step[index];
            int diff = sample - pred;
            int sign = diff < 0;
            if (sign) {
                diff = -diff;
            }

            int delta = 0;
            int vpdiff = step >> 3;

            if (diff >= step) {
                delta |= 4;
                diff -= step;
                vpdiff += step;
            }
            step >>= 1;
            if (diff >= step) {
                delta |= 2;
                diff -= step;
                vpdiff += step;
            }
            step >>= 1;
            if (diff >= step) {
                delta |= 1;
                vpdiff += step;
            }

            if (sign) {
                vpdiff = -vpdiff;
            }
            pred += vpdiff;
            if (pred > 32767) {
                pred = 32767;
            } else if (pred < -32768) {
                pred = -32768;
            }

            index += s_index_adjust[delta];
            if (index < 0) {
                index = 0;
            } else if (index > 88) {
                index = 88;
            }

            uint8_t nib = (uint8_t)(delta | (sign ? 8 : 0));
            if (half == 0) {
                byte = nib;
                half = 1;
            } else {
                byte |= (uint8_t)(nib << 4);
                out[written++] = byte;
                half = 0;
            }
        }

        if (half) {
            out[written++] = byte;
        }

        pos += n;
    }

    return written;
}

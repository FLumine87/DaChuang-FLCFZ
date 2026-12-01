#include <string.h>
#include <stdlib.h>
#include <math.h>

#include "cJSON.h"
#include "dc_board.h"
#include "dc_cam.h"
#include "dc_lcd.h"
#include "dc_link.h"
#include "dc_mic.h"
#include "esp_heap_caps.h"
#include "dc_proto.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"

static const char *TAG = "dc_app";

#define FW_VERSION "0.1.0"
#define CHUNK_SIZE 1024
#define CMD_QUEUE_LEN 8

#ifndef M_PI
#define M_PI 3.14159265f
#endif

extern const unsigned char bench_jpeg[];
extern const unsigned int bench_jpeg_len;

typedef struct {
    uint8_t type;
    uint16_t seq;
    uint16_t len;
    uint8_t payload[DC_PROTO_MAX_PAYLOAD];
} app_msg_t;

static QueueHandle_t s_cmd_q;
static bool s_streaming;
static uint32_t s_stream_fps = 2;
static int s_stream_w = 320;
static int s_stream_q = 12;
static uint32_t s_frames;
static uint32_t s_drops;
static uint32_t s_frame_id;
static TickType_t s_last_cap;
static TickType_t s_last_status;
static volatile bool s_recording;
static volatile bool s_bench;

static void send_json(uint8_t type, uint16_t seq, cJSON *root)
{
    char *text = cJSON_PrintUnformatted(root);
    if (text) {
        dc_link_send(type, seq, (const uint8_t *)text, (uint16_t)strlen(text));
        cJSON_free(text);
    }
    cJSON_Delete(root);
}

static void send_ack(uint16_t seq, bool ok, const char *err)
{
    cJSON *o = cJSON_CreateObject();
    if (!o) {
        return;
    }
    cJSON_AddNumberToObject(o, "seq", seq);
    cJSON_AddNumberToObject(o, "ok", ok ? 1 : 0);
    if (!ok) {
        cJSON_AddStringToObject(o, "err", err ? err : "error");
    }
    send_json(DC_MSG_ACK, seq, o);
}

static void send_hello(void)
{
    cJSON *o = cJSON_CreateObject();
    if (!o) {
        return;
    }
    cJSON_AddStringToObject(o, "fw", FW_VERSION);
    cJSON_AddStringToObject(o, "board", DC_BOARD_NAME);
    cJSON *caps = cJSON_AddArrayToObject(o, "caps");
    if (caps) {
        cJSON_AddItemToArray(caps, cJSON_CreateString("cam"));
        cJSON_AddItemToArray(caps, cJSON_CreateString("mic"));
    }
    cJSON_AddNumberToObject(o, "chunk", CHUNK_SIZE);
    cJSON_AddNumberToObject(o, "baud", DC_UART_BAUD);
    send_json(DC_MSG_HELLO, 0, o);
}

static void send_status(uint16_t seq)
{
    cJSON *o = cJSON_CreateObject();
    if (!o) {
        return;
    }
    cJSON_AddNumberToObject(o, "seq", seq);
    cJSON_AddStringToObject(o, "fw", FW_VERSION);
    cJSON_AddStringToObject(o, "board", DC_BOARD_NAME);
    cJSON_AddNumberToObject(o, "up", (double)(esp_timer_get_time() / 1000));
    cJSON_AddNumberToObject(o, "heap", (double)esp_get_free_heap_size());
    cJSON_AddStringToObject(o, "mode", s_streaming ? "stream" : "idle");
    cJSON_AddNumberToObject(o, "stream", s_streaming ? 1 : 0);
    cJSON_AddNumberToObject(o, "fps", s_stream_fps);
    cJSON_AddNumberToObject(o, "frames", (double)s_frames);
    cJSON_AddNumberToObject(o, "drops", (double)s_drops);
    cJSON_AddNumberToObject(o, "chunk", CHUNK_SIZE);
    cJSON_AddNumberToObject(o, "baud", DC_UART_BAUD);
    cJSON_AddBoolToObject(o, "cam", dc_cam_ready());
    cJSON_AddBoolToObject(o, "lcd", dc_lcd_ready());
    cJSON_AddBoolToObject(o, "mic", dc_mic_ready());
    cJSON_AddBoolToObject(o, "rec", s_recording);
    cJSON_AddBoolToObject(o, "bench", s_bench);
    send_json(DC_MSG_STATUS, seq, o);
}

static void send_image_buf(uint16_t seq, const uint8_t *buf, size_t len, uint32_t w, uint32_t h)
{
    if (!buf || len == 0 || len > 0xFFFFu) {
        s_drops++;
        return;
    }

    s_frames++;

    cJSON *o = cJSON_CreateObject();
    if (!o) {
        s_drops++;
        return;
    }
    cJSON_AddNumberToObject(o, "id", (double)(++s_frame_id));
    cJSON_AddNumberToObject(o, "len", (double)len);
    cJSON_AddNumberToObject(o, "w", (double)w);
    cJSON_AddNumberToObject(o, "h", (double)h);
    cJSON_AddNumberToObject(o, "seq", seq);
    send_json(DC_MSG_IMG_BEGIN, seq, o);

    size_t off = 0;
    while (off < len) {
        size_t n = len - off;
        if (n > CHUNK_SIZE) {
            n = CHUNK_SIZE;
        }
        if (dc_link_send(DC_MSG_IMG_CHUNK, seq, buf + off, (uint16_t)n) != ESP_OK) {
            s_drops++;
            break;
        }
        off += n;
    }

    // 同一帧解码后显示到板载屏（不影响串口链路）
    if (dc_lcd_ready()) {
        dc_lcd_show_jpeg(buf, len);
    }
}

static void send_image(uint16_t seq, camera_fb_t *fb)
{
    if (!fb) {
        s_drops++;
        return;
    }
    send_image_buf(seq, fb->buf, fb->len, fb->width, fb->height);
}

#define MAX_REC_SEC 10
#define MIC_RATE 16000

static void send_audio(uint16_t seq, const int16_t *pcm, size_t samples, uint32_t rate)
{
    size_t blocks = (samples + 255) / 256;
    size_t cap = blocks * 132;
    uint8_t *enc = heap_caps_malloc(cap, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!enc) {
        send_ack(seq, false, "mem");
        return;
    }

    size_t bytes = dc_mic_adpcm_encode(pcm, samples, enc, cap);
    if (bytes == 0) {
        heap_caps_free(enc);
        send_ack(seq, false, "enc");
        return;
    }

    cJSON *o = cJSON_CreateObject();
    if (!o) {
        heap_caps_free(enc);
        return;
    }
    cJSON_AddNumberToObject(o, "len", (double)bytes);
    cJSON_AddNumberToObject(o, "samples", (double)samples);
    cJSON_AddStringToObject(o, "codec", "adpcm");
    cJSON_AddNumberToObject(o, "block", 132);
    cJSON_AddNumberToObject(o, "rate", rate);
    cJSON_AddNumberToObject(o, "ch", 1);
    cJSON_AddNumberToObject(o, "bits", 16);
    cJSON_AddNumberToObject(o, "seq", seq);
    send_json(DC_MSG_AUDIO_BEGIN, seq, o);

    size_t off = 0;
    while (off < bytes) {
        size_t n = bytes - off;
        if (n > CHUNK_SIZE) {
            n = CHUNK_SIZE;
        }
        if (dc_link_send(DC_MSG_AUDIO_CHUNK, seq, enc + off, (uint16_t)n) != ESP_OK) {
            s_drops++;
            break;
        }
        off += n;
    }
    heap_caps_free(enc);
}

typedef struct {
    uint16_t seq;
    int sec;
} rec_job_t;

static void record_task(void *arg)
{
    rec_job_t *job = (rec_job_t *)arg;
    uint16_t seq = job->seq;
    int sec = job->sec;
    free(job);

    bool synth = s_bench;
    if (!synth && !dc_mic_ready() && dc_mic_init() != ESP_OK) {
        send_ack(seq, false, "mic");
        s_recording = false;
        vTaskDelete(NULL);
        return;
    }

    size_t total = (size_t)sec * MIC_RATE;
    int16_t *pcm = heap_caps_malloc(total * sizeof(int16_t),
                                    MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!pcm) {
        send_ack(seq, false, "mem");
        s_recording = false;
        vTaskDelete(NULL);
        return;
    }

    size_t got = 0;
    if (synth) {
        for (size_t i = 0; i < total; i++) {
            pcm[i] = (int16_t)(12000.0f *
                               sinf(2.0f * M_PI * 440.0f * (float)i / (float)MIC_RATE));
        }
        got = total;
    } else {
        TickType_t t0 = xTaskGetTickCount();
        while (got < total) {
            size_t n = dc_mic_read(pcm + got, total - got, 1000);
            if (n == 0) {
                break;
            }
            got += n;
            if ((xTaskGetTickCount() - t0) > pdMS_TO_TICKS((sec + 3) * 1000)) {
                break;
            }
        }
    }

    if (got > 0) {
        ESP_LOGI(TAG, "recorded %u samples (%.1fs)", (unsigned)got, (double)got / MIC_RATE);
        send_audio(seq, pcm, got, MIC_RATE);
    } else {
        send_ack(seq, false, "read");
    }

    heap_caps_free(pcm);
    s_recording = false;
    vTaskDelete(NULL);
}

static void do_capture(uint16_t seq, int width, int quality){
    if (s_bench) {
        send_ack(seq, true, NULL);
        send_image_buf(seq, bench_jpeg, bench_jpeg_len, 320, 240);
        return;
    }
    if (!dc_cam_ready() && dc_cam_init() != ESP_OK) {
        s_drops++;
        send_ack(seq, false, "cam");
        return;
    }
    dc_cam_set_format(width, quality);

    camera_fb_t *fb = dc_cam_grab();
    if (!fb) {
        s_drops++;
        send_ack(seq, false, "grab");
        return;
    }

    send_ack(seq, true, NULL);
    send_image(seq, fb);
    dc_cam_return(fb);
}

static void stream_tick(void)
{
    if (s_bench) {
        send_image_buf(0, bench_jpeg, bench_jpeg_len, 320, 240);
        return;
    }
    if (!dc_cam_ready() && dc_cam_init() != ESP_OK) {
        s_drops++;
        vTaskDelay(pdMS_TO_TICKS(1000));
        return;
    }
    dc_cam_set_format(s_stream_w, s_stream_q);

    camera_fb_t *fb = dc_cam_grab();
    if (!fb) {
        s_drops++;
        return;
    }
    send_image(0, fb);
    dc_cam_return(fb);
}

static int json_int(const cJSON *root, const char *key, int def)
{
    const cJSON *it = cJSON_GetObjectItemCaseSensitive(root, key);
    return cJSON_IsNumber(it) ? it->valueint : def;
}

static bool json_has(const cJSON *root, const char *key)
{
    return cJSON_GetObjectItemCaseSensitive(root, key) != NULL;
}

static void handle_cmd(const app_msg_t *m)
{
    cJSON *root = cJSON_ParseWithLength((const char *)m->payload, m->len);
    if (!root) {
        send_ack(m->seq, false, "json");
        return;
    }

    const cJSON *jcmd = cJSON_GetObjectItemCaseSensitive(root, "cmd");
    const char *cmd = cJSON_IsString(jcmd) ? jcmd->valuestring : NULL;
    if (!cmd) {
        send_ack(m->seq, false, "cmd");
        cJSON_Delete(root);
        return;
    }

    if (strcmp(cmd, "ping") == 0) {
        send_ack(m->seq, true, NULL);
    } else if (strcmp(cmd, "status") == 0) {
        send_ack(m->seq, true, NULL);
        send_status(m->seq);
    } else if (strcmp(cmd, "capture") == 0) {
        int w = json_int(root, "w", 320);
        int q = json_int(root, "q", 12);
        if (w < 80 || w > 640) {
            w = 320;
        }
        if (q < 1 || q > 63) {
            q = 12;
        }
        do_capture(m->seq, w, q);
    } else if (strcmp(cmd, "stream") == 0) {
        int on = json_int(root, "on", 0);
        int fps = json_int(root, "fps", (int)s_stream_fps);
        int w = json_int(root, "w", s_stream_w);
        int q = json_int(root, "q", s_stream_q);

        if (fps < 1) {
            fps = 1;
        }
        if (fps > 10) {
            fps = 10;
        }
        if (w < 80 || w > 640) {
            w = 320;
        }
        if (q < 1 || q > 63) {
            q = 12;
        }

        s_streaming = (on != 0);
        s_stream_fps = (uint32_t)fps;
        s_stream_w = w;
        s_stream_q = q;
        send_ack(m->seq, true, NULL);
    } else if (strcmp(cmd, "record") == 0) {
        int sec = json_int(root, "sec", 5);
        int keep_stream = json_int(root, "keep_stream", 0);

        if (sec < 1) {
            sec = 1;
        }
        if (sec > MAX_REC_SEC) {
            sec = MAX_REC_SEC;
        }

        if (s_recording) {
            send_ack(m->seq, false, "busy");
        } else {
            if (!keep_stream) {
                s_streaming = false;
            }
            rec_job_t *job = malloc(sizeof(rec_job_t));
            if (!job) {
                send_ack(m->seq, false, "mem");
            } else {
                job->seq = m->seq;
                job->sec = sec;
                s_recording = true;
                if (xTaskCreate(record_task, "dc_rec", 4096, job, 4, NULL) != pdPASS) {
                    free(job);
                    s_recording = false;
                    send_ack(m->seq, false, "task");
                } else {
                    send_ack(m->seq, true, NULL);
                }
            }
        }
    } else if (strcmp(cmd, "bench") == 0) {
        s_bench = json_int(root, "on", 0) != 0;
        send_ack(m->seq, true, NULL);
    } else if (strcmp(cmd, "sensor") == 0) {
        sensor_t *s = esp_camera_sensor_get();
        if (!s) {
            send_ack(m->seq, false, "cam");
        } else {
            if (json_has(root, "vflip")) s->set_vflip(s, json_int(root, "vflip", 0));
            if (json_has(root, "hmirror")) s->set_hmirror(s, json_int(root, "hmirror", 0));
            if (json_has(root, "sat")) s->set_saturation(s, json_int(root, "sat", 0));
            if (json_has(root, "awb")) s->set_awb_gain(s, json_int(root, "awb", 0));
            if (json_has(root, "whitebal")) s->set_whitebal(s, json_int(root, "whitebal", 0));
            if (json_has(root, "wb")) s->set_wb_mode(s, json_int(root, "wb", 0));
            if (json_has(root, "effect")) s->set_special_effect(s, json_int(root, "effect", 0));
            if (json_has(root, "ae")) s->set_ae_level(s, json_int(root, "ae", 0));
            if (json_has(root, "aec")) s->set_aec_value(s, json_int(root, "aec", 0));
            if (json_has(root, "agc")) s->set_agc_gain(s, json_int(root, "agc", 0));
            if (json_has(root, "exp")) s->set_exposure_ctrl(s, json_int(root, "exp", 1));
            if (json_has(root, "gain")) s->set_gain_ctrl(s, json_int(root, "gain", 1));
            if (json_has(root, "brightness")) s->set_brightness(s, json_int(root, "brightness", 0));
            if (json_has(root, "contrast")) s->set_contrast(s, json_int(root, "contrast", 0));
            send_ack(m->seq, true, NULL);
        }
    } else {
        send_ack(m->seq, false, "unknown");
    }

    cJSON_Delete(root);
}

static void on_frame(uint8_t type, uint16_t seq, const uint8_t *payload, uint16_t len,
                     void *ctx)
{
    (void)ctx;
    if (type != DC_MSG_CMD || len > DC_PROTO_MAX_PAYLOAD) {
        return;
    }

    // 只在 link rx 任务里调用，静态缓冲避免占 4KB 任务栈
    static app_msg_t msg;
    msg.type = type;
    msg.seq = seq;
    msg.len = len;
    memcpy(msg.payload, payload, len);

    if (xQueueSend(s_cmd_q, &msg, 0) != pdTRUE) {
        s_drops++;
    }
}

static void app_task(void *arg)
{
    (void)arg;
    send_hello();
    s_last_status = xTaskGetTickCount();

    for (;;) {
        TickType_t wait = s_streaming ? pdMS_TO_TICKS(5) : pdMS_TO_TICKS(1000);
        app_msg_t msg;
        if (xQueueReceive(s_cmd_q, &msg, wait) == pdTRUE) {
            handle_cmd(&msg);
        }

        TickType_t now = xTaskGetTickCount();
        if (s_streaming) {
            uint32_t fps = s_stream_fps ? s_stream_fps : 1;
            TickType_t interval = pdMS_TO_TICKS(1000 / fps);
            if ((now - s_last_cap) >= interval) {
                s_last_cap = now;
                stream_tick();
            }
        }

        now = xTaskGetTickCount();
        if ((now - s_last_status) >= pdMS_TO_TICKS(2000)) {
            s_last_status = now;
            send_status(0);
        }
    }
}

void app_main(void)
{
    ESP_LOGI(TAG, "DC-CAM link fw=%s board=%s", FW_VERSION, DC_BOARD_NAME);

    s_cmd_q = xQueueCreate(CMD_QUEUE_LEN, sizeof(app_msg_t));
    if (!s_cmd_q) {
        ESP_LOGE(TAG, "cmd queue alloc failed");
        return;
    }

    esp_err_t err = dc_link_init(DC_UART_BAUD);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "link init failed: %s", esp_err_to_name(err));
        return;
    }
    dc_link_set_callback(on_frame, NULL);

    if (dc_lcd_init() != ESP_OK) {
        ESP_LOGW(TAG, "LCD init failed, display disabled");
    }

    if (xTaskCreate(app_task, "dc_app", 8192, NULL, 5, NULL) != pdPASS) {
        ESP_LOGE(TAG, "app task create failed");
    }
}

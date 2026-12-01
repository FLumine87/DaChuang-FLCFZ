#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define DC_PROTO_MAGIC0 0x46u // 'F'
#define DC_PROTO_MAGIC1 0x4Cu // 'L'
#define DC_PROTO_VERSION 0x01u

#define DC_PROTO_HEADER_LEN 8u
#define DC_PROTO_CRC_LEN 2u
#define DC_PROTO_MAX_PAYLOAD 2048u
#define DC_PROTO_MAX_FRAME (DC_PROTO_HEADER_LEN + DC_PROTO_MAX_PAYLOAD + DC_PROTO_CRC_LEN)

typedef enum {
    DC_MSG_HELLO = 0x01,
    DC_MSG_CMD = 0x02,
    DC_MSG_ACK = 0x03,
    DC_MSG_STATUS = 0x04,
    DC_MSG_IMG_BEGIN = 0x10,
    DC_MSG_IMG_CHUNK = 0x11,
    DC_MSG_AUDIO_BEGIN = 0x20,
    DC_MSG_AUDIO_CHUNK = 0x21,
} dc_msg_type_t;

typedef void (*dc_frame_cb_t)(uint8_t type, uint16_t seq, const uint8_t *payload,
                              uint16_t len, void *ctx);

typedef struct {
    uint8_t buf[4096];
    size_t len;
} dc_parser_t;

uint16_t dc_crc16(const uint8_t *data, size_t len);

/// 编码一帧到 out，返回写入字节数；容量不足/参数非法返回 0。
size_t dc_frame_encode(uint8_t type, uint16_t seq, const uint8_t *payload, uint16_t len,
                       uint8_t *out, size_t cap);

void dc_parser_init(dc_parser_t *p);

/// 喂入任意字节流，按帧回调；内部自动重同步。
void dc_parser_feed(dc_parser_t *p, const uint8_t *data, size_t n, dc_frame_cb_t cb, void *ctx);

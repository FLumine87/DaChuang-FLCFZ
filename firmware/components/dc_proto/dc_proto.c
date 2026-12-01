#include "dc_proto.h"

#include <string.h>

uint16_t dc_crc16(const uint8_t *data, size_t len)
{
    uint16_t crc = 0xFFFF;
    for (size_t i = 0; i < len; i++) {
        crc ^= (uint16_t)data[i] << 8;
        for (int b = 0; b < 8; b++) {
            if (crc & 0x8000) {
                crc = (uint16_t)((crc << 1) ^ 0x1021);
            } else {
                crc = (uint16_t)(crc << 1);
            }
        }
    }
    return crc;
}

size_t dc_frame_encode(uint8_t type, uint16_t seq, const uint8_t *payload, uint16_t len,
                       uint8_t *out, size_t cap)
{
    if (!out || len > DC_PROTO_MAX_PAYLOAD) {
        return 0;
    }
    size_t total = DC_PROTO_HEADER_LEN + (size_t)len + DC_PROTO_CRC_LEN;
    if (total > cap) {
        return 0;
    }

    out[0] = DC_PROTO_MAGIC0;
    out[1] = DC_PROTO_MAGIC1;
    out[2] = DC_PROTO_VERSION;
    out[3] = type;
    out[4] = (uint8_t)(seq & 0xFF);
    out[5] = (uint8_t)(seq >> 8);
    out[6] = (uint8_t)(len & 0xFF);
    out[7] = (uint8_t)(len >> 8);
    if (len && payload) {
        memcpy(out + DC_PROTO_HEADER_LEN, payload, len);
    }

    uint16_t crc = dc_crc16(out + 2, 6u + (size_t)len);
    out[DC_PROTO_HEADER_LEN + len] = (uint8_t)(crc & 0xFF);
    out[DC_PROTO_HEADER_LEN + len + 1] = (uint8_t)(crc >> 8);
    return total;
}

void dc_parser_init(dc_parser_t *p)
{
    if (p) {
        p->len = 0;
    }
}

static void parser_shift(dc_parser_t *p, size_t n)
{
    if (n >= p->len) {
        p->len = 0;
        return;
    }
    memmove(p->buf, p->buf + n, p->len - n);
    p->len -= n;
}

void dc_parser_feed(dc_parser_t *p, const uint8_t *data, size_t n, dc_frame_cb_t cb, void *ctx)
{
    if (!p || (!data && n)) {
        return;
    }

    for (size_t i = 0; i < n; i++) {
        if (p->len >= sizeof(p->buf)) {
            parser_shift(p, 1);
        }
        p->buf[p->len++] = data[i];

        for (;;) {
            if (p->len < 2) {
                break;
            }
            if (p->buf[0] != DC_PROTO_MAGIC0 || p->buf[1] != DC_PROTO_MAGIC1) {
                parser_shift(p, 1);
                continue;
            }
            if (p->len < DC_PROTO_HEADER_LEN) {
                break;
            }
            if (p->buf[2] != DC_PROTO_VERSION) {
                parser_shift(p, 1);
                continue;
            }

            uint16_t plen = (uint16_t)(p->buf[6] | ((uint16_t)p->buf[7] << 8));
            if (plen > DC_PROTO_MAX_PAYLOAD) {
                parser_shift(p, 1);
                continue;
            }
            size_t total = DC_PROTO_HEADER_LEN + (size_t)plen + DC_PROTO_CRC_LEN;
            if (p->len < total) {
                break;
            }

            uint16_t want = (uint16_t)(p->buf[8 + plen] | ((uint16_t)p->buf[8 + plen + 1] << 8));
            uint16_t got = dc_crc16(p->buf + 2, 6u + (size_t)plen);
            if (want != got) {
                parser_shift(p, 1);
                continue;
            }

            uint16_t seq = (uint16_t)(p->buf[4] | ((uint16_t)p->buf[5] << 8));
            if (cb) {
                cb(p->buf[3], seq, p->buf + DC_PROTO_HEADER_LEN, plen, ctx);
            }
            parser_shift(p, total);
        }
    }
}

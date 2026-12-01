/**
 * protocol.ts — DC-CAM 有线链路帧编解码（与 firmware/PROTOCOL.md 一一对应）
 *
 * 帧：'F' 'L' | VER | TYPE | SEQ(2) | LEN(2) | PAYLOAD | CRC16(2)
 * CRC16-CCITT-FALSE，覆盖 VER..PAYLOAD。
 */

export const MAGIC0 = 0x46; // 'F'
export const MAGIC1 = 0x4c; // 'L'
export const PROTOCOL_VERSION = 1;
export const HEADER_LEN = 8;
export const MAX_PAYLOAD = 2048;

export const TYPE = {
  HELLO: 0x01,
  CMD: 0x02,
  ACK: 0x03,
  STATUS: 0x04,
  IMG_BEGIN: 0x10,
  IMG_CHUNK: 0x11,
  AUDIO_BEGIN: 0x20,
  AUDIO_CHUNK: 0x21,
} as const;

export interface Frame {
  type: number;
  seq: number;
  payload: Uint8Array;
}

export function crc16(data: Uint8Array): number {
  let crc = 0xffff;
  for (let i = 0; i < data.length; i += 1) {
    crc ^= data[i] << 8;
    for (let bit = 0; bit < 8; bit += 1) {
      if (crc & 0x8000) {
        crc = ((crc << 1) ^ 0x1021) & 0xffff;
      } else {
        crc = (crc << 1) & 0xffff;
      }
    }
  }
  return crc;
}

export function encodeFrame(type: number, seq: number, payload: Uint8Array): Uint8Array {
  if (payload.length > MAX_PAYLOAD) {
    throw new Error(`payload 过大：${payload.length} > ${MAX_PAYLOAD}`);
  }

  const total = HEADER_LEN + payload.length + 2;
  const out = new Uint8Array(total);
  out[0] = MAGIC0;
  out[1] = MAGIC1;
  out[2] = PROTOCOL_VERSION;
  out[3] = type;
  out[4] = seq & 0xff;
  out[5] = (seq >> 8) & 0xff;
  out[6] = payload.length & 0xff;
  out[7] = (payload.length >> 8) & 0xff;
  out.set(payload, HEADER_LEN);

  const crc = crc16(out.subarray(2, HEADER_LEN + payload.length));
  out[HEADER_LEN + payload.length] = crc & 0xff;
  out[HEADER_LEN + payload.length + 1] = (crc >> 8) & 0xff;
  return out;
}

export function decodeJson<T>(frame: Frame): T | null {
  try {
    const text = new TextDecoder().decode(frame.payload);
    return JSON.parse(text) as T;
  } catch {
    return null;
  }
}

/**
 * 流式解析器：容忍日志文本与半包，靠 MAGIC + CRC 自动重同步。
 */
export class FrameParser {
  private buf = new Uint8Array(0);

  push(chunk: Uint8Array): Frame[] {
    const merged = new Uint8Array(this.buf.length + chunk.length);
    merged.set(this.buf, 0);
    merged.set(chunk, this.buf.length);

    const frames: Frame[] = [];
    let off = 0;

    for (;;) {
      if (merged.length - off < HEADER_LEN) {
        break;
      }
      if (
        merged[off] !== MAGIC0 ||
        merged[off + 1] !== MAGIC1 ||
        merged[off + 2] !== PROTOCOL_VERSION
      ) {
        off += 1;
        continue;
      }

      const len = merged[off + 6] | (merged[off + 7] << 8);
      if (len > MAX_PAYLOAD) {
        off += 1;
        continue;
      }

      const total = HEADER_LEN + len + 2;
      if (merged.length - off < total) {
        break;
      }

      const want = merged[off + HEADER_LEN + len] | (merged[off + HEADER_LEN + len + 1] << 8);
      const got = crc16(merged.subarray(off + 2, off + HEADER_LEN + len));
      if (want !== got) {
        off += 1;
        continue;
      }

      frames.push({
        type: merged[off + 3],
        seq: merged[off + 4] | (merged[off + 5] << 8),
        payload: merged.slice(off + HEADER_LEN, off + HEADER_LEN + len),
      });
      off += total;
    }

    this.buf = merged.slice(off);
    // 防御：长时间收到无法同步的垃圾时，别让缓冲无限增长
    if (this.buf.length > 65536) {
      this.buf = this.buf.slice(this.buf.length - 4096);
    }
    return frames;
  }

  reset(): void {
    this.buf = new Uint8Array(0);
  }
}

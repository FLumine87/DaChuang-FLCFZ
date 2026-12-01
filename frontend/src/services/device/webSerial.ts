/**
 * webSerial.ts — 浏览器 Web Serial 连接 DC-CAM（CH343，VID 0x1A86 / PID 0x55D3）
 *
 * 注意：
 * - 仅 Chrome / Edge 桌面版支持；需要 HTTPS 或 localhost。
 * - 串口独占：打开前必须关掉 idf.py monitor / 串口助手。
 * - 打开后主动把 DTR/RTS 拉低，规避部分驱动的自动复位电路。
 */

import { FrameParser, TYPE, encodeFrame, type Frame } from './protocol';

export type LinkState = 'idle' | 'connecting' | 'connected' | 'error';

export const DEFAULT_BAUD = 921600;

function errText(err: unknown): string {
  if (err instanceof Error) {
    return err.message;
  }
  return String(err);
}

export class DeviceLink {
  private port: WebSerialPort | null = null;
  private reader: ReadableStreamDefaultReader<Uint8Array> | null = null;
  private writer: WritableStreamDefaultWriter<Uint8Array> | null = null;
  private parser = new FrameParser();
  private seq = 0;
  private closing = false;

  state: LinkState = 'idle';
  onFrame: ((frame: Frame) => void) | null = null;
  onState: ((state: LinkState, detail?: string) => void) | null = null;
  onError: ((message: string) => void) | null = null;

  private setState(state: LinkState, detail?: string): void {
    this.state = state;
    this.onState?.(state, detail);
  }

  async connect(baudRate = DEFAULT_BAUD): Promise<void> {
    const serial = navigator.serial;
    if (!serial) {
      throw new Error('当前浏览器不支持 Web Serial，请使用 Chrome / Edge 桌面版');
    }
    if (this.port) {
      return;
    }

    this.closing = false;
    this.parser.reset();
    this.seq = 0;
    this.setState('connecting');

    let port: WebSerialPort;
    try {
      port = await serial.requestPort({
        filters: [{ usbVendorId: 0x1a86, usbProductId: 0x55d3 }],
      });
    } catch (err) {
      const name = (err as DOMException | undefined)?.name;
      if (name === 'NotFoundError') {
        // CH343 的 PID 在不同批次/驱动下可能不同，退回手动选择
        port = await serial.requestPort();
      } else {
        this.setState('idle');
        throw err;
      }
    }

    try {
      await port.open({ baudRate, bufferSize: 4096 });
      try {
        await port.setSignals({ dataTerminalReady: false, requestToSend: false });
      } catch {
        // 个别平台不支持 setSignals，忽略
      }
    } catch (err) {
      this.setState('error', errText(err));
      throw err;
    }

    this.port = port;
    this.writer = port.writable ? port.writable.getWriter() : null;
    if (!this.writer) {
      await this.disconnect();
      throw new Error('串口不可写，可能被其它程序占用');
    }

    this.setState('connected');
    void this.readLoop();
  }

  private async readLoop(): Promise<void> {
    const readable = this.port?.readable;
    if (!readable) {
      this.fail('串口不可读，可能被其它程序占用');
      return;
    }

    const reader = readable.getReader();
    this.reader = reader;

    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) {
          break;
        }
        if (value && value.length) {
          const frames = this.parser.push(value);
          for (const frame of frames) {
            this.onFrame?.(frame);
          }
        }
      }
    } catch (err) {
      if (!this.closing) {
        this.fail(errText(err));
      }
    } finally {
      try {
        reader.releaseLock();
      } catch {
        // ignore
      }
      this.reader = null;
    }
  }

  async sendCmd(cmd: Record<string, unknown>): Promise<number> {
    const seq = (this.seq = (this.seq + 1) & 0xffff);
    const payload = new TextEncoder().encode(JSON.stringify(cmd));
    await this.writeFrame(TYPE.CMD, seq, payload);
    return seq;
  }

  private async writeFrame(type: number, seq: number, payload: Uint8Array): Promise<void> {
    if (!this.writer) {
      throw new Error('设备未连接');
    }
    const frame = encodeFrame(type, seq, payload);
    try {
      await this.writer.write(frame);
    } catch (err) {
      this.fail(errText(err));
      throw err;
    }
  }

  private fail(message: string): void {
    this.setState('error', message);
    this.onError?.(message);
  }

  async disconnect(): Promise<void> {
    this.closing = true;

    try {
      await this.reader?.cancel();
    } catch {
      // ignore
    }

    // 给读循环一点时间释放 reader lock
    await new Promise((resolve) => setTimeout(resolve, 60));

    try {
      this.writer?.releaseLock();
    } catch {
      // ignore
    }
    try {
      await this.port?.close();
    } catch {
      // ignore
    }

    this.reader = null;
    this.writer = null;
    this.port = null;
    this.setState('idle');
  }
}

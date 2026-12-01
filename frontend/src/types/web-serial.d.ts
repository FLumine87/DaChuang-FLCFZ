// Web Serial 的最小类型声明（TS 的 lib.dom 尚未内置）
// 只声明本项目用到的部分，避免与将来 TS 内置类型冲突时改一堆代码。

export {};

declare global {
  interface WebSerialPortInfo {
    usbVendorId?: number;
    usbProductId?: number;
  }

  interface WebSerialOpenOptions {
    baudRate: number;
    dataBits?: number;
    stopBits?: number;
    parity?: 'none' | 'even' | 'odd';
    bufferSize?: number;
    flowControl?: 'none' | 'hardware';
  }

  interface WebSerialSignals {
    dataTerminalReady?: boolean;
    requestToSend?: boolean;
    break?: boolean;
  }

  interface WebSerialPort extends EventTarget {
    readonly readable: ReadableStream<Uint8Array> | null;
    readonly writable: WritableStream<Uint8Array> | null;
    open(options: WebSerialOpenOptions): Promise<void>;
    close(): Promise<void>;
    setSignals(signals: WebSerialSignals): Promise<void>;
    getInfo(): WebSerialPortInfo;
  }

  interface WebSerial {
    requestPort(options?: { filters?: WebSerialPortInfo[] }): Promise<WebSerialPort>;
    getPorts(): Promise<WebSerialPort[]>;
  }

  interface Navigator {
    readonly serial?: WebSerial;
  }
}

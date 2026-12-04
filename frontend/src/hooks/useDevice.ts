import { useCallback, useEffect, useRef, useState } from 'react';

import { TYPE, decodeJson, type Frame } from '../services/device/protocol';
import { DeviceLink, type LinkState } from '../services/device/webSerial';

export interface DeviceHello {
  fw?: string;
  board?: string;
  caps?: string[];
  chunk?: number;
  baud?: number;
}

export interface DeviceStatusInfo {
  seq?: number;
  fw?: string;
  board?: string;
  up?: number;
  heap?: number;
  mode?: string;
  stream?: number;
  fps?: number;
  frames?: number;
  drops?: number;
  cam?: boolean;
  lcd?: boolean;
  mic?: boolean;
  bench?: boolean;
}

export interface CapturedImage {
  blob: Blob;
  simulated: boolean;
  bytes: number;
  width: number;
  height: number;
  at: number;
}

type ImagePreview = CapturedImage & { url: string };

export interface CapturedAudio {
  url: string;
  blob: Blob;
  simulated: boolean;
  bytes: number;
  samples: number;
  rate: number;
  channels: number;
  bits: number;
  at: number;
  live?: { image: CapturedImage | null };
}

interface ImgBegin {
  id?: number;
  seq?: number;
  len?: number;
  w?: number;
  h?: number;
}

interface PendingImage {
  len: number;
  w: number;
  h: number;
  parts: BlobPart[];
  got: number;
  live: boolean;
  simulated: boolean;
}

interface LiveRecording {
  midpoint: number;
  endsAt: number;
  image: CapturedImage | null;
}

interface AudioBegin {
  len?: number;
  samples?: number;
  codec?: string;
  rate?: number;
  ch?: number;
  bits?: number;
}

interface PendingAudio {
  len: number;
  samples: number;
  codec: string;
  rate: number;
  channels: number;
  bits: number;
  parts: BlobPart[];
  got: number;
}

interface Ack {
  seq?: number;
  ok?: number;
  err?: string;
}

function writeAscii(view: DataView, offset: number, text: string): void {
  for (let i = 0; i < text.length; i += 1) {
    view.setUint8(offset + i, text.charCodeAt(i));
  }
}

/** 裸 PCM → WAV 文件（默认 16k / 单声道 / 16bit） */
function pcmToWav(pcm: Uint8Array<ArrayBuffer>, rate: number, channels: number, bits: number): Blob {
  const header = new ArrayBuffer(44);
  const view = new DataView(header);
  const blockAlign = (channels * bits) / 8;
  const byteRate = rate * blockAlign;

  writeAscii(view, 0, 'RIFF');
  view.setUint32(4, 36 + pcm.length, true);
  writeAscii(view, 8, 'WAVE');
  writeAscii(view, 12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, channels, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, byteRate, true);
  view.setUint16(32, blockAlign, true);
  view.setUint16(34, bits, true);
  writeAscii(view, 36, 'data');
  view.setUint32(40, pcm.length, true);

  return new Blob([header, pcm], { type: 'audio/wav' });
}

const ADPCM_STEP = [
  7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
  50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230,
  253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876, 963,
  1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327,
  3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442,
  11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794,
  32767,
];

const ADPCM_ADJ = [-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8];

function concatBytes(parts: BlobPart[], length: number): Uint8Array<ArrayBuffer> {
  const out = new Uint8Array(length);
  let offset = 0;
  for (const part of parts) {
    const bytes = part instanceof Uint8Array ? part : new Uint8Array(part as ArrayBuffer);
    const n = Math.min(bytes.length, length - offset);
    out.set(bytes.subarray(0, n), offset);
    offset += n;
    if (offset >= length) {
      break;
    }
  }
  return out;
}

/** IMA ADPCM 块解码（块：int16 pred + uint8 index + uint8 rsv + 4bit nibbles） */
function decodeAdpcm(data: Uint8Array, totalSamples: number): Uint8Array<ArrayBuffer> {
  const out = new Int16Array(totalSamples);
  let o = 0;
  let i = 0;

  while (o < totalSamples && i + 4 <= data.length) {
    let pred = data[i] | (data[i + 1] << 8);
    if (pred & 0x8000) {
      pred -= 0x10000;
    }
    let index = data[i + 2] & 0x7f;
    i += 4;

    const blockSamples = Math.min(256, totalSamples - o);
    out[o++] = pred;

    let byte = 0;
    for (let k = 1; k < blockSamples; k += 1) {
      let nib: number;
      if ((k & 1) === 1) {
        if (i >= data.length) break;
        byte = data[i];
        i += 1;
        nib = byte & 0x0f;
      } else {
        nib = (byte >> 4) & 0x0f;
      }

      const step = ADPCM_STEP[index];
      const sign = nib & 8;
      const delta = nib & 7;
      let vpdiff = step >> 3;
      if (delta & 4) vpdiff += step;
      if (delta & 2) vpdiff += step >> 1;
      if (delta & 1) vpdiff += step >> 2;

      pred += sign ? -vpdiff : vpdiff;
      if (pred > 32767) pred = 32767;
      else if (pred < -32768) pred = -32768;

      index += ADPCM_ADJ[delta];
      if (index < 0) index = 0;
      else if (index > 88) index = 88;

      out[o++] = pred;
    }
  }

  const bytes = new Uint8Array(o * 2);
  bytes.set(new Uint8Array(out.buffer, 0, o * 2));
  return bytes;
}

export function useDevice() {
  const [linkState, setLinkState] = useState<LinkState>('idle');
  const [hello, setHello] = useState<DeviceHello | null>(null);
  const [status, setStatus] = useState<DeviceStatusInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<ImagePreview | null>(null);
  const [captured, setCaptured] = useState<ImagePreview | null>(null);
  const [audio, setAudio] = useState<CapturedAudio | null>(null);
  const [streaming, setStreaming] = useState(false);
  const [recording, setRecording] = useState(false);
  const [bench, setBench] = useState(false);
  const [profile, setProfileState] = useState<'smooth' | 'sharp'>('smooth');
  const [busy, setBusy] = useState(false);

  const linkRef = useRef<DeviceLink | null>(null);
  const pendingRef = useRef<PendingImage | null>(null);
  const audioPendingRef = useRef<PendingAudio | null>(null);
  const streamingRef = useRef(false);
  const benchRef = useRef(false);
  const captureWasSimulated = useRef(false);
  const audioWasSimulated = useRef(false);
  const previewRef = useRef<string | null>(null);
  const capturedRef = useRef<string | null>(null);
  const audioRef = useRef<CapturedAudio | null>(null);
  const liveRecordingRef = useRef<LiveRecording | null>(null);
  const captureTimer = useRef<number | null>(null);
  const recordTimer = useRef<number | null>(null);

  const replacePreview = useCallback((image: ImagePreview | null) => {
    if (previewRef.current) {
      URL.revokeObjectURL(previewRef.current);
    }
    previewRef.current = image?.url ?? null;
    setPreview(image);
  }, []);

  const replaceCapture = useCallback((image: ImagePreview | null) => {
    if (capturedRef.current) {
      URL.revokeObjectURL(capturedRef.current);
    }
    capturedRef.current = image?.url ?? null;
    setCaptured(image);
  }, []);

  const replaceAudio = useCallback((next: CapturedAudio | null) => {
    if (audioRef.current) {
      URL.revokeObjectURL(audioRef.current.url);
    }
    audioRef.current = next;
    setAudio(next);
  }, []);

  const clearCaptureTimer = useCallback(() => {
    if (captureTimer.current !== null) {
      window.clearTimeout(captureTimer.current);
      captureTimer.current = null;
    }
  }, []);

  const clearRecordTimer = useCallback(() => {
    if (recordTimer.current !== null) {
      window.clearTimeout(recordTimer.current);
      recordTimer.current = null;
    }
  }, []);

  const handleFrame = useCallback(
    (frame: Frame) => {
      switch (frame.type) {
        case TYPE.HELLO: {
          const info = decodeJson<DeviceHello>(frame);
          if (info) setHello(info);
          break;
        }
        case TYPE.STATUS: {
          const info = decodeJson<DeviceStatusInfo>(frame);
          if (info) {
            setStatus(info);
            if (typeof info.bench === 'boolean') {
              benchRef.current = info.bench;
              setBench(info.bench);
            }
          }
          break;
        }
        case TYPE.ACK: {
          const ack = decodeJson<Ack>(frame);
          if (ack && !ack.ok) {
            setError(`设备返回错误：${ack.err ?? 'unknown'}`);
          }
          break;
        }
        case TYPE.IMG_BEGIN: {
          const begin = decodeJson<ImgBegin>(frame);
          if (!begin || !begin.len) break;
          const awaitingCapture = captureTimer.current !== null;
          const live = streamingRef.current || (!awaitingCapture && begin.seq === 0);
          if (!live && !awaitingCapture) break;
          pendingRef.current = {
            len: begin.len,
            w: begin.w ?? 0,
            h: begin.h ?? 0,
            parts: [],
            got: 0,
            live,
            simulated: live ? benchRef.current : captureWasSimulated.current,
          };
          break;
        }
        case TYPE.IMG_CHUNK: {
          const pending = pendingRef.current;
          if (!pending) break;
          pending.parts.push(new Uint8Array(frame.payload));
          pending.got += frame.payload.length;
          if (pending.got < pending.len) break;

          pendingRef.current = null;
          if (pending.live ? !streamingRef.current : captureTimer.current === null) break;
          const blob = new Blob(pending.parts, { type: 'image/jpeg' });
          const image: CapturedImage = {
            blob,
            simulated: pending.simulated,
            bytes: pending.len,
            width: pending.w,
            height: pending.h,
            at: Date.now(),
          };
          const display = { ...image, url: URL.createObjectURL(blob) };
          if (pending.live) {
            replacePreview(display);
            const live = liveRecordingRef.current;
            // Keep one frame near the middle of the recording window.
            if (live && !image.simulated && image.at <= live.endsAt
                && (!live.image || live.image.at < live.midpoint)) live.image = image;
          } else {
            replaceCapture(display);
            clearCaptureTimer();
            setBusy(false);
          }
          break;
        }
        case TYPE.AUDIO_BEGIN: {
          const begin = decodeJson<AudioBegin>(frame);
          if (!begin || !begin.len || recordTimer.current === null) break;
          audioPendingRef.current = {
            len: begin.len,
            samples: begin.samples ?? 0,
            codec: begin.codec ?? 'pcm',
            rate: begin.rate ?? 16000,
            channels: begin.ch ?? 1,
            bits: begin.bits ?? 16,
            parts: [],
            got: 0,
          };
          break;
        }
        case TYPE.AUDIO_CHUNK: {
          const pending = audioPendingRef.current;
          if (!pending) break;
          pending.parts.push(new Uint8Array(frame.payload));
          pending.got += frame.payload.length;
          if (pending.got < pending.len) break;

          audioPendingRef.current = null;
          const encoded = concatBytes(pending.parts, pending.len);
          const pcm =
            pending.codec === 'adpcm' && pending.samples > 0
              ? decodeAdpcm(encoded, pending.samples)
              : encoded;

          const wav = pcmToWav(pcm, pending.rate, pending.channels, pending.bits);
          const live = liveRecordingRef.current;
          liveRecordingRef.current = null;
          replaceAudio({
            url: URL.createObjectURL(wav),
            blob: wav,
            simulated: audioWasSimulated.current,
            bytes: pending.len,
            samples:
              pending.samples > 0
                ? pending.samples
                : Math.floor(pcm.length / (pending.channels * (pending.bits / 8))),
            rate: pending.rate,
            channels: pending.channels,
            bits: pending.bits,
            at: Date.now(),
            live: live ? { image: live.image } : undefined,
          });
          clearRecordTimer();
          setRecording(false);
          break;
        }
        default:
          break;
      }
    },
    [clearCaptureTimer, clearRecordTimer, replaceAudio, replaceCapture, replacePreview],
  );

  const connect = useCallback(async () => {
    if (linkRef.current) return;
    setError(null);
    pendingRef.current = null;
    audioPendingRef.current = null;

    const link = new DeviceLink();
    link.onFrame = handleFrame;
    link.onState = (state: LinkState, detail?: string) => {
      setLinkState(state);
      if (state === 'error' && detail) setError(detail);
    };
    link.onError = (message: string) => setError(message);
    linkRef.current = link;

    try {
      await link.connect();
    } catch (err) {
      linkRef.current = null;
      setLinkState('idle');
      const name = (err as DOMException | undefined)?.name;
      setError(
        name === 'NotFoundError'
          ? '没有选择串口设备'
          : err instanceof Error
            ? err.message
            : String(err),
      );
    }
  }, [handleFrame]);

  const disconnect = useCallback(async () => {
    const link = linkRef.current;
    linkRef.current = null;
    if (link) {
      await link.disconnect();
    }
    clearCaptureTimer();
    clearRecordTimer();
    setLinkState('idle');
    setHello(null);
    setStatus(null);
    setBusy(false);
    setRecording(false);
    streamingRef.current = false;
    setStreaming(false);
    replacePreview(null);
    pendingRef.current = null;
    audioPendingRef.current = null;
    liveRecordingRef.current = null;
  }, [clearCaptureTimer, clearRecordTimer, replacePreview]);

  const capture = useCallback(async () => {
    const link = linkRef.current;
    if (!link) return;

    setError(null);
    replaceCapture(null);
    replacePreview(null);
    captureWasSimulated.current = benchRef.current;
    setBusy(true);
    clearCaptureTimer();
    captureTimer.current = window.setTimeout(() => {
      clearCaptureTimer();
      setBusy(false);
      setError((prev) => prev ?? '拍照超时：15 秒内没有收到图像');
    }, 15000);

    try {
      await link.sendCmd({ cmd: 'capture', w: 320, h: 240, q: 12 });
    } catch (err) {
      clearCaptureTimer();
      setBusy(false);
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [clearCaptureTimer, replaceCapture, replacePreview]);

  const toggleStream = useCallback(async () => {
    const link = linkRef.current;
    if (!link) return;

    const next = !streamingRef.current;
    setError(null);
    if (next) {
      replacePreview(null);
      if (audioRef.current?.live) replaceAudio(null);
    }
    streamingRef.current = next;
    setStreaming(next);

    try {
      await link.sendCmd({
        cmd: 'stream',
        on: next ? 1 : 0,
        fps: profile === 'smooth' ? 8 : 5,
        q: profile === 'smooth' ? 20 : 12,
        w: 320,
        h: 240,
      });
    } catch (err) {
      streamingRef.current = !next;
      setStreaming(!next);
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [profile, replaceAudio, replacePreview]);

  const changeProfile = useCallback(async (next: 'smooth' | 'sharp') => {
    setProfileState(next);
    if (streamingRef.current) {
      await linkRef.current
        ?.sendCmd({
          cmd: 'stream',
          on: 1,
          fps: next === 'smooth' ? 8 : 5,
          q: next === 'smooth' ? 20 : 12,
          w: 320,
          h: 240,
        })
        .catch(() => {});
    }
  }, []);

  /** 录一段音频（秒），结束后设备推 WAV 的 PCM 数据 */
  const record = useCallback(
    async (seconds = 5) => {
      const link = linkRef.current;
      if (!link) return;

      setError(null);
      replaceAudio(null);
      audioWasSimulated.current = benchRef.current;

      const keepStream = streamingRef.current;
      const now = Date.now();
      liveRecordingRef.current = keepStream
        ? { midpoint: now + seconds * 500, endsAt: now + seconds * 1000, image: null }
        : null;
      setRecording(true);
      clearRecordTimer();
      recordTimer.current = window.setTimeout(() => {
        clearRecordTimer();
        audioPendingRef.current = null;
        liveRecordingRef.current = null;
        setRecording(false);
        setError((prev) => prev ?? '录音超时：设备没有返回音频');
      }, (seconds + 20) * 1000);

      try {
        await link.sendCmd({ cmd: 'record', sec: seconds, keep_stream: keepStream ? 1 : 0 });
      } catch (err) {
        clearRecordTimer();
        liveRecordingRef.current = null;
        setRecording(false);
        setError(err instanceof Error ? err.message : String(err));
      }
    },
    [clearRecordTimer, replaceAudio],
  );

  const sensor = useCallback(async (patch: Record<string, number>) => {
    const link = linkRef.current;
    if (!link) return;
    try {
      await link.sendCmd({ cmd: 'sensor', ...patch });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  const toggleBench = useCallback(async () => {
    const link = linkRef.current;
    if (!link) return;
    const next = !benchRef.current;
    try {
      await link.sendCmd({ cmd: 'bench', on: next ? 1 : 0 });
      benchRef.current = next;
      setBench(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  // 连接期间每 3 秒要一次状态，兼作心跳
  useEffect(() => {
    if (linkState !== 'connected') return;
    const id = window.setInterval(() => {
      linkRef.current?.sendCmd({ cmd: 'status' }).catch(() => {
        // 心跳失败由 readLoop 的 error 事件统一处理
      });
    }, 3000);
    return () => window.clearInterval(id);
  }, [linkState]);

  useEffect(() => {
    return () => {
      if (captureTimer.current !== null) {
        window.clearTimeout(captureTimer.current);
      }
      if (recordTimer.current !== null) {
        window.clearTimeout(recordTimer.current);
      }
      if (previewRef.current) {
        URL.revokeObjectURL(previewRef.current);
      }
      if (capturedRef.current) {
        URL.revokeObjectURL(capturedRef.current);
      }
      if (audioRef.current) {
        URL.revokeObjectURL(audioRef.current.url);
      }
      const link = linkRef.current;
      linkRef.current = null;
      if (link) {
        void link.disconnect();
      }
    };
  }, []);

  return {
    supported: typeof navigator !== 'undefined' && !!navigator.serial,
    linkState,
    hello,
    status,
    error,
    preview,
    captured,
    audio,
    streaming,
    recording,
    bench,
    profile,
    changeProfile,
    busy,
    connect,
    disconnect,
    capture,
    toggleStream,
    record,
    toggleBench,
    sensor,
  };
}

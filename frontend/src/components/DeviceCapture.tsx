import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  Download,
  FlaskConical,
  Loader2,
  Mic,
  Play,
  Square,
  Usb,
} from 'lucide-react';

import { useDevice, type CapturedAudio, type CapturedImage } from '../hooks/useDevice';

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function formatUptime(ms?: number): string {
  if (!ms) return '—';
  const s = Math.floor(ms / 1000);
  const m = Math.floor(s / 60);
  return m > 0 ? `${m} 分 ${s % 60} 秒` : `${s} 秒`;
}

function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '—';
  return `${seconds.toFixed(1)} 秒`;
}

const stateText: Record<string, string> = {
  idle: '未连接',
  connecting: '连接中…',
  connected: '已连接',
  error: '连接异常',
};

const stateDot: Record<string, string> = {
  idle: 'bg-slate-300',
  connecting: 'bg-amber-400',
  connected: 'bg-success-500',
  error: 'bg-danger-500',
};

const WB_MODES: [string, number][] = [
  ['自动', 0],
  ['晴天', 1],
  ['阴天', 2],
  ['办公室', 3],
  ['家居', 4],
];

function RecordingPreview({ audio, onScreen }: { audio: CapturedAudio; onScreen: (audio: CapturedAudio) => void }) {
  return (
    <div className="p-3 bg-slate-50 rounded-lg space-y-2">
      <div className="flex items-center justify-between text-xs text-slate-500">
        <span>{formatDuration(audio.samples / audio.rate)} · {formatBytes(audio.bytes)}</span>
        <a
          href={audio.url}
          download={`dc-audio-${audio.at}.wav`}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 bg-primary-50 text-primary-700 rounded-lg text-xs font-medium hover:bg-primary-100 transition-colors"
        >
          <Download className="w-3.5 h-3.5" /> 下载 WAV
        </a>
      </div>
      <audio controls src={audio.url} className="w-full" />
      {audio.simulated ? <span className="text-xs text-slate-500">模拟数据仅用于设备调试</span> : (
        <button type="button" className="ui-button ui-button-primary" onClick={() => onScreen(audio)}>
          用这段录音做筛查
        </button>
      )}
    </div>
  );
}

export default function DeviceCapture({ onScreenImage, onScreenAudio }: {
  onScreenImage: (image: CapturedImage) => void;
  onScreenAudio: (audio: CapturedAudio) => void;
}) {
  const d = useDevice();
  const { captured, audio, preview } = d;
  const connected = d.linkState === 'connected';
  const shownUrl = preview?.url ?? (d.streaming ? null : captured?.url);
  const liveAudio = audio?.live ? audio : null;
  const liveFrame = liveAudio?.live?.image;
  const screeningFrame = liveFrame ?? preview;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
      {/* 连接 */}
      <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm">
        <div className="flex items-center justify-between mb-3">
          <h3 className="font-semibold text-slate-800 flex items-center gap-2">
            <Usb className="w-4 h-4 text-primary-600" />
            设备连接（USB 有线）
          </h3>
          <span className="inline-flex items-center gap-1.5 text-xs text-slate-500">
            <span className={`w-2 h-2 rounded-full ${stateDot[d.linkState]}`} />
            {stateText[d.linkState]}
          </span>
        </div>

        <p className="text-sm text-slate-500 leading-6">
          用 USB 数据线连接核心板的 <b>COM 口（CH343）</b>，浏览器需 Chrome / Edge 桌面版。
          连接前请关闭串口监视器 / <code className="text-xs">idf.py monitor</code>。
        </p>

        {!d.supported && (
          <div className="mt-3 flex items-start gap-2 p-3 bg-amber-50 border border-amber-200 rounded-lg">
            <AlertTriangle className="w-4 h-4 text-amber-500 mt-0.5 shrink-0" />
            <p className="text-xs text-amber-700 leading-5">
              当前浏览器不支持 Web Serial。请用 Chrome / Edge 桌面版打开本页（Firefox、Safari、手机浏览器均不支持）。
            </p>
          </div>
        )}

        <div className="mt-4 flex flex-wrap gap-2">
          <button
            onClick={() => void d.connect()}
            disabled={!d.supported || connected || d.linkState === 'connecting'}
            className="inline-flex items-center gap-2 px-4 py-2 bg-primary-600 text-white rounded-lg text-sm font-medium hover:bg-primary-700 disabled:opacity-40 disabled:cursor-not-allowed transition-colors cursor-pointer"
          >
            {d.linkState === 'connecting' ? (
              <Loader2 className="w-4 h-4 animate-spin" />
            ) : (
              <Usb className="w-4 h-4" />
            )}
            连接设备
          </button>
          <button
            onClick={() => void d.disconnect()}
            disabled={d.linkState === 'idle'}
            className="inline-flex items-center gap-2 px-4 py-2 bg-slate-100 text-slate-700 rounded-lg text-sm font-medium hover:bg-slate-200 disabled:opacity-40 disabled:cursor-not-allowed transition-colors cursor-pointer"
          >
            断开
          </button>
        </div>

        {d.error && (
          <div className="mt-3 p-3 bg-danger-50 border border-danger-500/30 rounded-lg">
            <p className="text-xs text-danger-600 leading-5">{d.error}</p>
          </div>
        )}

        {d.hello && (
          <div className="mt-4 grid grid-cols-2 gap-3 text-xs">
            <div className="p-2.5 bg-slate-50 rounded-lg">
              <p className="text-slate-400">固件版本</p>
              <p className="text-slate-700 font-medium mt-0.5">{d.hello.fw ?? '—'}</p>
            </div>
            <div className="p-2.5 bg-slate-50 rounded-lg">
              <p className="text-slate-400">板型</p>
              <p className="text-slate-700 font-medium mt-0.5">{d.hello.board ?? '—'}</p>
            </div>
            <div className="p-2.5 bg-slate-50 rounded-lg">
              <p className="text-slate-400">空闲堆</p>
              <p className="text-slate-700 font-medium mt-0.5">
                {d.status?.heap ? formatBytes(d.status.heap) : '—'}
              </p>
            </div>
            <div className="p-2.5 bg-slate-50 rounded-lg">
              <p className="text-slate-400">运行时长</p>
              <p className="text-slate-700 font-medium mt-0.5">{formatUptime(d.status?.up)}</p>
            </div>
          </div>
        )}

        {connected && (
          <div className="mt-3 flex items-center gap-2 text-xs text-slate-500">
            <CheckCircle2 className="w-3.5 h-3.5 text-success-500" />
            相机：
            {d.status?.cam ? '就绪' : d.status ? '未就绪（检查杜邦线）' : '等待状态…'}
            {d.status?.frames !== undefined && <span>· 已发 {d.status.frames} 帧</span>}
            {d.status?.drops ? <span>· 丢帧 {d.status.drops}</span> : null}
            {d.status?.mic ? <span>· 麦克风就绪</span> : null}
          </div>
        )}
      </div>

      {/* 采集 */}
      <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm flex flex-col gap-4">
        <div className="flex items-center justify-between">
          <h3 className="font-semibold text-slate-800 flex items-center gap-2">
            <Camera className="w-4 h-4 text-primary-600" />
            设备采集
          </h3>
          <div className="flex items-center gap-1.5">
            <span className="text-xs text-slate-400">921600</span>
            <button
              onClick={() => void d.changeProfile('smooth')}
              className={`px-2 py-1 rounded text-[11px] ${
                d.profile === 'smooth'
                  ? 'bg-primary-600 text-white'
                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              流畅
            </button>
            <button
              onClick={() => void d.changeProfile('sharp')}
              className={`px-2 py-1 rounded text-[11px] ${
                d.profile === 'sharp'
                  ? 'bg-primary-600 text-white'
                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              清晰
            </button>
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          <button
            onClick={() => void d.capture()}
            disabled={!connected || d.busy || d.streaming || d.recording}
            className="inline-flex items-center gap-2 px-4 py-2 bg-primary-600 text-white rounded-lg text-sm font-medium hover:bg-primary-700 disabled:opacity-40 disabled:cursor-not-allowed transition-colors cursor-pointer"
          >
            {d.busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Camera className="w-4 h-4" />}
            {d.busy ? '拍照中…' : '拍一张'}
          </button>
          <button
            onClick={() => void d.record(5)}
            disabled={!connected || d.recording || d.busy}
            aria-busy={d.recording}
            className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium transition-colors disabled:cursor-not-allowed ${
              d.recording ? 'bg-primary-600 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200 disabled:opacity-40 cursor-pointer'
            }`}
          >
            {d.recording ? <Loader2 className="w-4 h-4 animate-spin" /> : <Mic className="w-4 h-4" />}
            {d.recording ? '录音中…' : d.streaming ? '边看边录 5 秒' : '录 5 秒'}
          </button>
          <button
            onClick={() => void d.toggleStream()}
            disabled={!connected || d.recording || d.busy}
            className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed ${
              d.streaming
                ? 'bg-danger-500 text-white hover:bg-danger-600'
                : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
            }`}
          >
            {d.streaming ? <Square className="w-4 h-4" /> : <Play className="w-4 h-4" />}
            {d.streaming ? '停止实时画面' : '实时画面'}
          </button>
          <button
            onClick={() => void d.toggleBench()}
            disabled={!connected || d.busy || d.recording}
            className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed ${
              d.bench
                ? 'bg-amber-100 text-amber-700 hover:bg-amber-200'
                : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
            }`}
          >
            <FlaskConical className="w-4 h-4" />
            {d.bench ? '关闭模拟' : '模拟数据'}
          </button>
        </div>

        <div className="relative rounded-xl overflow-hidden border border-slate-200 bg-slate-900 aspect-[4/3] flex items-center justify-center">
          {shownUrl ? (
            <img src={shownUrl} alt="设备画面" className="w-full h-full object-contain" />
          ) : (
            <div className="text-center px-6">
              <Camera className="w-10 h-10 text-slate-600 mx-auto mb-2" />
              <p className="text-sm text-slate-400">
                {connected ? '点「拍一张」或「实时画面」' : '连接设备后，画面显示在这里'}
              </p>
            </div>
          )}
          {d.streaming && (
            <span className="absolute top-2 left-2 inline-flex items-center gap-1.5 px-2 py-1 rounded-full bg-black/60 text-[11px] text-white">
              <span className="w-1.5 h-1.5 rounded-full bg-red-500 animate-pulse" />
              实时 · 目标 6 fps
            </span>
          )}
        </div>

        {(d.streaming || preview || liveAudio) && (
          <section aria-label="实时画面筛查" className="space-y-3">
            {screeningFrame && (screeningFrame.simulated ? (
              <p className="text-xs text-slate-500">模拟画面仅用于设备调试</p>
            ) : (
              <button type="button" className="ui-button ui-button-primary" disabled={d.recording}
                onClick={() => onScreenImage(screeningFrame)}>
                {liveFrame ? '用录音期间的画面做筛查' : d.streaming ? '用当前画面做筛查' : '用最后一帧做筛查'}
              </button>
            ))}
            {liveAudio ? <RecordingPreview audio={liveAudio} onScreen={onScreenAudio} /> : d.streaming && (
              <div>
                <button type="button" className={`ui-button ${d.recording ? 'ui-button-primary' : ''}`} disabled={!connected || d.recording || d.busy}
                  aria-busy={d.recording} onClick={() => void d.record(5)}>
                  {d.recording ? '正在录音…' : '录 5 秒用于筛查'}
                </button>
              </div>
            )}
          </section>
        )}

        {captured && !d.streaming && (
          <div className="flex flex-wrap items-center justify-between gap-3 p-3 bg-slate-50 rounded-lg">
            <div className="text-xs text-slate-500">
              <p className="text-slate-700 font-medium">
                {captured.width}×{captured.height} · {formatBytes(captured.bytes)}
              </p>
              <p className="mt-0.5">拍摄于 {new Date(captured.at).toLocaleTimeString('zh-CN')}</p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {captured.simulated ? <span className="text-xs text-slate-500">模拟数据仅用于设备调试</span> : (
                <button type="button" className="ui-button ui-button-primary" onClick={() => onScreenImage(captured)}>
                  用这张图片做筛查
                </button>
              )}
              <a
                href={captured.url}
                download={`dc-cam-${captured.at}.jpg`}
                className="inline-flex items-center gap-1.5 px-3 py-2 bg-primary-50 text-primary-700 rounded-lg text-xs font-medium hover:bg-primary-100 transition-colors"
              >
                <Download className="w-3.5 h-3.5" />
                下载照片
              </a>
            </div>
          </div>
        )}

        {audio && !liveAudio && <RecordingPreview audio={audio} onScreen={onScreenAudio} />}

        <div className="p-3 border border-dashed border-slate-300 rounded-lg space-y-2">
          <p className="text-xs font-medium text-slate-600">传感器调节（调试，边看边调）</p>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] text-slate-400 w-12">白平衡</span>
            {WB_MODES.map(([label, value]) => (
              <button
                key={label}
                onClick={() =>
                  void d.sensor(
                    value === 0
                      ? { whitebal: 1, awb: 1, wb: 0 }
                      : { whitebal: 0, awb: 0, wb: value },
                  )
                }
                className="px-2 py-1 rounded bg-slate-100 text-[11px] text-slate-600 hover:bg-slate-200"
              >
                {label}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] text-slate-400 w-12">曝光</span>
            <button
              onClick={() => void d.sensor({ exp: 1, gain: 1, ae: 0 })}
              className="px-2 py-1 rounded bg-slate-100 text-[11px] text-slate-600 hover:bg-slate-200"
            >
              自动
            </button>
            <button
              onClick={() => void d.sensor({ exp: 1, gain: 1, ae: -1 })}
              className="px-2 py-1 rounded bg-slate-100 text-[11px] text-slate-600 hover:bg-slate-200"
            >
              -1
            </button>
            <button
              onClick={() => void d.sensor({ exp: 1, gain: 1, ae: -2 })}
              className="px-2 py-1 rounded bg-slate-100 text-[11px] text-slate-600 hover:bg-slate-200"
            >
              -2
            </button>
            <button
              onClick={() => void d.sensor({ exp: 0, aec: 500, gain: 0, agc: 6 })}
              className="px-2 py-1 rounded bg-slate-100 text-[11px] text-slate-600 hover:bg-slate-200"
            >
              手动暗
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] text-slate-400 w-12">饱和度</span>
            {[0, 1, 2].map((value) => (
              <button
                key={value}
                onClick={() => void d.sensor({ sat: value })}
                className="px-2 py-1 rounded bg-slate-100 text-[11px] text-slate-600 hover:bg-slate-200"
              >
                {value > 0 ? `+${value}` : value}
              </button>
            ))}
          </div>
          <button
            onClick={() =>
              void d.sensor({
                whitebal: 1,
                awb: 1,
                wb: 0,
                exp: 1,
                gain: 1,
                ae: 0,
                sat: 0,
                effect: 0,
                vflip: 1,
                hmirror: 1,
              })
            }
            className="px-3 py-1.5 rounded bg-primary-50 text-primary-700 text-[11px] font-medium hover:bg-primary-100"
          >
            重置色彩
          </button>
        </div>

        <p className="text-xs text-slate-400 leading-5">
          921600 波特率下单帧约 0.08 秒，实时画面最高可到 6 fps；图像与录音可同时进行。
          实时画面在本机预览。可选取画面或录音用于筛查。
        </p>
      </div>
    </div>
  );
}

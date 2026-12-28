import { useEffect, useId, useRef, useState } from 'react';
import type { MouseEvent, PointerEvent as ReactPointerEvent } from 'react';
import { Blend, Image as ImageIcon, Mic, Text } from 'lucide-react';
import portrait from '../assets/hero-wave-portrait.webp';
import './multimodal-wave.css';

// 两张底图均为 1254 × 1254。沿各自轮廓命中，保留波峰之间的空白。
// 从后向前依次是深蓝、天蓝、淡紫，最上层的交汇点单独响应。
const signals = [
  {
    key: 'voice', name: '语音', Icon: Mic, x: 234, y: 417,
    title: '语音分析', info: '从语调、语速和停顿中提取情绪线索。',
    shape: `M13 568 C135 712 197 222 393 222 C594 222 638 720 803 720
      C882 720 909 515 1054 515 C1147 515 1182 620 1238 622
      C1133 669 1090 536 999 559 C930 572 851 801 746 801
      C590 801 551 408 383 408 C272 408 225 634 106 634 Q45 634 13 568Z`,
  },
  {
    key: 'text', name: '文本', Icon: Text, x: 301, y: 607,
    title: '文本分析', info: '“安静了许多”描述了心情的变化。',
    shape: `M16 539 C128 442 198 638 319 577 C404 506 448 415 555 415
      C705 415 752 581 887 581 C1030 581 1142 460 1238 518 L1238 525
      C1128 525 1052 663 907 662 C814 620 798 658 646 545
      C565 482 489 500 410 564 C288 712 194 596 122 566 Q60 525 16 539Z`,
  },
  {
    key: 'image', name: '图像', Icon: ImageIcon, x: 1110, y: 558,
    title: '图像分析', info: '面部表情与文字、语音共同参与评估。',
    shape: `M78 633 C192 756 302 552 410 552 C520 552 580 714 684 714
      C838 714 866 408 1003 408 C1110 408 1168 620 1238 622
      C1130 666 1082 525 982 572 C890 618 856 718 752 735
      C593 785 483 610 372 626 C281 636 222 829 78 633Z`,
  },
  {
    key: 'fusion', name: '融合', Icon: Blend, x: 588, y: 429,
    title: '跨模态融合', info: '综合三种线索检索相似案例，结合心理知识库生成筛查报告。',
    shape: 'M509 439 Q547 396 605 417 Q643 468 644 538 Q580 491 516 507Z',
  },
] as const;

type Signal = (typeof signals)[number]['key'];

// 仅展示示例频谱，不读取音频或设备。
const spectrum = [6, 10, 18, 9, 26, 40, 32, 52, 28, 16, 12, 23, 39, 66, 86, 54, 30, 45, 24, 14, 35, 54, 32, 21, 12, 19, 11, 6];

function WavePreview({ signal }: { signal: Signal }) {
  const id = useId();
  switch (signal) {
    case 'voice':
      return (
        <g className="wave-voice">
          {spectrum.map((height, i) => {
            const x = 299 + i * 8;
            const y = 312 + (x - 396) ** 2 * 0.0036;
            return (
              <line key={x} x1={x} x2={x} y1={y - height / 2} y2={y + height / 2}
                style={{ animationDelay: `${-i * 0.17}s` }} />
            );
          })}
        </g>
      );
    case 'text':
      return (
        <g className="wave-text">
          <defs>
            <path id={id} d="M388 562 C475 481 493 473 555 470 S712 561 824 606" />
          </defs>
          <text className="wave-quote">
            <textPath href={'#' + id} textLength="467">今天在湖边，心里安静了许多。</textPath>
          </text>
        </g>
      );
    case 'image':
      return (
        <g className="wave-image" transform="translate(950 475) rotate(-6)">
          <g className="wave-portrait">
            <rect x="-85" y="-85" width="170" height="170" rx="30" />
            <image href={portrait} x="-80" y="-80" width="160" height="160" />
          </g>
        </g>
      );
    case 'fusion':
      return (
        <g className="wave-converge">
          <path d="M394 307 Q494 268 588 429" pathLength="100" />
          <path d="M300 605 C390 590 430 426 588 429" pathLength="100" />
          <path d="M977 508 C838 724 764 450 588 429" pathLength="100" />
        </g>
      );
  }
}

export default function MultimodalWave() {
  const id = useId();
  const scene = useRef<HTMLDivElement>(null);
  const [active, setActive] = useState<Signal | null>(null);
  const detail = signals.find(item => item.key === active);

  useEffect(() => {
    if (!active) return;
    const dismiss = (event: PointerEvent) => {
      if (!(event.target instanceof Element) || !scene.current?.contains(event.target.closest('[data-signal]'))) {
        setActive(null);
      }
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setActive(null);
    };
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('keydown', escape);
    };
  }, [active]);

  function interaction(key: Signal) {
    return {
      'data-signal': key,
      // 首次加载、换屏或窗口缩放时，光带恰好出现在光标下也不自动展开。
      onPointerMove: (event: ReactPointerEvent) => {
        if (event.pointerType === 'mouse' && active !== key) setActive(key);
      },
      onPointerLeave: (event: ReactPointerEvent) => {
        const next = event.relatedTarget;
        if (next instanceof Element && next.getAttribute('data-signal') === key) return;
        if (event.pointerType === 'mouse') setActive(null);
      },
      onClick: (event: MouseEvent) => {
        // 鼠标进入热区时已展开，轻触同一处或按回车可收起。
        const mouse = 'pointerType' in event.nativeEvent && event.nativeEvent.pointerType === 'mouse';
        setActive(current => !mouse && current === key ? null : key);
      },
    };
  }

  return (
    <div className="modal-wave" role="group" aria-label="三模态筛查示意" ref={scene} data-active={active}>
      <div className="wave-square">
        <svg className="wave-drawing" viewBox="0 0 1254 1254" aria-hidden="true">
          {signals.map(({ key, shape }) => (
            <path key={key} className="wave-target" d={shape} {...interaction(key)} />
          ))}
          {active && <WavePreview signal={active} />}
        </svg>
        {/* 按钮固定在光带上，键盘可聚焦。未选中时不渲染任何可见标识。 */}
        {signals.map(({ key, name, title, Icon, x, y }) => (
          <button
            key={key} type="button" className="wave-pin"
            style={{ left: x / 1254 * 100 + '%', top: y / 1254 * 100 + '%' }}
            aria-label={title} aria-expanded={active === key} aria-controls={id}
            {...interaction(key)}
            onFocus={event => { if (event.currentTarget.matches(':focus-visible')) setActive(key); }}
            onBlur={() => setActive(null)}
          >
            {active === key && <span><Icon aria-hidden="true" />{key !== 'fusion' && <b>{name}</b>}</span>}
          </button>
        ))}
        {active && <i key={active} className="wave-ripple" aria-hidden="true" />}
      </div>
      <div className="wave-detail" hidden={!detail} id={id} aria-live="polite">
        {detail && <><strong>{detail.title}</strong>{detail.info}</>}
      </div>
    </div>
  );
}

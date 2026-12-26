import type { CSSProperties } from "react";

export type LuminaState = "idle" | "listening" | "thinking" | "speaking";

/**
 * 心澜光核（Lumina Orb）—— MindWatch 的 AI 视觉签名。
 * 琉璃球体内包裹三层不同角速度（7.3s / 9.7s / 12.1s 质数周期）的流光：
 * 天青、深靛与一缕暖珊瑚晨光，顶部叠折射高光与底部反光。
 * 动画只作用于 transform / opacity（GPU 合成层），不触发重排重绘。
 */
export default function LuminaOrb({
  size = 36,
  state = "idle",
  className = "",
  style,
}: {
  size?: number;
  state?: LuminaState;
  className?: string;
  style?: CSSProperties;
}) {
  return (
    <span
      className={`lumina-orb lumina-orb--${state} ${className}`}
      style={{ width: size, height: size, ...style }}
      aria-hidden="true"
    >
      <span className="lumina-orb-halo" />
      <span className="lumina-orb-core">
        <span className="lumina-blob lumina-blob-1" />
        <span className="lumina-blob lumina-blob-2" />
        <span className="lumina-blob lumina-blob-3" />
        <span className="lumina-sheen" />
      </span>
    </span>
  );
}

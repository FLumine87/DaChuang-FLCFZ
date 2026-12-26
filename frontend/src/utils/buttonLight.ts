/**
 * 「鼠标即光源」动态光影控制器（Pointer Light）—— 仅用于大边框卡片
 * ----------------------------------------------------------------------
 * 只改变卡片外缘边框光影，绝不改变元素尺寸或位置；按钮不参与追光（采用静态干净按钮风格）。
 *
 *  - 大卡片 / 面板：光标在卡内（或贴边 14px 内）时驱动边线光影，避免相邻大卡同时泛光。
 *
 * 性能与兼容：
 *  - 仅在 pointermove 时通过 requestAnimationFrame 合并调度，鼠标静止时零计算；
 *  - 先批量读取 rect、再统一写 style（无 layout thrashing）；只写活跃集合中的元素；
 *  - 全部通过 inline CSS 变量驱动（不追加 class），不会被 React className diff 覆盖；
 *  - 触屏设备跳过。
 */

const CARD_SELECTOR = [
  '.ui-card',
  '.ai-surface',
  '.hero-porcelain',
  '.ui-modal-card',
  '.scale-intro-dialog',
  '.aw-toolbar',
  '.aw-report',
  '.aw-distribution',
  '.aw-list',
  '.aw-trace',
  '.aw-tasks',
  '.aw-start',
].join(',');

const CARD_NEAR_RADIUS = 14;
const STATE_KEY = '__mindwatchButtonLightCleanup';

interface LightState {
  on: string;
  x: string;
  y: string;
  sx: string;
  sy: string;
}

export function installButtonLight(): () => void {
  if (typeof window === 'undefined' || typeof document === 'undefined') return () => {};

  const win = window as unknown as Record<string, unknown>;
  if (typeof win[STATE_KEY] === 'function') {
    (win[STATE_KEY] as () => void)();
  }

  const litElements = new Set<HTMLElement>();
  let rafId = 0;
  let pointerX = 0;
  let pointerY = 0;
  let pointerActive = false;

  const collect = (
    selector: string,
    nearRadius: number,
    maxNearStrength: number,
    skipInteractive: boolean,
    nextLit: Map<HTMLElement, LightState>,
  ) => {
    const candidates = document.querySelectorAll<HTMLElement>(selector);
    const rects: Array<{ el: HTMLElement; rect: DOMRect }> = [];

    // 第一阶段：纯读取，避免读写交叉引发回流
    candidates.forEach((el) => {
      if (skipInteractive && el.matches(':disabled, [aria-disabled="true"], [role="switch"]')) return;
      if (el.closest('[aria-hidden="true"]')) return;
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return;
      if (
        rect.right < pointerX - nearRadius ||
        rect.left > pointerX + nearRadius ||
        rect.bottom < pointerY - nearRadius ||
        rect.top > pointerY + nearRadius
      ) {
        return;
      }
      rects.push({ el, rect });
    });

    for (const { el, rect } of rects) {
      const dx = Math.max(rect.left - pointerX, 0, pointerX - rect.right);
      const dy = Math.max(rect.top - pointerY, 0, pointerY - rect.bottom);
      const dist = Math.hypot(dx, dy);
      if (dist > nearRadius) continue;

      // 光标在卡内时强度为 1；贴近卡片外缘 14px 内按距离衰减
      const inside = dist === 0;
      const relX = ((pointerX - rect.left) / rect.width) * 100;
      const relY = ((pointerY - rect.top) / rect.height) * 100;
      const x = inside ? Math.min(100, Math.max(0, relX)) : Math.min(115, Math.max(-15, relX));
      const y = inside ? Math.min(100, Math.max(0, relY)) : Math.min(115, Math.max(-15, relY));
      const nx = (relX - 50) / 50;
      const ny = (relY - 50) / 50;
      const strength = inside
        ? 1
        : maxNearStrength * Math.max(0, 1 - dist / nearRadius);

      nextLit.set(el, {
        on: strength.toFixed(3),
        x: `${x.toFixed(1)}%`,
        y: `${y.toFixed(1)}%`,
        sx: `${(Math.max(-1, Math.min(1, nx)) * 9).toFixed(2)}px`,
        sy: `${(Math.max(-1, Math.min(1, ny)) * 9).toFixed(2)}px`,
      });
    }
  };

  const applyStates = () => {
    rafId = 0;
    const nextLit = new Map<HTMLElement, LightState>();

    if (pointerActive) {
      collect(CARD_SELECTOR, CARD_NEAR_RADIUS, 0.5, false, nextLit);
    }

    // 第二阶段：统一写光影变量（不写 width/height/transform）
    nextLit.forEach((state, el) => {
      if (getComputedStyle(el).position === 'static') {
        el.style.position = 'relative';
      }
      el.style.setProperty('--rim-on', state.on);
      el.style.setProperty('--rim-x', state.x);
      el.style.setProperty('--rim-y', state.y);
      el.style.setProperty('--rim-sx', state.sx);
      el.style.setProperty('--rim-sy', state.sy);
    });

    litElements.forEach((el) => {
      if (!nextLit.has(el)) {
        el.style.setProperty('--rim-on', '0');
        litElements.delete(el);
      }
    });
    nextLit.forEach((_, el) => litElements.add(el));
  };

  const schedule = () => {
    if (!rafId) rafId = window.requestAnimationFrame(applyStates);
  };

  const onPointerMove = (event: PointerEvent) => {
    if (event.pointerType === 'touch') return;
    pointerX = event.clientX;
    pointerY = event.clientY;
    pointerActive = true;
    schedule();
  };

  const clearAll = () => {
    pointerActive = false;
    if (rafId) {
      window.cancelAnimationFrame(rafId);
      rafId = 0;
    }
    litElements.forEach((el) => el.style.setProperty('--rim-on', '0'));
    litElements.clear();
  };

  const onPointerOut = (event: PointerEvent) => {
    if (!event.relatedTarget) clearAll();
  };

  const finePointer = window.matchMedia('(pointer: fine)');
  if (finePointer.matches || !window.matchMedia('(pointer: coarse)').matches) {
    window.addEventListener('pointermove', onPointerMove, { passive: true });
  }
  document.addEventListener('pointerout', onPointerOut, { passive: true });
  window.addEventListener('blur', clearAll);
  window.addEventListener('scroll', clearAll, { passive: true, capture: true });

  const cleanup = () => {
    clearAll();
    window.removeEventListener('pointermove', onPointerMove);
    document.removeEventListener('pointerout', onPointerOut);
    window.removeEventListener('blur', clearAll);
    window.removeEventListener('scroll', clearAll, true);
    delete win[STATE_KEY];
  };

  win[STATE_KEY] = cleanup;
  return cleanup;
}

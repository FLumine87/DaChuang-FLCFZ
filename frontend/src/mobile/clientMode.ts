/**
 * 登录前移动端界面的客户端判定（首页 + 了解平台）。
 *
 * 判定顺序与项目既有入口策略一致：
 *   1. 显式查询参数 ?client=mobile / ?client=desktop（演示包、二维码带参入口）
 *   2. <html data-client="...">（原生壳在启动时注入）
 *   3. 窄屏（< 768px）按手机处理
 *
 * 关键点：**只在本次页面加载时判定一次**。
 * 交接说明要求「宽度变化本身不应让已经打开的介绍页跳走」——
 * 手机横竖屏切换、桌面拖动窗口都不应该把正在读的章节换成另一套布局。
 */
export type ClientMode = 'mobile' | 'desktop';

const MOBILE_BREAKPOINT = 768;

let cached: ClientMode | null = null;

function detect(): ClientMode {
  if (typeof window === 'undefined') return 'desktop';

  const selected = new URLSearchParams(window.location.search).get('client');
  if (selected === 'mobile' || selected === 'desktop') return selected;

  const attr = document.documentElement.dataset.client;
  if (attr === 'mobile' || attr === 'desktop') return attr;

  return window.matchMedia(`(max-width: ${MOBILE_BREAKPOINT - 1}px)`).matches
    ? 'mobile'
    : 'desktop';
}

export function getClientMode(): ClientMode {
  if (cached === null) cached = detect();
  return cached;
}

export function useClientMode(): ClientMode {
  return getClientMode();
}

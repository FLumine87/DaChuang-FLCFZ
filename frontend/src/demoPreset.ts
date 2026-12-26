interface DemoPreset {
  route?: string;
  prefill?: { username?: string; password?: string };
}

function clientEntry(): 'desktop' | 'mobile' {
  const selected = new URLSearchParams(window.location.search).get('client');
  if (selected === 'desktop' || selected === 'mobile') return selected;
  return document.documentElement.dataset.client === 'mobile' ? 'mobile' : 'desktop';
}

export function readDemoPreset(): DemoPreset {
  if (typeof window === 'undefined') return {};
  const legacy = (window as Window & { __DEMO_PRESET__?: DemoPreset }).__DEMO_PRESET__;
  if (legacy && typeof legacy === 'object') return legacy;
  if (clientEntry() === 'desktop') return {};
  /* 手机端冷启动落在新的首页（#/），不再直接跳登录：
     登录由首页「立即体验」进入，介绍由「了解平台」进入。
     演示包仍然保留账号预填 —— 用户点进登录页时不用手打。 */
  return {
    prefill: import.meta.env.MODE === 'demo' ? { username: 'xiaoyu', password: '123456' } : undefined,
  };
}

export function applyDemoRoute(): void {
  const client = clientEntry();
  document.title += client === 'mobile' ? ' · 手机端' : ' · 电脑端';
  const { route } = readDemoPreset();
  if (route && ['', '#', '#/'].includes(window.location.hash)) {
    window.history.replaceState(window.history.state, '', route);
  }
}

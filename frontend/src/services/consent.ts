import { getToken, getTokenUsername, request, USE_MOCK } from './http';

/*
 * 提交时的「上传同意」
 * ====================
 * 默认：每次提交（量表 / 文字 / 语音 / 图片）都弹一次询问，同意才提交。
 * 用户可在「账号设置 → 数据与隐私」开启免确认，之后主动提交或保存时直接继续。
 *
 * 弹窗本身由 components/ConsentHost.tsx 渲染，任何代码都可以：
 *   if (!(await requestConsent())) return;   // 不同意就停在这里
 */

export interface ConsentPromptPref {
  submitWithoutPrompt: boolean;
  note?: string;
}

const FALLBACK: ConsentPromptPref = { submitWithoutPrompt: false };

function demoPreferenceKey(): string {
  const username = getTokenUsername();
  if (!username) throw new Error('请登录后修改提交设置');
  return `psych_demo_submit_without_prompt:${username}`;
}

export async function loadConsentPrompt(): Promise<ConsentPromptPref> {
  try {
    if (USE_MOCK) return { submitWithoutPrompt: localStorage.getItem(demoPreferenceKey()) === 'true' };
    const data = await request.get<ConsentPromptPref>('/api/account/consent-prompt');
    return data ?? FALLBACK;
  } catch {
    /* 拿不到偏好就按默认处理：仍然询问（宁可多问，不可默认同意） */
    return FALLBACK;
  }
}

export async function saveConsentPrompt(submitWithoutPrompt: boolean): Promise<ConsentPromptPref> {
  if (USE_MOCK) {
    localStorage.setItem(demoPreferenceKey(), String(submitWithoutPrompt));
    return { submitWithoutPrompt };
  }
  return request.put<ConsentPromptPref>('/api/account/consent-prompt', { submitWithoutPrompt });
}

/* ---------------- 全局询问队列（同一时刻只可能有一个弹窗） ---------------- */

type ConsentPurpose = 'submit' | 'archive';

interface ConsentState {
  open: boolean;
  purpose: ConsentPurpose;
  resolve: ((agree: boolean) => void) | null;
}

let state: ConsentState = { open: false, purpose: 'submit', resolve: null };
const listeners = new Set<() => void>();

function emit() {
  listeners.forEach((fn) => fn());
}

export function subscribeConsent(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function getConsentState(): ConsentState {
  return state;
}

/** 请求一次同意。返回 true 表示可以提交；false 表示不要提交。 */
export async function requestConsent(purpose: ConsentPurpose = 'submit'): Promise<boolean> {
  const token = getToken();
  const pref = await loadConsentPrompt();
  if (getToken() !== token || state.open) return false;
  if (pref.submitWithoutPrompt === true) return true;
  return new Promise<boolean>((resolve) => {
    state = { open: true, purpose, resolve: (agree) => resolve(agree && getToken() === token) };
    emit();
  });
}

/** 弹窗按钮回调 */
export function settleConsent(agree: boolean) {
  const resolve = state.resolve;
  state = { open: false, purpose: 'submit', resolve: null };
  emit();
  resolve?.(agree);
}

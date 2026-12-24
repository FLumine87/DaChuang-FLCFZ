import { useEffect, useState, useSyncExternalStore } from 'react';
import { personalRequest } from './api';
import { getToken, USE_MOCK } from './http';
import { useSteward } from './steward';
import { usePageActive } from './pageActivity';

export interface Preferences {
  active: boolean;
  version: number;
  name: string;
  voice: string;
  length: string;
  mode: string;
  focus: string;
  zone: string;
  daily: number;
  weekly: number;
  quiet_start: number;
  quiet_end: number;
  muted: string[];
  blocked: string[];
  pause: number;
  pause_all: boolean;
  goal: string;
  goal_date: string;
  reviews: boolean;
  weekly_report: boolean;
  monthly_report: boolean;
  report_hour: number;
}
export interface CareItem {
  drafts?: string[];
  id: string;
  version: number;
  kind: string;
  topic: string;
  title: string;
  due: number;
  expires: number;
  sent?: number;
  seen?: number;
  opened?: number;
  thread_id?: string;
  plan_id?: number;
  refs: string[];
}
interface Inbox {
  preferences: Preferences;
  messages: CareItem[];
  followups: CareItem[];
  push_key: string;
  preview: boolean;
}
export interface Recap {
  period: string;
  start: string;
  end: string;
  days: number;
  total: number;
  items: { text: string; ai?: boolean; refs: string[] }[];
}
interface Reviews {
  reports: Recap[];
  resources: { title: string; topic: string; detail: string; reason: string; small: string }[];
}

const root = '/api/v1/steward';
let inbox: Inbox | undefined;
let identity = '';
let serial = 0;
let timer = 0;
const listeners = new Set<() => void>();
const notify = () => listeners.forEach((fn) => fn());

export async function reloadCare() {
  const token = getToken();
  if (!token || USE_MOCK || !listeners.size) return;
  const revision = ++serial;
  const value = await personalRequest<Inbox>(root + '/care').catch(() => undefined);
  if (token !== getToken() || revision !== serial) return;
  identity = token;
  inbox = value?.preferences ? value : undefined;
  notify();
}

function subscribe(fn: () => void) {
  listeners.add(fn);
  if (!timer) {
    void reloadCare();
    timer = window.setInterval(() => {
      if (!document.hidden) void reloadCare();
    }, 20000);
    window.addEventListener('focus', reloadCare);
  }
  return () => {
    listeners.delete(fn);
    if (!listeners.size) {
      window.clearInterval(timer);
      window.removeEventListener('focus', reloadCare);
      timer = 0;
      serial++;
      inbox = undefined;
    }
  };
}
const noop = () => () => {};
export function useCare() {
  const { data } = useSteward();
  const active = usePageActive();
  const token = getToken();
  const enabled = active && !!data?.settings?.enabled && !USE_MOCK;
  const value = useSyncExternalStore(enabled ? subscribe : noop, () => inbox);
  useEffect(() => {
    if (enabled && identity && token !== identity) void reloadCare();
  }, [enabled, token]);
  return enabled && token === identity ? value : undefined;
}

export function useReviews() {
  const data = useCare();
  const [reviews, set] = useState<Reviews>();
  useEffect(() => {
    let alive = true;
    const token = getToken();
    if (!data) set(undefined);
    else
      void personalRequest<Reviews>(root + '/recaps')
        .then((value) => {
          if (alive && token === getToken()) set(value?.reports ? value : undefined);
        })
        .catch(() => {
          if (alive) set(undefined);
        });
    return () => {
      alive = false;
    };
  }, [data]);
  return data && reviews;
}

export async function change(path: string, body: object, method = 'POST') {
  try {
    await personalRequest(root + path, { method, body: JSON.stringify(body) });
    await reloadCare();
  } catch (e) {
    const raw = e instanceof Error ? e.message : '';
    const detail = raw.match(/"detail":"([^"]+)"/)?.[1];
    throw new Error(detail || '操作未保存，请检查输入或刷新重试');
  }
}
export const configure = (p: Preferences, patch: Partial<Preferences>) =>
  change('/preferences', { ...patch, version: p.version }, 'PATCH');
export const act = (item: CareItem, action: string, fields: object = {}) =>
  change('/messages/' + item.id + '/actions', { version: item.version, action, ...fields });
export const chatLink = (item: CareItem) => '/personal/me/chat?message=' + item.id;

export function useOperation() {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  async function run(job: () => Promise<unknown>, success = '') {
    if (busy) return;
    setBusy(true);
    setNotice('');
    try {
      await job();
      setNotice(success);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : '操作未完成，请重试');
    } finally {
      setBusy(false);
    }
  }
  return { busy, notice, run };
}

export async function enablePush(key: string) {
  if (!key || !('serviceWorker' in navigator) || !('PushManager' in window))
    throw new Error('当前环境仅支持站内提醒');
  if ((await Notification.requestPermission()) !== 'granted')
    throw new Error('浏览器通知未获允许，仍可使用站内提醒');
  await navigator.serviceWorker.register(import.meta.env.BASE_URL + 'care-worker.js');
  const registration = await navigator.serviceWorker.ready;
  const sub = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  try {
    await change('/push/subscriptions', sub.toJSON());
  } catch (error) {
    await sub.unsubscribe();
    throw error;
  }
}

export async function disablePush() {
  if (!('serviceWorker' in navigator)) return;
  const registration = await navigator.serviceWorker.getRegistration(import.meta.env.BASE_URL);
  const sub = await registration?.pushManager?.getSubscription();
  if (!sub) return;
  await sub.unsubscribe();
  await change('/push/subscriptions', { endpoint: sub.endpoint }, 'DELETE');
}

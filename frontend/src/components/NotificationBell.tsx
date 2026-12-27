import { act, chatLink, reloadCare, useCare } from '../services/care';
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { usePageActive } from '../services/pageActivity';
import { Bell, X, Sparkles } from 'lucide-react';
import { Link, useLocation } from 'react-router-dom';
import { loadNotices, readNotice, type Notice } from '../services/reviewRequestsApi';
import { USE_MOCK } from '../services/http';

function useAnchorRect(open: boolean, anchorRef: React.RefObject<HTMLElement | null>) {
  const [rect, setRect] = useState<DOMRect | null>(null);
  useLayoutEffect(() => {
    if (!open) return;
    const anchor = anchorRef.current;
    if (!anchor) return;
    const compute = () => {
      const next = anchor.getBoundingClientRect();
      setRect((prev) =>
        prev && prev.left === next.left && prev.top === next.top && prev.width === next.width && prev.height === next.height
          ? prev
          : next,
      );
    };
    compute();
    const frame = anchor.closest('.app-frame');
    const observer = new ResizeObserver(compute);
    if (frame) observer.observe(frame);
    observer.observe(anchor);
    window.addEventListener('resize', compute);
    window.addEventListener('scroll', compute, true);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', compute);
      window.removeEventListener('scroll', compute, true);
    };
  }, [open, anchorRef]);
  return rect;
}

export default function NotificationBell() {
  const pageActive = usePageActive();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLElement>(null);
  const rect = useAnchorRect(open && pageActive, trigger);
  useEffect(() => {
    if (!open || !pageActive) return;
    const dismiss = (event: PointerEvent | FocusEvent) => {
      const target = event.target;
      if (panel.current && target instanceof Node && !trigger.current?.contains(target) && !panel.current.contains(target)) {
        setOpen(false);
      }
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      setOpen(false);
      trigger.current?.focus();
    };
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('focusin', dismiss);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', dismiss);
      document.removeEventListener('focusin', dismiss);
      document.removeEventListener('keydown', escape);
    };
  }, [open, pageActive]);
  const care = useCare();
  const [business, setData] = useState<{ unread: number; items: Notice[] } | null>(null);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  useEffect(() => {
    if (!pageActive) return;
    let active = true;
    let pending = false;
    async function refresh() {
      if (pending || document.visibilityState === 'hidden') return;
      pending = true;
      try {
        const value = await loadNotices();
        if (active) {
          setData(value);
          setError('');
        }
      } catch (reason) {
        if (active) setError(reason instanceof Error ? reason.message : '读取通知失败');
      } finally {
        pending = false;
      }
    }
    void refresh();
    const timer = window.setInterval(() => void refresh(), 30000);
    window.addEventListener('focus', refresh);
    return () => {
      active = false;
      window.clearInterval(timer);
      window.removeEventListener('focus', refresh);
    };
  }, [location.pathname, reload, pageActive]);
  const personal: Notice[] = (care?.messages ?? []).map((item) => {
    const advice = item.kind === 'care' && item.topic === '行动建议';
    const feedback = item.kind === 'feedback';
    const label = feedback
      ? '行动回访'
      : item.kind === 'screening'
        ? '筛查回访'
        : item.kind === 'plan'
          ? '行动提醒'
          : item.kind === 'appointment'
            ? '我的约定'
            : advice
              ? 'AI 行动建议'
              : '管家关怀';
    return {
      id: 'care:' + item.id,
      request_id: null,
      message: label + ' · ' + item.title,
      created_at: new Date(item.sent! * 1000).toISOString(),
      read_at: item.opened ? String(item.opened) : null,
      path: advice
        ? '/personal/me/feed'
        : item.plan_id
          ? '/personal/dashboard?plan=' + item.plan_id
          : chatLink(item),
      link_label: advice ? '查看建议' : feedback ? '反馈感受' : item.plan_id ? '查看计划' : '聊一聊',
    };
  });
  const data =
    business || personal.length
      ? {
          unread: (business?.unread ?? 0) + personal.filter((item) => !item.read_at).length,
        }
      : null;
  const notices = [
    ...new Map([...personal, ...(business?.items ?? [])].map((item) => [item.id, item])).values(),
  ].sort(
    (a, b) =>
      Number(!!a.read_at) - Number(!!b.read_at) ||
      Number(b.id.startsWith('care:')) - Number(a.id.startsWith('care:')) ||
      Date.parse(b.created_at) - Date.parse(a.created_at),
  );
  const groups = new Map<string, Notice[]>();
  for (const item of notices) {
    const key =
      item.link_label === '查看复核结果' || item.link_label === '查看筛查结果'
        ? 'review:' + item.message
        : item.id;
    const group = groups.get(key);
    if (group) group.push(item);
    else groups.set(key, [item]);
  }
  async function markRead(item: Notice) {
    try {
      const message = care?.messages.find((m) => 'care:' + m.id === item.id);
      if (message) await act(message, 'read');
      else await readNotice(item.id);
      setReload((n) => n + 1);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '标记失败');
    }
  }

  return (
    <div className="relative">
      <button
        type="button"
        aria-label={data?.unread ? `站内通知，${data.unread} 条未读` : '站内通知'}
        ref={trigger}
        aria-expanded={open}
        aria-controls={open ? "notification-list" : undefined}
        className="bell-button ui-icon-button relative"
        onClick={() => {
          if (!open && care) void reloadCare();
          setOpen(!open);
          setReload((n) => n + 1);
        }}
      >
        <Bell className="h-4 w-4" />
        {!!data?.unread && (
          <span className="rounded-full bg-rose-600 px-1 text-xs text-white">{data.unread}</span>
        )}
      </button>
      {open &&
        pageActive &&
        rect &&
        createPortal(
          <section
            id="notification-list"
            ref={panel}
            style={{ top: rect.bottom + 8, left: `clamp(1rem, ${rect.left}px, calc(100vw - 21rem))` }}
            aria-label="站内通知列表"
            className="app-menu fixed z-[100] max-h-[70dvh] w-80 max-w-[calc(100vw-2rem)] space-y-3 overflow-auto rounded-xl border border-slate-200 bg-white p-4 shadow-xl"
          >
            <div className="flex items-center justify-between">
              <h3 className="font-semibold text-slate-800">站内通知</h3>
              <button
                type="button"
                aria-label="关闭通知"
                autoFocus
                className="grid h-8 w-8 place-items-center rounded-full bg-slate-100 text-slate-600 hover:text-primary-600"
                onClick={() => {
                  setOpen(false);
                  trigger.current?.focus();
                }}
              >
                <X size={18} aria-hidden />
              </button>
            </div>
            {error && (
              <p role="alert" className="text-sm text-rose-700">
                {error}
              </p>
            )}
            {USE_MOCK && <p className="text-xs text-amber-700">演示模式未连接真实通知。</p>}
            {!data && !error && <p role="status">正在加载通知…</p>}
            {!care && location.pathname.startsWith('/personal/') && !USE_MOCK && (
              <Link
                to="/personal/settings"
                onClick={() => setOpen(false)}
                className="block text-xs text-primary-700"
              >
                查看 AI 管家与主动关怀设置
              </Link>
            )}
            {care && (
              <div className="flex items-center gap-2 rounded-xl bg-primary-50 p-2.5 text-xs text-primary-700">
                <Sparkles size={15} aria-hidden />
                AI 管家
                {care.preview ? (
                  <span>预览模式，暂不发送主动提醒</span>
                ) : care.preferences.pause > Date.now() / 1000 ? (
                  <span>主动关怀已暂停</span>
                ) : care.preferences.active ? (
                  <span>{personal.length ? '关怀与提醒' : '主动关怀已开启，暂无新提醒'}</span>
                ) : (
                  <Link className="underline" onClick={() => setOpen(false)} to="/personal/settings">
                    管理主动关怀
                  </Link>
                )}
              </div>
            )}
            {data && !notices.length && !care && <p className="text-sm text-slate-500">暂无站内通知。</p>}
            {Array.from(groups, ([key, items]) => {
              const grouped = items.length > 1;
              const unread = items.filter((item) => !item.read_at).length;
              const rows = items.map((item) => (
                <div key={item.id} className="space-y-1.5 border-t border-slate-100 py-2 text-sm">
                  {!grouped && (
                    <p className="break-words text-slate-700">
                      {!item.read_at && <span className="text-primary-600">未读 · </span>}
                      <span>{item.message}</span>
                    </p>
                  )}
                  <p className="text-xs text-slate-500">
                    {grouped && !item.read_at && <span className="text-primary-600">未读 · </span>}
                    {new Date(item.created_at).toLocaleString('zh-CN', {
                      dateStyle: 'short',
                      timeStyle: 'short',
                    })}
                  </p>
                  <Link
                    className="text-primary-600 hover:underline"
                    to={item.path}
                    onClick={() => {
                      setOpen(false);
                      if (!item.read_at) void markRead(item);
                    }}
                  >
                    {item.link_label || '查看相关任务'} →
                  </Link>
                  {!item.read_at && (
                    <button className="ml-3 text-xs text-slate-500" onClick={() => void markRead(item)}>
                      标为已读
                    </button>
                  )}
                </div>
              ));
              return grouped ? (
                <details key={key} className="rounded-xl border border-slate-100 p-3 text-sm text-slate-700">
                  <summary className="cursor-pointer font-medium">
                    筛查复核结果 · {items.length} 条
                    {unread > 0 && <span className="ml-2 text-xs text-primary-600">{unread} 条未读</span>}
                    <span className="my-1 block text-xs font-normal text-slate-500">{items[0].message}</span>
                  </summary>
                  <div className="max-h-56 overflow-y-auto">{rows}</div>
                </details>
              ) : (
                rows[0]
              );
            })}
          </section>,
          document.body,
        )}
    </div>
  );
}

import { act, chatLink, reloadCare, useCare } from '../services/care';
import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { usePageActive } from '../services/pageActivity';
import { Bell } from 'lucide-react';
import { Link, useLocation } from 'react-router-dom';
import { loadNotices, readNotice, type Notice } from '../services/reviewRequestsApi';
import { USE_MOCK } from '../services/http';

export default function NotificationBell() {
  const pageActive = usePageActive();
  const location = useLocation();
  const [open, setOpen] = useState(false);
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
    const feedback = item.kind === 'feedback';
    const label = feedback
      ? '行动回访'
      : item.kind === 'screening'
        ? '筛查回访'
        : item.kind === 'plan'
          ? '行动提醒'
          : item.kind === 'appointment'
            ? '我的约定'
            : '管家关怀';
    return {
      id: 'care:' + item.id,
      request_id: null,
      message: label + ' · ' + item.title,
      created_at: new Date(item.sent! * 1000).toISOString(),
      read_at: item.opened ? String(item.opened) : null,
      path: item.plan_id ? '/personal/dashboard?plan=' + item.plan_id : chatLink(item),
      link_label: feedback ? '反馈感受' : item.plan_id ? '查看计划' : '聊一聊',
    };
  });
  const data =
    business || personal.length
      ? {
          items: [...personal, ...(business?.items ?? [])].sort(
            (a, b) =>
              Number(!!a.read_at) - Number(!!b.read_at) ||
              Date.parse(b.created_at) - Date.parse(a.created_at),
          ),
          unread: (business?.unread ?? 0) + personal.filter((m) => !m.read_at).length,
        }
      : null;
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
        aria-expanded={open}
        className="ui-button relative"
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
        createPortal(
          <section
            aria-label="站内通知列表"
            className="fixed right-4 top-16 z-[100] max-h-[70vh] w-80 max-w-[90vw] space-y-3 overflow-auto rounded-xl border border-slate-200 bg-white p-4 shadow-xl"
            onKeyDown={(event) => {
              if (event.key === 'Escape') setOpen(false);
            }}
          >
            <div className="flex justify-between">
              <h3 className="font-semibold text-slate-800">站内通知</h3>
              <button className="text-sm text-slate-500" onClick={() => setOpen(false)}>
                关闭通知
              </button>
            </div>
            {error && (
              <p role="alert" className="text-sm text-rose-700">
                {error}
              </p>
            )}
            {USE_MOCK && <p className="text-xs text-amber-700">演示模式未连接真实通知。</p>}
            {!data && !error && <p role="status">正在加载通知…</p>}
            {data && !data.items.length && <p className="text-sm text-slate-500">暂无站内通知。</p>}
            {data?.items.map((item) => (
              <div key={item.id} className="space-y-2 border-t border-slate-100 pt-2 text-sm">
                <p className="break-words text-slate-700">
                  {!item.read_at && <span className="text-primary-600">未读 · </span>}
                  <span>{item.message}</span>
                </p>
                <p className="text-xs text-slate-500">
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
            ))}
          </section>,
          document.body,
        )}
    </div>
  );
}

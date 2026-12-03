import { useLayoutEffect, useRef, useState, type MouseEvent } from 'react';
import { Ellipsis, MessageCircle, PanelRight, Search, Trash2, X } from 'lucide-react';
import { clockText, fullText, localDayKey, parseAt } from '../../services/chatTime';
import type { ChatThread } from '../../services/steward';

const periods = ['今天', '近 7 天', '更早'] as const;
type HistoryPeriod = typeof periods[number];
type HistoryRow = { thread: ChatThread; name: string; updated: Date | null; time: string };

function groupThreads(threads: ChatThread[], query: string, now = new Date()) {
  const today = localDayKey(now);
  const cutoff = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 6);
  const groups: Record<HistoryPeriod, HistoryRow[]> = { 今天: [], '近 7 天': [], 更早: [] };
  for (const thread of threads) {
    const name = thread.title?.trim() || '新对话';
    if (!name.toLocaleLowerCase().includes(query)) continue;
    const updated = parseAt(thread.updated_at);
    const isToday = updated && localDayKey(updated) === today;
    const period = isToday ? '今天' : updated && updated >= cutoff ? '近 7 天' : '更早';
    const time = !updated ? '' : isToday ? clockText(updated)
      : (updated.getFullYear() === now.getFullYear() ? '' : updated.getFullYear() + '年')
        + (updated.getMonth() + 1) + '月' + updated.getDate() + '日';
    groups[period].push({ thread, name, updated, time });
  }
  for (const rows of Object.values(groups)) {
    rows.sort((left, right) => (right.updated?.getTime() ?? 0) - (left.updated?.getTime() ?? 0));
  }
  return groups;
}

interface ChatHistoryDrawerProps {
  id: string;
  compact: boolean;
  threads: ChatThread[];
  activeId?: string;
  loading: boolean;
  failed: boolean;
  onClose: () => void;
  onSelect: (id: string) => void;
  onDelete: (thread: ChatThread) => void;
}

export default function ChatHistoryDrawer({
  id, compact, threads, activeId, loading, failed, onClose, onSelect, onDelete,
}: ChatHistoryDrawerProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const menuTriggerRef = useRef<HTMLButtonElement>(null);
  const [query, setQuery] = useState('');
  const [menuId, setMenuId] = useState<string | null>(null);
  const groups = groupThreads(threads, query.trim().toLocaleLowerCase());
  const hasResults = periods.some(period => groups[period].length > 0);

  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (compact) dialog.showModal();
    else dialog.show();
    closeRef.current?.focus({ preventScroll: true });
    return () => { if (dialog.open) dialog.close(); };
  }, [compact]);

  function onDrawerClick(event: MouseEvent<HTMLDialogElement>) {
    if (!compact || event.target !== event.currentTarget) return;
    const area = event.currentTarget.getBoundingClientRect();
    if (event.clientX < area.left || event.clientX > area.right
      || event.clientY < area.top || event.clientY > area.bottom) onClose();
  }

  return (
    <dialog id={id} ref={dialogRef} className="chat-history-drawer" aria-labelledby={id + '-title'}
      onCancel={event => { event.preventDefault(); onClose(); }}
      onClick={onDrawerClick}
      onKeyDown={event => {
        if (event.key !== 'Escape' || !menuId) return;
        event.preventDefault();
        event.stopPropagation();
        setMenuId(null);
        menuTriggerRef.current?.focus();
      }}>
      <header className="chat-history-heading">
        <span className="chat-surface-icon"><PanelRight size={17} aria-hidden="true" /></span>
        <h2 id={id + '-title'}>对话记录</h2>
        <button ref={closeRef} className="chat-icon-button" type="button" onClick={onClose} aria-label="关闭对话记录">
          <X size={18} aria-hidden="true" />
        </button>
      </header>
      <label className="chat-history-search">
        <Search size={16} aria-hidden="true" />
        <input type="search" aria-label="搜索对话标题" placeholder="搜索对话标题" value={query}
          onChange={event => { setQuery(event.target.value); setMenuId(null); }} />
      </label>
      <div className="chat-history-list app-scrollbar">
        {periods.map(period => {
          const rows = groups[period];
          if (!rows.length) return null;
          return (
            <section key={period} className="chat-history-group">
              <h3>{period}</h3>
              <ul>
                {rows.map(({ thread, name, updated, time }) => {
                  const current = thread.id === activeId;
                  const menuOpen = menuId === thread.id;
                  const timeId = id + '-updated-' + thread.id;
                  return (
                    <li key={thread.id} className="chat-history-row" data-current={current}>
                      <button type="button" className="chat-history-select" aria-label={name}
                        aria-describedby={updated ? timeId : undefined}
                        aria-current={current || undefined} title={name} onClick={() => { setMenuId(null); onSelect(thread.id); }}>
                        <MessageCircle size={16} aria-hidden="true" />
                        <span className="chat-history-meta">
                          <span>{name}</span>
                          {updated && <time id={timeId} dateTime={updated.toISOString()} title={fullText(updated)}>{time}</time>}
                        </span>
                      </button>
                      <div className="chat-history-menu" onBlur={event => {
                        if (menuOpen && !event.currentTarget.contains(event.relatedTarget)) setMenuId(null);
                      }}>
                        <button type="button" className="chat-icon-button" aria-label={'对话选项：' + name}
                          aria-expanded={menuOpen} onClick={event => {
                            menuTriggerRef.current = event.currentTarget;
                            setMenuId(menuOpen ? null : thread.id);
                          }}>
                          <Ellipsis size={17} aria-hidden="true" />
                        </button>
                        {menuOpen && <button type="button" className="chat-history-delete" aria-label={'删除对话：' + name}
                          onClick={() => onDelete(thread)}>
                          <Trash2 size={14} aria-hidden="true" />删除对话
                        </button>}
                      </div>
                    </li>
                  );
                })}
              </ul>
            </section>
          );
        })}
        {!hasResults && <p className="chat-history-empty" role="status">
          {failed ? '暂未读取对话。' : loading ? '正在读取对话…'
            : threads.length ? '没有找到匹配的对话。' : '还没有保存的对话。'}
        </p>}
      </div>
    </dialog>
  );
}

import { CareCard, proposal, Schedule } from '../../components/Care';
import { act, reloadCare, useCare } from '../../services/care';
import { useContext, useEffect, useId, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';
import { stewardApi, streamSteward, useSteward, type ChatRun, type ChatThread } from '../../services/steward';
import { useLocation, useNavigate } from 'react-router-dom';
import { Send, RefreshCw, AlertTriangle, MessageCircleHeart, BellRing, Plus, PanelRight, Clock, X } from 'lucide-react';
import LuminaOrb from '../../components/LuminaOrb';
import { api, type ChatTurn, type InferenceRunResult, type DailyCheckinItem } from '../../services/api';
import { getCurrentSession } from '../../auth/session';
import { briefErrorMessage, USE_MOCK } from '../../services/http';
import {
  buildLocalReport,
  collectLocalSignals,
  removeChatTriples,
} from '../../services/localKg';
import {
  clearChatHistory,
  readChatHistory,
  readLocalChatThreads,
  saveChatHistory,
  saveLocalChatThreads,
  type StoredChatMessage,
} from '../../services/chatHistory';
import { withTimeDividers } from '../../services/chatTime';
import DailyCheckinDialog from '../../components/DailyCheckinDialog';
import { markCheckinDeclined, markCheckinReplied } from '../../services/dailyCheckinFlags';
import RoamingBot from '../../components/RoamingBot';
import { PageActionsContext, usePageActive } from '../../services/pageActivity';
import ChatHistoryDrawer from './ChatHistoryDrawer';
import './chat-workspace.css';

/** 消息结构与本机存储层一致（StoredChatMessage），避免两边各定义一份走样 */
type ChatMessage = StoredChatMessage;

const WELCOME = '您好，我是您的 AI 心理陪伴助手。愿意的话，我们可以聊聊近况。';
const compactHistoryQuery = '(max-width: 1023px)';
const isCompactHistory = () => window.matchMedia(compactHistoryQuery).matches;
function subscribeToHistoryViewport(listener: () => void) {
  const viewport = window.matchMedia(compactHistoryQuery);
  viewport.addEventListener('change', listener);
  return () => viewport.removeEventListener('change', listener);
}

/**
 * 新一条欢迎语（带当前时间）。
 *
 * 为什么要带 at：对话里现在有时间节点，欢迎语是"这次对话的起点"，
 * 没有时间的话首条分隔线会空缺，看起来像时间功能坏了。
 */
function welcomeMessage(): ChatMessage {
  return { id: Date.now(), role: 'assistant', text: WELCOME, at: new Date().toISOString() };
}

// 本地兜底回复（后端未配置 LLM 对话时），语气温暖支持性
const FALLBACK_REPLIES = [
  '谢谢您愿意分享这些。我在认真听，也想多了解一点——能具体说说这件事带给您的感受吗？',
  '我能感受到这句话背后的分量。这样的时刻确实不容易，您已经在尽力面对了。',
  '收到。如果愿意，可以再聊一点，比如它对您的睡眠或心情有什么影响？',
  '我在。您说的这些对我很重要，我会一直在这里陪着您梳理。',
];

function randomId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
}

function newDraft() {
  return { id: randomId(), draft: true };
}

function updatedThread(threadId: string, text: string, at: string): ChatThread {
  return { id: threadId, title: text.trim().replace(/\s+/g, ' ').slice(0, 40), updated_at: at };
}

export default function ChatPage() {
  const session = getCurrentSession();
  const userId = session?.username ?? 'demo_user';
  return <ChatWorkspace key={userId} userId={userId} remote={!USE_MOCK && session?.role === 'user'} />;
}

function ChatWorkspace({ userId, remote }: { userId: string; remote: boolean }) {
  const pageActive = usePageActive();
  const actionsSlot = useContext(PageActionsContext);
  const compactHistory = useSyncExternalStore(subscribeToHistoryViewport, isCompactHistory, () => false);
  const historyId = useId();
  const historyToggleRef = useRef<HTMLButtonElement>(null);
  const [threads, setThreads] = useState(() => remote ? [] : readLocalChatThreads(userId));
  const [selected, setSelected] = useState<{ id: string; draft: boolean } | null>(() => {
    if (remote) return null;
    const first = readLocalChatThreads(userId)[0];
    return first ? { id: first.id, draft: false } : newDraft();
  });
  const [loaded, setLoaded] = useState(!remote);
  const [revision, setRevision] = useState(0);
  const [listError, setListError] = useState('');
  const [temporaryId, setTemporaryId] = useState<string | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const [deletion, setDeletion] = useState<{ thread: ChatThread; compactHistory: boolean } | null>(null);
  const [deleteError, setDeleteError] = useState('');
  const [deleteBusy, setDeleteBusy] = useState(false);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const deleting = deletion?.thread;

  useEffect(() => {
    if (!remote || !pageActive) return;
    let alive = true;
    const includeLegacy = readChatHistory(userId).some(message => message.role === 'user');
    void stewardApi.threads(includeLegacy).then(next => {
      if (!alive) return;
      if (includeLegacy && !next.some(thread => thread.id === 'legacy')) {
        clearChatHistory(userId, 'legacy');
        removeChatTriples(userId, 'legacy');
      }
      setThreads(next);
      setSelected(current => {
        if (current?.draft || next.some(thread => thread.id === current?.id)) return current;
        return next[0] ? { id: next[0].id, draft: false } : newDraft();
      });
      setLoaded(true);
      setListError('');
    }).catch(() => {
      if (alive) setListError('对话列表暂未加载。您可以重试，或开始临时对话。');
    });
    return () => { alive = false; };
  }, [pageActive, remote, revision, userId]);

  useEffect(() => {
    if (!remote) saveLocalChatThreads(userId, threads);
  }, [remote, threads, userId]);

  useEffect(() => {
    if (!pageActive) {
      setTemporaryId(null);
      setShowHistory(false);
    }
  }, [pageActive]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!pageActive || !deleting || !dialog) return;
    dialog.showModal();
    return () => { if (dialog.open) dialog.close(); };
  }, [deleting, pageActive]);

  function closeHistory() {
    setShowHistory(false);
    requestAnimationFrame(() => historyToggleRef.current?.focus({ preventScroll: true }));
  }

  function choose(thread: { id: string; draft: boolean }) {
    if (mid) navigate('/personal/me/chat', { replace: true });
    setSelected(thread);
    setTemporaryId(null);
    if (compactHistory && showHistory) closeHistory();
  }

  function recordThread(thread: ChatThread) {
    setThreads(previous => {
      const existing = previous.find(item => item.id === thread.id);
      const title = existing?.title || (thread.id === 'legacy' ? '历史对话' : thread.title);
      return [{ ...thread, title }, ...previous.filter(item => item.id !== thread.id)];
    });
    setSelected(current => current?.id === thread.id ? { id: thread.id, draft: false } : current);
  }

  async function removeThread() {
    if (!deleting || deleteBusy) return;
    setDeleteBusy(true);
    setDeleteError('');
    try {
      if (remote) await stewardApi.deleteThread(deleting.id);
      clearChatHistory(userId, deleting.id);
      removeChatTriples(userId, deleting.id);
      const remaining = threads.filter(thread => thread.id !== deleting.id);
      setThreads(current => current.filter(thread => thread.id !== deleting.id));
      setSelected(current => current?.id === deleting.id
        ? remaining[0] ? { id: remaining[0].id, draft: false } : newDraft()
        : current);
      setDeletion(null);
      if (remote) setRevision(value => value + 1);
    } catch {
      setDeleteError('删除尚未确认，请检查连接后重试。');
    } finally {
      setDeleteBusy(false);
    }
  }

  const activeId = temporaryId ?? selected?.id;
  const title = temporaryId ? '临时对话' : threads.find(thread => thread.id === activeId)?.title || '新对话';
  const care=useCare();
  const location=useLocation();
  const navigate = useNavigate();
  const mid=new URLSearchParams(location.search).get('message');
  const incoming=care?.messages.find(m=>m.id===mid);
  const routed=useRef('');
  useEffect(()=>{
    if (!mid) routed.current='';
    if (!incoming || !loaded || routed.current===mid || !pageActive) return;
    routed.current=incoming.id;
    setTemporaryId(null);
    const thread=threads.find(t=>t.id===incoming.thread_id);
    setSelected(thread?{id:thread.id,draft:false}:newDraft());
    void act(incoming,'read').catch(()=>{});
  },[incoming,loaded,mid,pageActive,threads]);
  const historyOpen = pageActive && showHistory;
  const tools = (
    <div className="chat-tools" role="group" aria-label="对话工具">
      <button type="button" className="chat-tool chat-tool-temporary"
        aria-current={temporaryId ? 'true' : undefined} onClick={() => {
          if (mid) navigate('/personal/me/chat', { replace: true });
          setTemporaryId(current => current ?? randomId());
        }}>
        <Clock size={17} aria-hidden="true" />临时对话
      </button>
      <button ref={historyToggleRef} type="button" className="chat-tool chat-tool-history"
        aria-expanded={historyOpen} aria-controls={historyOpen ? historyId : undefined}
        aria-haspopup={compactHistory ? 'dialog' : undefined} onClick={() => historyOpen ? closeHistory() : setShowHistory(true)}>
        <PanelRight size={17} aria-hidden="true" />对话记录
      </button>
      <button type="button" className="chat-tool chat-tool-new" disabled={!loaded} onClick={() => choose(newDraft())}>
        <Plus size={17} aria-hidden="true" />新建对话
      </button>
    </div>
  );

  return <div className="chat-fullheight chat-workspace" onKeyDown={event => {
    if (event.key === 'Escape' && historyOpen && !deleting && !event.defaultPrevented) {
      event.preventDefault();
      closeHistory();
    }
  }}>
    {pageActive && (actionsSlot ? createPortal(tools, actionsSlot) : tools)}
    <div className="chat-layout" data-history-open={historyOpen}>
      {activeId && (loaded || temporaryId) ?
        <ChatConversation key={activeId} threadId={activeId} title={title} userId={userId} remote={remote}
          draft={Boolean(temporaryId || selected?.draft)} temporary={Boolean(temporaryId)} onSent={recordThread} /> :
        <div className="ui-card flex min-h-52 flex-1 flex-col items-center justify-center gap-3 p-6 text-center text-sm text-slate-600">
          <p role="status">{listError || '正在读取对话…'}</p>
          {listError && <div className="flex flex-wrap justify-center gap-2">
            <button type="button" className="ui-button ui-button-secondary" onClick={() => { setListError(''); setRevision(value => value + 1); }}>重试</button>
            <button type="button" className="ui-button ui-button-secondary" onClick={() => setTemporaryId(randomId())}>临时对话</button>
          </div>}
        </div>}
      {historyOpen && <ChatHistoryDrawer id={historyId} compact={deletion?.compactHistory ?? compactHistory} threads={threads}
        activeId={activeId} loading={!loaded} failed={Boolean(listError)} onClose={closeHistory}
        onSelect={id => choose({ id, draft: false })}
        onDelete={thread => { setDeleteError(''); setDeletion({ thread, compactHistory }); }} />}
    </div>
    {pageActive && deleting && <dialog ref={dialogRef} aria-labelledby="chat-delete-title" className="ui-card m-auto w-[calc(100%-2rem)] max-w-md p-6 backdrop:bg-black/30"
      onCancel={event => { event.preventDefault(); if (!deleteBusy) setDeletion(null); }}>
      <h3 id="chat-delete-title" className="text-base font-semibold text-slate-800">删除这段对话？</h3>
      <p className="mt-3 text-sm leading-relaxed text-slate-600">将移除「{deleting.title || '新对话'}」及由这段对话形成的长期记忆。删除后无法恢复。</p>
      {deleteError && <p role="alert" className="mt-2 text-sm text-red-700">{deleteError}</p>}
      <div className="mt-5 flex justify-end gap-2">
        <button type="button" autoFocus className="ui-button ui-button-secondary" disabled={deleteBusy} onClick={() => setDeletion(null)}>取消</button>
        <button type="button" className="rounded-xl bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700 disabled:opacity-50"
          disabled={deleteBusy} onClick={() => void removeThread()}>{deleteBusy ? '正在删除…' : '确认删除'}</button>
      </div>
    </dialog>}
  </div>;
}

function restoredMessages(runs: ChatRun[]): ChatMessage[] {
  return runs.flatMap(run => {
    const id = Number.parseInt(run.id.slice(0, 12), 16) * 2;
    return [
      { id, role: 'user', text: run.message, at: run.created_at },
      { id: id + 1, role: 'assistant', text: run.reply || (run.status === 'failed' ? run.error : '正在生成回复…'),
        at: run.created_at, runId: run.id, generationStatus: run.status },
    ];
  });
}

function ChatConversation({ threadId, title, userId, remote, draft, temporary, onSent }: {
  threadId: string; title: string; userId: string; remote: boolean; draft: boolean; temporary: boolean;
  onSent: (thread: ChatThread) => void;
}) {
  const pageActive = usePageActive();
  const { data: stewardState } = useSteward();
  const [readHistory] = useState(remote && !draft && !temporary);
  const [recovering, setRecovering] = useState(readHistory);
  const [historyFailed, setHistoryFailed] = useState(false);
  const [historyRevision, setHistoryRevision] = useState(0);
  const controllerRef = useRef<AbortController | null>(null);
  const sending = useRef(false);
  const unconfirmed = useRef<{ id: string; text: string; checkinId?: number } | null>(null);
  const location = useLocation();
  const navigate = useNavigate();

  const [messages, setMessages] = useState<ChatMessage[]>(() => {
    const stored = !temporary && (!remote || threadId === 'legacy') ? readChatHistory(userId, threadId) : [];
    return stored.length ? stored : [welcomeMessage()];
  });
  const care = useCare();
  const messageId=new URLSearchParams(location.search).get('message') || undefined;
  const replyTo=care?.messages.find(m=>m.id===messageId);
  const draftReply = (text:string) => {
    setInput(text);
    composerRef.current?.querySelector('textarea')?.focus();
  };
  const [suggested,setSuggested]=useState<ReturnType<typeof proposal>>();
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [checkinError, setCheckinError] = useState('');
  /** 今日问询由服务端统一分配展示资格，卡片只呈现允许的这一轮。 */
  const [flowCheckin, setFlowCheckin] = useState<{
    item: DailyCheckinItem;
    message: string;
    note?: string;
    err?: string;
  } | null>(null);
  useEffect(() => {
    if (!flowCheckin || busy) return;
    const timer = window.setTimeout(() => setFlowCheckin(null), 120_000);
    return () => window.clearTimeout(timer);
  }, [flowCheckin, busy]);

  /** 手动点击「今日问询」：弹出居中弹窗，并在无可用问询/失败时给出明确说明 */
  const [checkinModal, setCheckinModal] = useState<{
    loading: boolean;
    item?: DailyCheckinItem;
    message?: string;
    note?: string;
    err?: string;
    empty?: boolean;
  } | null>(null);

  const openCheckinModal = async () => {
    setCheckinModal({ loading: true });
    try {
      const r = await api.presentDailyCheckin(userId);
      if (!r.checkin) {
        setCheckinModal({ loading: false, empty: true });
        return;
      }
      setCheckinModal({
        loading: false,
        item: r.checkin,
        message: r.checkin.message,
        note: '每天最多提醒三次，回复后今天不再出现；仅在您允许时用于个人记忆',
      });
    } catch (e) {
      setCheckinModal({
        loading: false,
        err: briefErrorMessage(e, '暂时无法获取今日问询，请检查网络后重试'),
      });
    }
  };

  useEffect(() => {
    if (!checkinModal) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setCheckinModal(null);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [checkinModal]);

  const bottomRef = useRef<HTMLDivElement>(null);

  /* ── 机器人（2026-11-08 第三轮：改为全屏游走） ──────────────────────────
     panelRef  —— 本页整块对话面板。机器人挂在整个页面内容区（宿主框由面板的
                  实时 rect 反推），位置全部相对面板推算（见 RoamingBot 文件头）。
     composerRef —— 输入行，用户一输入它就贴到这一行的外侧探身看
     peeking   —— 是否处于"探身看"姿态：输入框聚焦或有内容时为真
     为什么用"聚焦 或 有内容"而不是只看聚焦：用户按 Esc 或点到别处但字还没发，
     机器人立刻站回去会显得很跳；有内容就继续看着，直到输入被清空/发出。 */
  const panelRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLDivElement>(null);
  const [inputFocused, setInputFocused] = useState(false);
  const peeking = inputFocused || input.trim().length > 0;

  /** 渲染序列：给消息插时间分隔线（跨天 / 长间隔 / 首条） */
  const rows = useMemo(() => withTimeDividers(messages), [messages]);

  useEffect(() => {
    if (!remote && !temporary && messages.some(message => message.role === 'user')) {
      saveChatHistory(userId, messages, threadId);
    }
  }, [userId, messages, remote, temporary, threadId]);

  useEffect(() => {
    const controller = new AbortController();
    controllerRef.current = controller;
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!readHistory) return;
    const controller = new AbortController();
    let timeout: ReturnType<typeof setTimeout>;
    const recover = async () => {
      try {
        const runs = await stewardApi.history(threadId, controller.signal);
        if (controller.signal.aborted) return;
        if (runs.length) setMessages(restoredMessages(runs));
        setHistoryFailed(false);
        const unfinished = runs.some(run => run.status === 'queued' || run.status === 'running');
        setRecovering(unfinished);
        if (unfinished) timeout = setTimeout(() => void recover(), 1000);
      } catch {
        if (controller.signal.aborted) return;
        setRecovering(false);
        setHistoryFailed(true);
      }
    };
    void recover();
    return () => { controller.abort(); clearTimeout(timeout); };
  }, [readHistory, threadId, historyRevision]);

  /** 正在回复的每日问询：用户点"回复"或从弹窗跳来后置位，下一条发出的消息即作为它的答复 */
  const [answering, setAnswering] = useState<DailyCheckinItem | null>(null);
  const privacySources=JSON.stringify(stewardState?.settings);
  useEffect(() => {
    const id=flowCheckin?.item?.id ?? answering?.id;
    if (!pageActive || !id || id < 1) return;
    let alive=true;
    void api.getPendingCheckins(userId).then(result => {
      if (alive && !(result.pending ?? []).some(item => item.id === id)) {
        setFlowCheckin(null); setAnswering(null);
      }
    }).catch(() => {});
    return () => { alive=false; };
  },[pageActive,userId,flowCheckin?.item?.id,answering?.id,stewardState?.evidence_count,privacySources]);

  /* 从「每日问询」弹窗点「现在就聊聊」跳过来时，路由 state 里带着那条问询。
     两处都要用到它的 id：
       · 待回复列表拉回来时把这条排除掉（用户已在回复了，横幅不该重复挂着）；
       · 自动进入回答态。
     用 ref 存住"初始那一条"、用另一个 ref 记"是否已消费"——若把 item 本身清掉，
     异步返回的列表就没法再做排除，会出现"已进入回答态但横幅还在"。 */
  const incomingRef = useRef<DailyCheckinItem | null>(
    (location.state as { answerCheckin?: DailyCheckinItem } | null)?.answerCheckin ?? null,
  );
  const incomingConsumedRef = useRef(false);

  useEffect(() => {
    if (pageActive) bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, busy, pageActive]);

  /** 开始回复某条每日问询：把它作为助手消息补进对话，并标记为当前待答复对象 */
  const startAnswer = (item: DailyCheckinItem) => {
    setAnswering(item);
    setMessages((prev) => [
      ...prev,
      {
        id: Date.now(),
        role: 'assistant',
        text: `${item.message}\n（每日问询 · ${item.checkin_date}）`,
        at: new Date().toISOString(),
      },
    ]);
  };

  /* 兼容从别处跳转过来时带的问询（老路径）：自动进入回答态，只消费一次。
     正常情况下弹窗就在本页内，点「回复」直接调 startAnswer，不走这条路径。 */
  useEffect(() => {
    const incoming = incomingRef.current;
    if (!incoming || incomingConsumedRef.current) return;
    incomingConsumedRef.current = true;
    startAnswer(incoming);
    navigate(location.pathname, { replace: true, state: null });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** 取消手动回复；下一轮仍由服务端提醒预算决定。 */
  const cancelAnswer = () => {
    setAnswering(null);
  };

  /**
   * 「不想回复」某条问询（页内横幅用）：乐观地把横幅撤掉，再让服务端置 declined。
   * 失败不重挂横幅 —— 用户的意图已经表达清楚，不该因为网络问题再追着问一次。
   */
  const declineCheckin = (item: DailyCheckinItem) => {
    void api.declineCheckin(item.id, userId).catch(() => {
      /* 静默：拒绝是"减负"操作，失败不打扰用户 */
    });
  };

  /* ── 对话流卡片上的三个动作（与原来的弹窗一一对应） ─────────────────── */

  const replyFlowCheckin = () => {
    const target = flowCheckin?.item;
    setFlowCheckin(null);
    if (target) startAnswer(target);
  };

  /** 收起本次提醒，下一次需满足服务端的间隔和次数限制。 */
  const laterFlowCheckin = () => {
    setFlowCheckin(null);
  };

  /** 不想回复：服务端置 declined，本机标记今天不再打扰 */
  const declineFlowCheckin = () => {
    const target = flowCheckin?.item;
    if (target) declineCheckin(target);
    markCheckinDeclined(userId);
    setFlowCheckin(null);
  };

  const send = async (suggestion?: string, checkin?: DailyCheckinItem) => {
    const text = (suggestion ?? input).trim();
    const signal = controllerRef.current?.signal;
    if (!text || !signal || signal.aborted || sending.current || recovering || historyFailed ||
        userId !== getCurrentSession()?.username) return;
    sending.current = true;
    if (!suggestion) setInput('');
    setError('');
    setCheckinError('');
    setBusy(true);

    /* 一条消息一个时间戳：用户消息与它的回复同刻创建，共用同一个 at，
       这样"你问 → 我答"会被划在同一段时间节点里，而不是被分隔线切开。 */
    const at = new Date().toISOString();
    const userMsg: ChatMessage = { id: Date.now() * 2, role: 'user', text, at };
    /* 历史取"当前列表"的最近 6 轮（此时还没把本轮 user 消息放进去），
       供后端 LLM 保持上下文；离线兜底消息不进历史，避免污染语境。 */
    const history: ChatTurn[] = messages
      .filter((m) => !m.offline)
      .slice(-6)
      .map((m) => ({ role: m.role, text: m.text }));

    const target = temporary ? null : checkin ?? answering;
    const durable = remote && !temporary;
    const checkinId = target && target.id > 0 ? target.id : undefined;
    const outstanding = unconfirmed.current;
    const requestId = outstanding?.text === text && outstanding.checkinId === checkinId ? outstanding.id : randomId();
    if (durable) unconfirmed.current = { id: requestId, text, checkinId };
    const replyId = userMsg.id + 1;
    setMessages((prev) => [
      ...prev,
      userMsg,
      { id: replyId, role: 'assistant', text: '', at },
    ]);

    if (remote) void stewardApi.safety(text).then(result => {
      if (!signal.aborted) setMessages(prev => prev.map(m => m.id === replyId ? { ...m, crisisHits: result.crisis_hits } : m));
    }).catch(() => {});

    const updateReply = (patch: Partial<ChatMessage>) =>
      setMessages(previous => previous.map(message => message.id === replyId ? { ...message, ...patch } : message));
    const saved = () => {
      if (!temporary) onSent(updatedThread(threadId, text, at));
      if (durable && care) {
        setSuggested(proposal(text));
        if (replyTo) {
          void reloadCare();
          navigate('/personal/me/chat',{replace:true});
        }
      }
      if (target) {
        markCheckinReplied(userId);
        setAnswering(null);
        setFlowCheckin(null);
      }
    };
    let reply = '';
    let accepted = false;
    try {
      if (durable && draft) await stewardApi.createThread(threadId, signal);
      if (!durable && target && target.id > 0) await api.replyCheckin(target.id, userId, text);
      if (signal.aborted) return;
      if (!durable) saved();
      const stream = durable
        ? streamSteward(threadId, requestId, text, threadId === 'legacy' ? history : [], checkinId, signal, undefined, replyTo?.id)
        : api.streamChatCompanion(userId, text, history, signal, temporary, threadId);
      for await (const chunk of stream) {
        if (signal.aborted) return;
        if ('run_id' in chunk && typeof chunk.run_id === 'string') {
          accepted = true;
          unconfirmed.current = null;
          updateReply({ runId: chunk.run_id, generationStatus: 'running' });
          saved();
        }
        if (chunk.error) throw new Error(chunk.error);
        if ('replace' in chunk && typeof chunk.replace === 'string') {
          reply = chunk.replace;
          updateReply({ text: reply.trimStart() });
        }
        if (!chunk.delta) continue;
        reply += chunk.delta;
        updateReply({ text: reply.trimStart(), ...('offline' in chunk && chunk.offline ? { offline: true } : {}) });
      }
      if (signal.aborted) return;
      if (!reply.trim()) throw new Error('回复为空');
      updateReply({ generationStatus: 'done' });
    } catch {
      if (signal.aborted) return;
      if (durable && accepted) {
        updateReply({ text: reply || '回复暂未生成，可以重试。', generationStatus: 'failed' });
        setError('回复暂未完成，请重试或切换对话后查看进度。');
      } else if (durable || target) {
        setMessages(previous => previous.filter(message => message.id !== userMsg.id && message.id !== replyId));
        if (!suggestion) setInput(text);
        if (target) setCheckinError('问询回复暂未确认，请检查连接后重试。');
        else setError('消息暂未确认。请检查连接后重试，或开始临时对话。');
      } else {
        const fallback = FALLBACK_REPLIES[Math.floor(Math.random() * FALLBACK_REPLIES.length)];
        updateReply({ text: fallback, offline: true, generationStatus: 'done' });
      }
    } finally {
      sending.current = false;
      if (!signal.aborted) setBusy(false);
    }
  };

  const retryReply = async (message: ChatMessage) => {
    const signal = controllerRef.current?.signal;
    if (!message.runId || !signal || signal.aborted || sending.current) return;
    sending.current = true;
    setBusy(true); setError('');
    try {
      await stewardApi.retry(message.runId);
      while (!signal.aborted) {
        const run = await stewardApi.run(message.runId, signal);
        setMessages(prev => prev.map(m => m.id === message.id ? { ...m,text:run.reply || '正在重新生成…',generationStatus:run.status } : m));
        if (run.status === 'failed') throw new Error(run.error);
        if (run.status === 'done') break;
        await new Promise(resolve => setTimeout(resolve,250));
      }
    } catch {
      if (!signal.aborted) setError('本条回复暂未生成成功，进度已保留，可稍后重试。');
    } finally {
      sending.current = false;
      if (!signal.aborted) setBusy(false);
    }
  };

  return (
    <div ref={panelRef} className="relative mx-auto flex min-h-0 min-w-0 w-full max-w-4xl flex-1 flex-col">
      <header className="ui-card flex shrink-0 flex-wrap items-center justify-between gap-3 px-4 py-3.5">
        <div className="min-w-0">
          <h2 className="flex min-w-0 items-center gap-2.5 text-base font-semibold text-slate-800">
            <LuminaOrb size={24} state={busy ? 'thinking' : inputFocused ? 'listening' : 'idle'} className="shrink-0" />
            <span className="truncate">{title}</span>
          </h2>
          <p className="mt-1 text-xs leading-5 text-slate-500">
            {temporary ? '消息只保留在本页，离开后自动清除。' : !remote ? '对话保存在此浏览器。' :
              stewardState?.settings.chat && stewardState.settings.enabled ? '聊天已获准用于个人记忆。' : '可在心理档案中管理聊天记忆。'}
          </p>
        </div>
        {!temporary && <div className="flex flex-wrap items-center gap-2">
          {remote && !care?.preferences.version && (
            <DailyCheckinButton loading={Boolean(checkinModal?.loading)} onClick={() => void openCheckinModal()} />
          )}
          {getCurrentSession()?.role === 'user' ?
            <button type="button" className="rounded-lg bg-primary-50 px-3 py-2 text-sm text-primary-700 hover:bg-primary-100"
              onClick={() => navigate('/personal/me/kg')}>我的心理档案</button> : <RunInferenceButton userId={userId} />}
        </div>}
      </header>

      {(recovering || historyFailed) && <div className="mt-3 flex flex-wrap items-center gap-2 text-sm text-slate-500" role="status">
        {historyFailed ? <>暂时无法读取这段对话。
          <button type="button" className="font-medium text-primary-700 hover:underline"
            onClick={() => { setHistoryFailed(false); setRecovering(true); setHistoryRevision(value => value + 1); }}>重试</button>
        </> : '正在同步这段对话…'}
      </div>}
      {error && (
        <div className="mt-3 flex items-center gap-2 text-sm text-slate-600 bg-slate-50 border border-slate-200 rounded-lg px-3 py-2">
          <AlertTriangle className="w-4 h-4 shrink-0 text-warning-500" />
          <span>{error}</span>
        </div>
      )}
      {checkinError && <p role="alert" className="mt-3 text-sm text-amber-700">{checkinError}</p>}

      {answering && (
        <div className="mt-3 flex items-center gap-2 text-sm text-primary-700 bg-primary-50 border border-primary-100 rounded-lg px-3 py-2">
          <BellRing className="w-4 h-4 shrink-0" />
          <span className="flex-1">正在回复这条问询（{answering.checkin_date}）：发送后保存为答复，仅在您允许时用于个人记忆。</span>
          <button onClick={cancelAnswer} className="text-primary-600 hover:text-primary-800 text-xs cursor-pointer">
            取消
          </button>
        </div>
      )}

      <div className="chat-transcript -ml-3 mt-4 min-h-0 flex-1 space-y-4 overflow-y-auto pl-3 pr-1 app-scrollbar">
        {rows.map(({ message: m, divider, title }) => (
          <div key={m.id}>
            {/* 时间节点：跨天 / 间隔较久 / 首条时插一条居中分隔线。
                「没有时间信息的旧消息」不显示 —— 不猜时间（见 chatTime.ts） */}
            {divider && (
              <div className="flex items-center gap-3 py-1">
                <span className="h-px flex-1 bg-slate-200" />
                <span className="chat-time-pill shrink-0 rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] text-slate-500">
                  {divider}
                </span>
                <span className="h-px flex-1 bg-slate-200" />
              </div>
            )}
            <div className={`flex items-end gap-2.5 ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}>
              {m.role === 'assistant' && (
                <LuminaOrb
                  size={26}
                  state={!m.text ? 'thinking' : 'idle'}
                  className="mb-auto mt-2.5 shrink-0"
                />
              )}
              <div
                /* title：鼠标悬停看这条消息的完整时间（精确到分）。分隔线只给
                   "大致在什么时候"，具体时刻放这里，不占版面。 */
                title={title ?? undefined}
                className={`min-w-0 max-w-[80%] rounded-2xl px-4 py-3 text-sm leading-relaxed ${
                  m.role === 'user'
                    ? 'chat-bubble-user border bg-primary-500 text-white rounded-br-sm'
                    : 'chat-bubble-ai border text-slate-700 rounded-bl-sm'
                }`}
              >
                {/* 流式占位：回复气泡还没拿到第一个字时，就地显示思考动画；
                    有内容后同一气泡直接显示文本，不再有第二个"正在思考中" */}
                {m.text ? (
                  <p className="whitespace-pre-wrap break-words">{m.text}</p>
                ) : (
                  <span className="inline-flex items-center gap-2.5 text-[13px] text-slate-500">
                    正在思考中
                    <span className="lumina-thinking" aria-hidden="true">
                      <i />
                      <i />
                      <i />
                    </span>
                  </span>
                )}
                {m.runId && m.generationStatus === 'failed' && <button className="mt-2 block text-xs text-primary-600" disabled={busy || recovering || historyFailed} onClick={() => void retryReply(m)}>重新生成此回复</button>}
                {m.offline && (
                  <span className="mt-2 inline-block rounded-full bg-warning-50 px-2 py-0.5 text-[11px] text-warning-600">
                    离线模式
                  </span>
                )}
                {m.replyMock && !m.offline && (
                  <span className="mt-2 inline-block rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-500">
                    本机文案 · 未走大模型
                  </span>
                )}
                {((m.crisisHits?.length ?? 0) > 0 || (m.extract?.crisis_hits?.length ?? 0) > 0) && (
                  /* 安全提示放在抽取结果之前：它是这条消息里优先级最高的信息，
                     不该排在"已抽取 N 条"下面。后端在原文上直检得到（不经语义归一），
                     所以不会因为抽取器把"活着没意思"归成"无意义感"而漏掉。 */
                  <div className="mt-2 rounded-lg border border-red-200 bg-red-50 px-3 py-2">
                    <p className="text-xs font-medium text-red-700">
                      您刚才的话让我很在意，谢谢您愿意说出来
                    </p>
                    <p className="mt-1 text-xs leading-5 text-red-700/90 break-words">
                      如果此刻很难受，请立即联系您信任的人，或拨打全国心理援助热线
                      <span className="font-medium"> 12356</span>（24 小时）；学校心理咨询中心也可以随时去找。
                      您不需要一个人扛着。
                    </p>
                  </div>
                )}
                {m.extract && m.extract.triples.length > 0 && (
                  <div className="mt-2 pt-2 border-t border-slate-100 space-y-1">
                    <p className="text-xs font-medium text-slate-400">
                      已抽取 {m.extract.triples.length} 条并存入本机记录：
                    </p>
                    {m.extract.triples.slice(0, 4).map((t, i) => (
                      <p key={i} className="text-xs text-primary-600 font-mono">
                        ({t.relation}) {t.object}
                        {t.category ? ` · ${t.category}` : ''}
                      </p>
                    ))}
                    <p className="text-xs text-slate-400">
                      {m.extract.neo4j_connected
                        ? '已同时写入服务端知识图谱。'
                        : '服务端知识图谱未连接，本次只存在本机（刷新或重开浏览器仍在）。'}
                      {m.extract.mock ? ' 抽取走演示引擎（内置关键词），非大模型输出。' : ''}
                    </p>
                  </div>
                )}
              </div>
            </div>
          </div>
        ))}

        {remote && !temporary && care && <>
          <CareCard chat id={messageId} onDraft={!input && !busy ? draftReply : undefined}/>
          {suggested && <Schedule key={suggested.title} thread={stewardState?.settings.chat ? threadId : undefined} title={suggested.title} when={suggested.when}
            label="确认这次提醒的时间"/>}
        </>}
        {/* 今日关怀问询：作为对话流里的一条 assistant 卡片，不再用居中弹窗。
            三个动作与原来的弹窗一致：回复（原地进入回答态）/ 稍后回复 / 不想回复。 */}
        {flowCheckin && (
          <div className="flex items-end justify-start gap-2.5">
            <LuminaOrb size={26} state="idle" className="mb-auto mt-2.5 shrink-0" />
            <div className="ai-surface min-w-0 w-full max-w-[80%] rounded-2xl rounded-bl-sm border px-4 py-3 text-sm leading-relaxed text-slate-700">
              <p className="flex items-center gap-1.5 text-xs font-medium text-primary-600">
                <MessageCircleHeart className="h-3.5 w-3.5" /> 今日关怀问询
                <span className="font-normal text-slate-400">· {flowCheckin.item.checkin_date}</span>
              </p>
              <p className="mt-2 whitespace-pre-wrap break-words">{flowCheckin.message}</p>
              {flowCheckin.note && (
                <p className="mt-2 text-[11px] leading-5 text-slate-400">{flowCheckin.note}</p>
              )}
              {flowCheckin.err && (
                <p className="mt-1 text-[11px] leading-5 text-slate-400">
                  服务端问询暂时取不到（{flowCheckin.err}），已改用本机问询。
                </p>
              )}
              <p className="mt-3 text-xs text-slate-400">
                点一下填入，发送前可以修改
              </p>
              <div className="mt-2 flex flex-wrap gap-2">
                {(!input ? flowCheckin.item.suggested_replies ?? [] : []).slice(0,2).map((reply) => (
                  <button key={reply} disabled={busy} onClick={() => { replyFlowCheckin(); draftReply(reply); }}
                    className="cursor-pointer rounded-xl border border-primary-200 bg-primary-50 px-3 py-2 text-left text-sm text-primary-700 hover:bg-primary-100 disabled:opacity-50">
                    {reply}
                  </button>
                ))}
              </div>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <button onClick={replyFlowCheckin} className="px-2 py-1.5 text-xs font-medium text-primary-600">自己回复</button>
                <button
                  onClick={laterFlowCheckin}
                  className="cursor-pointer rounded-lg border border-slate-200 px-3 py-1.5 text-xs text-slate-600 transition-colors hover:bg-slate-50"
                >
                  稍后回复
                </button>
                <button
                  onClick={declineFlowCheckin}
                  className="cursor-pointer rounded-lg px-2.5 py-1.5 text-xs text-slate-400 transition-colors hover:bg-slate-50 hover:text-slate-600"
                >
                  不想回复
                </button>
              </div>
            </div>
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      <div ref={composerRef} className="mt-4 flex gap-2 shrink-0 pt-1">
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onFocus={() => setInputFocused(true)}
          onBlur={() => setInputFocused(false)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              send();
            }
          }}
          aria-label="输入消息"
          maxLength={4000}
          placeholder={replyTo?'回复这条关怀…':'聊聊您此刻的感受…'}
          rows={2}
          className="chat-composer-input min-w-0 flex-1 resize-none rounded-2xl border border-slate-200 bg-white px-4 py-3 text-sm text-slate-800 placeholder:text-slate-400 focus:outline-none"
        />
        <button
          type="button"
          onClick={() => void send()}
          disabled={busy || recovering || historyFailed || !input.trim()}
          className="self-end inline-flex items-center gap-2 px-5 py-3 rounded-xl bg-primary-500 text-white text-sm font-medium hover:bg-primary-600 disabled:opacity-50 cursor-pointer"
        >
          {busy ? <RefreshCw className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
          发送
        </button>
      </div>

      {/* 会走动的机器人：在整个页面内容区里游走，会从对话面板**下层**走过
          （图层压在面板之下，z-index:-1 —— 面板不透明的部分自然盖住它，
          气泡之间的透明空隙里能看到它在走）。用户一输入，它就走到输入框
          那一行的外侧探身往里看。
          这里没有"绕开面板"的逻辑：用户明确要求"直接在对话框下层走过即可"，
          所以它走的是直线，从背后穿过 —— 读起来是"从下面经过"，不是闪现。 */}
      {pageActive && <RoamingBot
        panelRef={panelRef}
        composerRef={composerRef}
        peeking={peeking}
        busy={busy}
      />}

      {/* 每日最多三轮提醒；卡片可见或正在手动回复时暂停领取下一轮。 */}
      {remote && !temporary && !care?.preferences.version && <DailyCheckinDialog
        active={recovering || Boolean(flowCheckin) || Boolean(answering)}
        onEnsure={(item) => {
          if (item.status !== 'pending') return;
          setFlowCheckin({
            item,
            message: item.message,
            note: '每天最多提醒三次，回复后今天不再出现；仅在您允许时用于个人记忆',
          });
        }}
      />}

      {/* 手动点击「今日问询」弹出的居中对话框 */}
      {checkinModal && createPortal(
        <div
          className="fixed inset-0 z-[100] flex items-center justify-center bg-black/30 p-4"
          onClick={() => setCheckinModal(null)}
        >
          <section
            role="dialog"
            aria-modal="true"
            aria-label="今日问询弹窗"
            className="ui-card max-h-[85vh] w-full max-w-lg overflow-y-auto p-6"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-center justify-between gap-3">
              <h3 className="flex items-center gap-2 text-lg font-semibold text-slate-800">
                <MessageCircleHeart className="h-5 w-5 text-primary-600" />
                今日问询
              </h3>
              <button
                type="button"
                aria-label="关闭今日问询"
                onClick={() => setCheckinModal(null)}
                className="grid h-8 w-8 place-items-center rounded-full text-slate-400 hover:bg-slate-100 hover:text-slate-600 cursor-pointer"
              >
                <X size={18} />
              </button>
            </div>

            {checkinModal.loading && (
              <p className="py-8 text-center text-sm text-slate-500" role="status">正在获取今日问询…</p>
            )}

            {!checkinModal.loading && checkinModal.err && (
              <div className="mt-4 space-y-4">
                <p className="rounded-xl bg-amber-50 px-4 py-3 text-sm text-amber-800">{checkinModal.err}</p>
                <div className="flex justify-end gap-3">
                  <button type="button" onClick={() => setCheckinModal(null)} className="cursor-pointer rounded-lg border border-slate-200 px-4 py-2 text-sm text-slate-600 hover:bg-slate-50">关闭</button>
                  <button type="button" onClick={() => void openCheckinModal()} className="cursor-pointer rounded-lg bg-primary-500 px-4 py-2 text-sm font-medium text-white hover:bg-primary-600">重试</button>
                </div>
              </div>
            )}

            {!checkinModal.loading && checkinModal.empty && !checkinModal.err && (
              <div className="mt-4 space-y-4">
                <p className="text-[15px] font-medium text-slate-700">今天暂时没有新的问询啦</p>
                <p className="text-sm leading-6 text-slate-500">
                  可能今天已经回复过问询、达到了每天最多三次的提醒上限，或当前还没到提醒时间。你可以直接在下方对话框和我聊聊此刻的感受。
                </p>
                <div className="flex justify-end">
                  <button
                    type="button"
                    onClick={() => {
                      setCheckinModal(null);
                      composerRef.current?.querySelector('textarea')?.focus();
                    }}
                    className="ui-button ui-button-primary cursor-pointer"
                  >
                    去聊聊
                  </button>
                </div>
              </div>
            )}

            {!checkinModal.loading && checkinModal.item && (
              <div className="mt-4">
                <p className="flex items-center gap-1.5 text-xs font-medium text-primary-600">
                  今日关怀问询
                  <span className="font-normal text-slate-400">· {checkinModal.item.checkin_date}</span>
                </p>
                <p className="mt-2 whitespace-pre-wrap text-sm leading-7 text-slate-700">{checkinModal.message}</p>
                {checkinModal.note && <p className="mt-2 text-xs leading-5 text-slate-400">{checkinModal.note}</p>}

                {(!input ? checkinModal.item.suggested_replies ?? [] : []).length > 0 && (
                  <div className="mt-4 flex flex-wrap gap-2">
                    {(!input ? checkinModal.item.suggested_replies ?? [] : []).slice(0, 2).map((reply) => (
                      <button
                        key={reply}
                        type="button"
                        disabled={busy}
                        onClick={() => {
                          const target = checkinModal.item;
                          setCheckinModal(null);
                          if (target) startAnswer(target);
                          draftReply(reply);
                        }}
                        className="cursor-pointer rounded-xl border border-primary-200 bg-primary-50 px-3 py-2 text-left text-sm text-primary-700 hover:bg-primary-100 disabled:opacity-50"
                      >
                        {reply}
                      </button>
                    ))}
                  </div>
                )}

                <div className="mt-6 flex flex-wrap items-center justify-end gap-3 border-t border-slate-100 pt-4">
                  <button
                    type="button"
                    onClick={() => {
                      const target = checkinModal.item;
                      setCheckinModal(null);
                      if (target) declineCheckin(target);
                      markCheckinDeclined(userId);
                    }}
                    className="cursor-pointer rounded-lg px-2.5 py-2 text-xs text-slate-400 hover:bg-slate-50 hover:text-slate-600"
                  >
                    不想回复
                  </button>
                  <button
                    type="button"
                    onClick={() => setCheckinModal(null)}
                    className="cursor-pointer rounded-lg border border-slate-200 px-3 py-2 text-xs text-slate-600 hover:bg-slate-50"
                  >
                    稍后回复
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      const target = checkinModal.item;
                      setCheckinModal(null);
                      if (target) startAnswer(target);
                    }}
                    className="ui-button ui-button-primary cursor-pointer"
                  >
                    自己回复
                  </button>
                </div>
              </div>
            )}
          </section>
        </div>,
        document.body,
      )}

    </div>
  );
}

function DailyCheckinButton({ loading, onClick }: { loading: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={loading}
      className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-primary-50 text-primary-600 text-sm font-medium hover:bg-primary-100 disabled:opacity-50 whitespace-nowrap cursor-pointer"
    >
      <MessageCircleHeart className={`w-4 h-4 shrink-0 ${loading ? 'animate-pulse' : ''}`} /> 今日问询
    </button>
  );
}

function RunInferenceButton({ userId }: { userId: string }) {
  const [open, setOpen] = useState(false);
  const [result, setResult] = useState<InferenceRunResult | null>(null);
  /** 报告来源：服务端（含演示 mock）/ 本机组装 */
  const [source, setSource] = useState<'server' | 'local'>('server');
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState('');

  const run = async () => {
    setLoading(true);
    setErr('');
    try {
      const r = await api.runInference(userId);
      setResult(r);
      setSource('server');
    } catch (e) {
      /* 服务端推理拿不到就用地本机数据组装一份（结构相同），并在标题上标注来源 */
      setErr(briefErrorMessage(e, '未连接到服务端'));
      const signals = await collectLocalSignals(userId);
      setResult(buildLocalReport(userId, signals) as unknown as InferenceRunResult);
      setSource('local');
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <button
        onClick={() => setOpen(true)}
        className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-primary-50 text-primary-600 text-sm font-medium hover:bg-primary-100 whitespace-nowrap cursor-pointer"
      >
        <RefreshCw className="w-4 h-4 shrink-0" /> 生成心理状况报告
      </button>

      {open && (
        <div className="fixed inset-0 bg-black/30 flex items-center justify-center z-50 p-4" onClick={() => setOpen(false)}>
          <div
            className="ui-card max-w-2xl w-full max-h-[85vh] overflow-y-auto p-6 shadow-[0_24px_70px_-36px_rgba(16,24,40,0.45)]"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-lg font-semibold text-slate-800">
                心理状况推理报告
                {result && (
                  <span className="ml-2 align-middle rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-normal text-slate-500">
                    {source === 'local'
                      ? '本机组装'
                      : result.report.mock
                        ? '演示模式 · 模板生成'
                        : '服务端推理'}
                  </span>
                )}
              </h3>
              <button onClick={() => setOpen(false)} className="text-slate-400 hover:text-slate-600 cursor-pointer">✕</button>
            </div>

            {!result && !loading && (
              <div className="text-center py-8">
                <p className="text-sm text-slate-500 mb-4">
                  将基于个人知识图谱和领域知识图谱整理参考线索与建议；正式筛查结论以量表及后端评估为准。
                </p>
                {err && <p className="text-sm text-slate-500 mb-3">服务端推理不可用（{err}），会用本机记录组装一份报告。</p>}
                <button
                  onClick={run}
                  className="px-6 py-2.5 rounded-xl bg-primary-500 text-white text-sm font-medium hover:bg-primary-600 cursor-pointer"
                >
                  开始推理
                </button>
              </div>
            )}

            {loading && <p className="text-center text-sm text-slate-500 py-8">推理中，请稍候…</p>}

            {result && (
              <div className="space-y-4">
                <div className="flex items-center gap-3">
                  <span
                    className={`px-3 py-1.5 rounded-lg text-sm font-bold ${
                      result.report.reference_only || result.report.risk_level === 'unknown' || source === 'local'
                        ? 'bg-slate-100 text-slate-700'
                        : result.report.risk_level === 'red'
                        ? 'bg-danger-50 text-danger-600'
                        : result.report.risk_level === 'orange'
                        ? 'bg-orange-50 text-orange-600'
                        : result.report.risk_level === 'yellow'
                        ? 'bg-warning-50 text-warning-600'
                        : 'bg-success-50 text-success-600'
                    }`}
                  >
                    {source === 'local' ? '本机记录参考，待标准筛查' : result.report.risk_level === 'unknown' || result.report.reference_only ? '图谱参考，待标准筛查' : result.report.risk_label}
                  </span>
                  <span className="text-sm text-slate-500">参考线索不直接决定本人风险</span>
                  {result.report.alert_created && (
                    <span className="text-xs text-orange-600 flex items-center gap-1">
                      <AlertTriangle className="w-3.5 h-3.5" /> 已生成预警
                    </span>
                  )}
                  {source === 'local' && (
                    <span className="text-xs text-slate-500">数据来自本机记录，未经过服务端推理</span>
                  )}
                </div>

                {result.report.crisis && (
                  /* 安全提示置于报告最顶部：它是整份报告里最需要被立刻看到的信息。
                     两种情形措辞必须区分（后端 crisis_verified 给出）——
                     本人近期直接表达过 → 给即时求助指引；
                     仅图谱历史线索 → 提示待核实，不渲染成当前已确认危机。 */
                  <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3">
                    {result.report.crisis_verified ? (
                      <>
                        <p className="text-sm font-medium text-red-700 break-words">
                          检测到近期表达过的安全线索，请优先照顾自己
                        </p>
                        <p className="mt-1 text-xs leading-5 text-red-700/90 break-words">
                          建议立即联系信任的人、学校心理咨询中心，或拨打全国心理援助热线
                          <span className="font-medium"> 12356</span>（24 小时）。
                          本报告仅供参考，不替代专业评估。
                        </p>
                      </>
                    ) : (
                      <>
                        <p className="text-sm font-medium text-red-700 break-words">
                          图谱中留有历史安全线索，需核实
                        </p>
                        <p className="mt-1 text-xs leading-5 text-red-700/90 break-words">
                          这是以往记录中的内容，不代表当前状态。如您近期确有类似感受，
                          请联系学校心理咨询中心或拨打 12356。
                        </p>
                      </>
                    )}
                  </div>
                )}

                {result.report.summary && (
                  <div className="bg-slate-50 rounded-xl p-4 text-sm text-slate-700 leading-relaxed whitespace-pre-wrap break-words">
                    {result.report.summary}
                  </div>
                )}

                {result.report.factors.length > 0 && (
                  <div>
                    <p className="text-sm font-semibold text-slate-700 mb-2">待核实的参考因素</p>
                    <ul className="space-y-1">
                      {result.report.factors.map((f, i) => (
                        <li key={i} className="text-sm text-slate-600 flex gap-2">
                          <span className="text-primary-500">•</span> {f}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {result.content_feed.length > 0 && (
                  <div>
                    <p className="text-sm font-semibold text-slate-700 mb-2">为您推荐的缓解内容</p>
                    <div className="space-y-2">
                      {result.content_feed.map((f, i) => (
                        <div key={i} className="ui-card p-3">
                          <p className="text-sm font-medium text-slate-800">{f.name}</p>
                          {/* 与「个性化推送」同一份数据，同样可能带无空格的长搜索链接，
                              故一并加 break-words（详见 FeedPage 中的说明） */}
                          {f.suggestion && (
                            <p className="text-sm text-slate-600 mt-1 whitespace-pre-wrap break-words">{f.suggestion}</p>
                          )}
                          <p className="text-xs text-primary-600 mt-1 break-words">{f.reason}</p>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                <p className="text-xs text-slate-400 border-t border-slate-100 pt-3">{result.report.disclaimer}</p>
              </div>
            )}
          </div>
        </div>
      )}
    </>
  );
}

// Offline conversations are saved per thread. The legacy key is still read for
// existing histories and for consented migration into the personal backend.
import type { ExtractResult } from './api';
import type { ChatThread } from './steward';

/** 与 ChatPage 的 ChatMessage 同结构；单独定义一份，避免服务层反向依赖页面组件 */
export interface StoredChatMessage {
  id: number;
  role: 'user' | 'assistant';
  text: string;
  /**
   * 这条消息产生的时间（ISO 字符串）。用于对话里的时间节点。
   *
   * 为什么用 ISO 而不是时间戳：与本项目其它持久化（LocalTriple.at、
   * LocalKgStore.updatedAt）保持同一格式，读日志时人眼也能直接看懂。
   * 老记录（本次改动之前写的）没有这个字段 —— 此时**不猜时间**，
   * 界面上就不显示时间分隔，而不是拿"打开页面的时刻"冒充历史时间。
   */
  at?: string;
  extract?: ExtractResult;
  /** 这条回应是本机规则给的（后端不可达），界面上标注「离线模式」 */
  offline?: boolean;
  /** 对话服务端处于演示模式（未配 LLM 或 Mock），回复来自本机文案 */
  replyMock?: boolean;
  runId?: string;
  generationStatus?: string;
  crisisHits?: string[];
}

export interface ChatHistoryStore {
  messages: StoredChatMessage[];
  updatedAt: string;
}

const KEY_PREFIX = 'psych_chat:v1:';

/** 只保留最近的消息条数：localStorage 有配额，长聊不该无限堆积 */
const MAX_MESSAGES = 300;

export function chatHistoryKey(username: string, threadId = 'legacy'): string {
  const owner = username || 'demo_user';
  return threadId === 'legacy' ? `${KEY_PREFIX}${owner}` : `psych_chat:v2:${owner}:${threadId}`;
}

/**
 * 读取本机聊天记录。
 * 读不到（首次 / 隐私模式 / 数据损坏）一律返回空数组，由调用方决定是否放欢迎语，
 * 不在这里造任何默认消息。
 */
export function readChatHistory(username: string, threadId = 'legacy'): StoredChatMessage[] {
  try {
    const raw = localStorage.getItem(chatHistoryKey(username, threadId));
    if (!raw) return [];
    const parsed = JSON.parse(raw) as ChatHistoryStore;
    const list = Array.isArray(parsed?.messages) ? parsed.messages : [];
    return list.filter(
      (m): m is StoredChatMessage =>
        Boolean(m) &&
        (m.role === 'user' || m.role === 'assistant') &&
        typeof m.id === 'number' &&
        typeof m.text === 'string',
    );
  } catch {
    /* 隐私模式或数据损坏：当作"本机还没有聊天记录"，不阻断页面 */
    return [];
  }
}

/**
 * 覆盖写入本机聊天记录。
 *
 * 写入前两道过滤，都是为了避免把"半成品"存进去：
 *   1. 丢掉 text 为空的消息 —— 流式回复的占位气泡在拿到第一个字之前 text 是 ''，
 *      用户中途离开页面时不该把空泡泡留在历史里；
 *   2. 只留最近 MAX_MESSAGES 条 —— 超长会话按最旧的丢弃。
 *
 * 写入失败（配额满 / 隐私模式）不抛错：本次会话仍可正常聊天，只是刷新后会丢，
 * 页面另有「本机聊天记录」说明。
 */
export function saveChatHistory(username: string, messages: StoredChatMessage[], threadId: string): void {
  const clean = messages.filter((m) => m.text.trim() !== '');
  const trimmed = clean.length > MAX_MESSAGES ? clean.slice(-MAX_MESSAGES) : clean;
  const next: ChatHistoryStore = { messages: trimmed, updatedAt: new Date().toISOString() };
  try {
    localStorage.setItem(chatHistoryKey(username, threadId), JSON.stringify(next));
  } catch {
    /* 写不进去也不报错 */
  }
}

export function clearChatHistory(username: string, threadId: string): void {
  try {
    localStorage.removeItem(chatHistoryKey(username, threadId));
  } catch {
    /* 忽略 */
  }
}

function threadListKey(username: string): string {
  return `psych_chat_threads:v2:${username}`;
}

export function readLocalChatThreads(username: string): ChatThread[] {
  let saved: ChatThread[] = [];
  try {
    const data: unknown = JSON.parse(localStorage.getItem(threadListKey(username)) ?? '[]');
    if (Array.isArray(data)) saved = data.filter(item => item && typeof item.id === 'string' &&
      typeof item.title === 'string' && typeof item.updated_at === 'string');
  } catch {
    // Keep legacy history available if the thread index cannot be read.
  }
  const old = readChatHistory(username);
  if (!saved.some(thread => thread.id === 'legacy') && old.some(message => message.role === 'user')) {
    saved.push({ id: 'legacy', title: '历史对话', updated_at: old.at(-1)?.at ?? '' });
  }
  return saved.sort((a, b) => b.updated_at.localeCompare(a.updated_at));
}

export function saveLocalChatThreads(username: string, threads: ChatThread[]): void {
  try {
    localStorage.setItem(threadListKey(username), JSON.stringify(threads));
  } catch {
    // The conversation remains available for the current page session.
  }
}

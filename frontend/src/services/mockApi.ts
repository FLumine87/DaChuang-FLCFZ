/**
 * mockApi.ts —— 个人端接口层（早期单体，仍在服役）
 * - VITE_USE_MOCK=true：返回本地演示数据；false：走真实后端（见 http.ts）
 *
 * ⚠ 划分现状：管理端接口在 adminApi.ts，心理管家在 steward.ts，验证码在 captcha.ts，
 *   图谱在 kgProfile.ts / localKg.ts。本文件只保留个人端「筛查 / 计划 / 账号 / 首页数据」
 *   这些既有接口；**新增接口请按领域建文件，不要再往这里加**（详见 frontend/STRUCTURE.md）。
 */

import {
  activateOfflineDemo,
  briefErrorMessage,
  request,
  STRICT_BACKEND,
  USE_MOCK,
  getTokenUsername,
  isDemoToken,
} from './http';
import type { RetrievalAssessment } from './screeningAssessment';

import {
  screeningRecords,
  warningEvents,
  retrievalResults,
  ragReport,
  moodTrend,
  warningDistribution,
  actionPlan,
  userProfile,
  questionnaireCatalog,
  personalTimeline,
  type PersonalScreeningRecord,
  type ScreeningRetrievalSnapshot,
  type AlertLevel,
  type RetrievalResult as PersonalRetrievalResult,
  type RetrievalIndexInfo,
  type WarningEvent,
  type UserProfile,
  type PersonalTimelineEvent,
  type MoodTrendPoint,
} from '../data/mockData';

import {
  screeningRecords as adminScreeningRecords,
  alertRecords,
  caseRecords,
  trendData,
  alertDistribution,
  ragReport as adminRagReport,
  retrievalResults as adminRetrievalResults,
  textSubmissions,
  audioSubmissions,
  imageSubmissions,
  type ScreeningRecord as AdminScreeningRecord,
  type AlertRecord,
  type CaseRecord,
  type RetrievalResult as AdminRetrievalResult,
  type TextSubmission,
  type AudioSubmission,
  type ImageSubmission,
} from '../admin/data/adminMockData';

import {
  login as mockAuthLogin,
  register as mockAuthRegister,
} from '../auth/mockAuth';

// ─── 工具函数 ────────────────────────────────────────────────────────────────

/**
 * 演示模式的"网络"延迟。
 * 原先 200~800ms 是照着真实接口的体感写的，但首次引导要连着走
 * 作答 → 补充 → 结果 → 主页四屏，每一步都等半秒就明显发顿（用户反馈过）。
 * 现在收到 90~240ms：仍然能看出"数据是取回来的"，但不挡手。
 */
function delay(ms?: number): Promise<void> {
  return new Promise((resolve) =>
    setTimeout(resolve, ms ?? 90 + Math.random() * 150)
  );
}

// ─── 演示数据（仅 VITE_USE_MOCK=true 生效）──────────────────────────────────
/**
 * 用户 2026-10-14 拍板：**不做空状态，演示数据要给足** ——
 * "不要空状态，还是要保留我们本来带有的展示数据，这样才能看到更多的东西。"
 *
 * 所以个人端在演示模式下**恒等于**「仓库自带那套样例记录 + 本账号自己提交的记录」：
 * 任何新注册账号进首页都能看到预警卡、最近 30 天趋势与最近记录，而不是一片空白。
 * 同一 id 只保留一条，避免自己的提交与样例数据重复计数。
 *
 * 下面这组函数只负责"本账号提交过什么"，是上面那份合并结果的增量部分；
 * `rememberSubmittedRecord` 保留 —— 自己刚提交的筛查要真的出现在列表与档案里。
 * 接了真实后端以后这一段完全不生效。
 */
const MOCK_RECORDS_KEY = 'psych_mock_records:v1';

function readSubmittedRecords(): Record<string, PersonalScreeningRecord[]> {
  try {
    const raw = localStorage.getItem(MOCK_RECORDS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, PersonalScreeningRecord[]>;
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function writeSubmittedRecords(all: Record<string, PersonalScreeningRecord[]>) {
  try {
    localStorage.setItem(MOCK_RECORDS_KEY, JSON.stringify(all));
  } catch {
    /* 隐私模式下写不进去：本次会话内列表会少一条自己的提交，不影响流程 */
  }
}

/** 当前账号能看到的个人筛查记录（新的在前）：样例数据 + 本账号自己的提交 */
function personalRecords(): PersonalScreeningRecord[] {
  const username = getTokenUsername();
  const mine = username ? readSubmittedRecords()[username] ?? [] : [];
  // 自己的提交排在前面；与样例数据同 id 的只留一条
  return withLocalRetrieval([
    ...mine,
    ...screeningRecords.filter((item) => !mine.some((s) => s.id === item.id)),
  ]);
}

/* ── 检索快照（L1：存在浏览器本地，随记录一起回看） ──────────────────────────
   为什么单独一个覆盖层：真实后端没有这个字段（不做后端落库是用户选定的 L1 口径），
   所以本地存一份「记录 id → 快照」，读取记录时并进去。
   demo 模式下同时把快照写进那条记录本身，两种模式读到的结果因此一致。 */
const RETRIEVAL_KEY = 'psych_screening_retrieval:v1';

function readRetrievalOverlay(): Record<string, ScreeningRetrievalSnapshot> {
  try {
    const raw = localStorage.getItem(RETRIEVAL_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, ScreeningRetrievalSnapshot>;
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

/** 把本地快照并进记录（记录自身已有快照时不覆盖） */
function withLocalRetrieval(records: PersonalScreeningRecord[]): PersonalScreeningRecord[] {
  const overlay = readRetrievalOverlay();
  return records.map((record) =>
    overlay[record.id] && !record.retrieval
      ? { ...record, retrieval: overlay[record.id] }
      : record,
  );
}

/** 给已提交的记录补一条内容（改它、再写回当前账号的记录列表） */
function patchSubmittedRecord(id: string, patch: Partial<PersonalScreeningRecord>) {
  const username = getTokenUsername();
  if (!username) return;
  const all = readSubmittedRecords();
  const mine = all[username] ?? [];
  const index = mine.findIndex((item) => item.id === id);
  if (index < 0) return;
  mine[index] = { ...mine[index], ...patch };
  all[username] = mine;
  writeSubmittedRecords(all);
}

/** 记一条自己提交的筛查，让它在列表/档案里真的出现 */
function rememberSubmittedRecord(record: PersonalScreeningRecord) {
  const username = getTokenUsername();
  if (!username) return;
  const all = readSubmittedRecords();
  all[username] = [record, ...(all[username] ?? [])].slice(0, 50);
  writeSubmittedRecords(all);
}

// ─── 类型定义 ────────────────────────────────────────────────────────────────

export interface LoginResult {
  ok: boolean;
  token?: string;
  role?: 'admin' | 'user';
  name?: string;
  message?: string;
  /**
   * true = 这次登录是因为"连不上后端"才用本机演示数据完成的。
   * 登录页据此把提示写成"已切到离线演示"，而不是假装连上了。
   */
  offline?: boolean;
}

export interface RegisterResult {
  ok: boolean;
  message?: string;
  /** 同 LoginResult.offline：账号只建在本机。 */
  offline?: boolean;
}

export interface SearchResponse<T> {
  results: T[];
  report: {
    summary: string;
    riskLevel?: string;
    sections?: { title: string; content: string }[];
    recommendations?: string[];
  };
  query: string;
  /** 检索过程信息：候选数、探测桶数、查询哈希码等（真实后端返回） */
  index?: RetrievalIndexInfo;
  assessment?: RetrievalAssessment;
}

export interface DashboardInput {
  id:string; kind:'scale'|'text'|'audio'|'image'; at:string; text:string;
  recordId?:string|null; supplement?:PersonalSupplement; scale?:PersonalScreeningRecord;
}
export interface DashboardResponse {
  latestInput?:DashboardInput|null;
  screeningActivity?: { total:number; byKind:Record<DashboardInput['kind'],number> };
  moodTrend: MoodTrendPoint[];
  warningDistribution: { name: string; value: number; color: string }[];
  warningEvents: WarningEvent[];
  actionPlan: { id: string; title: string; duration: string; status: 'new' | 'tracking' | 'resolved' }[];
  screeningRecords: PersonalScreeningRecord[];
  /** 采集补充列表（含挂用户名下、未挂记录的）：「最近一次输入」的兜底来源 */
  supplements?: PersonalSupplement[];
  userProfile: UserProfile;
  questionnaireCatalog: typeof questionnaireCatalog;
  personalTimeline: PersonalTimelineEvent[];
}

export interface AdminDashboardResponse {
  trendData: { date: string; count: number; alerts: number }[];
  alertDistribution: { name: string; value: number; color: string }[];
  monthlyAlertCounts: { yellow: number; red: number };
  alertRecords: AlertRecord[];
  screeningRecords: AdminScreeningRecord[];
  caseRecords: CaseRecord[];
}

// ─── 认证 ────────────────────────────────────────────────────────────────────

/* 打包成 App 后没有开发代理，请求失败时 axios 会抛出
   "timeout of 15000ms exceeded" / "Network Error" 这类英文原文。
   直接甩给用户看不懂，也不知道该做什么。这里统一换成能照着做的中文提示。
   「连后端版」和「离线版」的失败原因不同，提示也分开：
     · 连后端版：地址是电脑的局域网地址，手机不在同一 WiFi 或后端没启动就会超时
     · 线上部署：地址是公网后端（Cloudflare Worker）；网络不通/服务异常与手机无关，
       不能再提示"和电脑同一个 WiFi"——2026-11-07 线上就出现了这句误导性提示 */
const API_BASE = import.meta.env.VITE_API_BASE_URL || '';
const LIVE_BUILD = Boolean(API_BASE);
const API_IS_LAN = /\/\/(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|0\.0\.0\.0)/.test(
  API_BASE,
);
const NETWORK_HINT = API_IS_LAN
  ? '连不上服务器：请确认手机与电脑在同一个 WiFi，且电脑上的后端已启动'
  : LIVE_BUILD
    ? '连不上后端服务：网络不通或服务暂不可用，请稍后重试'
    : '连不上服务器，请检查网络后重试';

/** 登录/注册只等这么久：后端是公网服务时 8 秒足够；再久就该切离线演示，别让用户干等。 */
const AUTH_TIMEOUT = 8000;

/**
 * 只有"请求根本没到后端"才允许降级到演示数据。
 *
 * 必须把 401（密码错误）、404（接口不存在）这类**后端已应答**的情况排除掉：
 * 否则输错密码也会被"放行"进演示模式，等于把鉴权绕过。
 */
function isConnectivityError(reason: unknown): boolean {
  const raw = reason instanceof Error ? reason.message : String(reason ?? '');
  return /Network Error|Failed to fetch|Load failed|ECONNREFUSED|ETIMEDOUT|ENOTFOUND|timeout of|status code 5(0[234]|2[1234])/i.test(
    raw,
  );
}

/**
 * 后端能连上、但它自己 500（典型：线上 D1 结构旧 → D1_ERROR: no such column）。
 *
 * 这和"网络没通"不是一回事：网络问题在登录层已经降级；这里针对已经登录、
 * 但某个读接口挂了的情况——页面不该整页停在错误态，也不该提示用户去查 WiFi。
 * 退回演示数据至少能让人继续看界面，顶栏会明确标注「离线演示」。
 */
function isServerFailure(reason: unknown): boolean {
  const status = (reason as { status?: number } | null)?.status;
  if (typeof status === 'number' && status >= 500) return true;
  const raw = reason instanceof Error ? reason.message : String(reason ?? '');
  return /服务器内部错误|D1_ERROR|Internal Server Error|status code 5\d\d/i.test(raw);
}

/**
 * 读接口失败时是否退回演示数据。
 *
 * 返回 true 时已经把全局切到离线演示（顶栏出现「离线演示」标记），
 * 后续请求统一走本机数据，避免"一半真一半假"的会话。
 */
function fallbackToDemo(reason: unknown): boolean {
  /* 严格后端模式：失败就是失败，不能换成演示数据 */
  if (STRICT_BACKEND) return false;
  if (isDemoToken()) return true;
  if (!isServerFailure(reason)) return false;
  activateOfflineDemo();
  return true;
}

/** 构造标准 JWT 三段式演示 token：<header>.<payload>.<sig>，session.ts 解码第二段。 */
function buildDemoToken(username: string, role: 'admin' | 'user'): string {
  const header = btoa(JSON.stringify({ alg: 'none', typ: 'JWT' }));
  const payload = btoa(
    JSON.stringify({
      username,
      role,
      exp: Date.now() + 24 * 3600 * 1000,
    }),
  );
  return `${header}.${payload}.mock`;
}

function mockLoginResult(username: string, password: string): LoginResult {
  const result = mockAuthLogin(username, password);
  if (!result.ok) return { ok: false, message: result.message };
  const role = result.role ?? 'user';
  return {
    ok: true,
    token: buildDemoToken(username, role),
    role,
    name: role === 'admin' ? '管理员' : username,
  };
}

export async function apiLogin(
  username: string,
  password: string,
  /** 验证码（服务端生成、服务端校验）；离线演示流程不会用到 */
  captchaId?: string,
  captchaCode?: string
): Promise<LoginResult> {
  if (USE_MOCK) {
    await delay();
    return mockLoginResult(username, password);
  }

  try {
    const data = await request.post<{ token: string; role: string; name: string }>(
      '/api/auth/login',
      {
        username,
        password,
        ...(captchaId ? { captchaId, captchaCode: captchaCode ?? '' } : {}),
      },
      { timeout: AUTH_TIMEOUT }
    );
    // 后端返回的role可能是'admin'或'counselor'，前端统一处理
    return { 
      ok: true, 
      ...data, 
      role: data.role === 'admin' ? 'admin' : 'user' as 'admin' | 'user' 
    };
  } catch (err) {
    /* 后端不可达时不再把用户挡在登录页：
       切到本机演示数据，用演示账号完成登录（界面会标注「离线演示」）。
       后端恢复后退出登录重进，就会重新走真实接口。 */
    if (isConnectivityError(err)) {
      if (STRICT_BACKEND) {
        return {
          ok: false,
          message:
            '连不上后端服务（当前是严格后端模式，不会使用演示数据）。' +
            '请确认主后端已在 8000 端口启动，然后重试。',
        };
      }
      activateOfflineDemo();
      const fallback = mockLoginResult(username, password);
      if (!fallback.ok) {
        return {
          ok: false,
          offline: true,
          message: `连不上后端服务，无法校验这个账号。可先用页面下方的演示账号离线体验。`,
        };
      }
      return { ...fallback, offline: true };
    }
    return { ok: false, message: briefErrorMessage(err, NETWORK_HINT) };
  }
}

export async function apiRegister(
  username: string,
  password: string,
  name: string
): Promise<RegisterResult> {
  if (USE_MOCK) {
    await delay();
    return mockAuthRegister(username, password);
  }
  try {
    await request.post('/api/auth/register', { username, password, name, role: "user" }, { timeout: AUTH_TIMEOUT });
    return { ok: true };
  } catch (err) {
    if (isConnectivityError(err)) {
      if (STRICT_BACKEND) {
        return {
          ok: false,
          message:
            '连不上后端服务（当前是严格后端模式，不会在本机创建演示账号）。' +
            '请确认主后端已在 8000 端口启动，然后重试。',
        };
      }
      activateOfflineDemo();
      const fallback = mockAuthRegister(username, password);
      return {
        ...fallback,
        offline: true,
        message: fallback.ok
          ? '后端连不上，已在本机创建演示账号（数据只保存在这台设备）'
          : fallback.message,
      };
    }
    return { ok: false, message: briefErrorMessage(err, NETWORK_HINT) };
  }
}

export async function apiLogout(): Promise<void> {
  if (USE_MOCK) return;
  try {
    await request.post('/api/auth/logout');
  } catch {
    /* 登出失败也无妨，前端清 token 即可 */
  }
}

// ─── 个人端 ──────────────────────────────────────────────────────────────────

export async function getScreeningRecords(): Promise<PersonalScreeningRecord[]> {
  if (USE_MOCK) {
    await delay();
    return personalRecords();
  }
  try {
    const rows = await request.get<PersonalScreeningRecord[]>('/api/personal/screenings');
    return withLocalRetrieval(rows);
  } catch (err) {
    /* 同 getDashboardData：演示会话拿不到真实记录时退回演示数据，不整页报错 */
    if (!fallbackToDemo(err)) throw err;
    await delay();
    return personalRecords();
  }
}

/** Unified screening history. Scales and media remain distinct source records. */
export async function getPersonalScreeningHistory(): Promise<DashboardInput[]> {
  if (!USE_MOCK) {
    try {
      const rows = await request.get<DashboardInput[]>('/api/personal/records');
      return rows.map(row => row.scale ? {...row, scale:withLocalRetrieval([row.scale])[0]} : row);
    } catch (err) {
      if (!fallbackToDemo(err)) throw err;
    }
  }
  const [scales,media] = await Promise.all([getScreeningRecords(),getPersonalSupplements()]);
  return [
    ...scales.filter(s=>s.status==='completed').map<DashboardInput>(s=>({id:`scale:${s.id}`,kind:'scale',at:s.date,recordId:s.id,text:`${s.questionnaire}：${s.score}/${s.maxScore}分`,scale:s})),
    ...media.map<DashboardInput>(s=>({id:`media:${s.id}`,kind:s.kind,at:s.createdAt || '',recordId:s.screeningId,text:s.text || s.filename || '',supplement:s})),
  ];
}

/**
 * 把本次「检索与解释」的快照挂到这条筛查记录上（L1：只存在浏览器本地）。
 *
 * 调用时机：02 提交补充、普通筛查提交完成之后各一次。快照由
 * firstRunRetrieval.toRetrievalSnapshot 收敛，拿不到就是 mode='unavailable'，
 * 这里只负责存，不做任何补全。
 */
export async function saveScreeningRetrieval(
  recordId: string,
  snapshot: ScreeningRetrievalSnapshot,
): Promise<void> {
  try {
    const overlay = readRetrievalOverlay();
    overlay[recordId] = snapshot;
    localStorage.setItem(RETRIEVAL_KEY, JSON.stringify(overlay));
  } catch {
    /* 隐私模式写不进去：本次会话的详情页会少这一块，不影响其它内容 */
  }
  if (USE_MOCK) {
    /* demo 模式记录就在本地，顺手写进记录本身（读的时候两种来源都能拿到） */
    patchSubmittedRecord(recordId, { retrieval: snapshot });
  }
}

export async function submitScreening(data: {
  questionnaire: string;
  score: number;
  maxScore: number;
  level: AlertLevel;
  answers?: Record<string, number>;
  questionnaireVersion?: string;
  answerEncoding?: 'option-index';
}): Promise<{ id: string; status: 'success'; riskLevel: string; score?: number; maxScore?: number; assessment?: RetrievalAssessment }> {
  if (USE_MOCK) {
    await delay();
    const id = `ME-SCR-${Date.now().toString().slice(-6)}`;
    /* 以前只返回一个 id，数据里什么都不落 —— 演示模式下刚做完的筛查
       不会出现在记录列表里。现在按账号记一条，列表和档案都能看到。 */
    rememberSubmittedRecord({
      id,
      questionnaire: data.questionnaire,
      score: data.score,
      maxScore: data.maxScore,
      level: data.level,
      status: 'completed',
      moodTag: '已完成',
      date: new Date().toLocaleDateString('sv-SE'),
      /* 逐题作答也要落下来：以前只存分数，档案里看不到"哪一题答了什么" */
      answers: data.answers,
      questionnaireVersion: data.questionnaireVersion,
      answerEncoding: data.answerEncoding,
    });
    return {
      id,
      status: 'success',
      riskLevel: data.level,
      score: data.score,
      maxScore: data.maxScore,
    };
  }
  /* 调用方已确认同意或读取了账号的免确认设置。 */
  return request.post('/api/personal/screenings', { ...data, consent: true });
}

/** 采集分析报告里的一条命中记录（后端 /api/personal/supplements 返回）。 */
export interface CollectionHit {
  id: string;
  modality?: string;
  modalityLabel?: string;
  summary?: string;
  similarity: number;
  alertLevel: 'green' | 'yellow' | 'orange' | 'red' | string;
  tags?: string[];
  date?: string;
  explain?: string;
}

/**
 * 哈希检索引擎对一次采集的分析报告。
 *
 * 采集提交后由后端同步生成（见 backend app/handlers/personal.py 的
 * _analyze_collection）：检索引擎跑一次跨模态检索 → 按「相似度 × 风险等级」
 * 评估 → 达到预警级别（orange/red）时同步建档到预警中心。
 */
export interface CollectionAnalysis {
  modality: 'text' | 'audio' | 'image';
  query?: string;
  level: 'green' | 'yellow' | 'orange' | 'red' | 'unknown';
  levelLabel: string;
  isAlert: boolean;
  reason: string;
  conclusion: string;
  hits: CollectionHit[];
  alertId?: string | null;
  index?: unknown;
  createdAt?: string;
  supplementId?: number;
  assessment?: RetrievalAssessment;
}

/**
 * 把用户在 02「补充记录」里写/传的内容挂到本次筛查记录上。
 *
 * 之前这一步只写进了 sessionStorage 草稿（给 03 结果页看），一离开就没了——
 * 档案里查不到，等于白填。真实后端需要对应的
 * `POST /api/personal/screenings/{id}/supplement` 接口。
 * 返回哈希检索引擎的检索报告（后端同步分析；分析失败时为 null）。
 */
export async function saveScreeningSupplement(
  recordId: string,
  supplement: {
    kind: 'text' | 'audio' | 'image';
    text?: string;
    filename?: string;
    url?: string;
    /** 音频/图片的分析描述（上传接口返回），首页与检索页据此展示同一段文字 */
    description?: string;
  },
): Promise<CollectionAnalysis | null> {
  if (USE_MOCK) {
    await delay(120);
    patchSubmittedRecord(recordId, { supplement });
    return null;
  }
  const data = await request.post<{ id: number; report?: CollectionAnalysis | null }>(
    `/api/personal/screenings/${encodeURIComponent(recordId)}/supplement`,
    { ...supplement, consent: true },
  );
  return data?.report ?? null;
}

/** 采集补充的对外形状（挂记录与挂用户名下共用）。 */
export interface PersonalSupplement {
  id: number;
  /** screening=挂在筛查记录下；user=直接挂在用户名下（新账号首次采集） */
  context: 'screening' | 'user';
  kind: 'text' | 'audio' | 'image';
  text?: string;
  filename?: string;
  url?: string;
  description?: string;
  screeningId?: string;
  /** 哈希检索分析报告（保存时同步生成；早期数据可能没有） */
  analysis?: CollectionAnalysis;
  createdAt?: string;
  /** 我给这条记录写的便签（空串表示没有） */
  note?: string;
  /** 便签最后修改时间 */
  noteUpdatedAt?: string;
}

/**
 * 把一次采集补充挂到**用户名下**（没有筛查记录时的路径）。
 *
 * 新账号一次筛查都没做过时，此前采集内容无处可挂（"只上传不挂靠"——
 * 首页「最近一次输入」与检索页「我的记录」都看不到）。后端按 user_id
 * 落库后，读取侧会一并展示；见 GET /api/personal/supplements。
 * 与挂记录路径一样，返回哈希检索引擎的检索报告。
 */
export async function saveUserSupplement(supplement: {
  consent: true;
  analysisMode?: 'retrieval';
  retrievalToken?: string;
  kind: 'text' | 'audio' | 'image';
  text?: string;
  filename?: string;
  url?: string;
  description?: string;
}): Promise<CollectionAnalysis | null> {
  if (USE_MOCK) {
    await delay(120);
    return null;
  }
  const data = await request.post<{ id: number; report?: CollectionAnalysis | null }>(
    '/api/personal/supplements',
    supplement,
  );
  return data?.report ?? null;
}

/** 当前用户的采集补充列表（挂记录 + 挂用户名下），按时间倒序。 */
export async function getPersonalSupplements(): Promise<PersonalSupplement[]> {
  if (USE_MOCK) return [];
  const data = await request.get<PersonalSupplement[]>('/api/personal/supplements');
  return Array.isArray(data) ? data : [];
}

/* ---------------- 筛查记录：便签与删除 ---------------- */

/** 给一条记录写 / 改便签。content 传空串等于删掉这张便签。 */
export async function saveSupplementNote(
  supplementId: number,
  content: string,
): Promise<{ note: string; noteUpdatedAt: string }> {
  if (USE_MOCK) return { note: content, noteUpdatedAt: '' };
  const data = await request.put<{ supplementId: number; note: string; noteUpdatedAt?: string }>(
    `/api/personal/supplements/${supplementId}/note`,
    { content },
  );
  return { note: data?.note ?? '', noteUpdatedAt: data?.noteUpdatedAt ?? '' };
}

/** 删除一条记录（连带它的便签与上传的媒体文件）。 */
export async function deletePersonalSupplement(supplementId: number): Promise<boolean> {
  if (USE_MOCK) return false;
  await request.del<{ deleted: number }>(`/api/personal/supplements/${supplementId}`);
  return true;
}

/** 删除一条量表记录（连带它的哈希检索副本；派生预警保留）。 */
export async function deletePersonalScreening(screeningId: string): Promise<boolean> {
  if (USE_MOCK) return false;
  await request.del<{ deleted: string }>(`/api/personal/screenings/${encodeURIComponent(screeningId)}`);
  return true;
}

/* ---------------- 今日行动计划 ----------------
 * 后端落库（action_plans 表），所以"完成"能持久化：
 * 待进行 → 标注完成 → 进归档。前端只负责展示与触发。
 */
export interface ActionPlanItem {
  id: number;
  title: string;
  detail: string;
  /** auto = 系统按条件生成；user = 自己写的 */
  source: 'auto' | 'user';
  status: 'pending' | 'done';
  /** 计划制定的那一刻（右上角显示，精确到分） */
  createdAt: string;
  /** 计划截止时间；空串表示没设 */
  dueAt: string;
  completedAt: string;
}

export interface PersonalPlansResponse {
  pending: ActionPlanItem[];
  archived: ActionPlanItem[];
  generatedAt: string;
}

export async function getPersonalPlans(): Promise<PersonalPlansResponse> {
  if (USE_MOCK) return { pending: [], archived: [], generatedAt: '' };
  const data = await request.get<PersonalPlansResponse>('/api/personal/plans');
  return {
    pending: Array.isArray(data?.pending) ? data.pending : [],
    archived: Array.isArray(data?.archived) ? data.archived : [],
    generatedAt: data?.generatedAt ?? '',
  };
}

export async function createPersonalPlan(input: {
  title: string;
  detail?: string;
  dueAt?: string;
}): Promise<ActionPlanItem | null> {
  if (USE_MOCK) return null;
  const data = await request.post<{ plan: ActionPlanItem | null }>('/api/personal/plans', input);
  return data?.plan ?? null;
}

/** 给待进行的计划设置（或修改）提醒/截止时间；dueAt 传空串表示清空。 */
export async function updatePersonalPlan(
  id: number,
  input: { dueAt: string },
): Promise<ActionPlanItem | null> {
  if (USE_MOCK) return null;
  const data = await request.put<{ plan: ActionPlanItem | null }>(`/api/personal/plans/${id}`, input);
  return data?.plan ?? null;
}

export async function completePersonalPlan(id: number): Promise<ActionPlanItem | null> {
  if (USE_MOCK) return null;
  const data = await request.post<{ plan: ActionPlanItem | null }>(
    `/api/personal/plans/${id}/complete`, {});
  return data?.plan ?? null;
}

/** 归档 → 退回待进行（误标完成时的后悔药） */
export async function restorePersonalPlan(id: number): Promise<ActionPlanItem | null> {
  if (USE_MOCK) return null;
  const data = await request.post<{ plan: ActionPlanItem | null }>(
    `/api/personal/plans/${id}/restore`, {});
  return data?.plan ?? null;
}

export async function deletePersonalPlan(id: number): Promise<boolean> {
  if (USE_MOCK) return false;
  await request.del<{ deleted: number }>(`/api/personal/plans/${id}`);
  return true;
}

/* ---------------- 账号设置 ----------------
 * 改个人信息 + 改密码。后端只放行姓名 / 院系 / 手机 / 邮箱四项
 * （用户名与角色涉及登录与权限，不开放自改）。
 */
export interface MyAccount {
  username: string;
  name: string;
  role: string;
  department: string;
  phone: string;
  email: string;
  /** 头像：前端压缩后的 data URL；空字符串表示未设置 */
  avatar: string;
}

export async function getMyAccount(): Promise<MyAccount | null> {
  if (USE_MOCK) return null;
  const data = await request.get<{ account: MyAccount | null }>('/api/account');
  return data?.account ?? null;
}

export async function updateMyAccount(input: {
  name: string;
  department?: string;
  phone?: string;
  email?: string;
}): Promise<MyAccount | null> {
  if (USE_MOCK) return null;
  const data = await request.put<{ account: MyAccount | null }>('/api/account', input);
  return data?.account ?? null;
}

export async function updateMyAvatar(avatar: string): Promise<MyAccount | null> {
  if (USE_MOCK) return null;
  const data = await request.put<{ account: MyAccount | null }>('/api/account/avatar', { avatar });
  return data?.account ?? null;
}

export async function changeMyPassword(input: {
  oldPassword: string;
  newPassword: string;
}): Promise<boolean> {
  if (USE_MOCK) return false;
  await request.post<{ changed: boolean }>('/api/account/password', input);
  return true;
}

/** 训练数据同意状态：默认关闭，关闭时本人记录不进共享训练集 */
export interface TrainingConsent {
  enabled: boolean;
  /** 开启时间（关闭后为空） */
  sinceAt: string;
  /** 后端给的说明文案，避免前后端两套说法 */
  note: string;
}

export async function getTrainingConsent(): Promise<TrainingConsent | null> {
  if (USE_MOCK) return { enabled: false, sinceAt: '', note: '' };
  return request.get<TrainingConsent>('/api/account/training-consent');
}

export async function setTrainingConsent(enabled: boolean): Promise<TrainingConsent | null> {
  if (USE_MOCK) return { enabled, sinceAt: '', note: '' };
  return request.put<TrainingConsent>('/api/account/training-consent', { enabled });
}

/** 演示数据整包：demo 模式与"演示会话被真实后端拒绝"两种情况共用同一份 */
function demoDashboard(): DashboardResponse {
  return {
    moodTrend,
    warningDistribution,
    warningEvents,
    actionPlan: [...actionPlan],
    screeningRecords: personalRecords(),
    userProfile,
    questionnaireCatalog,
    personalTimeline,
  };
}

export async function getDashboardData(): Promise<DashboardResponse> {
  if (USE_MOCK) {
    await delay();
    /* 演示模式下整页都给仓库那套样例数据（趋势 / 预警 / 行动计划 / 筛查记录），
       筛查记录再叠上本账号自己的提交 —— 见文件开头的「演示数据」说明。
       用户明确要求不做空状态：新账号也要能看到预警卡、趋势与最近记录。
       真实后端下这些字段自然随账号返回。 */
    return demoDashboard();
  }
  try {
    return await request.get<DashboardResponse>('/api/personal/dashboard');
  } catch (err) {
    /* 演示会话（自签 alg=none token）在真实后端下必然 401。首页不该因此变成
       一行错误文字或一片空白，所以退回演示数据；真实账号失败照实抛出，
       由页面给出局部提示（见 Dashboard.tsx 的兜底分支）。 */
    if (!fallbackToDemo(err)) throw err;
    await delay();
    return demoDashboard();
  }
}

/** 管理端顶部指标（真实聚合查询）。后端 /api/dashboard/stats 已提供
 *  monthly_screenings / completion_rate 等字段，此前前端用的是写死的 87%、9。 */
export interface DashboardStats {
  total_screenings: number;
  monthly_screenings: number;
  pending_alerts: number;
  completion_rate: number;
}

function demoDashboardStats(): DashboardStats {
  return {
    total_screenings: 300,
    monthly_screenings: 261,
    pending_alerts: 9,
    completion_rate: 87,
  };
}

export async function getDashboardStats(): Promise<DashboardStats> {
  if (USE_MOCK) {
    await delay();
    return demoDashboardStats();
  }
  try {
    return await request.get<DashboardStats>('/api/dashboard/stats');
  } catch (err) {
    /* 管理端首页指标：后端 5xx（如 D1 旧结构）时退回演示数字，
       不让整个管理端停在"加载失败"。 */
    if (!fallbackToDemo(err)) throw err;
    await delay();
    return demoDashboardStats();
  }
}

export async function getWarnings(alertId?: string): Promise<WarningEvent[]> {
  if (USE_MOCK) {
    await delay();
    return [...warningEvents];
  }
  try {
    return await request.get<WarningEvent[]>('/api/personal/warnings', { params: { alert: alertId } });
  } catch (err) {
    /* 同 getDashboardData：演示会话拿不到真实预警时退回演示数据 */
    if (!fallbackToDemo(err)) throw err;
    await delay();
    return [...warningEvents];
  }
}

/**
 * 更新一条预警的处理状态（标记为跟踪中 / 已缓解）。
 *
 * 真实模式走 **PUT /api/personal/warnings/{展示码}**（个人端专用端点）。
 *
 * 2026-10-14 修正：原先打的是 PUT /api/alerts/{id}，那条路个人端根本走不通，
 * 而且不止一处不对：
 *   1) 角色 —— 该路由注册为 admin，普通用户 token 直接被 403 拦掉；
 *   2) id  —— 个人预警列表返回的是展示码（ALT-…），后端那条要的是数字主键；
 *   3) 词表 —— 这里发的是前端的 'tracking'，后端状态机只认
 *      pending/processing/resolved/closed，会判"无效的预警状态"400。
 * 新端点按展示码寻址、在 SQL 里校验预警归属（越权查不到 → 404），
 * 并在服务层把 tracking→processing 翻译过去，三处一起解决。
 *
 * 调用方仍必须处理失败并回滚界面 —— 绝不能静默改状态。
 */
export async function updateWarningStatus(
  id: string,
  status: WarningEvent['status']
): Promise<void> {
  if (USE_MOCK) {
    await delay(200);
    return;
  }
  await request.put(`/api/personal/warnings/${encodeURIComponent(id)}`, { status });
}

export interface PersonalArchiveSummary {
  status: 'ready' | 'pending' | 'disabled' | 'unavailable' | 'empty';
  overview?: string;
  highlights?: string[];
  suggestion?: string;
  message?: string;
  model?: string;
  generatedAt?: string;
  cached?: boolean;
  coverage?: { scaleRecords?: number; multimodalRecords?: number; warnings?: number; windowDays?: number };
}

/** 由服务端读取本人多源记录并生成；前端不上传摘要依据。 */
export async function generatePersonalArchiveSummary(refresh = false): Promise<PersonalArchiveSummary> {
  if (USE_MOCK) return { status: 'unavailable', message: '演示模式未连接摘要模型' };
  try {
    return await request.post<PersonalArchiveSummary>('/api/personal/archive-summary', { refresh });
  } catch {
    return { status: 'unavailable', message: '摘要服务暂时无法连接' };
  }
}

export async function getCases() {
  if (USE_MOCK) {
    await delay();
    return { screeningRecords: personalRecords(), warningEvents, userProfile, personalTimeline };
  }
  try {
    const data = await request.get<{
      screeningRecords: PersonalScreeningRecord[];
      warningEvents: WarningEvent[];
      userProfile: UserProfile;
      personalTimeline: PersonalTimelineEvent[];
    }>('/api/personal/profile');
    /* 「我的档案」与其它读路径保持一致：本地检索快照并进记录，回看时才看得到 */
    return { ...data, screeningRecords: withLocalRetrieval(data.screeningRecords ?? []) };
  } catch (err) {
    /* 同 getDashboardData：演示会话下「我的档案」也退回演示数据 */
    if (!fallbackToDemo(err)) throw err;
    await delay();
    return { screeningRecords: personalRecords(), warningEvents, userProfile, personalTimeline };
  }
}

/** 检索请求参数（文本 / 图像 / 语音三种查询方式共用） */
export interface RetrievalQuery {
  /** 查询模态：text（默认）/ image / audio */
  modality?: 'text' | 'image' | 'audio';
  /** 结果范围过滤：只返回该模态的命中单元 */
  modalityFilter?: 'text' | 'image' | 'audio';
  /** 图像 / 语音查询的媒体内容（base64，不含 data URL 前缀） */
  mediaBase64?: string | null;
  /** 媒体原始文件名（仅用于推断扩展名，决定落盘格式） */
  mediaName?: string;
  /** 返回条数（1~20，后端另有 1~50 的兜底夹取）。不传则由后端用默认值 */
  topK?: number;
}

export async function search(
  query: string,
  opts: RetrievalQuery = {},
): Promise<SearchResponse<PersonalRetrievalResult>> {
  if (USE_MOCK) {
    await delay(400 + Math.random() * 400);
    const filtered = opts.modalityFilter
      ? retrievalResults.filter((r) => r.modality === opts.modalityFilter)
      : retrievalResults;
    return { results: filtered, report: ragReport, query };
  }
  return request.post<SearchResponse<PersonalRetrievalResult>>(
    '/api/personal/search',
    {
      query,
      modality: opts.modality ?? 'text',
      modality_filter: opts.modalityFilter ?? 'all',
      media_base64: opts.mediaBase64 ?? null,
      media_name: opts.mediaName ?? '',
      top_k: opts.topK,
    }
  );
}

/** 单元的真实媒体文件（语音可播放 / 图像原图），按需单独取用 */
export interface RetrievalMediaPayload {
  unit_id: string;
  modality: 'image' | 'audio';
  media_kind?: string | null;
  /** data URL：语音为可直接播放的 wav，图像为原图 */
  media: string;
  media_meta?: Record<string, unknown> | null;
}

export async function fetchRetrievalMedia(unitId: string): Promise<RetrievalMediaPayload> {
  if (USE_MOCK) {
    await delay(150);
    throw new Error('演示语料没有真实媒体文件，请连接后端（VITE_USE_MOCK=false）');
  }
  return request.get<RetrievalMediaPayload>(
    `/api/retrieval/media/${encodeURIComponent(unitId)}`
  );
}

/** RAG 深度报告请求体：带上检索命中的精简信息，供大模型做检索增强分析 */
export interface RagReportRequest {
  audience?: 'personal_home';
  analysisMode?: 'retrieval';
  includeOriginalInput?: boolean;
  retrievalToken?: string;
  query: string;
  screeningId?: string | null;
  supplementId?: number | null;
  hits: {
    recordId?: string;
    alertLevel?: string;
    similarity?: number;
    summary?: string;
  }[];
}

/**
 * RAG 深度报告（大模型生成，约 20~30 秒）。
 * 与检索接口分离：检索秒出，报告由前端在结果出来后异步请求，
 * 期间报告区显示"大模型思考中"。此请求单独放行 90 秒超时
 * （http 实例默认 15 秒是给普通接口的，会掐断大模型生成）。
 * 返回 mock=true 表示后端处于离线模式（无 Key / 引擎降级），
 * 调用方应兜底显示规则分析并标注来源。
 */
export async function fetchRagReport<T>(payload: RagReportRequest): Promise<{ report: T | null; mock: boolean }> {
  if (USE_MOCK) {
    await delay(800);
    return { report: null, mock: true };
  }
  return request.post<{ report: T | null; mock: boolean }>(
    '/api/personal/rag-report',
    { query: payload.query, hits: payload.hits, screeningId: payload.screeningId, supplementId: payload.supplementId, analysisMode: payload.analysisMode, retrievalToken: payload.retrievalToken, includeOriginalInput: payload.includeOriginalInput, audience: payload.audience },
    { timeout: 90_000 },
  );
}

export async function uploadFile(file: File): Promise<{ url: string; filename: string; analysis: string }> {
  if (USE_MOCK) {
    await delay(600 + Math.random() * 400);
    return {
      url: URL.createObjectURL(file),
      filename: file.name,
      analysis: `对"${file.name}"的模拟分析完成：已完成哈希编码，特征向量维度 256，与历史库相似度最高 0.87。`,
    };
  }
  const form = new FormData();
  form.append('file', file);
  // 注意：不要手动设置 Content-Type，浏览器/axios 会在发送 FormData 时
  // 自动加上带 boundary 的 multipart/form-data，否则 FastAPI 无法解析。
  const data = await request.post<{ file_path: string; file_name: string; file_id: string; analysis?: string }>('/api/upload', form);
  return {
    url: data.file_path,
    filename: data.file_name,
    analysis: data.analysis || `文件上传成功，文件ID: ${data.file_id}`,
  };
}

// ─── 管理端 ──────────────────────────────────────────────────────────────────

function adminDashboardDemo(): AdminDashboardResponse {
  /* 月份口径：**按数据里最新的那个月**统计，不用当前自然月。
     演示数据是 2026-03、今天是 2026-10 —— 按自然月过滤会恒显示 0 条，
     看起来像"本月没有预警"，其实是口径错了。
     个人端「最近预警」卡片早就用了这个口径（见 Dashboard.tsx 同名判断），
     管理端这里之前没跟上，所以「本月预警」一直是 0。 */
  const monthPrefix =
    alertRecords.map((a) => (a.createdAt ?? '').slice(0, 7)).sort().pop() ?? '';
  return {
    trendData,
    alertDistribution,
    monthlyAlertCounts: {
      yellow: alertRecords.filter((item) => item.level === 'yellow' && item.createdAt.startsWith(monthPrefix)).length,
      red: alertRecords.filter((item) => item.level === 'red' && item.createdAt.startsWith(monthPrefix)).length,
    },
    alertRecords,
    screeningRecords: adminScreeningRecords,
    caseRecords,
  };
}

export async function getAdminDashboardData(): Promise<AdminDashboardResponse> {
  if (USE_MOCK) {
    await delay();
    return adminDashboardDemo();
  }
  try {
    return await request.get<AdminDashboardResponse>('/api/admin/dashboard');
  } catch (err) {
    /* 同个人端：后端在线但 5xx 时退回演示数据，管理端不至于整页报错。 */
    if (!fallbackToDemo(err)) throw err;
    await delay();
    return adminDashboardDemo();
  }
}

export async function getAdminScreeningRecords(): Promise<AdminScreeningRecord[]> {
  if (USE_MOCK) {
    await delay();
    return [...adminScreeningRecords];
  }
  return request.get<AdminScreeningRecord[]>('/api/admin/screenings');
}

/** 删除筛查管理里的一条筛查记录（按公开 screening_id 编码，如 SCR-XXX）。 */
export async function deleteAdminScreeningRecord(id: string): Promise<boolean> {
  if (USE_MOCK) {
    await delay();
    return true;
  }
  await request.del<{ deleted: number }>(`/api/admin/screenings/${encodeURIComponent(id)}`);
  return true;
}

export async function getAdminAlerts(): Promise<AlertRecord[]> {
  if (USE_MOCK) {
    await delay();
    return [...alertRecords];
  }
  /* 后端 /api/admin/alerts 返回分页包装 { items, total, page, pageSize }
     （见 services/adminApi.ts 的 Page<T> 与 backend get_admin_alerts），不是裸数组。
     2026-10-14 修复：此前直接按 AlertRecord[] 取用，AdminDashboard 与
     AdminJudgement 对拿到的对象调 .filter 抛出
     "alerts.filter is not a function"——React 无错误边界，整个管理端白屏。
     这里解包出 items；兼容两种形状（裸数组 / 分页包装），异常形状返回空数组。 */
  const page = await request.get<{ items?: AlertRecord[] } | AlertRecord[]>(
    '/api/admin/alerts',
  );
  if (Array.isArray(page)) return page;
  return Array.isArray(page?.items) ? page.items : [];
}

export async function getAdminCases(): Promise<CaseRecord[]> {
  if (USE_MOCK) {
    await delay();
    return [...caseRecords];
  }
  /* 与 getAdminAlerts 同源的问题：/api/admin/cases 返回分页包装
     { items, total, page, pageSize }（见 adminApi.ts 的 listAdminCases 的 Page<T>），
     不是裸数组。2026-10-14 修复：此前直接当数组用，案例页对拿到的对象做数组操作
     会抛错白屏。这里解包出 items，并兼容裸数组形状。 */
  const page = await request.get<{ items?: CaseRecord[] } | CaseRecord[]>(
    '/api/admin/cases',
  );
  if (Array.isArray(page)) return page;
  return Array.isArray(page?.items) ? page.items : [];
}

export async function adminSearch(
  query: string,
  opts?: {
    modality?: 'text' | 'image' | 'audio';
    mediaBase64?: string;
    mediaName?: string;
  }
): Promise<SearchResponse<AdminRetrievalResult>> {
  if (USE_MOCK) {
    await delay(400 + Math.random() * 400);
    return { results: adminRetrievalResults, report: adminRagReport, query };
  }
  // 后端本来就支持图像 / 语音查询（与个人端同一套），此前前端只传了 query
  return request.post<SearchResponse<AdminRetrievalResult>>('/api/admin/search', {
    query,
    modality: opts?.modality ?? 'text',
    ...(opts?.mediaBase64
      ? { media_base64: opts.mediaBase64, media_name: opts.mediaName ?? '' }
      : {}),
  });
}

export async function getAdminCollectionData(): Promise<{
  textSubmissions: TextSubmission[];
  audioSubmissions: AudioSubmission[];
  imageSubmissions: ImageSubmission[];
}> {
  if (USE_MOCK) {
    await delay();
    return { textSubmissions, audioSubmissions, imageSubmissions };
  }
  return request.get('/api/admin/data-collection');
}

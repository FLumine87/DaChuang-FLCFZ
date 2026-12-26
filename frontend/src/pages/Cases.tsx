import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ClipboardList,
  FileText,
  Lock,
  Phone,
  RefreshCw,
  ShieldCheck,
  UserRound,
} from 'lucide-react';
import LuminaOrb from '../components/LuminaOrb';
import {
  type PersonalScreeningRecord,
  type WarningEvent,
  type PersonalTimelineEvent,
  type UserProfile,
} from '../data/mockData';
import {
  generatePersonalArchiveSummary,
  getCases,
  getMyAccount,
  getPersonalSupplements,
  type PersonalArchiveSummary,
  type PersonalSupplement,
} from '../services/mockApi';
import { getCurrentSession, getDisplayName } from '../auth/session';
import AlertBadge from '../components/AlertBadge';
import { RiskBadge } from '../components/RiskSummaryCard';
import { riskLabels, useRiskSummary, type RiskLevel } from '../services/riskSummary';

/*
 * 我的心理档案
 * ============
 * 版式按「纸质档案袋里的那张表」来做，而不是三张信息卡：
 *   · 表头：建档日期 / 姓名与院系，像档案封面
 *   · 基本信息：标签在左、值在右的两列表格，带分隔线
 *   · 档案状态：等级、量表/多模态/预警事件数、最近更新，做成右侧一竖栏
 *   · 记录明细：真正的 <table>，有表头、有对齐、有操作列
 *   · 关键时间线：日期用等宽字，事件按时间倒序
 *
 * 为什么不用"气泡卡片"：三张并列的卡片读起来像仪表盘，看不出"这是一份档案"。
 * 档案的本质是**有栏目、有表格、有留痕**，所以这里全用表格和分栏。
 */

/** 取一串日期里最早的一个（YYYY-MM-DD） */
function earliestDate(dates: (string | undefined)[]): string {
  const clean = dates
    .map((d) => String(d ?? '').trim())
    .filter((d) => /^\d{4}-\d{2}-\d{2}/.test(d))
    .map((d) => d.slice(0, 10))
    .sort();
  return clean[0] ?? '';
}

const LEVEL_TEXT: Record<string, string> = {
  green: '正常',
  yellow: '关注',
  orange: '警告',
  red: '高危',
};

const SCALE_TEXT: Record<string, string> = {
  'PHQ-9': '情绪筛查',
  'GAD-7': '焦虑筛查',
  ISI: '睡眠评估',
  'PSS-10': '压力评估',
};

/**
 * 规则降级摘要：AI 摘要不可用时使用，没有完成量表时返回 null。
 * 取最近一次完成的量表 → 与同名量表上一次对比 → 未处理预警 → 分级建议。
 */
function buildSummary(
  records: PersonalScreeningRecord[],
  warnings: WarningEvent[],
  overallLevel?: RiskLevel,
): string[] | null {
  const completed = records
    .filter((item) => item.status === 'completed')
    .sort((a, b) => String(b.date).localeCompare(String(a.date)));
  const latest = completed[0];
  if (!latest) return null;

  const lines: string[] = [];
  const scaleName = SCALE_TEXT[latest.questionnaire] ?? latest.questionnaire;
  lines.push(
    `最近一次${scaleName}（${latest.date}）得分 ${latest.score}/${latest.maxScore}，处于「${LEVEL_TEXT[latest.level] ?? latest.level}」区间。`,
  );

  /* 单条量表的等级与「近 30 天综合风险」可能不同（最近一次可能刚好是绿色，
     但 30 天内其他量表偏高）。摘要要说清以哪个为准，否则会和档案状态打架。 */
  const overall = overallLevel ?? latest.level;
  if (overallLevel && overallLevel !== latest.level) {
    lines.push(
      `不过按近 30 天的全部记录，综合风险为「${riskLabels[overallLevel] ?? overallLevel}」，以这一整体判断为准。`,
    );
  }

  const previous = completed.find(
    (item) => item.id !== latest.id && item.questionnaire === latest.questionnaire,
  );
  if (previous) {
    const delta = latest.score - previous.score;
    lines.push(
      delta === 0
        ? `与上一次同名量表（${previous.date}）相比持平。`
        : `与上一次同名量表（${previous.date}）相比${delta > 0 ? '上升' : '下降'} ${Math.abs(delta)} 分。`,
    );
  } else {
    lines.push('这是该量表在当前档案里的第一条完整记录，后续可以做同量表复测来观察变化。');
  }

  const openWarnings = warnings.filter((item) => item.status !== 'resolved');
  if (openWarnings.length > 0) {
    const latestWarning = openWarnings[0];
    const suggestion = (latestWarning.suggestion || '建议按预警页的提示跟进').replace(/[。！？!?；;]+$/, '');
    lines.push(
      `目前还有 ${openWarnings.length} 条未处理预警；最近一条是「${latestWarning.title}」（${latestWarning.createdAt}），${suggestion}。`,
    );
  } else {
    lines.push('目前没有未处理的预警记录。');
  }

  if (overall === 'red' || overall === 'orange') {
    lines.push('建议优先联系学校心理中心、咨询师或医疗专业人员，先安排一次面对面的支持。');
  } else if (overall === 'yellow') {
    lines.push('建议保持规律记录，并在 1–2 周内用同一份量表复测一次；若持续加重，及时联系专业人员。');
  } else {
    lines.push('当前结果较平稳，保持现有节奏即可；下次想了解变化时再做一次同量表复测。');
  }

  return lines;
}

/** 表格里统一的小字号 */
const tdCls = 'px-4 py-2.5 text-[12.5px] text-slate-700';
const thCls =
  'px-4 py-2 text-left text-[11px] font-medium uppercase tracking-wider text-slate-400';

/** 基本信息的一行：标签 + 值 */
function Field({
  label,
  value,
  mono,
}: {
  label: string;
  value: string;
  mono?: boolean;
}) {
  const empty = !value || value === '—';

  return (
    <div className="flex items-baseline gap-3 px-5 py-2.5">
      <span className="w-20 shrink-0 text-[12px] text-slate-400">{label}</span>
      <span
        className={`min-w-0 flex-1 break-words text-[13px] ${
          empty ? 'text-slate-300' : 'text-slate-800'
        } ${mono && !empty ? 'tabular-nums' : ''}`}
      >
        {empty ? '未填写' : value}
      </span>
    </div>
  );
}

/** 区块标题条 */
function SectionTitle({
  icon: Icon,
  title,
  extra,
  hint,
}: {
  icon: typeof UserRound;
  title: string;
  extra?: string;
  /** 标题下一句说明，用来交代这个区块和相邻区块的分工（避免几块看着像同一件事） */
  hint?: string;
}) {
  return (
    <div className="flex items-start justify-between gap-3 border-b border-slate-200 bg-slate-50 px-5 py-2.5">
      <div className="min-w-0">
        <h3 className="flex items-center gap-2 text-[12.5px] font-semibold uppercase tracking-wider text-slate-600">
          <Icon className="h-3.5 w-3.5 shrink-0 text-slate-400" />
          {title}
        </h3>
        {hint && <p className="mt-1 pl-5 text-[11px] leading-4 text-slate-400">{hint}</p>}
      </div>
      {extra && <span className="shrink-0 text-[11px] tabular-nums text-slate-400">{extra}</span>}
    </div>
  );
}


const SUP_MODALITY: Record<string, string> = { text: '文字', audio: '语音', image: '照片' };

/** 检索记录的摘要：文字取原文，语音/照片取文件名或描述 */
function supplementSummary(item: PersonalSupplement): string {
  if (item.kind === 'text') return (item.text || '').trim() || '（空文本）';
  return item.filename || item.description || '（媒体文件）';
}

/** 预警状态 → 人话 */
function alertStatusLabel(status: WarningEvent['status']): string {
  return status === 'resolved' ? '已处置' : status === 'tracking' ? '跟踪中' : '待处置';
}

/** 同一筛查可能挂着多条预警（量表 / 多模态 / 复核），合并成一个汇总徽标，避免一行刷屏 */
function alertSummaryLabel(list: WarningEvent[]): string {
  if (list.length === 1) return `预警 · ${alertStatusLabel(list[0].status)}`;
  const open = list.filter((a) => a.status !== 'resolved').length;
  return open > 0 ? `预警 ${list.length} 条 · ${open} 条待处置` : `预警 ${list.length} 条 · 均已处置`;
}

/** 鼠标悬停时仍能看到每一条预警的来源与状态 */
function alertSummaryTitle(list: WarningEvent[]): string {
  return list.map((a) => `${a.id} · ${a.title}（${alertStatusLabel(a.status)}）`).join('\n');
}

export default function Cases() {
  const [screeningRecords, setScreeningRecords] = useState<PersonalScreeningRecord[]>([]);
  const [warningEvents, setWarningEvents] = useState<WarningEvent[]>([]);
  const [personalTimeline, setPersonalTimeline] = useState<PersonalTimelineEvent[]>([]);
  const [userProfile, setUserProfile] = useState<UserProfile>({
    name: '—', age: 0, gender: '', campus: '', major: '', stage: '', emergencyContact: '',
  });
  const [avatar, setAvatar] = useState('');
  const [loading, setLoading] = useState(false);
  /* 检索记录（文字/语音/照片）：与「筛查记录」页同一份数据 */
  const [supplements, setSupplements] = useState<PersonalSupplement[]>([]);
  /* 下方明细表的切换：量表 / 检索 */
  const [recordTab, setRecordTab] = useState<'screening' | 'retrieval'>('screening');
  const [aiSummary, setAiSummary] = useState<PersonalArchiveSummary | null>(null);
  const [summaryLoading, setSummaryLoading] = useState(true);
  const summaryBusy = summaryLoading || aiSummary?.status === 'pending';

  useEffect(() => {
    (async () => {
      try {
        setLoading(true);
        const data = await getCases();
        setScreeningRecords(data.screeningRecords ?? []);
        setWarningEvents(data.warningEvents ?? []);
        setPersonalTimeline(data.personalTimeline ?? []);
        if (data.userProfile) {
          // 个人端名称与登录时输入的用户名一致，避免演示资料中的姓名覆盖当前账号。
          const signedInUsername = getCurrentSession()?.username;
          const fallback = getDisplayName();
          const name = data.userProfile.name;
          setUserProfile({
            ...data.userProfile,
            name: signedInUsername || fallback || name || '—',
          });
        }
        // 检索记录单独取一次（档案主接口只回量表），失败不影响其余区块
        try {
          setSupplements(await getPersonalSupplements());
        } catch {
          setSupplements([]);
        }
      } catch (e) {
        console.error('加载档案失败', e);
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  useEffect(() => {
    let active = true;
    setSummaryLoading(true);
    void generatePersonalArchiveSummary()
      .then(value => { if (active) setAiSummary(value); })
      .catch(() => { if (active) setAiSummary({ status: 'unavailable', message: '摘要服务暂时无法连接' }); })
      .finally(() => { if (active) setSummaryLoading(false); });
    return () => { active = false; };
  }, []);

  async function refreshAiSummary(refresh = true) {
    setSummaryLoading(true);
    const value = await generatePersonalArchiveSummary(refresh);
    setAiSummary(value);
    setSummaryLoading(false);
  }

  useEffect(() => {
    if (aiSummary?.status !== 'pending') return;
    let active = true;
    let timer = 0;
    const poll = async () => {
      // 等本次请求结束后再决定下一次，避免重叠请求和 pending→pending 停止。
      const value = await generatePersonalArchiveSummary(false);
      if (!active) return;
      setAiSummary(value);
      if (value.status === 'pending') {
        timer = window.setTimeout(poll, 1500);
      } else {
        setSummaryLoading(false);
      }
    };
    timer = window.setTimeout(poll, 1500);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [aiSummary?.status]);

  // 头像独立取一次，并跟随设置页的更新事件同步
  useEffect(() => {
    let active = true;
    const apply = (value: string) => { if (active) setAvatar(value); };
    getMyAccount()
      .then((account) => apply(account?.avatar || ''))
      .catch(() => {});
    const onAvatar = (event: Event) => apply((event as CustomEvent<string>).detail || '');
    window.addEventListener('account-avatar-updated', onAvatar);
    return () => {
      active = false;
      window.removeEventListener('account-avatar-updated', onAvatar);
    };
  }, []);

  const openedAt = earliestDate([
    ...screeningRecords.map((r) => r.date),
    ...personalTimeline.map((t) => t.date),
  ]);

  /* 当前等级与「预警中心 · 近期综合风险」同一个口径：直接复用它的数据源。
     只取"最近一条筛查"是不对的 —— 最近一次可能是绿色，但 30 天内其他量表偏高，
     综合结论应为橙色，两处会互相矛盾。 */
  const risk = useRiskSummary();

  /* 规则降级摘要：仅在 AI 不可用时显示，并用综合等级兜住「单条 vs 整体」的差异 */
  const summary = buildSummary(screeningRecords, warningEvents, risk.data?.level);

  const latest = screeningRecords[0];
  const latestLevel = risk.data?.level ?? latest?.level ?? warningEvents[0]?.level ?? 'green';

  /* 预警按来源建索引：量表看 screeningId，检索记录看 analysis.alertId。
     这样在原表格的行上就能直接标出"这条产生了预警"，不必再单列一张预警表。 */
  const alertsByScreen = useMemo(() => {
    const map = new Map<string, WarningEvent[]>();
    for (const a of warningEvents) {
      if (!a.screeningId) continue;
      const list = map.get(a.screeningId) ?? [];
      list.push(a);
      map.set(a.screeningId, list);
    }
    return map;
  }, [warningEvents]);

  const alertsById = useMemo(() => {
    const map = new Map<string, WarningEvent>();
    for (const a of warningEvents) map.set(a.id, a);
    return map;
  }, [warningEvents]);

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      {/* ==================== 档案封面 ==================== */}
      <div className="ui-card overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-[0_1px_2px_rgba(16,24,40,0.04)]">
        <div className="flex flex-wrap items-start justify-between gap-5 p-6">
          <div className="flex min-w-0 items-start gap-4">
            {/* 照片位 */}
            <div className="grid h-16 w-14 shrink-0 place-items-center overflow-hidden rounded-md border border-slate-200 bg-gradient-to-b from-slate-50 to-slate-100">
              {avatar ? (
                <img src={avatar} alt="头像" className="h-full w-full object-cover" />
              ) : (
                <span className="text-[22px] font-semibold text-slate-400">
                  {(userProfile.name || '—').slice(0, 1)}
                </span>
              )}
            </div>

            <div className="min-w-0">
              <p className="text-[11px] uppercase tracking-[0.18em] text-slate-400">
                心理健康档案
              </p>
              <h1 className="mt-1 text-[24px] font-semibold leading-tight text-slate-900">
                {userProfile.name || '—'}
              </h1>
              <p className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12.5px] text-slate-500">
                {[userProfile.gender, userProfile.age ? `${userProfile.age} 岁` : '',
                  userProfile.campus, userProfile.stage]
                  .filter(Boolean)
                  .join(' · ') || '资料待完善'}
              </p>
            </div>
          </div>

          {/* 建档日期 */}
          <div className="shrink-0 text-right">
            <p className="text-[10.5px] uppercase tracking-wider text-slate-400">建档日期</p>
            <p className="font-mono text-[12.5px] text-slate-600">{openedAt || '—'}</p>
          </div>
        </div>
      </div>

      {/* ==================== 档案摘要（AI 综合量表、多模态、预警与风险） ==================== */}
      <div className="ui-card ai-surface overflow-hidden rounded-2xl border bg-white">
        <div className="flex items-start justify-between gap-3 border-b border-primary-100/60 bg-white/40 px-5 py-3 dark:bg-transparent">
          <div>
            <h3 className="flex items-center gap-2 text-[13px] font-semibold tracking-wide text-slate-700">
              <LuminaOrb size={18} state={summaryBusy ? 'thinking' : 'idle'} />档案摘要
              <Link to="/personal/me/kg" className="ml-2 text-primary-600">生活回顾 →</Link>
            </h3>
            <p className="mt-1 pl-5 text-[11px] text-slate-400">综合近30天量表与多模态记录、预警及近30天综合风险</p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <span className="text-[11px] text-slate-400">
              {summaryBusy ? 'AI 生成中' : aiSummary?.status === 'ready' ? 'AI 综合摘要' : '规则摘要'}
            </span>
            <button type="button" aria-label="重新生成档案摘要" disabled={summaryBusy}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-[11px] text-slate-600 hover:border-primary-300 disabled:opacity-50"
              onClick={() => void refreshAiSummary()}>
              <RefreshCw className={`h-3 w-3 ${summaryBusy ? 'animate-spin' : ''}`} />重新生成
            </button>
          </div>
        </div>
        {summaryBusy ? (
          <div className="space-y-3 px-5 py-6" role="status">
            <p className="text-[13px] text-slate-500">{aiSummary?.status === 'pending' ? '已有摘要生成任务正在进行，正在自动获取结果…' : 'AI 正在综合分析近期量表、多模态记录、预警与风险…'}</p>
            <div className="h-3 w-11/12 animate-pulse rounded bg-slate-100" />
            <div className="h-3 w-4/5 animate-pulse rounded bg-slate-100" />
          </div>
        ) : aiSummary?.status === 'ready' ? (
          <div className="space-y-4 px-5 py-4 text-[13px] leading-6 text-slate-600">
            <div className="flex flex-wrap gap-2 text-[11px] text-slate-400">
              <span>近 {aiSummary.coverage?.windowDays ?? 30} 天</span>
              <span>量表 {aiSummary.coverage?.scaleRecords ?? 0} 条</span>
              <span>多模态 {aiSummary.coverage?.multimodalRecords ?? 0} 条</span>
              <span>预警 {aiSummary.coverage?.warnings ?? 0} 条</span>
            </div>
            <p className="text-[14px] leading-7 text-slate-700">{aiSummary.overview}</p>
            <ul className="space-y-2">
              {(aiSummary.highlights ?? []).map((line, index) => (
                <li key={index} className="flex gap-2">
                  <span aria-hidden="true" className="mt-2 h-1 w-1 shrink-0 rounded-full bg-primary-400" />
                  <span>{line}</span>
                </li>
              ))}
            </ul>
            <div className="rounded-xl bg-primary-50 px-4 py-3 text-primary-900">
              <span className="mr-2 font-medium">建议</span>{aiSummary.suggestion}
            </div>
            <p className="text-[11px] leading-5 text-slate-400">AI 根据近期记录生成，仅供自我了解，不构成诊断。{aiSummary.generatedAt ? `生成于 ${aiSummary.generatedAt}` : ''}</p>
          </div>
        ) : summary ? (
          <div className="space-y-2.5 px-5 py-4 text-[13px] leading-6 text-slate-600">
            <p className="rounded-lg bg-amber-50 px-3 py-2 text-[12px] text-amber-800">
              {aiSummary?.message || 'AI 摘要暂不可用'}，以下为规则摘要，不是大模型生成。
            </p>
            {summary.map((line, index) => (
              <p key={index} className="flex gap-2">
                <span aria-hidden="true" className="mt-2 h-1 w-1 shrink-0 rounded-full bg-slate-300" />
                <span>{line}</span>
              </p>
            ))}
          </div>
        ) : (
          <p className="px-5 py-10 text-center text-[12.5px] leading-6 text-slate-400">
            {aiSummary?.message || '还没有可用于生成摘要的近期记录。'}
            <br />{aiSummary?.status === 'empty' ? '完成量表或多模态记录后即可生成。' : '可点击重新生成，或先完成一次筛查。'}
          </p>
        )}
      </div>

      {/* ==================== 基本信息 + 档案状态 ==================== */}
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,300px)]">
        <div className="ui-card overflow-hidden rounded-2xl border border-slate-200 bg-white">
          <SectionTitle icon={UserRound} title="基本信息" />
          <div className="divide-y divide-slate-100">
            <Field label="姓名" value={userProfile.name} />
            <Field label="性别" value={userProfile.gender} />
            <Field label="年龄" value={userProfile.age ? `${userProfile.age} 岁` : ''} mono />
            <Field label="院系" value={userProfile.campus} />
            <Field label="专业" value={userProfile.major} />
            <Field label="年级" value={userProfile.stage} />
            <div className="flex items-baseline gap-3 px-5 py-2.5">
              <span className="flex w-20 shrink-0 items-center gap-1 text-[12px] text-slate-400">
                <Phone className="h-3 w-3" />
                紧急联系
              </span>
              <span
                className={`min-w-0 flex-1 break-words text-[13px] tabular-nums ${
                  userProfile.emergencyContact ? 'text-slate-800' : 'text-slate-300'
                }`}
              >
                {userProfile.emergencyContact || '未填写'}
              </span>
            </div>
          </div>
          <div className="border-t border-slate-100 bg-slate-50/60 px-5 py-2.5">
            <p className="text-[11px] leading-5 text-slate-400">
              档案内容随筛查与记录自动更新。可以在
              <Link
                to="/personal/settings"
                className="mx-1 font-medium text-primary-600 hover:text-primary-700"
              >
                账号设置
              </Link>
              里补全或修改基本信息。
            </p>
          </div>
        </div>

        {/* 档案状态 */}
        <div className="space-y-6">
          <div className="ui-card overflow-hidden rounded-2xl border border-slate-200 bg-white">
            <SectionTitle icon={ShieldCheck} title="档案状态" />
            <div className="divide-y divide-slate-100">
              <div className="flex items-center justify-between gap-3 px-5 py-3">
                <span className="text-[12px] text-slate-400">当前等级</span>
                {/* 用与「预警中心 · 近期综合风险」同一套等级与措辞，
                    否则同一个账号在两处看到"警告"和"建议人工复核"两种说法。 */}
                <RiskBadge level={latestLevel} />
              </div>
              <div className="flex items-center justify-between px-5 py-3">
                <span className="text-[12px] text-slate-400">量表次数</span>
                <span className="text-[13px] font-medium tabular-nums text-slate-800">
                  {screeningRecords.length}
                </span>
              </div>
              <div className="flex items-center justify-between px-5 py-3">
                <span className="text-[12px] text-slate-400">多模态记录</span>
                <span className="text-[13px] font-medium tabular-nums text-slate-800">
                  {supplements.length}
                </span>
              </div>
              <div className="flex items-center justify-between px-5 py-3">
                <span className="text-[12px] text-slate-400">预警事件</span>
                <span className="text-[13px] font-medium tabular-nums text-slate-800">
                  {warningEvents.length}
                </span>
              </div>
              <div className="flex items-center justify-between gap-3 px-5 py-3">
                <span className="shrink-0 text-[12px] text-slate-400">最近量表</span>
                <span className="min-w-0 truncate text-right text-[12px] text-slate-600">
                  {latest ? `${latest.questionnaire} ${latest.score}/${latest.maxScore}` : '—'}
                </span>
              </div>
              <div className="flex items-center justify-between px-5 py-3">
                <span className="text-[12px] text-slate-400">最近更新</span>
                <span className="font-mono text-[12px] text-slate-600">
                  {latest?.date?.slice(0, 10) ?? '—'}
                </span>
              </div>
            </div>
            <div className="border-t border-slate-100 bg-slate-50/60 px-5 py-2.5">
              <p className="text-[11px] leading-5 text-slate-400">
                当前等级取自
                <Link to="/personal/alerts" className="mx-1 font-medium text-primary-600 hover:text-primary-700">
                  预警中心
                </Link>
                的「近期综合风险」，按近 30 天记录综合得出
                {risk.data ? `（覆盖 ${risk.data.coverage.dimension_count}/${risk.data.dimensions.length} 个维度 · ${risk.data.coverage.records} 条记录）` : ''}
                ，与下方单条记录的等级不是一回事。
              </p>
            </div>
          </div>

          <div className="ui-card rounded-2xl border border-slate-200 bg-white p-5">
            <p className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider text-slate-400">
              <Lock className="h-3 w-3" />
              保管说明
            </p>
            <p className="mt-2 text-[12px] leading-6 text-slate-500">
              本档案仅本人与值班咨询师可见。记录用于连续性评估，
              不作为诊断结论；需要专业判断时会转介人工复核。
            </p>
          </div>
        </div>
      </div>

      {/* ==================== 筛查记录：量表 / 检索，预警附在条目上 ==================== */}
      <div className="ui-card overflow-hidden rounded-2xl border border-slate-200 bg-white">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-slate-50 px-5 py-2.5">
          <h3 className="flex items-center gap-2 text-[12.5px] font-semibold uppercase tracking-wider text-slate-600">
            <ClipboardList className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            筛查记录
          </h3>
          {/* 量表 / 检索 切换：两类记录都挂在"筛查记录"名下，用切换代替并列两张表 */}
          <div className="flex items-center gap-0.5 rounded-lg border border-slate-200 bg-white p-0.5">
            {([
              ['screening', '量表', screeningRecords.length],
              ['retrieval', '检索', supplements.length],
            ] as const).map(([key, label, n]) => {
              const active = recordTab === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setRecordTab(key)}
                  aria-pressed={active}
                  className={`flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11.5px] font-medium transition-colors ${
                    active ? 'bg-primary-500 text-white shadow-sm' : 'text-slate-500 hover:bg-slate-50'
                  }`}
                >
                  {label}
                  <span className={`tabular-nums ${active ? 'text-white/80' : 'text-slate-400'}`}>{n}</span>
                </button>
              );
            })}
          </div>
        </div>

        {recordTab === 'screening' ? (
          screeningRecords.length === 0 ? (
            <p className="px-5 py-10 text-center text-[12.5px] text-slate-400">
              还没有筛查记录。完成一次心理筛查后，结果会登记在这里。
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[560px] border-collapse">
                <thead>
                  <tr className="border-b border-slate-200 bg-white">
                    <th className={thCls}>日期</th>
                    <th className={thCls}>量表</th>
                    <th className={thCls}>得分</th>
                    <th className={thCls}>等级</th>
                    <th className={`${thCls} text-right`}>操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {screeningRecords.map((item) => {
                    const linked = alertsByScreen.get(item.id) ?? [];
                    return (
                      <tr key={item.id} className="transition-colors hover:bg-slate-50/70">
                        <td className={`${tdCls} whitespace-nowrap font-mono text-slate-500`}>
                          {item.createdAt ?? item.date}
                        </td>
                        <td className={tdCls}>{item.questionnaire}</td>
                        <td className={`${tdCls} whitespace-nowrap tabular-nums`}>
                          {item.score}
                          <span className="text-slate-400">/{item.maxScore}</span>
                        </td>
                        <td className={tdCls}>
                          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                            <AlertBadge level={item.level} size="sm" />
                            {/* 这次筛查产生的预警，合并成一个汇总徽标挂在这一行上 */}
                            {linked.length > 0 && (
                              <Link
                                to="/personal/alerts"
                                title={alertSummaryTitle(linked)}
                                className="inline-flex items-center gap-1 text-[11px] font-medium text-danger-600 hover:underline"
                              >
                                <AlertTriangle className="h-3 w-3" />
                                {alertSummaryLabel(linked)}
                              </Link>
                            )}
                          </div>
                        </td>
                        <td className={`${tdCls} whitespace-nowrap text-right`}>
                          <Link
                            to={`/personal/screening?record=${encodeURIComponent(item.id)}`}
                            className="text-[12px] font-medium text-primary-600 hover:text-primary-700"
                          >
                            查看详情
                          </Link>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )
        ) : supplements.length === 0 ? (
          <p className="px-5 py-10 text-center text-[12.5px] text-slate-400">
            还没有检索记录。在「心理筛查分析」里写下文字、录一段语音或上传照片后，
            系统会同步做一次检索，结果登记在这里。
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[600px] border-collapse">
              <thead>
                <tr className="border-b border-slate-200 bg-white">
                  <th className={thCls}>时间</th>
                  <th className={thCls}>类型</th>
                  <th className={thCls}>内容</th>
                  <th className={thCls}>等级</th>
                  <th className={`${thCls} text-right`}>操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {supplements.map((item) => {
                  const linked = item.analysis?.alertId ? alertsById.get(item.analysis.alertId) : undefined;
                  return (
                    <tr key={item.id} className="transition-colors hover:bg-slate-50/70">
                      <td className={`${tdCls} whitespace-nowrap font-mono text-slate-500`}>
                        {item.createdAt ?? '—'}
                      </td>
                      <td className={tdCls}>
                        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600">
                          {SUP_MODALITY[item.kind] ?? item.kind}
                        </span>
                      </td>
                      <td className={`${tdCls} max-w-[300px] truncate`} title={supplementSummary(item)}>
                        {supplementSummary(item)}
                      </td>
                      <td className={tdCls}>
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                          <AlertBadge level={item.analysis?.level ?? 'unknown'} size="sm" />
                          {linked && (
                            <Link
                              to="/personal/alerts"
                              title={`${linked.id} · ${linked.title}`}
                              className="inline-flex items-center gap-1 text-[11px] font-medium text-danger-600 hover:underline"
                            >
                              <AlertTriangle className="h-3 w-3" />
                              预警 · {alertStatusLabel(linked.status)}
                            </Link>
                          )}
                        </div>
                      </td>
                      <td className={`${tdCls} whitespace-nowrap text-right`}>
                        <Link
                          to={`/personal/screening?tab=retrieval&assessmentSupplementId=${item.id}`}
                          className="text-[12px] font-medium text-primary-600 hover:text-primary-700"
                        >
                          查看结论
                        </Link>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* ==================== 档案说明 ==================== */}
      <div className="rounded-2xl border border-dashed border-slate-200 bg-slate-50/60 p-5">
        <p className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider text-slate-400">
          <FileText className="h-3 w-3" />
          档案说明
        </p>
        <ul className="mt-2.5 space-y-1.5 text-[12px] leading-6 text-slate-500">
          <li>· 保持每周至少 2 次记录，连续性越完整，检索与建议越贴近您的实际情况。</li>
          <li>· 出现红色预警时不要独自承受，优先联系可信赖的同伴或学校心理支持资源。</li>
          <li>· 连续 7 天执行行动计划后，再回看趋势变化并做下一轮调整。</li>
        </ul>
      </div>

      {loading && (
        <p className="text-center text-[12px] text-slate-400">正在读取档案…</p>
      )}
    </div>
  );
}

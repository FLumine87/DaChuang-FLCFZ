import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import { usePageActive } from '../../services/pageActivity';
import { RetainedView } from '../../components/RetainedWorkspace';
import { Activity, ArrowRight, Bell, Check, ChevronRight, ClipboardCheck, FileText, Image,
  Loader2, Mic, Play, Search, ShieldCheck, Sparkles, Users, X } from 'lucide-react';
import { analyseCase, loadCase, loadWorkspace, saveTask, startRun, type CaseDetail, type Scope,
  type Subject, type Task, type Workspace } from '../../services/workspaceApi';
import { USE_MOCK } from '../../services/http';
import { riskLabels } from '../../services/riskSummary';
import RiskSummaryCard from '../../components/RiskSummaryCard';
import LuminaOrb from '../../components/LuminaOrb';
import OfflineBackendNotice from '../components/OfflineBackendNotice';
import AdminAlerts from './AdminAlerts';
import './agent-workspace.css';

const levels: Record<string, string> = { red: riskLabels.red, orange: riskLabels.orange, yellow: riskLabels.yellow, green: riskLabels.green, unknown: riskLabels.unknown };
const states: Record<string, string> = { proposed: '待审核', confirmed: '已分配', modified: '已调整', completed: '已完成', rejected: '已拒绝' };
const actions: Record<string, string> = { confirm: '确认并分配', modify: '修改并分配', reject: '拒绝草案', complete: '完成任务', followup: '记录随访' };
const aiLabels: Record<string, string> = {
  generated: 'AI 已生成', disabled: '模型未开启', not_configured: '未配置密钥',
  unavailable: 'AI 暂不可用', live_rules: '仅规则', no_data: '窗口无数据',
  rules: '规则生成',
};
function AiBadge({ status }: { status?: string }) {
  const key = status || 'unavailable';
  return <span className={`aw-ai-badge ${key}`}>{aiLabels[key] || 'AI 暂不可用'}</span>;
}
function AiList({ title, items, empty }: { title: string; items?: string[]; empty?: string }) {
  return <div className="aw-ai-list"><h4>{title}</h4>
    {items?.length ? <ul>{items.map((item, index) => <li key={index}>{item}</li>)}</ul>
      : <p className="aw-ai-empty">{empty || '暂无'}</p>}
  </div>;
}
function message(e: unknown) { return e instanceof Error ? e.message : '请求失败，请重试'; }
function date(value: string) { return new Date(value).toLocaleString('zh-CN', { hour12: false }); }
function assetPath(value?: string) { return value?.startsWith('/') ? import.meta.env.BASE_URL.replace(/\/$/, '') + value : value; }
function dialogKeys(event: KeyboardEvent<HTMLElement>, close: () => void) {
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); }
  if (event.key !== 'Tab') return;
  const nodes = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled),summary,a[href],audio[controls]'));
  const first = nodes[0], last = nodes[nodes.length - 1];
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
}

export default function AgentWorkspaceV2() {
  const pageActive = usePageActive();
  const [searchParams, setSearchParams] = useSearchParams();
  const deepCase = searchParams.get('caseId');
  const scope: Scope = 'live';
  const requestedTab = searchParams.get('tab');
  const tab = requestedTab && ['overview', 'alerts', 'tasks', 'trace'].includes(requestedTab) ? requestedTab : 'overview';
  const detailScope: Scope = tab === 'alerts' ? 'live' : scope;
  function changeView(values: { tab?: string; scope?: Scope; clearCase?: boolean }) {
    const next = new URLSearchParams(searchParams);
    if (values.tab) next.set('tab', values.tab);
    if (values.scope) next.set('scope', values.scope);
    if (values.clearCase) {
      next.delete('caseId');
      next.set('scope', values.scope ?? scope);
    }
    setSearchParams(next, { replace: true });
  }
  const [days, setDays] = useState(90);
  const [department, setDepartment] = useState('all');
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [keyword, setKeyword] = useState('');
  const [detail, setDetail] = useState<CaseDetail | null>(null);
  const [detailError, setDetailError] = useState('');
  const [detailOpen, setDetailOpen] = useState(false);
  const [caseBusy, setCaseBusy] = useState(false);
  const [caseRunError, setCaseRunError] = useState('');
  const [editing, setEditing] = useState<{ task: Task; action: string } | null>(null);
  const [notice, setNotice] = useState('');
  const generation = useRef(0);
  const detailGeneration = useRef(0);
  const dialogOrigin = useRef<HTMLElement | null>(null);
  const run = workspace?.latest_run;
  const aiReport = run?.ai_summary?.status === 'generated' ? run.ai_summary.summary : null;
  const groupReport = aiReport || run?.rule_summary;
  const screeningProfile = aiReport?.screening_profile || run?.rule_summary?.screening_profile;
  const groupReportTitle = aiReport ? 'AI 群体研判报告' : '群体研判报告';
  const caseDraft = detail?.assessment?.model_draft;
  /* 时间线合并量表筛查与多模态采集：只靠 detail.history 会漏掉文本/语音/图片。 */
  const caseTimeline = detail
    ? [
        ...detail.history.map((item) => ({
          key: `screening-${item.id}`,
          sort: item.date || '',
          kind: 'screening' as const,
          score: item.score,
          maxScore: item.max_score,
          title: item.questionnaire,
          content: '',
          at: item.date,
        })),
        ...(detail.materials || []).map((item, index) => {
          const content = item.text || item.analysis?.conclusion || '已采集';
          return {
            key: `material-${index}`,
            sort: item.createdAt || '',
            kind: 'material' as const,
            score: 0,
            maxScore: 0,
            title: item.title,
            content: content.length > 60 ? `${content.slice(0, 60)}…` : content,
            at: item.createdAt || '',
          };
        }),
      ].sort((a, b) => b.sort.localeCompare(a.sort))
    : [];

  useEffect(() => {
    if (!detailOpen || editing || !pageActive) return;
    const handleKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') {
        ++detailGeneration.current; setDetailOpen(false); dialogOrigin.current?.focus();
      } else if (event.key === 'Tab') {
        const drawer = document.querySelector('.aw-drawer');
        if (drawer && !drawer.contains(document.activeElement)) {
          event.preventDefault(); drawer.querySelector<HTMLElement>('button:not(:disabled)')?.focus();
        }
      }
    };
    document.addEventListener('keydown', handleKey);
    return () => document.removeEventListener('keydown', handleKey);
  }, [detailOpen, editing, pageActive]);

  useEffect(() => {
    if (USE_MOCK) {
      setLoading(false);
      return;
    }
    let disposed = false;
    const id = ++generation.current;
    setLoading(true); setError(''); setWorkspace(null); setDetailOpen(false);
    ++detailGeneration.current;
    loadWorkspace(scope).then(data => { if (!disposed && id === generation.current) setWorkspace(data); })
      .catch(e => { if (!disposed) setError(message(e)); })
      .finally(() => { if (!disposed) setLoading(false); });
    return () => { disposed = true; };
  }, [scope]);

  useEffect(() => {
    if (USE_MOCK) return;
    const subject = deepCase;
    if (!subject) return;
    let disposed = false;
    setDetailOpen(true); setDetailError(''); setCaseRunError(''); setDetail(null);
    loadCase('live', subject).then(data => { if (!disposed) setDetail(data); })
      .catch(e => { if (!disposed) setDetailError(message(e)); });
    return () => { disposed = true; };
  }, [deepCase]);

  const analyse = async (daysOverride?: number) => {
    const runDays = daysOverride ?? days;
    if (daysOverride) setDays(daysOverride);
    const id = generation.current;
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await startRun(scope, runDays, department);
      if (id === generation.current) { setWorkspace(result); changeView({ tab: 'overview' }); setNotice('本次研判已保存，任务草案等待人工审核。'); }
    } catch (e) { setError(message(e)); } finally { setBusy(false); }
  };
  const openCase = async (subject: string) => {
    dialogOrigin.current = document.activeElement as HTMLElement;
    const id = ++detailGeneration.current;
    setDetailOpen(true); setDetail(null); setDetailError(''); setCaseRunError('');
    try { const data = await loadCase(detailScope, subject); if (id === detailGeneration.current) setDetail(data); }
    catch (e) { if (id === detailGeneration.current) setDetailError(message(e)); }
  };
  const closeCase = () => { ++detailGeneration.current; setDetailOpen(false); dialogOrigin.current?.focus(); };
  const runIndividual = async () => {
    if (!detail) return;
    const id = detailGeneration.current;
    setCaseBusy(true); setCaseRunError('');
    try {
      const result = await analyseCase(detailScope, detail.subject);
      if (id === detailGeneration.current) setDetail(result);
      if (scope === detailScope) {
        const refreshed = await loadWorkspace(scope);
        if (id === detailGeneration.current) setWorkspace(refreshed);
      }
    } catch (e) { if (id === detailGeneration.current) setCaseRunError(message(e)); }
    finally { setCaseBusy(false); }
  };
  const saved = (task: Task) => {
    setWorkspace(current => current && ({ ...current, tasks: current.tasks.map(t => t.id === task.id ? task : t) }));
    setDetail(current => current && ({ ...current, tasks: current.tasks.map(t => t.id === task.id ? task : t) }));
    setEditing(null); setNotice('处理结果已保存到后端，刷新页面仍可查看。');
  };
  const subjects = (run?.subjects || []).filter(s => ['yellow','orange','red'].includes(s.alert_level) && `${s.ref} ${s.department}`.includes(keyword));
  const pending = workspace?.tasks.filter(t => t.state === 'proposed').length || 0;
  const active = workspace?.tasks.filter(t => ['confirmed', 'modified'].includes(t.state)).length || 0;

  const showWorkflow = tab !== 'alerts' && !USE_MOCK;

  return <div className="aw">
    {showWorkflow && <>
    <div className="aw-heading"><span className="aw-mode">{workspace?.model_available ? <><LuminaOrb size={15} />AI 辅助研判</> : <><span />规则研判</>}</span></div>
    <div className="aw-toolbar">
      <label>观察窗口<select disabled={busy} value={days} onChange={e => setDays(Number(e.target.value))}><option value={7}>最近 7 天</option><option value={30}>最近 30 天</option><option value={90}>最近 90 天</option></select></label>
      <label>院系范围<select disabled={busy} value={department} onChange={e => setDepartment(e.target.value)}><option value="all">全部院系</option>{(workspace?.departments || []).map(d => <option key={d}>{d}</option>)}</select></label>
      <button className="aw-primary" disabled={busy || loading} onClick={() => void analyse()}>{busy ? <Loader2 className="aw-spin" size={16} /> : <Play size={16} />} {busy ? '正在运行工具与生成任务…' : '启动群体研判'}</button>
    </div>
    <p className="aw-source">业务空间：量表与多模态证据按对象整理；缺少案例关联的记录按独立对象计数，不自动匹配姓名。</p>
    {error && <div className="aw-error" role="alert">{error}<button onClick={() => window.location.reload()}>重新加载</button></div>}
    </>}
    {notice && <div className="aw-notice" role="status"><Check size={15} />{notice}</div>}
    <div className="aw-tabs" role="group" aria-label="工作台视图">
      {[['overview', '群体研判', Users], ['alerts', '预警队列', Bell], ['tasks', `随访处置 · ${pending + active}`, ClipboardCheck], ['trace', '协作记录', Activity]].map(([id, label, Icon]) => {
        const I = Icon as typeof Users;
        return <button key={String(id)} aria-pressed={tab === id} disabled={busy} className={tab === id ? 'active' : ''} onClick={() => { closeCase(); changeView({ tab: String(id), scope: id === 'alerts' ? 'live' : undefined, clearCase: Boolean(deepCase) }); }}><I size={16} />{String(label)}</button>;
      })}{showWorkflow && <span className="aw-save">{run ? `上次运行 ${date(run.created_at)}` : '尚未生成研判'}</span>}
    </div>
    <RetainedView active={tab === 'alerts'}><section aria-label="预警队列"><p className="aw-source">按单条业务预警分配处理人、记录进展和查看处置历史。</p><AdminAlerts onOpenCase={code => void openCase(`screening-code:${code}`)} /></section></RetainedView>
    {tab !== 'alerts' && USE_MOCK && <OfflineBackendNotice feature="预警研判与处置" detail="群体研判、个案档案和随访任务需要连接主后端。" />}
    {showWorkflow && (loading ? <div className="aw-empty"><Loader2 className="aw-spin" />正在读取工作台…</div> : <>
      {tab === 'overview' && (run ? <>
        <div className="aw-summary-grid">
          <section className="aw-report"><div className="aw-section-title"><span className="aw-icon"><Activity size={18} /></span><h3>本次群体观察</h3><span className="aw-tag">历史快照</span></div>
            <p className="aw-conclusion">{run.summary}</p>
            <div className="aw-metrics"><div><strong>{run.total}</strong><span>分析对象</span></div><div><strong>{run.records}</strong><span>分析输入</span></div><div><strong className="aw-red">{run.priority_count}</strong><span>待关注对象</span></div><div><strong>{pending}</strong><span>待审核任务</span></div></div>
            <p className="aw-footnote">报告范围：{run.department === 'all' ? '全部院系' : run.department} / {run.days} 天 · 待审核任务为整个数据空间统计</p>
            <p className="aw-footnote">历史快照不随新记录自动变化；当前数据源可用对象：{workspace?.available_subjects ?? 0}。重新运行后生成新快照。</p>
            {run.total === 0 && <p className="aw-footnote">本次运行窗口没有分析输入{workspace?.latest_screening_date ? `（最近一条：${workspace.latest_screening_date.slice(0, 10)}）` : ''}，可放宽观察窗口后重试。</p>}
          </section>
          <section className="aw-distribution"><h3>预警分布</h3><p>依据已记录预警等级</p>
            {Object.keys(levels).map(level => <div className="aw-bar-row" key={level}><span><i className={`aw-dot ${level}`} />{levels[level]}</span><div className="aw-bar-track"><div className={level} style={{ width: `${(run.distribution[level] || 0) / Math.max(1, run.total) * 100}%` }} /></div><b>{run.distribution[level] || 0}</b></div>)}
            <small>{run.unlinked_count ? `${run.unlinked_count} 条记录缺少案例关联` : '当前范围内的对象已有稳定关联'}</small>
          </section>
        </div>
        {(run.ai_summary || groupReport) && <section className="aw-ai" aria-label={groupReportTitle}>
          <div className="aw-ai-head">
            <h3><Sparkles size={16} /> {groupReportTitle}</h3>
            <AiBadge status={!aiReport && groupReport ? 'rules' : run.ai_summary?.status} />
          </div>
          {groupReport ? <>
            {aiReport && <p className="aw-ai-meta">本次运行覆盖 {run.total} 位对象、{run.records} 条分析输入。报告生成于 {date(run.ai_summary?.generated_at || run.created_at)}。</p>}
            <h4 className="aw-ai-subtitle">总体观察</h4>
            <p className="aw-ai-overview">{groupReport.overview}</p>
            {screeningProfile && <>
              <h4 className="aw-ai-subtitle">群体筛查特征{aiReport && !aiReport.screening_profile ? '（规则统计）' : ''}</h4>
              <p className="aw-ai-overview">{screeningProfile}</p>
            </>}
            <div className="aw-ai-grid">
              <AiList title="数据要点" items={groupReport.key_findings} />
              <AiList title="待核查线索" items={groupReport.anomalies} empty="暂无待核查线索" />
              {(aiReport || groupReport.department_focus.length > 0) && <AiList title="院系关注" items={groupReport.department_focus} empty="暂无院系级关注点" />}
              <AiList title="管理建议" items={groupReport.suggested_actions} />
            </div>
            {!!groupReport.limits.length && <p className="aw-ai-note"><strong>数据局限</strong> {groupReport.limits.join(' ')}</p>}
            <p className="aw-ai-meta">
              {!aiReport && run.ai_summary?.status && `${aiLabels[run.ai_summary.status]}。 `}
              报告基于本次运行时的数据，可供工作人员安排复核。
            </p>
          </> : <p className="aw-ai-note">
            {run.ai_summary?.status === 'no_data'
              ? `当前观察窗口内没有已完成筛查${workspace?.latest_screening_date ? `（最近一条：${workspace.latest_screening_date.slice(0, 10)}）` : ''}，未调用 AI。`
              : '模型未开启或暂不可用，本次仅展示规则统计。'}
            {run.ai_summary?.status === 'no_data' && run.days < 90 && <button type="button" className="aw-link" onClick={() => void analyse(90)}>改用最近 90 天重新研判</button>}
          </p>}
        </section>}
        <section className="aw-list"><div className="aw-list-heading"><div><h3>重点复核名单 <span>{run.priority_count}</span></h3><p>按已有预警等级和同量表变化排序，点击进入个人档案。</p></div><label className="aw-search"><Search size={16} /><input aria-label="搜索案例或院系" placeholder="搜索案例或院系" value={keyword} onChange={e => setKeyword(e.target.value)} /></label></div>
          <div className="aw-table-wrap"><table><thead><tr><th>案例 / 所属院系</th><th>当前关注级别</th><th>量表与趋势</th><th>复核依据</th><th>资料</th><th>操作</th></tr></thead><tbody>{subjects.map(s => <tr key={s.subject}>
            <td><strong>{s.ref}</strong><small>{s.department}</small></td><td><Level value={s.alert_level} /></td><td>{s.score}/{s.max_score}<small>{s.delta === null ? '暂无可比历史' : `较上次 ${s.delta > 0 ? '+' : ''}${s.delta} 分`}</small></td>
            <td><span className="aw-reason">{s.reasons.join('；')}</span></td><td><MediaIcons media={s.media} /></td><td><button className="aw-link" onClick={() => openCase(s.subject)}>查看档案<ChevronRight size={14} /></button></td>
          </tr>)}</tbody></table></div>{!subjects.length && <div className="aw-empty">没有符合条件的案例。调整范围后重新分析。</div>}
        </section>
      </> : <div className="aw-start"><span className="aw-icon"><Users /></span><h3>从一批筛查，开始一次有依据的研判</h3><p>选择数据与观察窗口，工作流将依次整理证据、统计群体特征、筛选复核对象并生成任务草案。</p><button className="aw-primary" onClick={() => void analyse()} disabled={busy}><Play size={16} />启动群体研判</button><small>当前数据源可用对象：{workspace?.available_subjects ?? 0}</small></div>)}
      {tab === 'trace' && <section className="aw-trace"><h3>群体研判执行记录</h3><p>以下步骤由规则与 AI 辅助执行。个案的 AI 草案及引用可在个案档案查看。</p>
        {run?.trace.map((step, i) => <article key={step.tool}><span className="aw-step">{i + 1}</span><div><h4>{step.agent}<span className="aw-tag">已完成</span></h4><p>{step.summary}</p><code>{step.tool}</code><small>{date(step.at)}</small></div><Check size={18} /></article>)}
        {!run && <div className="aw-empty">启动一次研判后，这里将显示执行记录。</div>}
        {run && <details><summary>数据边界与不足</summary>{run.limits.map(l => <p key={l}>{l}</p>)}</details>}
      </section>}
      {tab === 'tasks' && <section className="aw-tasks"><div className="aw-list-heading"><div><h3>随访处置</h3><p>{pending} 条待审核 · {active} 条执行中。所有处理记录保存在后端。</p></div></div>
        {workspace?.tasks.map(task => <TaskCard key={task.id} task={task} onAction={action => setEditing({ task, action })} onCase={() => openCase(task.subject)} />)}
        {!workspace?.tasks.length && <div className="aw-empty">暂无任务。完成一次研判后，在此审核任务草案。</div>}
      </section>}
    </>)}
    {detailOpen && <div className="aw-overlay" onClick={closeCase}><section className="aw-drawer" role="dialog" aria-modal="true" aria-label="个人研判档案" onKeyDown={e => dialogKeys(e, closeCase)} onClick={e => e.stopPropagation()}><button autoFocus className="aw-close" aria-label="关闭档案" onClick={closeCase}><X /></button>
      {detailError ? <div role="alert" className="aw-error">{detailError}</div> : !detail ? <div className="aw-empty"><Loader2 className="aw-spin" />正在读取档案…</div> : <>
        <p className="aw-breadcrumb">个人档案 / 证据与处置</p><h2>{detail.ref}</h2><div className="aw-case-meta"><Level value={detail.alert_level} /><span>{detail.department}</span><span>{detail.questionnaire}</span></div>
        {detail.case_code && <RiskSummaryCard caseId={detail.case_code} />}
        <div className="aw-case-lead"><ShieldCheck size={24} /><div><h3>建议由授权工作人员复核</h3><p>{detail.reasons.join('；')}。{scope==='live'?'当前等级采用统一近期综合评估，历史检测保留当次结论。':'演示数据仅用于工作流预览。'}</p></div></div>
        {detail.assessmentState?.status === 'outdated' && <p role="status" className="aw-error">这份研判后新增 {detail.assessmentState.newRecords} 条、修改 {detail.assessmentState.changedRecords} 条、移除 {detail.assessmentState.removedRecords || 0} 条材料，原记录已保留，请重新运行个案研判。</p>}
        {detail.assessmentState?.status === 'unknown' && <p className="aw-footnote">旧研判没有材料快照，请重新运行后确认资料范围。</p>}
        <h3>记录时间线</h3><div className="aw-history">{caseTimeline.map(item => <div key={item.key}><span className={`aw-history-dot${item.kind === 'material' ? ' material' : ''}`} /><div><strong>{item.kind === 'screening' ? <>{item.score} <small>/ {item.maxScore}</small></> : item.title}</strong><p>{item.kind === 'screening' ? item.title : item.content}</p><small>{item.at ? date(item.at) : '时间未记录'}</small></div></div>)}</div>
        <section className="aw-individual"><button className="aw-primary" disabled={caseBusy} onClick={runIndividual}>{caseBusy ? <Loader2 className="aw-spin" size={16} /> : <Play size={16} />}{caseBusy ? '正在研判…' : '运行个案研判'}</button>
          {caseRunError && <p role="alert" className="aw-error">{caseRunError}</p>}
          {detail.assessment && <div><h3>个案研判记录</h3><p>{detail.assessment.summary}</p><p>{detail.assessment.recommendation}</p><small>规则依据 · 保存于 {date(detail.assessment.created_at)}</small><details><summary>工具执行与证据边界</summary>{detail.assessment.trace.map(step => <p key={step.tool}>{step.summary} <code>{step.tool}</code></p>)}{detail.assessment.limits.map(limit => <p key={limit}>{limit}</p>)}</details></div>}
          {detail.assessment && <div className="aw-model-draft">
            <div className="aw-ai-head">
              <h3><Sparkles size={16} /> AI 个案研判 · 多模态 + 量表</h3>
              <AiBadge status={detail.assessment.model_status} />
            </div>
            {caseDraft ? <>
              <p>{caseDraft.summary}</p>
              <div className="aw-ai-grid">
                <AiList title="观察" items={caseDraft.observations} />
                <AiList title="多模态材料说明" items={caseDraft.multimodal_notes} empty="本次没有可用的多模态材料" />
                <AiList title="需核对的风险点" items={caseDraft.risk_points} empty="未提出额外风险点" />
                <AiList title="处置建议" items={caseDraft.recommendations} />
              </div>
              {!!caseDraft.evidence_refs.length && <div className="aw-refs">
                {caseDraft.evidence_refs.map(item => <span className="aw-ref-chip" key={item}>{item}</span>)}
              </div>}
              <small>{detail.assessment.ai_model || 'DeepSeek'} · {detail.assessment.ai_latency_ms ?? 0}ms · 仅供参考，处置由工作人员决定</small>
            </> : <p className="aw-ai-note">模型未开启或暂不可用，本次仅规则研判。</p>}
          </div>}
        </section>
        <h3>多模态资料</h3><p className="aw-muted">用于展示材料与核查来源，不从表情或声音直接推断心理状态。</p>
        <div className="aw-materials">{detail.materials.map((m, index) => <article key={m.title + index}><h4>{m.kind === 'text' ? <FileText size={16} /> : m.kind === 'audio' ? <Mic size={16} /> : <Image size={16} />}{m.title}</h4>
          {m.text && <p>{m.text}</p>}{m.analysis?.conclusion && <small className="aw-analysis">检索结论：{m.analysis.conclusion}</small>}
          {m.kind === 'audio' && m.url && <audio controls preload="none" src={assetPath(m.url)}>当前浏览器不支持音频播放。</audio>}
          {m.kind === 'image' && m.url && <img src={assetPath(m.url)} alt="个人采集图片" />}<small>{m.source}</small></article>)}</div>
        {!detail.materials.length && <p className="aw-no-data">暂无可展示的三模态材料。不会用其他人的素材补成该案例的证据。</p>}
        <details className="aw-evidence"><summary>查看研判依据与数据缺口</summary><p>引用筛查记录：{detail.evidence_ids.join('、')}</p>{detail.missing.map(m => <p key={m}>{m}</p>)}</details>
        <h3>处置与随访</h3>{detail.tasks.map(task => <TaskCard key={task.id} task={task} onAction={action => setEditing({ task, action })} />)}
        {!detail.tasks.length && <p className="aw-no-data">该案例暂无处置草案，运行群体研判后生成。</p>}
      </>}
    </section></div>}
    {editing && <TaskEditor task={editing.task} action={editing.action} onClose={() => setEditing(null)} onSaved={saved} />}
  </div>;
}

function Level({ value }: { value: string }) { return <span className={`aw-level ${value}`}><i />{levels[value] || '待核实'}</span>; }
function MediaIcons({ media }: { media: Subject['media'] }) { return <span className="aw-media">{[[FileText, 'text', '文本'], [Mic, 'audio', '语音'], [Image, 'image', '图像']].map(([Icon, key, title]) => { const I = Icon as typeof FileText; return <span key={String(key)} title={`${title}${media.includes(String(key)) ? '材料已登记' : '暂无材料'}`} className={media.includes(String(key)) ? 'present' : ''}><I size={15} /></span>; })}</span>; }
function TaskCard({ task, onAction, onCase }: { task: Task; onAction: (action: string) => void; onCase?: () => void }) {
  return <article className="aw-task"><div className="aw-task-top"><span className={`aw-task-state ${task.state}`}>{states[task.state] || task.state}</span><strong>{task.title}</strong>{onCase && <button className="aw-link" onClick={onCase}>个人档案<ArrowRight size={14} /></button>}</div>
    <p>{task.subject} <span>负责人：{task.assignee || '待分配'}</span><span>计划日期：{task.due_at}</span></p>
    <div className="aw-task-actions">{(task.state === 'proposed' ? ['confirm', 'modify', 'reject'] : ['confirmed', 'modified'].includes(task.state) ? ['followup', 'modify', 'complete'] : []).map(action => <button key={action} className={action === 'confirm' ? 'aw-primary' : 'aw-secondary'} onClick={() => onAction(action)}>{actions[action]}</button>)}</div>
    <details><summary>处理记录 · {task.events.length}</summary>{task.events.map((e, i) => <p key={i}>{date(e.at)} · {e.actor} · {actions[e.action] || '生成草案'}<br />{e.note}</p>)}</details>
  </article>;
}
function TaskEditor({ task, action, onClose, onSaved }: { task: Task; action: string; onClose: () => void; onSaved: (task: Task) => void }) {
  const [title, setTitle] = useState(task.title);
  const [assignee, setAssignee] = useState(task.assignee);
  const [due, setDue] = useState(task.due_at);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  return <div className="aw-modal-overlay"><form className="aw-modal" role="dialog" aria-modal="true" aria-label={actions[action]} onKeyDown={e => dialogKeys(e, () => { if (!busy) onClose(); })} onSubmit={async e => { e.preventDefault(); setBusy(true); setError(''); try { onSaved(await saveTask(task, action, { title, assignee, due_at: due, note })); } catch (err) { setError(message(err)); } finally { setBusy(false); } }}>
    <h3>{actions[action]}</h3><p>保存后记录处理人和时间，保留在该任务的历史中。</p>
    <label>任务标题<input autoFocus required maxLength={180} value={title} readOnly={action !== 'modify'} onChange={e => setTitle(e.target.value)} /></label>
    {['confirm', 'modify'].includes(action) && <><label>负责人<input required maxLength={80} placeholder="填写负责老师或工作人员" value={assignee} onChange={e => setAssignee(e.target.value)} /></label><label>计划日期<input type="date" required value={due} onChange={e => setDue(e.target.value)} /></label></>}
    {action === 'followup' && <label>下一次计划日期<input type="date" required value={due} onChange={e => setDue(e.target.value)} /></label>}
    <label>{action === 'followup' ? '随访记录' : '处理说明'}<textarea required={['reject', 'complete', 'followup'].includes(action)} maxLength={2000} rows={4} value={note} onChange={e => setNote(e.target.value)} placeholder="填写实际处理情况或调整原因" /></label>
    {error && <p className="aw-error" role="alert">{error}</p>}<div className="aw-modal-actions"><button type="button" className="aw-secondary" disabled={busy} onClick={onClose}>取消</button><button className="aw-primary" disabled={busy}>{busy ? <Loader2 size={16} className="aw-spin" /> : <Check size={16} />}保存到后端</button></div>
  </form></div>;
}

import { Schedule } from '../components/Care';
import { useState, useEffect, useLayoutEffect, useRef, useCallback } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { usePageActive } from '../services/pageActivity';
import ScreeningDetail from './ScreeningDetail';
import {
  Search,
  Filter,
  ChevronDown,
  PlayCircle,
  ClipboardCheck,
  Info,
  X,
  Clock3,
  Target,
  BarChart3,
  ShieldCheck,
} from 'lucide-react';
import { questionnaireCatalog, type PersonalScreeningRecord } from '../data/mockData';
import { QUESTIONNAIRE_ANSWER_ENCODING, QUESTIONNAIRE_VERSION, questionnaires } from '../data/questionnaireData';
import { getScreeningRecords, saveScreeningRetrieval, submitScreening } from '../services/mockApi';
import { loadFirstRunEvidence, toRetrievalSnapshot } from '../services/firstRunRetrieval';
import { getCurrentSession } from '../auth/session';
import AlertBadge from '../components/AlertBadge';
import StatusBadge from '../components/StatusBadge';
import QuestionnaireForm from '../components/QuestionnaireForm';

type AlertLevel = 'green' | 'yellow' | 'orange' | 'red';

/**
 * 量表工作区：选量表作答、看历史记录、看单条详情。
 *
 * 原先这是一个独立页面（/personal/screening），与「多模态采集」页的量表入口重复。
 * 现在两页合并成一页「心理筛查」，这里只作为其中「量表填写」标签页的内容，
 * URL 参数仍是 ?paper=<量表> 与 ?record=<记录>：
 *   - 完成作答后写入 ?record=，详情因此可以直接分享/刷新
 *   - 内层改参数时保留其它参数（尤其是 ?tab=），刷新后仍停在同一标签页
 */
export default function ScreeningWorkspace() {
  const pageActive = usePageActive();
  const navigate = useNavigate();
  const pageActiveRef = useRef(pageActive);
  const pendingNavigation = useRef<string | null>(null);
  useLayoutEffect(() => {
    pageActiveRef.current = pageActive;
    if (pageActive && pendingNavigation.current) {
      const target = pendingNavigation.current;
      pendingNavigation.current = null;
      navigate(target, { replace: true });
    }
  }, [pageActive, navigate]);
  const [params, setParams] = useSearchParams();
  const selectedId = params.get('record');
  // ?paper=PHQ-9 时直接打开该量表的作答表单（首页「评估心理状态」等入口跳到这里）
  const paperParam = params.get('paper');
  const [savedRecord, setSavedRecord] = useState<PersonalScreeningRecord | null>(null);
  const [searchTerm, setSearchTerm] = useState('');
  const [filterLevel, setFilterLevel] = useState<'all' | AlertLevel>('all');
  const [activeQuestionnaire, setActiveQuestionnaire] = useState<string | null>(paperParam);
  const [infoQuestionnaire, setInfoQuestionnaire] = useState<string | null>(null);
  const [localRecords, setLocalRecords] = useState<PersonalScreeningRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [kgSyncMsg, setKgSyncMsg] = useState<string | null>(null);
  const userId = getCurrentSession()?.username ?? 'demo_user';

  /* 只改 record / paper，其余参数（?tab=）原样留着。
     两处兜底都是为了刷新或点「返回」之后仍停在这一页：
       - 打开详情/作答时补 ?tab=scale：从别处带着 record 进来时地址栏本来没有 tab
       - 清空它们之后也补回 ?tab=scale：外层按"没有 tab"会回落到文本采集，
         一条返回键就把人从量表页踢走了 */
  const patchParams = useCallback(
    (patch: Record<string, string | null>, replace = false) => {
      setParams((prev) => {
        const next = new URLSearchParams(prev);
        for (const [key, value] of Object.entries(patch)) {
          if (value === null) next.delete(key);
          else next.set(key, value);
        }
        if (!next.get('record') && !next.get('paper') && !next.get('tab')) {
          next.set('tab', 'scale');
        }
        return next;
      }, { replace });
    },
    [setParams],
  );

  const fetchRecords = useCallback(async () => {
    try {
      setLoading(true);
      const data = await getScreeningRecords();
      setLocalRecords(data);
    } catch (e) {
      console.error('加载筛查记录失败', e);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchRecords();
  }, [fetchRecords]);

  useEffect(() => {
    if (pageActive) window.scrollTo(0, 0);
  }, [activeQuestionnaire, selectedId, pageActive]);

  // 让 ?paper= 成为"当前在作答哪个量表"的唯一来源：
  // 带参数进来会打开表单，参数被清掉（点侧栏/关闭表单）则回到列表
  useEffect(() => {
    setActiveQuestionnaire(paperParam);
  }, [paperParam]);

  useEffect(() => {
    if (!infoQuestionnaire || !pageActive) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setInfoQuestionnaire(null);
    };
    window.addEventListener('keydown', handleEscape);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener('keydown', handleEscape);
    };
  }, [infoQuestionnaire, pageActive]);

  const selectedInfo = questionnaires.find((item) => item.id === infoQuestionnaire);

  /* 只列真实历史记录，全部汇总在一起。
     原先用 ?example=1 往列表头部插一条示例记录，和真实记录混在同一张表里，
     再靠"示例记录"标签区分 —— 用户要求不区分，直接去掉这套。 */
  const records = localRecords;
  const selectedRecord = records.find(record => record.id === selectedId) ?? (savedRecord?.id === selectedId ? savedRecord : undefined);
  const filtered = records.filter(
    (record) =>
      (record.id.includes(searchTerm) || record.questionnaire.toLowerCase().includes(searchTerm.toLowerCase())) &&
      (filterLevel === 'all' || record.level === filterLevel)
  );

  /* 合并要点：团队 main 给 onComplete 加了第 4 个参数 answers（答卷逐题得分要一起落库，
     供分析依据里的检索用），我们这版则负责"提交成功先本地存一份再跳详情"。
     两边都留：answers 透传给 submitScreening，保存与跳转逻辑仍走我们这版。 */
  const handleComplete = async (
    score: number,
    maxScore: number,
    level: AlertLevel,
    answers: Record<string, number>,
  ) => {
    const scaleId = activeQuestionnaire;
    if (!scaleId) throw new Error('请先选择量表');
    let recordId: string | null = null;
    let authoritativeScore = score;
    try {
      const response = await submitScreening({
        questionnaire: scaleId,
        score,
        maxScore,
        level,
        answers,
        questionnaireVersion: QUESTIONNAIRE_VERSION,
        answerEncoding: QUESTIONNAIRE_ANSWER_ENCODING,
      });
      if (response.status !== 'success') throw new Error('筛查尚未保存，请重试');
      recordId = response.id;
      authoritativeScore = response.score ?? score;
      const serverLevel = ['green', 'yellow', 'orange', 'red'].includes(response.riskLevel) ? response.riskLevel as AlertLevel : level;
      setSavedRecord({ id: response.id, questionnaire: scaleId, score: authoritativeScore, maxScore: response.maxScore ?? maxScore, level: serverLevel, status: 'completed', moodTag: '已完成', date: new Date().toLocaleDateString('sv-SE') });
      if (pageActiveRef.current) patchParams({ record: response.id });
      else pendingNavigation.current = `/personal/screening?${new URLSearchParams({ tab: 'scale', record: response.id })}`;
    } catch (e) {
      console.error('提交筛查失败', e);
      throw e;
    }
    setActiveQuestionnaire(null);
    // 重新从后端拉取（真实模式下后端会生成筛查记录与分级预警）
    await fetchRecords();

    // The shared loader waits for this scale to be written before KG inference.
    // Its optional graph reference cannot override the server screening result.
    if (recordId) {
      const id = recordId;
      setKgSyncMsg('量表已保存，正在同步图谱参考…');
      void loadFirstRunEvidence(userId, undefined, { recordId: id, scaleId, score: authoritativeScore })
        .then(async (evidence) => {
          await saveScreeningRetrieval(id, toRetrievalSnapshot(evidence));
          setKgSyncMsg(evidence.scaleSyncError
            ? '量表已保存；图谱同步未完成，本次未使用旧图谱生成分析。'
            : evidence.neo4jConnected ? '本次量表已同步；图谱结果仅作参考，不覆盖筛查结论。'
              : '量表已保存；个人图谱未连接，图谱参考未参与本次筛查。');
        })
        .catch(() =>
          saveScreeningRetrieval(id, {
            at: new Date().toISOString(),
            mode: 'unavailable',
            reason: '检索服务暂不可用',
          }),
        )
        .then(() => fetchRecords())
        .catch(() => setKgSyncMsg('量表已保存，图谱参考暂不可用。'));
    }
    const supplementId = params.get('assessmentSupplementId');
    if (supplementId && recordId) {
      const next = new URLSearchParams({ tab: 'retrieval', assessmentSupplementId: supplementId, screeningId: recordId });
      const query = params.get('assessmentQuery');
      if (query) next.set('q', query);
      const target = `/personal/screening?${next.toString()}`;
      if (pageActiveRef.current) navigate(target);
      else pendingNavigation.current = target;
    }
  };

  if (activeQuestionnaire) {
    return (
      <div className="space-y-4">
        <QuestionnaireForm
          questionnaireId={activeQuestionnaire}
          onClose={() => {
            setActiveQuestionnaire(null);
            // 清掉 ?paper=，避免刷新后又被自动打开
            if (paperParam) {
              patchParams({ paper: null }, true);
            }
          }}
          onComplete={handleComplete}
        />
      </div>
    );
  }

  if (selectedRecord) return <>
    <ScreeningDetail record={selectedRecord} onBack={() => patchParams({ record: null }, true)} />
    <Schedule key={selectedRecord.id} source={'record:'+selectedRecord.id} title="回顾一下这次量表后自己的感受" label="帮我跟进这次筛查"/>
  </>;
  if (selectedId) return <div className="ui-card p-6"><p className="text-sm text-slate-500">{loading ? '正在加载筛查详情…' : '未找到该筛查记录，请返回列表重试。'}</p><button className="ui-button mt-4" onClick={() => patchParams({ record: null })}>返回筛查记录</button></div>;

  return (
    <div className="space-y-6">
      {/* 量表回写知识图谱的结果提示（团队 main 的功能）：容器换成 .ui-card，
          内层配色改走令牌，深色下不再是一块固定的浅绿。 */}
      {kgSyncMsg && (
        <div className="ui-card flex items-center gap-2 px-4 py-2.5 text-sm text-slate-600">
          <ClipboardCheck className="w-3.5 h-3.5 shrink-0 text-primary-500" /> {kgSyncMsg}
        </div>
      )}
      {/* 量表卡片：整页的说明在标签页上方那张卡里，这里只留一句引导，
          不再单独占一张"筛查说明"卡（同一段话说两遍）。 */}
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="text-base font-semibold text-slate-800">选一个量表开始</h3>
        <p className="text-sm text-slate-500">
          都是自评量表，按最近两周的实际情况作答，结果仅作参考。
        </p>
      </div>

      {/* Questionnaire Cards */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        {questionnaireCatalog.map((item) => (
          <div
            key={item.id}
            className="ui-card p-5"
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                <h4 className="text-base font-semibold text-slate-800">{item.name}</h4>
                <p className="text-sm text-slate-500 mt-2">{item.description}</p>
              </div>
              <ClipboardCheck className="w-5 h-5 text-primary-600 shrink-0 mt-1" />
            </div>
            <div className="flex items-center gap-4 mt-4 text-xs text-slate-500">
              <span>{item.questions} 题</span>
              <span>约 {item.minutes} 分钟</span>
              <span>关注：{item.target}</span>
            </div>
            <div className="mt-4 flex flex-wrap gap-2">
              <button
                onClick={() => patchParams({ paper: item.id })}
                className="ui-button ui-button-primary"
              >
                <PlayCircle className="w-4 h-4" /> 开始 {item.id}
              </button>
              <button
                onClick={() => setInfoQuestionnaire(item.id)}
                className="ui-button"
                aria-label={`了解 ${item.name}`}
              >
                <Info className="w-4 h-4" /> 了解量表
              </button>
            </div>
          </div>
        ))}
      </div>

      {selectedInfo && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/45 p-4 backdrop-blur-sm"
          role="presentation"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) setInfoQuestionnaire(null);
          }}
        >
          <section
            role="dialog"
            aria-modal="true"
            aria-labelledby="questionnaire-info-title"
            className="ui-modal-card app-scrollbar max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-slate-200 bg-white shadow-2xl"
          >
            <div className="flex items-start gap-4 border-b border-slate-100 px-5 py-5 sm:px-6">
              <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-primary-50 text-primary-600">
                <ClipboardCheck className="h-5 w-5" />
              </div>
              <div className="min-w-0 flex-1">
                <p className="text-xs font-semibold uppercase tracking-wider text-primary-600">
                  {selectedInfo.id} · 量表简介
                </p>
                <h2 id="questionnaire-info-title" className="mt-1 text-xl font-semibold text-slate-900">
                  {selectedInfo.name}
                </h2>
              </div>
              <button
                onClick={() => setInfoQuestionnaire(null)}
                className="ui-icon-button"
                aria-label="关闭量表介绍"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="space-y-5 px-5 py-5 sm:px-6">
              <p className="text-sm leading-7 text-slate-600">
                {selectedInfo.introduction.summary}
              </p>

              <div className="grid gap-4 sm:grid-cols-2">
                <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4">
                  <div className="flex items-center gap-2 text-sm font-semibold text-slate-800">
                    <Target className="h-4 w-4 text-primary-600" /> 主要关注什么
                  </div>
                  <ul className="mt-3 space-y-2 text-sm text-slate-600">
                    {selectedInfo.introduction.measures.map((measure) => (
                      <li key={measure} className="flex gap-2">
                        <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-primary-400" />
                        <span>{measure}</span>
                      </li>
                    ))}
                  </ul>
                </div>

                <div className="space-y-4">
                  <div className="rounded-xl border border-slate-200 p-4">
                    <div className="flex items-center gap-2 text-sm font-semibold text-slate-800">
                      <Info className="h-4 w-4 text-primary-600" /> 什么时候适合做
                    </div>
                    <p className="mt-2 text-sm leading-6 text-slate-600">
                      {selectedInfo.introduction.suitableFor}
                    </p>
                  </div>
                  <div className="rounded-xl border border-slate-200 p-4">
                    <div className="flex items-center gap-2 text-sm font-semibold text-slate-800">
                      <Clock3 className="h-4 w-4 text-primary-600" /> 回答时间范围
                    </div>
                    <p className="mt-2 text-sm leading-6 text-slate-600">
                      {selectedInfo.introduction.recallPeriod}
                    </p>
                  </div>
                </div>
              </div>

              <div className="rounded-xl border border-slate-200 p-4">
                <div className="flex items-center gap-2 text-sm font-semibold text-slate-800">
                  <BarChart3 className="h-4 w-4 text-primary-600" /> 结果如何理解
                </div>
                <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                  {selectedInfo.introduction.scoreBands.map((band) => (
                    <div key={band.range} className="rounded-lg bg-slate-50 px-3 py-2.5">
                      <p className="text-sm font-semibold text-slate-800">{band.range} 分</p>
                      <p className="mt-0.5 text-xs leading-5 text-slate-500">{band.label}</p>
                    </div>
                  ))}
                </div>
              </div>

              <div className="rounded-xl border border-primary-100 bg-primary-50/70 p-4">
                <div className="flex items-start gap-3">
                  <ShieldCheck className="mt-0.5 h-5 w-5 shrink-0 text-primary-600" />
                  <div>
                    <p className="text-sm font-semibold text-slate-800">请注意</p>
                    <p className="mt-1 text-sm leading-6 text-slate-600">
                      {selectedInfo.introduction.notice}
                    </p>
                  </div>
                </div>
              </div>
            </div>

            <div className="flex flex-col-reverse gap-2 border-t border-slate-100 px-5 py-4 sm:flex-row sm:justify-end sm:px-6">
              <button onClick={() => setInfoQuestionnaire(null)} className="ui-button">
                稍后再做
              </button>
              <button
                onClick={() => {
                  setInfoQuestionnaire(null);
                  setActiveQuestionnaire(selectedInfo.id);
                }}
                className="ui-button ui-button-primary"
              >
                <PlayCircle className="h-4 w-4" /> 开始 {selectedInfo.id}
              </button>
            </div>
          </section>
        </div>
      )}

      {/* Toolbar */}
      <div className="ui-card flex flex-wrap items-center justify-between gap-3 p-5">
        <div><h3 className="font-semibold text-slate-800">量表筛查记录</h3><p className="mt-1 text-sm text-slate-500">完成筛查后，点击下方记录的“查看详情”，回看得分、解释和建议。</p></div>
      </div>
      <div className="flex flex-col sm:flex-row gap-3 items-start sm:items-center justify-between">
        <div className="flex flex-wrap gap-3 items-center">
          <div className="relative">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
            <input
              type="text"
              placeholder="搜索编号或量表..."
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              className="pl-9 pr-4 py-2 border border-slate-200 rounded-lg text-sm bg-white focus:outline-none focus:ring-2 focus:ring-primary-500 focus:border-transparent w-64"
            />
          </div>
          <div className="relative">
            <Filter className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
            <select
              value={filterLevel}
              onChange={(e) => setFilterLevel(e.target.value as 'all' | AlertLevel)}
              className="pl-9 pr-8 py-2 border border-slate-200 rounded-lg text-sm bg-white appearance-none focus:outline-none focus:ring-2 focus:ring-primary-500 cursor-pointer"
            >
              <option value="all">全部等级</option>
              <option value="red">危险</option>
              <option value="orange">警告</option>
              <option value="yellow">关注</option>
              <option value="green">正常</option>
            </select>
            <ChevronDown className="absolute right-2.5 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400 pointer-events-none" />
          </div>
        </div>
        <p className="text-sm text-slate-500">
          {loading ? '加载中…' : `共 ${filtered.length} 条记录`}
        </p>
      </div>

      {/* Table */}
      <div className="ui-card overflow-hidden">
        <div className="ui-table-scroll"><table className="ui-table">
          <thead>
            <tr className="bg-slate-50 border-b border-slate-200">
              <th className="text-left px-5 py-3 text-xs font-semibold text-slate-500 uppercase tracking-wider">编号</th>
              <th className="text-left px-5 py-3 text-xs font-semibold text-slate-500 uppercase tracking-wider">问卷</th>
              <th className="text-left px-5 py-3 text-xs font-semibold text-slate-500 uppercase tracking-wider">得分</th>
              <th className="text-left px-5 py-3 text-xs font-semibold text-slate-500 uppercase tracking-wider">预警等级</th>
              <th className="text-left px-5 py-3 text-xs font-semibold text-slate-500 uppercase tracking-wider">状态</th>
              <th className="text-left px-5 py-3 text-xs font-semibold text-slate-500 uppercase tracking-wider">情绪标签</th>
              <th className="text-left px-5 py-3 text-xs font-semibold text-slate-500 uppercase tracking-wider">日期</th>
              <th className="text-left px-5 py-3 text-xs font-semibold text-slate-500">操作</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {filtered.map((record) => (
              <tr key={record.id} className="hover:bg-slate-50 transition-colors">
                <td className="px-5 py-3.5 text-sm font-mono text-slate-500">{record.id}</td>
                <td className="px-5 py-3.5 text-sm text-slate-600">{record.questionnaire}</td>
                <td className="px-5 py-3.5">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-slate-800">{record.score}</span>
                    <span className="text-xs text-slate-400">/ {record.maxScore}</span>
                    <div className="w-16 h-1.5 bg-slate-100 rounded-full overflow-hidden">
                      <div
                        className={`h-full rounded-full ${
                          record.level === 'red' ? 'bg-danger-500' :
                          record.level === 'orange' ? 'bg-orange-500' :
                          record.level === 'yellow' ? 'bg-warning-500' : 'bg-success-500'
                        }`}
                        style={{ width: `${(record.score / record.maxScore) * 100}%` }}
                      />
                    </div>
                  </div>
                </td>
                <td className="px-5 py-3.5"><AlertBadge level={record.level} size="sm" /></td>
                <td className="px-5 py-3.5"><StatusBadge status={record.status} /></td>
                <td className="px-5 py-3.5 text-sm text-slate-600">{record.moodTag}</td>
                <td className="px-5 py-3.5 text-sm text-slate-500">{record.date}</td>
                <td className="px-5 py-3.5"><button className="whitespace-nowrap text-sm font-medium text-primary-600 hover:underline" onClick={() => patchParams({ record: record.id })}>查看详情</button></td>
              </tr>
            ))}
          </tbody>
        </table></div>
        {filtered.length === 0 && (
          <div className="text-center py-12 text-slate-400 text-sm">
            {loading
              ? '正在加载筛查记录…'
              : records.length === 0
                ? '还没有筛查记录。从上方选择一个量表开始作答，结果会显示在这里。'
                : '当前筛选条件下没有筛查记录，试试清空搜索词或把等级改成全部。'}
          </div>
        )}
      </div>
    </div>
  );
}

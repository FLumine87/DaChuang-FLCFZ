import { useState, useEffect, useMemo, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  ChevronDown, ChevronRight, Clock, Filter, RotateCcw, ShieldAlert,
} from 'lucide-react';
import { type WarningEvent } from '../data/mockData';
import { getWarnings, updateWarningStatus } from '../services/mockApi';
import AlertBadge from '../components/AlertBadge';
import RiskSummaryCard from '../components/RiskSummaryCard';
import { reviewTaskLabel } from '../services/riskSummary';
import StatusBadge from '../components/StatusBadge';
import { MasterDetail, DetailPanel } from '../components/MasterDetail';

/**
 * 个人端 · 预警中心
 *
 * 评审问题 5：「不点案例的话没人知道右边可以显示文字」。
 * 根因不是“缺空态”，而是空态被网格拉高、垂直居中到了首屏之外，右侧看着就是一整块空白。
 * 现在按邮箱/工单类界面的通行做法处理：
 *   · 首屏默认选中当前筛选下的第一条（筛选变化时同步修正选中项）；
 *   · 右侧详情栏粘顶、限高内滚，列表再长也不会“点完看不到”；
 *   · 未选中（比如用户主动关掉详情、或筛选后没有数据）时，空态贴顶显示，
 *     并明确写出「左侧每一条都能点开」。
 */
export default function Alerts() {
  const [params] = useSearchParams();
  const requestedAlert = params.get('alert');
  const [filterLevel, setFilterLevel] = useState<'all' | 'red' | 'orange' | 'yellow' | 'green'>('all');
  const [filterStatus, setFilterStatus] = useState<'all' | 'new' | 'tracking' | 'resolved'>('all');
  const [selectedAlert, setSelectedAlert] = useState<string | null>(null);
  const [warningEvents, setWarningEvents] = useState<WarningEvent[]>([]);
  const [statusNotice, setStatusNotice] = useState<{ kind: 'busy' | 'ok' | 'error'; text: string } | null>(null);
  const [loading, setLoading] = useState(true);
  /** 用户点了详情栏的 × 之后标记一下，别让“默认选中第一条”立刻又把它选回来 */
  const userClosed = useRef(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    if (requestedAlert) {
      userClosed.current = false;
      setFilterLevel('all');
      setFilterStatus('all');
      setSelectedAlert(requestedAlert);
      setStatusNotice(null);
    }
    void getWarnings(requestedAlert ?? undefined).then((data) => {
      if (active) setWarningEvents(data);
    }).catch((error: unknown) => {
      if (active) console.error('加载预警失败', error);
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [requestedAlert]);

  const filtered = useMemo(
    () =>
      warningEvents.filter((a) => {
        const matchLevel = filterLevel === 'all' || a.level === filterLevel;
        const matchStatus = filterStatus === 'all' || a.status === filterStatus;
        return matchLevel && matchStatus;
      }),
    [warningEvents, filterLevel, filterStatus],
  );

  /* 未处置的一直铺在外面；已处置的收进一个折叠块，
     否则历史越积越多，真正要处理的几条会被淹掉。 */
  const activeList = useMemo(() => filtered.filter((a) => a.status !== 'resolved'), [filtered]);
  const resolvedList = useMemo(() => filtered.filter((a) => a.status === 'resolved'), [filtered]);

  /* 默认选中第一条：右侧首屏就有内容，“点卡片 → 右侧变化”这层关系才看得见。
     筛选后如果当前选中的已经不在列表里，就顺延到新列表的第一条。 */
  useEffect(() => {
    if (loading) return;
    if (filtered.length === 0) {
      if (selectedAlert) setSelectedAlert(null);
      return;
    }
    /* 用户刚点 × 关掉详情：保持关闭，不要马上又默认选中第一条 */
    if (userClosed.current) return;
    if (!filtered.some((a) => a.id === selectedAlert)) {
      setSelectedAlert((activeList[0] ?? filtered[0]).id);
    }
  }, [loading, filtered, activeList, selectedAlert]);

  const selected = warningEvents.find((a) => a.id === selectedAlert);

  /**
   * 标记预警状态。先做乐观更新让界面立刻响应，失败则回滚并明确播报
   * （静默回滚会让用户以为成功了，是最坏的结果）。
   */
  const handleStatusChange = async (next: 'tracking' | 'resolved') => {
    if (!selected) return;
    const prev = selected;
    setStatusNotice({ kind: 'busy', text: '正在同步…' });
    setWarningEvents((list) =>
      list.map((a) =>
        a.id === prev.id
          ? { ...a, status: next, updatedAt: new Date().toLocaleString('sv-SE').slice(0, 16) }
          : a
      )
    );
    try {
      await updateWarningStatus(prev.id, next);
      /* 成功不弹提示：状态徽标、列表和统计已经变了；失败必须说清楚并回滚 */
      setStatusNotice(null);
    } catch (e) {
      setWarningEvents((list) => list.map((a) => (a.id === prev.id ? prev : a)));
      setStatusNotice({ kind: 'error', text: `同步失败，已回滚：${(e as Error).message}` });
    }
  };

  const stats = [
    { label: '待处理', count: warningEvents.filter((a) => a.status === 'new' && !a.staleEvidence).length, tone: 'text-danger-600' },
    { label: '跟踪中', count: warningEvents.filter((a) => a.status === 'tracking' && !a.staleEvidence).length, tone: 'text-primary-600' },
    { label: '已处理', count: warningEvents.filter((a) => a.status === 'resolved').length, tone: 'text-success-600' },
    { label: '优先处理', count: warningEvents.filter((a) => a.level === 'red' && a.status !== 'resolved' && !a.staleEvidence).length, tone: 'text-orange-600' },
  ];

  const filterSelect = 'cursor-pointer appearance-none rounded-lg border border-slate-200 bg-white py-2 pr-8 text-sm text-slate-700 focus:outline-none focus:ring-2 focus:ring-primary-500';

  /* 单条预警卡片：未处置列表和"已处置"折叠块共用，避免两份一样的 JSX 走偏 */
  const renderAlert = (alert: WarningEvent) => {
    const isSelected = selectedAlert === alert.id;
    return (
          <button
            type="button"
            onClick={() => {
              userClosed.current = false;
              setSelectedAlert(alert.id);
              setStatusNotice(null);
            }}
            aria-pressed={isSelected}
            className={`group w-full cursor-pointer rounded-2xl border bg-white p-4 text-left shadow-sm transition ${
              isSelected
                ? 'border-primary-500 ring-1 ring-primary-200'
                : 'border-slate-200 hover:border-primary-300 hover:shadow'
            }`}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex min-w-0 items-center gap-2.5">
                <AlertBadge level={alert.level} label={reviewTaskLabel(alert)} />
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium text-slate-800">{alert.title}</p>
                  <p className="mt-0.5 text-xs text-slate-400">{alert.id}</p>
                </div>
              </div>
              <StatusBadge status={alert.status} />
            </div>
            <p className="mt-2.5 line-clamp-2 text-sm leading-6 text-slate-600">{alert.reason}</p>
            <div className="mt-2 flex items-center justify-between text-xs">
              <span className="flex items-center gap-1 text-slate-400">
                <Clock className="h-3 w-3" /> {alert.createdAt}
              </span>
              {/* 明确写出“可以点开” —— 评审说不知道右边会有内容，问题就出在这 */}
              <span className="inline-flex items-center gap-0.5 font-medium text-primary-600">
                {isSelected ? '正在查看' : '查看详情'}
                <ChevronRight className="h-3.5 w-3.5" />
              </span>
            </div>
          </button>
    );
  };

  return (
    <div className="space-y-5">
      <RiskSummaryCard compact />
      <p className="text-xs text-slate-500">以下为历史预警事件，保留触发时的等级和处置状态；当前综合状态见上方。</p>
      {/* 统计：原来的四张卡各占一行高度，把下面的“列表 + 详情”挤到首屏之外；
          改成同一张卡里四格，省下约 70px，也是这里最要紧的纵向空间。 */}
      <div className="ui-card grid grid-cols-2 divide-slate-100 p-0 sm:grid-cols-4 sm:divide-x">
        {stats.map((item) => (
          <div key={item.label} className="px-5 py-4">
            <p className="text-sm text-slate-500">{item.label}</p>
            <p className={`mt-1 text-2xl font-semibold tabular-nums ${item.tone}`}>{item.count}</p>
          </div>
        ))}
      </div>

      {/* 筛选 + 结果计数 */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative">
          <Filter className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <select
            aria-label="按等级筛选"
            value={filterLevel}
            onChange={(e) => {
              userClosed.current = false;
              setFilterLevel(e.target.value as 'all' | 'red' | 'orange' | 'yellow' | 'green');
            }}
            className={`${filterSelect} pl-9`}
          >
            <option value="all">全部等级</option>
            <option value="red">危险</option>
            <option value="orange">警告</option>
            <option value="yellow">关注</option>
            <option value="green">正常</option>
          </select>
          <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
        </div>
        <div className="relative">
          <select
            aria-label="按状态筛选"
            value={filterStatus}
            onChange={(e) => {
              userClosed.current = false;
              setFilterStatus(e.target.value as 'all' | 'new' | 'tracking' | 'resolved');
            }}
            className={`${filterSelect} pl-3.5`}
          >
            <option value="all">全部状态</option>
            <option value="new">新触发</option>
            <option value="tracking">跟踪中</option>
            <option value="resolved">已缓解</option>
          </select>
          <ChevronDown className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
        </div>
        <span className="ml-auto text-xs text-slate-400">
          共 {filtered.length} 条
          {filtered.length > 0 && filtered.length !== warningEvents.length
            ? `（全部 ${warningEvents.length} 条）`
            : ''}
        </span>
      </div>

      <MasterDetail
        width="md"
        list={
          <div className="space-y-3">
            {loading && (
              <div className="space-y-3" role="status" aria-label="正在加载预警">
                {[0, 1, 2].map((i) => (
                  <div key={i} className="h-[116px] animate-pulse rounded-2xl border border-slate-200 bg-white" />
                ))}
              </div>
            )}
            {!loading && activeList.map((alert) => renderAlert(alert))}

            {!loading && resolvedList.length > 0 && filterStatus !== 'resolved' && (
              <details className="group mt-1">
                <summary className="flex cursor-pointer list-none items-center justify-between rounded-xl border border-dashed border-slate-200 bg-slate-50/60 px-4 py-2.5 text-xs text-slate-500 transition-colors hover:border-slate-300 hover:text-slate-600">
                  <span className="inline-flex items-center gap-1.5">
                    <ChevronRight className="h-3.5 w-3.5 transition-transform group-open:rotate-90" aria-hidden="true" />
                    已处置的预警（{resolvedList.length}）
                  </span>
                  <span className="text-slate-400">默认收起，点开查看历史</span>
                </summary>
                <div className="mt-3 space-y-3">
                  {resolvedList.map((alert) => renderAlert(alert))}
                </div>
              </details>
            )}

            {!loading && filtered.length === 0 && (
              <div className="ui-card px-6 py-12 text-center">
                <ShieldAlert className="mx-auto h-8 w-8 text-slate-200" />
                <p className="mt-3 text-sm font-medium text-slate-600">
                  {warningEvents.length === 0 ? '还没有预警记录' : '当前筛选条件下没有预警'}
                </p>
                <p className="mx-auto mt-1.5 max-w-[300px] text-xs leading-5 text-slate-400">
                  {warningEvents.length === 0
                    ? '需要人工复核的筛查会在这里显示处理进度。'
                    : '试试把「等级」或「状态」改成全部。'}
                </p>
              </div>
            )}
          </div>
        }
        detail={
          <DetailPanel
            selectionKey={selectedAlert}
            title={selected?.title}
            subtitle={selected ? `${selected.id} · ${selected.createdAt}` : undefined}
            meta={selected ? <AlertBadge level={selected.level} label={reviewTaskLabel(selected)} /> : undefined}
            onClose={() => {
              userClosed.current = true;
              setSelectedAlert(null);
              setStatusNotice(null);
            }}
            emptyIcon={<ShieldAlert className="h-6 w-6" />}
            emptyTitle={warningEvents.length === 0 ? '暂时没有预警' : '选择一条预警查看详情'}
            emptyDescription={
              warningEvents.length === 0
                ? '出现复核任务时，这里会显示触发原因、建议和处理进度。'
                : '选择左侧记录可查看触发原因和处理进度。'
            }
          >
            {selected && (
              <div className="space-y-4">
                <div className="rounded-xl bg-slate-50 p-3.5">
                  <p className="text-xs text-slate-400">触发原因</p>
                  <p className="mt-1 text-sm leading-6 text-slate-700">{selected.reason}</p>
                </div>

                <dl className="space-y-2.5 text-sm">
                  {[
                    ['预警编号', selected.id],
                    ['创建时间', selected.createdAt],
                    ['更新时间', selected.updatedAt],
                  ].map(([label, value]) => (
                    <div key={label} className="flex items-center justify-between gap-4">
                      <dt className="text-slate-400">{label}</dt>
                      <dd className="font-medium text-slate-700">{value}</dd>
                    </div>
                  ))}
                  <div className="flex items-center justify-between gap-4">
                    <dt className="text-slate-400">状态</dt>
                    <dd>{selected.staleEvidence ? '综合依据已变化' : selected.reviewTrack && selected.status === 'resolved' ? '已复核' : <StatusBadge status={selected.status} />}</dd>
                  </div>
                </dl>

                <div className="border-t border-slate-100 pt-3.5">
                  <p className="text-xs text-slate-400">建议动作</p>
                  <p className="mt-1 text-sm leading-6 text-slate-700">{selected.suggestion}</p>
                </div>

                <div className="flex gap-2">
                  {!selected.reviewTrack && selected.status === 'new' && (
                    <button
                      onClick={() => handleStatusChange('tracking')}
                      disabled={statusNotice?.kind === 'busy'}
                      className="flex-1 cursor-pointer rounded-lg bg-primary-500 py-2 text-sm font-medium text-white transition-colors hover:bg-primary-600 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      标记为跟踪中
                    </button>
                  )}
                  {!selected.reviewTrack && selected.status === 'tracking' && (
                    <button
                      onClick={() => handleStatusChange('resolved')}
                      disabled={statusNotice?.kind === 'busy'}
                      className="flex-1 cursor-pointer rounded-lg bg-success-600 py-2 text-sm font-medium text-white transition-colors hover:bg-success-500 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      标记为已缓解
                    </button>
                  )}
                  {statusNotice?.kind === 'error' && (
                    <p role="alert" className="w-full text-xs leading-5 text-danger-600">
                      {statusNotice.text}
                    </p>
                  )}
                  {!selected.reviewTrack && selected.status === 'resolved' && (
                    /* 误点保护：回退按钮放在这条"已缓解"提示的右侧（详情底部），
                       而不是状态徽标旁边 —— 用户标记完看到的就是这里。 */
                    <div className="flex w-full items-center gap-3 rounded-lg bg-success-50 px-3 py-2">
                      <p className="flex-1 text-xs leading-5 text-success-600">
                        这条预警已缓解。如仍有不适，可以回到「心理筛查」重新做一次记录。
                      </p>
                      <button
                        type="button"
                        onClick={() => handleStatusChange('tracking')}
                        disabled={statusNotice?.kind === 'busy'}
                        title="误点保护：把这条预警回退为「跟踪中」"
                        className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-full border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-500 transition-colors hover:border-slate-300 hover:text-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        <RotateCcw className="h-3 w-3" />
                        回退
                      </button>
                    </div>
                  )}
                </div>


              </div>
            )}
          </DetailPanel>
        }
      />
    </div>
  );
}

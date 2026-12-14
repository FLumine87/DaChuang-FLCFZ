import { useEffect, useRef, useState } from 'react';
import { ArrowRight, ChevronLeft, ChevronRight, ClipboardCheck, ClipboardList, FileText, Image as ImageIcon, Mic } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useSteward } from '../services/steward';
import { getPersonalScreeningHistory } from '../services/mockApi';

const mediaMeta = {
  text: { label: '文字筛查', Icon: FileText },
  audio: { label: '语音筛查', Icon: Mic },
  image: { label: '图像筛查', Icon: ImageIcon },
} as const;

// 与下方文章的 h-[84px]、列表 gap-2.5 保持一致，用于按实际可用高度计算页容量。
const ROW_HEIGHT = 84;
const ROW_GAP = 10;

const timestamp = (value: string) => {
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? 0 : parsed;
};

const dateLabel = (value: string) => {
  if (!timestamp(value)) return '日期未知';
  return new Date(value).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' });
};

/** 星图下方的自适应摘要：当前空间能放多少条就显示多少条，其余记录分页查看。 */
export default function RecentScreeningCard() {
  const { data, error } = useSteward();
  const listRef = useRef<HTMLDivElement>(null);
  const [pageSize, setPageSize] = useState(1);
  const [page, setPage] = useState(0);
  const [rawTotal, setRawTotal] = useState<number | null>(null);
  const media = data?.multimodal_history ?? [];
  const scaleEntries = Object.entries(data?.series ?? {}).flatMap(([name, values]) =>
    values.map(item => ({
      id: `scale:${item.id}`,
      at: item.at,
      label: `${name} 量表`,
      detail: `本次得分 ${item.score}/${item.max}，保留该量表的原始结果。`,
      Icon: ClipboardCheck,
    })),
  );
  const mediaEntries = media.map(item => {
    const meta = mediaMeta[item.kind];
    return {
      id: `media:${item.id}`,
      at: item.at,
      label: meta.label,
      detail: item.conclusion || item.summary || item.filename || '已保存本次原始记录。',
      Icon: meta.Icon,
    };
  });
  const entries = [...scaleEntries, ...mediaEntries]
    .sort((a, b) => timestamp(b.at) - timestamp(a.at) || a.id.localeCompare(b.id));
  const total = entries.length;
  const pageCount = Math.max(1, Math.ceil(total / pageSize));
  const visibleStart = page * pageSize;
  const visibleEnd = visibleStart + pageSize;

  useEffect(() => {
    let active = true;
    void getPersonalScreeningHistory()
      .then(rows => { if (active) setRawTotal(rows.length); })
      .catch(() => { if (active) setRawTotal(null); });
    return () => { active = false; };
  }, [data?.evidence_count]);

  useEffect(() => {
    const node = listRef.current;
    if (!node) return;
    const updateCapacity = () => {
      const capacity = Math.max(1, Math.floor((node.clientHeight + ROW_GAP) / (ROW_HEIGHT + ROW_GAP)));
      setPageSize(current => current === capacity ? current : capacity);
    };
    updateCapacity();
    const observer = new ResizeObserver(updateCapacity);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    setPage(current => Math.min(current, pageCount - 1));
  }, [pageCount]);

  useEffect(() => {
    const node = listRef.current;
    if (node) node.scrollTop = page * pageSize * (ROW_HEIGHT + ROW_GAP);
  }, [page, pageSize, total]);

  return (
    <section className="ui-card flex min-h-[300px] flex-1 flex-col overflow-hidden p-5" aria-label="近期心理筛查记录">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="flex items-center gap-2 text-base font-semibold text-slate-800">
            <ClipboardList className="h-4 w-4 text-primary-600" />近期心理筛查记录
          </h2>
          <p className="mt-1 text-xs text-slate-500">
            {data?.settings.enabled ? `量表 ${scaleEntries.length} 条 · 多模态 ${mediaEntries.length} 条 · 每页 ${pageSize} 条` : '仅展示您已授权纳入档案的记录'}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {total > 0 && <span className="hidden rounded-full bg-slate-100 px-2.5 py-1 text-[11px] text-slate-500 sm:inline">已授权 {total} 条</span>}
          <Link to="/personal/records" className="inline-flex items-center gap-1 py-1 text-xs font-medium text-primary-600 hover:text-primary-700">
            查看全部记录<ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
      </div>

      {data && rawTotal !== null && rawTotal > total && (
        <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-800">
          原始筛查共 {rawTotal} 条；另有 {rawTotal - total} 条未授权管家使用，仍完整保留在「筛查记录」页。
        </p>
      )}

      {/* h-0 + flex-1 固定可见区域由栏布局分配；翻页只滚动内部列表，不改变卡片高度。 */}
      <div ref={listRef} className="mt-4 flex h-0 min-h-0 flex-1 flex-col gap-2.5 overflow-hidden" aria-label="本页筛查记录">
        {entries.map(({ id, at, label, detail, Icon }, index) => (
          <article key={id} data-record-id={id} aria-hidden={index < visibleStart || index >= visibleEnd} className="h-[84px] shrink-0 rounded-xl bg-slate-50 px-3 py-2.5">
            <div className="flex items-center justify-between gap-3">
              <p className="flex min-w-0 items-center gap-1.5 text-xs font-medium text-slate-700">
                <Icon className="h-3.5 w-3.5 shrink-0 text-primary-500" /><span className="truncate">{label}</span>
              </p>
              <time className="shrink-0 text-[11px] tabular-nums text-slate-400">{dateLabel(at)}</time>
            </div>
            <p className="mt-1.5 line-clamp-2 break-words text-xs leading-5 text-slate-500">{detail}</p>
          </article>
        ))}
        {!total && (
          <div className="rounded-xl bg-slate-50 p-4 text-sm leading-6 text-slate-500">
            {!data && !error ? '正在读取筛查记录…' : error ? '筛查记录暂时未能读取，可稍后刷新页面。' : data && !data.settings.enabled ? '心理管家尚未开启，这里不会读取您的个人筛查记录。' : '暂无已授权纳入档案的筛查记录。'}
          </div>
        )}
      </div>

      <div className="mt-auto pt-4">
        {total > 0 && (pageCount > 1 ? (
          <div className="flex flex-wrap items-center justify-center gap-2 text-xs">
            <button type="button" className="inline-flex items-center rounded-lg border border-slate-200 px-2 py-1.5 text-slate-600 hover:border-primary-300 disabled:cursor-not-allowed disabled:opacity-40" disabled={page === 0} onClick={() => setPage(current => Math.max(0, current - 1))}>
              <ChevronLeft className="h-3.5 w-3.5" />上一页
            </button>
            <span className="tabular-nums text-slate-400" aria-live="polite">第 {page + 1} / {pageCount} 页</span>
            <button type="button" className="inline-flex items-center rounded-lg border border-slate-200 px-2 py-1.5 text-slate-600 hover:border-primary-300 disabled:cursor-not-allowed disabled:opacity-40" disabled={page === pageCount - 1} onClick={() => setPage(current => Math.min(pageCount - 1, current + 1))}>
              下一页<ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        ) : <p className="text-center text-[11px] text-slate-400">已显示全部记录</p>)}
        <p className="mt-2 text-[11px] text-slate-400">不同量表分数不合并，筛查结果不构成诊断。</p>
      </div>
    </section>
  );
}
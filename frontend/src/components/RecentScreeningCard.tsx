import { useEffect, useState } from 'react';
import { ArrowRight, ClipboardCheck, ClipboardList, FileText, Image as ImageIcon, Mic } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useSteward } from '../services/steward';
import { getPersonalScreeningHistory } from '../services/mockApi';

import RecordPages, { PAGE_SIZE } from './RecordPages';

const mediaMeta = {
  text: { label: '文字筛查', Icon: FileText },
  audio: { label: '语音筛查', Icon: Mic },
  image: { label: '图像筛查', Icon: ImageIcon },
} as const;

const timestamp = (value: string) => {
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? 0 : parsed;
};

const dateLabel = (value: string) => {
  if (!timestamp(value)) return '日期未知';
  return new Date(value).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' });
};

export default function RecentScreeningCard() {
  const { data, error } = useSteward();
  const [rawTotal, setRawTotal] = useState<number | null>(null);
  const media = data?.multimodal_history ?? [];
  const scaleEntries = Object.entries(data?.series ?? {}).flatMap(([name, values]) =>
    values.map((item) => ({
      id: `scale:${item.id}`,
      at: item.at,
      label: `${name} 量表`,
      detail: `本次得分 ${item.score}/${item.max}，保留该量表的原始结果。`,
      Icon: ClipboardCheck,
    })),
  );
  const mediaEntries = media.map((item) => {
    const meta = mediaMeta[item.kind];
    return {
      id: `media:${item.id}`,
      at: item.at,
      label: meta.label,
      detail: item.conclusion || item.summary || item.filename || '已保存本次原始记录。',
      Icon: meta.Icon,
    };
  });
  const entries = [...scaleEntries, ...mediaEntries].sort(
    (a, b) => timestamp(b.at) - timestamp(a.at) || a.id.localeCompare(b.id),
  );
  const total = entries.length;
  useEffect(() => {
    let active = true;
    void getPersonalScreeningHistory()
      .then((rows) => {
        if (active) setRawTotal(rows.length);
      })
      .catch(() => {
        if (active) setRawTotal(null);
      });
    return () => {
      active = false;
    };
  }, [data?.evidence_count]);

  return (
    <section
      className="ui-card flex min-h-[300px] flex-1 flex-col overflow-hidden p-5"
      aria-label="近期心理筛查记录"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="flex items-center gap-2 text-base font-semibold text-slate-800">
            <ClipboardList className="h-4 w-4 text-primary-600" />
            近期心理筛查记录
          </h2>
          <p className="mt-1 text-xs text-slate-500">
            {data?.settings.enabled
              ? `量表 ${scaleEntries.length} 条 · 多模态 ${mediaEntries.length} 条 · 每页 ${PAGE_SIZE} 条`
              : '仅展示您已授权纳入档案的记录'}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {total > 0 && (
            <span className="hidden rounded-full bg-slate-100 px-2.5 py-1 text-[11px] text-slate-500 sm:inline">
              已授权 {total} 条
            </span>
          )}
          <Link
            to="/personal/records"
            className="inline-flex items-center gap-1 py-1 text-xs font-medium text-primary-600 hover:text-primary-700"
          >
            查看全部记录
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
      </div>

      {data && rawTotal !== null && rawTotal > total && (
        <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-800">
          原始筛查共 {rawTotal} 条；另有 {rawTotal - total} 条未授权管家使用，仍完整保留在「筛查记录」页。
        </p>
      )}

      {total > 0 && (
        <RecordPages
          items={entries}
          label="本页筛查记录"
          className={`mt-4 flex flex-col gap-2.5 ${total > PAGE_SIZE ? 'min-h-[272px]' : ''}`}
        >
          {({ id, at, label, detail, Icon }) => (
            <article
              key={id}
              data-record-id={id}
              className="h-[84px] shrink-0 rounded-xl bg-slate-50 px-3 py-2.5"
            >
              <div className="flex items-center justify-between gap-3">
                <p className="flex min-w-0 items-center gap-1.5 text-xs font-medium text-slate-700">
                  <Icon className="h-3.5 w-3.5 shrink-0 text-primary-500" />
                  <span className="truncate">{label}</span>
                </p>
                <time className="shrink-0 text-[11px] tabular-nums text-slate-400">{dateLabel(at)}</time>
              </div>
              <p className="mt-1.5 line-clamp-2 break-words text-xs leading-5 text-slate-500">{detail}</p>
            </article>
          )}
        </RecordPages>
      )}
      {!total && (
        <div className="rounded-xl bg-slate-50 p-4 text-sm leading-6 text-slate-500">
          {!data && !error
            ? '正在读取筛查记录…'
            : error
              ? '筛查记录暂时未能读取，可稍后刷新页面。'
              : data && !data.settings.enabled
                ? '心理管家尚未开启，这里不会读取您的个人筛查记录。'
                : '暂无已授权纳入档案的筛查记录。'}
        </div>
      )}
      <div className="mt-auto pt-2">
        <p className="mt-2 text-[11px] text-slate-400">不同量表分数不合并，筛查结果不构成诊断。</p>
      </div>
    </section>
  );
}

import { useState, type ReactNode } from 'react';

export const PAGE_SIZE = 3;

export default function RecordPages<T>({
  items,
  label,
  children,
  className,
  onPageChange,
}: {
  items: T[];
  label: string;
  children: (item: T) => ReactNode;
  className?: string;
  onPageChange?: () => void;
}) {
  const [index, setIndex] = useState(0);
  const count = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
  const page = Math.min(index, count - 1);
  const change = (next: number) => {
    setIndex(next);
    onPageChange?.();
  };
  const button =
    'rounded-lg border border-slate-200 px-3 py-1.5 text-slate-600 hover:border-primary-300 disabled:opacity-40';
  return (
    <>
      <div className={className ?? 'space-y-2'} aria-label={label}>
        {items.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).map(children)}
      </div>
      {count > 1 && (
        <nav
          aria-label={label + '翻页'}
          className="flex flex-wrap items-center justify-center gap-2 pt-2 text-xs"
        >
          <button type="button" className={button} disabled={!page} onClick={() => change(page - 1)}>
            上一页
          </button>
          <span className="tabular-nums text-slate-500" aria-live="polite">
            第 {page + 1} / {count} 页
          </span>
          <button
            type="button"
            className={button}
            disabled={page === count - 1}
            onClick={() => change(page + 1)}
          >
            下一页
          </button>
        </nav>
      )}
    </>
  );
}

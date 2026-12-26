import { useState } from 'react';
import LuminaOrb from './LuminaOrb';
import { configure, useCare, useOperation, useReviews } from '../services/care';
import { stewardApi, type Suggestion } from '../services/steward';
import { createPersonalPlan } from '../services/mockApi';
import { EvidenceList, Schedule } from './Care';

export function CareReview() {
  const reviews = useReviews();
  if (!reviews) return null;
  const item = reviews.reports.find((report) => report.period === 'recent')?.items[0];
  return (
    <article
      aria-label="近期回顾"
      className="space-y-2.5 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"
      style={{ backgroundImage: 'var(--ai-bloom)' }}
    >
      <h3 className="flex items-center gap-2 text-xs font-semibold text-primary-700">
        <LuminaOrb size={16} />
        近期回顾
      </h3>
      <p className="break-words text-sm leading-6 text-slate-700">
        {item?.text || '有了新的生活片段，我会在这里帮你回顾。'}
      </p>
      {item && <EvidenceList key={item.refs.join()} ids={item.refs} />}
    </article>
  );
}

export function SuggestedAction({ suggestions }: { suggestions: Suggestion[] }) {
  const care = useCare();
  const reviews = useReviews();
  const { busy, run, notice } = useOperation();
  const [saved, setSaved] = useState<string[]>([]);
  const [short, setShort] = useState<string[]>([]);
  const offered = suggestions.filter(
    (s) => s.state === 'suggested' && !care?.preferences.blocked.includes(s.title),
  );
  const accepted = suggestions.filter((s) => s.state === 'accepted');
  const alternatives = (reviews?.resources ?? []).filter(
    (r) => !suggestions.some((s) => s.title === r.title),
  );
  const options = [...offered, ...alternatives]
    .filter(
      (item, i, all) =>
        !saved.includes(item.title) &&
        !care?.preferences.blocked.includes(item.title) &&
        all.findIndex((other) => other.title.trim() === item.title.trim()) === i,
    )
    .slice(0, 3);
  return (
    <div className="space-y-4">
      {notice && (
        <p className="text-sm text-primary-700" role="status">
          {notice}
        </p>
      )}
      {options.map((choice) => {
        const ai = 'id' in choice ? choice : null;
        const small = 'small' in choice ? choice.small : '';
        const simpler = short.includes(choice.title);
        const detail = small && simpler ? small : choice.detail;
        return (
          <article
            key={choice.title}
            className="ai-surface space-y-2.5 rounded-2xl border p-4"
          >
            <div className="flex items-center gap-2 text-xs font-semibold text-primary-600">
              <LuminaOrb size={16} />
              {ai ? 'AI 管家建议' : '推荐练习'}
            </div>
            <h3 className="text-lg font-semibold text-slate-900">{choice.title}</h3>
            <p className="text-sm leading-7 text-slate-700">{detail}</p>
            {choice.reason && <p className="text-xs leading-5 text-slate-500">{choice.reason}</p>}
            <div className="flex flex-wrap items-center gap-4 pt-1 text-sm">
              <button
                className="rounded-xl bg-primary-600 px-4 py-2 font-medium text-white disabled:opacity-60"
                disabled={busy || saved.includes(choice.title)}
                onClick={() =>
                  void run(async () => {
                    if (ai) await stewardApi.suggestion(ai.id, 'accept');
                    else {
                      const result = await createPersonalPlan({ title: choice.title, detail });
                      if (!result) throw new Error('计划未保存');
                      window.dispatchEvent(new Event('steward-plans-changed'));
                    }
                    setSaved((old) => [...old, choice.title]);
                  }, '已加入行动计划')
                }
              >
                {saved.includes(choice.title) ? '已加入' : '加入行动计划'}
              </button>
              <details className="text-xs text-slate-500">
                <summary className="cursor-pointer py-2">更多</summary>
                <div className="flex flex-wrap items-center gap-3 py-2">
                  {ai && <EvidenceList ids={ai.evidence_ids} />}
                  {small && small !== choice.detail && (
                    <button
                      onClick={() =>
                        setShort((old) =>
                          simpler ? old.filter((t) => t !== choice.title) : [...old, choice.title],
                        )
                      }
                    >
                      {simpler ? '原来的步骤' : '更轻松一点'}
                    </button>
                  )}
                  {(ai || care) && (
                    <button
                      disabled={busy}
                      onClick={() =>
                        void run(async () => {
                          if (ai) await stewardApi.suggestion(ai.id, 'dismiss');
                          else if (care)
                            await configure(care.preferences, {
                              blocked: [...care.preferences.blocked, choice.title],
                            });
                        }, '已收起这条建议')
                      }
                    >
                      暂不推荐
                    </button>
                  )}
                </div>
              </details>
            </div>
          </article>
        );
      })}
      {!options.length && !accepted.length && (
        <p className="text-sm text-slate-500">有了合适的建议，我会放在这里。</p>
      )}
      {accepted.length > 0 && (
        <details className="border-t border-slate-100 pt-3 text-sm text-slate-500">
          <summary className="cursor-pointer py-2">已加入的建议 · {accepted.length}</summary>
          {accepted.map((s) => (
            <div key={s.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span>{s.title}</span>
              {s.plan_id && <Schedule plan={s.plan_id} title={s.title} label="提醒我执行" />}
            </div>
          ))}
        </details>
      )}
    </div>
  );
}

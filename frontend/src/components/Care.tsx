import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import LuminaOrb from './LuminaOrb';
import { CalendarClock, MessageCircleHeart } from 'lucide-react';
import {
  act,
  change,
  chatLink,
  configure,
  reloadCare,
  disablePush,
  enablePush,
  useCare,
  useOperation,
  type CareItem,
  type Preferences,
} from '../services/care';
import { stewardApi, useSteward } from '../services/steward';
import { request } from '../services/http';

export const btn =
  'btn-glaze rounded-xl border border-slate-200 px-3 py-2 text-sm hover:bg-primary-50 disabled:opacity-50';
export const field = 'min-w-0 w-full rounded-xl border border-slate-200 bg-white p-2 text-sm text-slate-800';
const primary = 'inline-flex items-center justify-center rounded-xl bg-primary-600 px-3 py-2 text-sm font-medium text-white disabled:opacity-50';
function suggestedTime(p: Preferences, after?: number) {
  const now = new Date();
  const date = new Date(Math.max(Date.now(), (after ?? 0) * 1000));
  date.setDate(date.getDate() + 1);
  date.setHours(19, 0, 0, 0);
  // Prefer an evening outside quiet hours in the user's configured time zone.
  for (let i = 0; i < 24; i++) {
    if (+date > +now && !isQuiet(localInput(date), p)) break;
    date.setHours(date.getHours() - 1);
  }
  return localInput(date);
}

function isQuiet(value: string, p: Preferences) {
  if (!Number.isFinite(Date.parse(value))) return false;
  const hour = Number(
    new Intl.DateTimeFormat('en-GB', { timeZone: p.zone, hour: '2-digit', hourCycle: 'h23' }).format(
      new Date(value),
    ),
  );
  const { quiet_start: start, quiet_end: end } = p;
  return start <= end ? hour >= start && hour < end : hour >= start || hour < end;
}

const clock = (t: number) =>
  new Date(t * 1000).toLocaleString('zh-CN', { dateStyle: 'short', timeStyle: 'short' });

function localInput(date: Date) {
  return new Date(+date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function proposal(text: string) {
  if (
    !/(提醒我|帮我安排|陪我练|到时问我|叫我|记得问我)/.test(text) ||
    /不要|不再|不用|取消|别提醒/.test(text)
  )
    return;
  const date = new Date();
  const day = text.match(/周([一二三四五六日天])/);
  const hour = text.match(
    /(上午|下午|晚上|晚|早上)?\s*(\d{1,2}|十二|十一|[一二三四五六七八九十])(?:点|:|：)(半|\d{1,2})?/,
  );
  let when = '';
  if (hour && (day || /明天|今天|明晚|今晚/.test(text))) {
    const weekday = day ? '日一二三四五六'.indexOf(day[1].replace('天', '日')) : 0;
    const offset = day
      ? /下周/.test(text)
        ? 7 - date.getDay() + (weekday || 7) - (date.getDay() === 0 ? 7 : 0)
        : (weekday - date.getDay() + 7) % 7
      : /明天|明晚/.test(text)
        ? 1
        : 0;
    const h = /^\d+$/.test(hour[2])
      ? Number(hour[2])
      : ['零', '一', '二', '三', '四', '五', '六', '七', '八', '九', '十', '十一', '十二'].indexOf(hour[2]);
    const minutes = hour[3] === '半' ? 30 : Number(hour[3] || 0);
    if (h > 23 || minutes > 59) return { title: text.slice(0, 160), when };
    date.setDate(date.getDate() + offset);
    date.setHours(h + (h < 12 && /晚|下午/.test(text) ? 12 : 0), minutes, 0, 0);
    if (+date > Date.now()) when = localInput(date);
  }
  return { title: text.slice(0, 160), when };
}

type ScheduleProps = {
  title?: string;
  when?: string;
  label?: string;
  source?: string;
  plan?: number;
  thread?: string;
  item?: CareItem;
};
export function Schedule({
  title = '',
  when = '',
  label = '约个时间',
  source,
  plan,
  thread,
  item,
}: ScheduleProps) {
  const data = useCare();
  const { data: profile } = useSteward();
  const [open, setOpen] = useState(false);
  const [time, setTime] = useState('');
  const [id, setId] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  const { busy, notice, run } = useOperation();
  useEffect(() => {
    if (open) dialog.current?.showModal();
  }, [open]);
  if (!data || (source && !profile?.settings.screening) || (plan && !profile?.settings.feedback)) return null;

  return (
    <div className="text-sm">
      <button
        type="button"
        className="inline-flex items-center gap-1.5 py-2 font-medium text-primary-600"
        onClick={() => {
          setTime(when || suggestedTime(data.preferences, item?.due));
          setId(crypto.randomUUID());
          setOpen(true);
        }}
      >
        <CalendarClock size={16} />
        {label}
      </button>
      {!open && notice && (
        <span role="status" className="ml-2">
          {notice}
        </span>
      )}
      {open && (
        <dialog
          ref={dialog}
          onClose={() => setOpen(false)}
          aria-label="确认约定"
          className="ui-card m-auto w-[min(92vw,26rem)] p-5 backdrop:bg-black/30"
        >
          <form
            className="grid gap-4"
            onSubmit={(e) => {
              e.preventDefault();
              const form = new FormData(e.currentTarget);
              const due = Date.parse(String(form.get('time'))) / 1000;
              const times = {
                due,
                expires: due + (item ? item.expires - item.due : 86400),
                override_quiet: form.has('override'),
              };
              void run(async () => {
                if (item) await act(item, 'reschedule', times);
                else
                  await change('/followups', {
                    ...times,
                    title: form.get('title'),
                    request_id: id,
                    source,
                    plan_id: plan,
                    thread_id: profile?.settings.chat ? thread : undefined,
                  });
                dialog.current?.close();
              }, '已安排，可在设置中管理');
            }}
          >
            <h3 className="text-lg font-semibold">确认约定</h3>
            <label>
              想让我跟进什么？
              <input
                name="title"
                className={field}
                required
                maxLength={160}
                defaultValue={
                  item?.title ||
                  title ||
                  profile?.suggestions.find((s) => s.state === 'suggested')?.title ||
                  '聊聊最近的感受'
                }
                readOnly={!!item}
              />
            </label>
            <label>
              提醒时间（本地时间）
              <input
                type="datetime-local"
                name="time"
                required
                min={localInput(new Date())}
                value={time}
                onChange={(e) => setTime(e.target.value)}
                className={field}
              />
            </label>
            {isQuiet(time, data.preferences) && (
              <label key={time}>
                <input type="checkbox" name="override" required /> 这个时间通常免打扰，本次仍然提醒我
              </label>
            )}
            {notice && <p role="status">{notice}</p>}
            <div className="flex justify-end gap-2">
              <button type="button" className={btn} onClick={() => dialog.current?.close()}>
                取消
              </button>
              <button className={primary} disabled={busy}>
                确认安排
              </button>
            </div>
          </form>
        </dialog>
      )}
    </div>
  );
}

export function EvidenceList({ ids }: { ids: string[] }) {
  const [lines, set] = useState<string[]>([]);
  if (!ids.length) return null;
  return (
    <details
      className="text-xs text-slate-500"
      onToggle={(e) => {
        if (e.currentTarget.open)
          void stewardApi
            .evidence(0, ids)
            .then((rows) =>
              set(
                rows.length
                  ? rows.map((r) => clock(Date.parse(r.occurred_at) / 1000) + ' · ' + r.body.slice(0, 120))
                  : ['依据已失效'],
              ),
            )
            .catch(() => set(['暂时无法读取依据']));
        else set([]);
      }}
    >
      <summary className="cursor-pointer">查看依据</summary>
      {lines.map((line, i) => (
        <p className="mt-2 break-all" key={i}>
          {line}
        </p>
      ))}
    </details>
  );
}

export function CareCard({
  chat = false,
  id,
  onDraft,
  excludeTopics,
}: {
  chat?: boolean;
  id?: string;
  onDraft?: (text: string) => void;
  /** 不展示的话题（例如首页不弹「行动建议」）。指定 id 时不受影响。 */
  excludeTopics?: string[];
}) {
  const data = useCare();
  const item = id
    ? data?.messages.find((m) => m.id === id)
    : data?.messages.find((m) => !excludeTopics?.includes(m.topic));
  const ref = useRef<HTMLDivElement>(null);
  const { busy, notice, run } = useOperation();
  useEffect(() => {
    if (!ref.current || !item || item.seen) return;
    const watcher = new IntersectionObserver((entries) => {
      if (entries[0]?.isIntersecting && !document.hidden) {
        watcher.disconnect();
        void act(item, 'seen').catch(() => {});
      }
    });
    watcher.observe(ref.current);
    return () => watcher.disconnect();
  }, [item]);
  if (!item) return id && data ? <p className="text-sm text-slate-500">这条关怀已处理或失效。</p> : null;
  const automatic = ['care', 'feedback'].includes(item.kind);
  const drafts = item.drafts?.length
    ? item.drafts
    : item.kind === 'care' || item.kind === 'screening'
      ? ['想和你聊聊这件事', '我还没想好怎么说']
      : ['现在方便，开始吧', '我想晚一点再聊'];
  return (
    <div ref={ref} className="ui-card ai-surface mt-4 space-y-2.5 border p-4 text-sm text-slate-700">
      <div className="flex items-center gap-2.5 font-semibold text-primary-700">
        <span className="grid h-7 w-7 place-items-center rounded-lg border border-primary-100 bg-white/90 text-primary-600 shadow-sm">
          <MessageCircleHeart size={15} />
        </span>
        <span>{item.topic}</span>
        <LuminaOrb size={16} className="ml-auto" />
      </div>
      <p className="break-words leading-6">{item.title}</p>

      <div className="flex flex-wrap items-center gap-3">
        {item.kind === 'care' && item.topic === '行动建议' ? (
          <Link className={primary} to="/personal/me/feed" onClick={() => void act(item, 'read').catch(() => reloadCare())}>
            查看建议
          </Link>
        ) : item.kind === 'feedback' ? (
          <Link
            onClick={() => void act(item, 'read').catch(() => reloadCare())}
            to={'/personal/dashboard?plan=' + item.plan_id}
          >
            反馈感受 →
          </Link>
        ) : chat && id ? (
          onDraft && (
            <div className="flex flex-wrap gap-2" aria-label="可编辑的回复草稿">
              {drafts.slice(0, 2).map((text) => (
                <button key={text} className={btn} type="button" onClick={() => onDraft(text)}>
                  {text}
                </button>
              ))}
            </div>
          )
        ) : (
          <Link className={primary} to={chatLink(item)}>
            聊一聊
          </Link>
        )}
        <details className="text-xs text-slate-500">
          <summary className="cursor-pointer py-2">更多</summary>
          <div className="flex flex-wrap items-center gap-3 py-2">
            <EvidenceList ids={item.refs} />
            {item.expires > Date.now() / 1000 + 3600 && (
              <button
                disabled={busy}
                onClick={() => void run(() => act(item, 'snooze', { due: Date.now() / 1000 + 3600 }))}
              >
                一小时后
              </button>
            )}
            {!automatic && <Schedule item={item} label="改期" />}
            <button disabled={busy} onClick={() => void run(() => act(item, 'dismiss'))}>
              结束
            </button>
            {automatic && (
              <button disabled={busy} onClick={() => void run(() => act(item, 'mute_topic'))}>
                不再提醒此话题
              </button>
            )}
          </div>
        </details>
      </div>
      {notice && <p role="status">{notice}</p>}
    </div>
  );
}

export function PlanFeedback({ id, selected }: { id: number; selected?: boolean }) {
  const { data } = useSteward();
  const care = useCare();
  const requestItem = care?.messages.find((m) => m.kind === 'feedback' && m.plan_id === id);
  const { busy, notice, run } = useOperation();
  const panel = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (selected && requestItem && panel.current) panel.current.open = true;
  }, [selected, requestItem?.id]);
  if (!data?.settings?.enabled || !data.settings.feedback) return null;
  return (
    <details ref={panel} className="mt-2 text-xs text-slate-600">
      <summary className="cursor-pointer">这次有帮助吗？</summary>
      <div className="mt-2 flex flex-wrap gap-1">
        {Object.entries({
          helpful: '有帮助',
          neutral: '一般',
          unhelpful: '没帮助',
          difficult: '执行困难',
        }).map(([value, label]) => (
          <button
            type="button"
            className={btn}
            disabled={busy}
            key={value}
            onClick={() =>
              void run(async () => {
                await request.post('/api/personal/steward/feedback', { plan_id: id, value });
                if (requestItem) await act(requestItem, 'complete').catch(() => reloadCare());
              }, '已记录 · ' + label)
            }
          >
            {label}
          </button>
        ))}
      </div>
      <span role="status">{notice}</span>
    </details>
  );
}

export function CareSettings() {
  const data = useCare();
  const { data: profile } = useSteward();
  const { notice, run, busy } = useOperation();
  const [subscribed, setSubscribed] = useState(false);
  useEffect(() => {
    let alive = true;
    if (data && 'serviceWorker' in navigator)
      void navigator.serviceWorker
        .getRegistration(import.meta.env.BASE_URL)
        .then((reg) => reg?.pushManager?.getSubscription())
        .then((sub) => {
          if (alive) setSubscribed(!!sub);
        })
        .catch(() => {});
    return () => {
      alive = false;
    };
  }, [data?.push_key]);
  if (!data) return null;
  const p = data.preferences;
  const paused = p.pause > Date.now() / 1000;
  const save = (patch: Partial<Preferences>, message = '已保存') =>
    void run(() => configure(p, patch), message);
  const feedback = !!profile?.settings.feedback;
  return (
    <section className="mt-4 space-y-3 border-t border-slate-100 pt-4 text-sm">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h3 className="font-semibold text-slate-800">陪伴与主动关怀{data.preview && ' · 预览模式'}</h3>
          <p className="mt-1 text-xs leading-5 text-slate-500">
            {paused
              ? '已暂停至 ' + clock(p.pause)
              : '我会根据你允许使用的记录，偶尔问问近况。' +
                (feedback && (p.reviews || !p.version) ? '行动完成后，也会问问感受。' : '')}
          </p>
        </div>
        <button
          role="switch"
          type="button"
          aria-label="允许主动关怀"
          aria-checked={p.active}
          disabled={busy}
          className={
            'h-6 w-11 shrink-0 rounded-full p-0.5 transition-colors ' +
            (p.active ? 'bg-primary-500' : 'bg-slate-300')
          }
          onClick={() =>
            save(
              {
                active: !p.active,
                mode: 'auto',
                ...(!p.version ? { reviews: feedback } : {}),
                ...(!p.version ? { zone: Intl.DateTimeFormat().resolvedOptions().timeZone } : {}),
              },
              p.active ? '已关闭主动关怀' : '已开启主动关怀',
            )
          }
        >
          <span
            className={
              'block h-5 w-5 rounded-full bg-white shadow-sm transition-transform ' +
              (p.active ? 'translate-x-5' : 'translate-x-0')
            }
          />
        </button>
      </div>
      {paused && (
        <button className={btn} disabled={busy} onClick={() => save({ pause: 0, pause_all: false })}>
          恢复提醒
        </button>
      )}
      <details>
        <summary className="cursor-pointer text-xs font-medium text-primary-600">
          管理提醒{data.followups.length ? ' · ' + data.followups.length + ' 个约定' : ''}
        </summary>
        <div className="mt-3 space-y-3 text-xs text-slate-600">
          {p.active && (
            <p>
              每天最多 {p.daily} 次，每周最多 {p.weekly} 次。
              {p.quiet_start !== p.quiet_end && p.quiet_start + ' 点至 ' + p.quiet_end + ' 点免打扰。'}
              已确认的约定按原时间执行。
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            {p.active && !paused && (
              <button
                className={btn}
                disabled={busy}
                onClick={() => save({ pause: Date.now() / 1000 + 604800, pause_all: false })}
              >
                关怀暂停一周
              </button>
            )}
            {!paused && data.followups.length > 0 && (
              <button
                className={btn}
                disabled={busy}
                onClick={() => save({ pause: Date.now() / 1000 + 604800, pause_all: true })}
              >
                所有提醒暂停一周
              </button>
            )}
            {feedback && p.active && (
              <button className={btn} disabled={busy} onClick={() => save({ reviews: !p.reviews })}>
                {p.reviews ? '关闭' : '开启'}行动回访
              </button>
            )}
            {(data.push_key || subscribed) && (
              <button
                className={btn}
                disabled={busy}
                onClick={() =>
                  void run(
                    async () => {
                      if (subscribed) await disablePush();
                      else await enablePush(data.push_key);
                      setSubscribed(!subscribed);
                    },
                    subscribed ? '已关闭浏览器通知' : '已开启浏览器通知',
                  )
                }
              >
                {subscribed ? '关闭浏览器通知' : '开启浏览器通知'}
              </button>
            )}
          </div>
          {(['muted', 'blocked'] as const).map((k) =>
            p[k].map((v) => (
              <button
                className={btn}
                key={k + v}
                disabled={busy}
                onClick={() => save({ [k]: p[k].filter((t) => t !== v) })}
              >
                恢复「{v}」
              </button>
            )),
          )}
          {(p.focus || p.name || p.goal || p.length !== '适中' || p.voice !== '温和') && (
            <div className="flex flex-wrap gap-2">
              {p.goal && (
                <button className={btn} disabled={busy} onClick={() => save({ goal: '', goal_date: '' })}>
                  结束目标「{p.goal}」
                </button>
              )}
              {p.focus && (
                <button className={btn} disabled={busy} onClick={() => save({ focus: '' })}>
                  取消关注「{p.focus}」
                </button>
              )}
              {(p.name || p.voice !== '温和' || p.length !== '适中') && (
                <button
                  className={btn}
                  disabled={busy}
                  onClick={() => save({ name: '', voice: '温和', length: '适中' })}
                >
                  恢复默认称呼和语气
                </button>
              )}
            </div>
          )}
          <Schedule />
          {data.followups.map((item) => (
            <div className="flex flex-wrap items-center gap-3" key={item.id}>
              <span className="flex-1 break-words">
                {clock(item.due)} · {item.title}
              </span>
              <Schedule item={item} label="改期" />
              <button disabled={busy} onClick={() => void run(() => act(item, 'cancel'), '已取消约定')}>
                取消
              </button>
            </div>
          ))}
        </div>
      </details>
      {notice && (
        <p role="status" className="text-xs text-slate-500">
          {notice}
        </p>
      )}
    </section>
  );
}

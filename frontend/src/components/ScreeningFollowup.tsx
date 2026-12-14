import { useState, type FormEvent } from 'react';
import type { RetrievalAssessment } from '../services/screeningAssessment';
import CurrentSafetyNotice from './CurrentSafetyNotice';

const domains = [
  ['PHQ-9', '情绪低落或兴趣下降'],
  ['GAD-7', '紧张或反复担忧'],
  ['ISI', '入睡困难、夜醒或早醒'],
];

export default function ScreeningFollowup({ assessment, busy, save }: {
  assessment: RetrievalAssessment; busy: boolean; save: (answers: Record<string, string>) => void;
}) {
  const previous = assessment.followupAnswers ?? {};
  const suggested = assessment.questions.find((question) => question.domain);
  const [domain, setDomain] = useState(previous.symptomDomain || suggested?.domain || '');
  const [status, setStatus] = useState(previous.symptomStatus || 'unsure');
  const [duration, setDuration] = useState(previous.duration || 'unknown');
  const [frequency, setFrequency] = useState(previous.frequency || 'unknown');
  const [impact, setImpact] = useState(previous.functionalImpact || 'unknown');
  const [transcript, setTranscript] = useState(previous.confirmedTranscript || '');
  const audio = assessment.queryModality === 'audio';
  const canSave = (!!domain && (status !== 'unsure' || !!previous.symptomDomain))
    || (audio && transcript.trim() !== (previous.confirmedTranscript || ''));
  const formClass = 'mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2';

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSave || busy) return;
    const answers: Record<string, string> = {};
    if (domain) {
      Object.assign(answers, { symptomDomain: domain, symptomStatus: status,
        duration: status === 'present' ? duration : 'unknown', frequency: status === 'present' ? frequency : 'unknown',
        functionalImpact: status === 'present' ? impact : 'unknown' });
    }
    if (audio) answers.confirmedTranscript = transcript.trim();
    save(answers);
  }

  return <details className="mt-4 rounded-lg border border-slate-200 px-4 py-3">
    <summary className="cursor-pointer text-sm font-medium text-slate-700">补充本次近况（选填）</summary>
    <form className="mt-3 space-y-3 text-sm text-slate-700" onSubmit={submit}>
      {suggested && <p className="text-slate-500">{suggested.prompt}</p>}
      <div className="grid gap-3 sm:grid-cols-2">
        <label>想说明哪方面<select className={formClass} value={domain} onChange={(event) => {
          setDomain(event.target.value); setStatus('unsure'); setDuration('unknown'); setFrequency('unknown'); setImpact('unknown');
        }}>
          <option value="">请选择</option>
          {domains.map(([code, label]) => <option key={code} value={code}>{label}</option>)}
        </select></label>
        {domain && <label>您近期有这方面的困扰吗<select className={formClass} value={status} onChange={(event) => setStatus(event.target.value)}>
          <option value="unsure">尚不确定</option><option value="present">有</option><option value="absent">无明显困扰</option>
        </select></label>}
      </div>
      {domain && status === 'present' && <div className="grid gap-3 sm:grid-cols-3">
        <label>持续时间<select className={formClass} value={duration} onChange={(event) => setDuration(event.target.value)}>
          <option value="unknown">不确定</option><option value="less_than_week">不到一周</option><option value="one_to_two_weeks">一到两周</option><option value="two_weeks_or_more">两周及以上</option>
        </select></label>
        <label>出现频率<select className={formClass} value={frequency} onChange={(event) => setFrequency(event.target.value)}>
          <option value="unknown">不确定</option><option value="occasionally">偶尔</option><option value="several_days">有些日子</option><option value="most_days">大多数日子</option>
        </select></label>
        <label>日常生活影响<select className={formClass} value={impact} onChange={(event) => setImpact(event.target.value)}>
          <option value="unknown">不确定</option><option value="none">没有明显影响</option><option value="mild">轻微影响</option><option value="significant">明显影响</option>
        </select></label>
      </div>}
      {audio && <label className="block">本人确认的语音内容<textarea className={formClass} rows={3} maxLength={6000}
        value={transcript} onChange={(event) => setTranscript(event.target.value)} placeholder="可填入这段录音中您本人说过的话" /></label>}
      {audio && transcript !== previous.confirmedTranscript && <CurrentSafetyNotice draft={transcript} />}
      <button type="submit" className="ui-button" disabled={busy || !canSave}>{busy ? '正在保存…' : '保存补充信息'}</button>
      <p className="text-xs text-slate-500">补充信息会保存到这条筛查记录，并用于近期综合评估。</p>
    </form>
  </details>;
}

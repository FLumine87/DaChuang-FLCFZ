import { useCallback, useEffect, useRef, useState } from 'react';
import { getToken, request } from './http';
import { usePageActive } from './pageActivity';

export type RiskLevel='unknown'|'green'|'yellow'|'orange'|'red';
export const riskLabels:Record<RiskLevel,string>={unknown:'待评估',green:'正常',yellow:'需要关注',orange:'建议人工复核',red:'优先人工复核'};

export function reviewTaskLabel(task: { level: RiskLevel; reviewTrack?: 'routine' | 'safety' | null; staleEvidence?: boolean }) {
  if (task.staleEvidence) return '历史复核记录';
  if (task.reviewTrack === 'safety') return task.level === 'red' ? '安全线索 · 优先核实' : '安全线索 · 人工核实';
  if (task.reviewTrack === 'routine') return riskLabels[task.level];
  return undefined;
}
export interface RiskItem { id:string; source_id:string; source_hash:string; at:string; status:string; label?:string; kind?:string; recent?:boolean; urgent?:boolean; feature?:string; quote?:string; certainty?:string }
export interface RiskDecision {
  code: string; label: string; level: RiskLevel; qualifying_days: number;
  scale: { score: number; max_score: number; severity: string; at: string; source_id: string; version: string; weight: number } | null;
  record_days: { date: string; source_id: string; weight: number; duration_days: number }[];
  reasons: string[]; missing: string[]; valid_until: string | null; priority_until?: string | null; rule_version?: string;
}
export interface RiskSummary {
  window_days?: number;
  decisions?: RiskDecision[];
  review_history?:{item_id:string;action:string;note:string;actor_id:number;created_at:string}[];
  level:RiskLevel;label:string;rule_version:string;data_version:string;window_start:string;window_end:string;computed_at:string;notice:string;
  reasons:{text:string;source_ids:string[]}[];
  dimensions:{code:string;label:string;level:RiskLevel;severity:string;score?:number;max_score?:number;at?:string;count:number;trend:{delta:number;label:string;previous_at:string}|null}[];
  coverage:{records:number;scales:number;multimodal:number;incompatible:number;dimension_count:number};
  safety:{status:string;urgent?:boolean;flags:RiskItem[]};ai:{status:string;units:number;completed:number;failed:number;findings:RiskItem[]};
  evidence:{id:string;at:string;kind:string;reference:string}[];
}

/** A readable overview of the canonical result, without exposing workflow rules. */
export function riskOverview(data: RiskSummary): string {
  const checks = data.decisions?.filter((item) => item.level === data.level) ?? [];
  const primary = checks[0];
  if (data.level === 'green') {
    const scope = checks.map((item) => item.label).join('、');
    return scope ? `近期${scope}的量表分数较低，现有记录未提示明显需要关注的线索。` : '现有筛查记录未提示明显需要关注的线索。';
  }
  if (data.level === 'orange' || data.level === 'red') {
    const evidence = primary?.reasons.slice(0, 2).join('，') || '近期量表与多日本人记录相互支持';
    return `${evidence}。${riskLabels[data.level]}。`;
  }
  if (data.level === 'yellow') {
    if (!primary && data.safety.flags.some((flag) => flag.recent && flag.status !== 'resolved')) return '近期有安全线索待人工核实。';
    const evidence = primary?.reasons[0] || '近期有本人报告的困扰线索';
    return `${evidence}。可以自愿补充近况，困扰持续或影响生活时可联系专业人员。`;
  }
  return '近期还缺有效量表，独立的多模态筛查记录也少于 3 条。';
}

export function useRiskSummary(caseId?:string) {
  const active=usePageActive(),token=getToken();
  const endpoint=caseId?`/api/admin/cases/${encodeURIComponent(caseId)}/risk-summary`:'/api/personal/risk-summary';
  const key=token+':'+endpoint;
  const [state,setState]=useState<{key:string;data?:RiskSummary;error?:string}>({key:''});
  const sequence=useRef(0);
  const load=useCallback(async()=>{
    const order=++sequence.current;
    try {
      const data=await request.get<RiskSummary>(endpoint);
      if(!data?.coverage || !data?.safety || !data?.ai)throw new Error('近期综合结果暂未返回，请稍后重试');
      if(getToken()===token && sequence.current===order)setState({key,data});
    }catch(e){if(getToken()===token && sequence.current===order)setState({key,error:e instanceof Error?e.message:'近期综合结果暂不可用'});}
  },[endpoint,key,token]);
  useEffect(()=>{
    if(!active)return;
    let live=true;
    const update=()=>{if(live)void load();};
    update();const timer=setInterval(update,30000);
    window.addEventListener('risk-summary-changed',update);
    return()=>{live=false;clearInterval(timer);window.removeEventListener('risk-summary-changed',update);};
  },[active,load]);
  return {...(state.key===key?state:{}),reload:load};
}

export async function reviewRisk(caseId:string,item:RiskItem,action:string,note:string) {
  const value=await request.post<RiskSummary>(`/api/admin/cases/${encodeURIComponent(caseId)}/risk-reviews`,{item_id:item.id,source_hash:item.source_hash,action,note});
  window.dispatchEvent(new Event('risk-summary-changed'));
  return value;
}

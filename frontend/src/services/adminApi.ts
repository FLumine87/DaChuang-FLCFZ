/** Management views use this module so their data source is explicit. */
import { request, USE_MOCK } from './http';
import {
  alertRecords as sampleAlerts,
  caseRecords as sampleCases,
  trendData as sampleTrend,
  alertDistribution as sampleDistribution,
  screeningRecords as sampleScreenings,
  type AlertRecord,
  type CaseRecord,
} from '../admin/data/adminMockData';

export { USE_MOCK };

export interface AdminSupplement {
  id: number;
  name: string;
  kind: 'text' | 'audio' | 'image';
  screeningId?: string;
  text?: string;
  filename?: string;
  hasMedia?: boolean;
  description?: string;
  createdAt: string;
  analysis?: { level?: string; levelLabel?: string; conclusion?: string; reason?: string; alertId?: string; [key: string]: unknown };
}

export async function listAdminSupplements(filters: {
  keyword?: string; kind?: string; page?: number;
}): Promise<Page<AdminSupplement>> {
  if (USE_MOCK) return { items: [], total: 0, page: 1, pageSize: 50 };
  return request.get<Page<AdminSupplement>>(`/api/admin/supplements?${params(filters)}`);
}

/** 按服务端 total 翻完所有页，供筛查、检索等需要完整列表的页面使用。 */
export async function listAllAdminSupplements(): Promise<AdminSupplement[]> {
  const first = await listAdminSupplements({ page: 1 });
  const items = [...first.items];
  const pageCount = Math.ceil(first.total / first.pageSize);
  for (let page = 2; page <= pageCount; page += 1) {
    const data = await listAdminSupplements({ page });
    items.push(...data.items);
  }
  return items;
}

export function getAdminSupplementMedia(id: number) {
  return request.get<{ content: string; mimeType: string }>(`/api/admin/supplements/${id}/media`);
}

/** 删除筛查管理里的一条多模态采集记录（连带便签与上传的媒体文件）。 */
export async function deleteAdminSupplement(id: number): Promise<boolean> {
  if (USE_MOCK) return true;
  await request.del<{ deleted: number }>(`/api/admin/supplements/${id}`);
  return true;
}

export interface AdminStats {
  totalScreenings: number;
  monthlyScreenings: number;
  openAlerts: number;
  completionRate: number;
  seedRecords: number;
}

export interface AdminDashboardData {
  stats: AdminStats;
  trendData: { date: string; count: number; alerts: number }[];
  alertDistribution: { name: string; value: number; color: string }[];
  alertRecords: AlertRecord[];
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  pageSize: number;
}

export interface AlertEvent {
  id: number;
  fromStatus: string | null;
  toStatus: string;
  note: string;
  actor: string;
  createdAt: string;
}

export interface AdminAlertDetail extends AlertRecord {
  reviewEvidence?: import('./riskSummary').RiskDecision | null;
  assigneeId: number | null;
  followUpNotes: string;
  score: number | null;
  maxScore: number | null;
  questionnaire: string;
  history: AlertEvent[];
}

export interface Assignee {
  id: number;
  name: string;
  role: string;
}

export interface AdminCaseDetail extends CaseRecord {
  agentSubject?: string;
  ownershipAmbiguous?: boolean;
  supplements?: { id: number; kind: string; text?: string; filename?: string; description?: string; createdAt: string }[];
  tasks?: { id: string; title: string; state: string; assignee: string; due_at: string }[];
  assessmentState?: { status: 'none' | 'unknown' | 'current' | 'outdated'; createdAt?: string; newRecords: number; changedRecords: number; removedRecords?: number };
  userId: number | null;
  notes: string;
  screenings: { id: string; questionnaire: string; score: number; maxScore: number; alertLevel: string; date: string }[];
  alerts: { id: string; level: string; status: string; createdAt: string }[];
  timeline: { id: number | string; type: string; title: string; description: string; date: string }[];
}

export interface WorkQueue {
  date: string; timezone: string; openAlerts: number; unassignedAlerts: number;
  todayUnassignedAlerts: number;
  dueToday: number; overdue: number; pendingReview: number;
  tasks: { id: string; subject: string; caseId?: string; title: string; state: string; assignee: string; due_at: string }[];
}
export async function getWorkQueue(): Promise<WorkQueue> {
  if (USE_MOCK) return { date: '', timezone: '', openAlerts: 0, unassignedAlerts: 0,
    todayUnassignedAlerts: 0,
    dueToday: 0, overdue: 0, pendingReview: 0, tasks: [] };
  return request.get<WorkQueue>('/api/admin/work-queue');
}

let demoAlerts = sampleAlerts.map((item) => ({ ...item }));
let demoCases = sampleCases.map((item) => ({ ...item }));
const demoHistory: Record<string, AlertEvent[]> = {};
const demoTimeline: Record<string, AdminCaseDetail['timeline']> = {};
const demoCaseNotes: Record<string, string> = {};
const demoAlertNotes: Record<string, string> = {};

function params(values: Record<string, string | number | undefined>) {
  const query = new URLSearchParams();
  Object.entries(values).forEach(([key, value]) => {
    if (value !== undefined && value !== '') query.set(key, String(value));
  });
  return query.toString();
}

export async function getAdminDashboard(): Promise<AdminDashboardData> {
  if (USE_MOCK) {
    return {
      stats: {
        totalScreenings: sampleScreenings.length,
        monthlyScreenings: sampleScreenings.length,
        openAlerts: demoAlerts.filter((a) => a.status === 'pending' || a.status === 'processing').length,
        completionRate: sampleScreenings.length
          ? Math.round(sampleScreenings.filter((s) => s.status === 'completed').length / sampleScreenings.length * 100)
          : 0,
        seedRecords: sampleScreenings.length,
      },
      trendData: sampleTrend,
      alertDistribution: sampleDistribution,
      alertRecords: demoAlerts,
    };
  }
  return request.get<AdminDashboardData>('/api/admin/dashboard');
}

export async function listAdminAlerts(filters: {
  keyword?: string; level?: string; status?: string; track?: string; page?: number; pageSize?: number;
}): Promise<Page<AlertRecord>> {
  const pageSize = filters.pageSize ?? 50;
  if (USE_MOCK) {
    const filtered = demoAlerts.filter((a) =>
      (!filters.keyword || a.name.includes(filters.keyword) || a.id.includes(filters.keyword)) &&
      (!filters.level || a.level === filters.level) &&
      (!filters.status || a.status === filters.status) && !filters.track);
    const page = filters.page || 1;
    return {
      items: filtered.slice((page - 1) * pageSize, page * pageSize),
      total: filtered.length, page, pageSize,
    };
  }
  return request.get<Page<AlertRecord>>(`/api/admin/alerts?${params({
    keyword: filters.keyword, level: filters.level, status: filters.status, track: filters.track,
    page: filters.page, page_size: pageSize,
  })}`);
}

/** 首页和研判需要全量状态统计，不能用第一页 items 代替所有预警。 */
export async function listAllAdminAlerts(filters: {
  keyword?: string; level?: string; status?: string; track?: string;
} = {}): Promise<AlertRecord[]> {
  const first = await listAdminAlerts({ ...filters, page: 1, pageSize: 100 });
  const items = [...first.items];
  const pageCount = Math.ceil(first.total / first.pageSize);
  for (let page = 2; page <= pageCount; page += 1) {
    const data = await listAdminAlerts({ ...filters, page, pageSize: 100 });
    items.push(...data.items);
  }
  return items;
}

export async function getAdminAlert(id: string): Promise<AdminAlertDetail> {
  if (USE_MOCK) {
    const found = demoAlerts.find((a) => a.id === id);
    if (!found) throw new Error('预警不存在');
    return { ...found, assigneeId: found.assignee === '演示管理员' ? 1 : null,
      followUpNotes: demoAlertNotes[id] || '', score: null,
      maxScore: null, questionnaire: '', history: demoHistory[id] || [] };
  }
  return request.get<AdminAlertDetail>(`/api/admin/alerts/${encodeURIComponent(id)}`);
}

export async function listAdminAssignees(): Promise<Assignee[]> {
  if (USE_MOCK) return [{ id: 1, name: '演示管理员', role: 'admin' }];
  return request.get<Assignee[]>('/api/admin/assignees');
}

export async function updateAdminAlert(id: string, data: {
  status: string; assignee_id: number | null; follow_up_notes: string;
}): Promise<AdminAlertDetail> {
  if (USE_MOCK) {
    const found = demoAlerts.find((a) => a.id === id);
    if (!found) throw new Error('预警不存在');
    const previous = found.status;
    const note = data.follow_up_notes.trim();
    if (data.status === 'resolved' && previous !== 'resolved' && !note) throw new Error('解决预警时需要填写处理记录');
    if (data.status !== previous || note) {
      demoHistory[id] = [{ id: Date.now(), fromStatus: previous, toStatus: data.status,
        note, actor: '演示管理员', createdAt: new Date().toLocaleString('zh-CN') }, ...(demoHistory[id] || [])];
    }
    if (note) demoAlertNotes[id] = [demoAlertNotes[id], note].filter(Boolean).join('\n');
    demoAlerts = demoAlerts.map((a) => a.id === id ? {
      ...a, status: data.status as AlertRecord['status'],
      assignee: data.assignee_id ? '演示管理员' : (found.assignee === '演示管理员' ? '未分配' : found.assignee),
      updatedAt: new Date().toLocaleString('zh-CN'),
    } : a);
    return getAdminAlert(id);
  }
  return request.put<AdminAlertDetail>(`/api/admin/alerts/${encodeURIComponent(id)}`, data);
}

export async function listAdminCases(filters: {
  keyword?: string; status?: string; page?: number;
}): Promise<Page<CaseRecord>> {
  if (USE_MOCK) {
    const filtered = demoCases.filter((c) =>
      (!filters.keyword || c.name.includes(filters.keyword) || c.id.includes(filters.keyword)) &&
      (!filters.status || c.status === filters.status));
    const page = filters.page || 1;
    return { items: filtered.slice((page - 1) * 50, page * 50), total: filtered.length, page, pageSize: 50 };
  }
  return request.get<Page<CaseRecord>>(`/api/admin/cases?${params(filters)}`);
}

export async function getAdminCase(id: string): Promise<AdminCaseDetail> {
  if (USE_MOCK) {
    const found = demoCases.find((c) => c.id === id);
    if (!found) throw new Error('案例不存在');
    return { ...found, userId: null, notes: demoCaseNotes[id] || '', screenings: [], alerts: [], timeline: demoTimeline[id] || [] };
  }
  return request.get<AdminCaseDetail>(`/api/admin/cases/${encodeURIComponent(id)}`);
}

export async function updateAdminCase(id: string, data: { status: string; notes: string }): Promise<AdminCaseDetail> {
  if (USE_MOCK) {
    demoCases = demoCases.map((c) => c.id === id ? { ...c, status: data.status as CaseRecord['status'] } : c);
    demoCaseNotes[id] = data.notes;
    return getAdminCase(id);
  }
  return request.put<AdminCaseDetail>(`/api/admin/cases/${encodeURIComponent(id)}`, data);
}

export async function addAdminCaseEvent(id: string, data: { title: string; description: string }): Promise<AdminCaseDetail> {
  if (USE_MOCK) {
    demoTimeline[id] = [{ id: Date.now(), type: 'follow_up', title: data.title,
      description: data.description, date: new Date().toLocaleString('zh-CN') }, ...(demoTimeline[id] || [])];
    return getAdminCase(id);
  }
  return request.post<AdminCaseDetail>(`/api/admin/cases/${encodeURIComponent(id)}/timeline`, data);
}

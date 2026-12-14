// Synthetic admin fixtures only; no real user records or model service are accessed.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const app = process.env.TEST_APP_URL || 'http://127.0.0.1:38982';
const token = 'e30.' + Buffer.from(JSON.stringify({ sub: 1, username: 'adminer', role: 'admin' })).toString('base64url') + '.test';
const alerts = Array.from({ length: 120 }, (_, index) => ({
  id: `ALT-${index}`, name: '合成对象', level: 'orange',
  status: index < 60 ? 'pending' : index < 90 ? 'processing' : 'resolved',
  trigger: '合成预警', createdAt: `2026-12-${String(index % 28 + 1).padStart(2, '0')} 10:00`,
  assignee: '未分配', assigneeId: null, caseId: null, track: null,
}));
const alertPages = [];
const distribution = { unknown: 0, green: 0, yellow: 0, orange: 0, red: 0 };
const caseItem = {
  id: 'CASE-TEST', name: '合成案例', department: '', alertLevel: 'orange', status: 'active',
  screeningCount: 0, lastScreening: null, userId: 1, agentSubject: 'case:1',
};
const caseDetail = {
  ...caseItem, screenings: [], supplements: [], tasks: [], notes: '', tags: [], ownershipAmbiguous: false,
  alerts: [{ id: 'ALT-1', level: 'orange', status: 'pending', createdAt: '2026-12-01 10:00' }],
  timeline: [
    { id: 'alert:ALT-1', type: 'alert', title: '不应重复的预警时间线', date: '2026-12-01 10:00', description: 'ALT-1' },
    { id: 'follow:1', type: 'follow_up', title: '实际跟进', date: '2026-12-02 10:00', description: '合成跟进内容' },
  ],
  assessmentState: { status: 'none', newRecords: 0, changedRecords: 0 },
};

(async () => {
  const browser = await chromium.launch({ headless: true, ...(process.env.TEST_BROWSER_PATH ? { executablePath: process.env.TEST_BROWSER_PATH } : {}) });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.addInitScript(value => localStorage.setItem('psych_token_persistent', value), token);
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    let result = {};
    if (path === '/api/admin/alerts') {
      const pageNumber = Number(url.searchParams.get('page') || 1);
      const pageSize = Number(url.searchParams.get('page_size') || 50);
      alertPages.push(pageNumber);
      result = { items: alerts.slice((pageNumber - 1) * pageSize, pageNumber * pageSize), total: alerts.length, page: pageNumber, pageSize };
    } else if (path === '/api/admin/dashboard') {
      result = {
        stats: { totalScreenings: 120, monthlyScreenings: 120, openAlerts: 90, completionRate: 100, seedRecords: 0 },
        trendData: [], alertDistribution: [{ name: '警告', value: 120, color: '#f59e0b' }],
        alertRecords: alerts.slice(0, 4), screeningRecords: [], caseRecords: [], monthlyAlertCounts: { yellow: 0, red: 0 },
      };
    } else if (path === '/api/dashboard/stats') {
      result = { total_screenings: 120, monthly_screenings: 120, pending_alerts: 60, completion_rate: 100, alert_distribution: { orange: 120 }, trend_data: [] };
    } else if (path === '/api/admin/work-queue') {
      result = { date: '2026-12-15', tasks: [], openAlerts: 90, unassignedAlerts: 0, todayUnassignedAlerts: 0, dueToday: 0, overdue: 0, pendingReview: 0 };
    } else if (path === '/api/admin/risk-summary') {
      result = { people: 0, distribution, safety_pending_people: 0 };
    } else if (path === '/api/admin/cases') {
      result = { items: [caseItem], total: 1, page: 1, pageSize: 50 };
    } else if (path === '/api/admin/cases/CASE-TEST') {
      result = caseDetail;
    } else if (path === '/api/agent-workspace') {
      result = {
        scope: 'live', mode: 'workflow-preview', model_connected: false, model_available: false,
        latest_run: {
          id: 'snapshot', scope: 'live', created_at: '2026-12-01T00:00:00Z', days: 30, department: 'all',
          total: 1, records: 4, distribution: { orange: 1 }, priority_count: 1, unlinked_count: 0,
          summary: '保存时的历史报告', subjects: [], trace: [], ai_summary: { status: 'disabled' },
        },
        tasks: [], available_subjects: 2, departments: [], latest_screening_date: '2026-12-15',
      };
    } else if (path === '/api/notifications') {
      result = { unread: 0, items: [] };
    }
    await route.fulfill({ status: 200, json: result });
  });
  const go = async path => {
    await page.evaluate(value => { location.hash = '#' + value; }, path);
    await page.waitForURL('**/#' + path);
  };
  try {
    await page.goto(app + '/#/admin/dashboard');
    await page.getByText('预警事件', { exact: true }).waitFor();
    await page.getByText(/采用统一近 30 天评估/).waitFor();
    const completion = page.getByText('处置完成度', { exact: true }).locator('..');
    assert.match(await completion.innerText(), /30 \/ 120 条 · 25%/);
    assert.ok(alertPages.includes(2), '首页必须继续请求第二页预警');

    await go('/admin/cases');
    await page.getByRole('button', { name: '查看详情', exact: true }).click();
    const followTab = page.getByRole('button', { name: /跟进记录/ });
    await followTab.click();
    assert.match(await followTab.innerText(), /2/);
    assert.equal(await page.getByText('不应重复的预警时间线', { exact: true }).count(), 0);
    await page.getByText('实际跟进', { exact: true }).waitFor();
    assert.equal(await page.getByText('ALT-1', { exact: true }).count(), 1);

    await go('/admin/agent-workbench');
    await page.getByText('历史快照', { exact: true }).first().waitFor();
    await page.getByText('分析输入', { exact: true }).waitFor();
    assert.match(await page.locator('.aw-report').innerText(), /当前数据源可用对象：2/);
    assert.deepEqual(errors, []);
    console.log('PASS: 首页120条预警全量统计、预警事件标签、案例时间线去重、群体研判历史快照与分析输入口径');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
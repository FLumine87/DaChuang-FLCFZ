const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const app = process.env.TEST_APP_URL || 'http://127.0.0.1:38982';
const token = 'e30.' + Buffer.from(JSON.stringify({ sub: 2, username: 'xiaoyu', role: 'user' })).toString('base64url') + '.test';
const warnings = Array.from({ length: 19 }, (_, index) => ({
  id: `ALT-${index}`, level: index < 4 ? 'red' : 'orange',
  status: index < 4 ? 'new' : index < 7 ? 'tracking' : 'resolved',
  title: `合成预警${index}`, reason: '合成依据', suggestion: '',
  createdAt: `2026-${index === 18 ? '11' : '10'}-01 10:00`, staleEvidence: false,
}));
const supplements = Array.from({ length: 17 }, (_, index) => ({
  id: index + 1, kind: 'text', text: `合成文字${index}`, createdAt: '2026-12-01 10:00',
}));
const scale = { id: 'S1', questionnaire: 'PHQ-9', date: '2026-12-15', score: 13, maxScore: 27, level: 'yellow', status: 'completed' };
const media = Array.from({ length: 16 }, (_, index) => ({
  id: `M${index}`, at: '2026-12-01T10:00:00Z', kind: 'text', summary: `管家记录${index}`, conclusion: '',
}));
const steward = {
  settings: { enabled: true, screening: true, chat: true, checkin: true, feedback: true, history: true },
  indicators: { risk: { level: 'yellow' }, mbti: null }, version: 1, updated_at: '', status: 'ready', error: '', evidence_count: 30,
  snapshot: { source: 'ai', home_highlight: { advice: '保持规律作息' }, observations: [], portrait: [] },
  memories: [], suggestions: [], series: { 'PHQ-9': [{ id: 'S1', at: '2026-12-15', score: 13, max: 27 }] }, multimodal_history: media,
};

(async () => {
  const browser = await chromium.launch({ headless: true, ...(process.env.TEST_BROWSER_PATH ? { executablePath: process.env.TEST_BROWSER_PATH } : {}) });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  await page.addInitScript(value => localStorage.setItem('psych_token_persistent', value), token);
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    let result = {};
    if (path === '/api/personal/dashboard') {
      result = {
        moodTrend: [], warningDistribution: [], warningEvents: warnings, actionPlan: [],
        screeningRecords: [scale], supplements, userProfile: { name: 'xiaoyu' }, questionnaireCatalog: [], personalTimeline: [], latestInput: null,
        screeningActivity: { total: 11, byKind: { scale: 1, text: 7, audio: 2, image: 1 } },
      };
    } else if (path === '/api/personal/profile') {
      result = { screeningRecords: [scale], warningEvents: warnings, userProfile: { name: 'xiaoyu' }, personalTimeline: [] };
    } else if (path === '/api/personal/supplements') {
      result = supplements;
    } else if (path === '/api/personal/records') {
      result = Array.from({ length: 18 }, (_, index) => ({ id: `R${index}`, kind: index ? 'text' : 'scale', at: '2026-12-01', text: '' }));
    } else if (path === '/api/personal/archive-summary') {
      result = { status: 'unavailable', message: '合成模型不可用' };
    } else if (path === '/api/personal/risk-summary') {
      result = { level: 'yellow', label: '需要关注', reasons: [], decisions: [], dimensions: [], safety: { status: 'not_identified', flags: [] }, ai: { status: 'paused', findings: [] }, coverage: { records: 6 } };
    } else if (path === '/api/personal/warnings') {
      result = warnings;
    } else if (path === '/api/v1/steward') {
      result = steward;
    } else if (path === '/api/personal/action-plans') {
      result = { pending: [], archived: [], generatedAt: '2026-12-15' };
    } else if (path === '/api/account') {
      result = { username: 'xiaoyu', avatar: '' };
    } else if (path === '/api/notifications') {
      result = { unread: 0, items: [] };
    } else if (path.endsWith('/graph')) {
      result = { nodes: [], edges: [], neo4j_connected: true };
    } else if (path.endsWith('/health')) {
      result = { neo4j_connected: true, mock_mode: false };
    }
    await route.fulfill({ status: 200, json: result });
  });
  const go = async path => {
    await page.evaluate(value => { location.hash = '#' + value; }, path);
    await page.waitForURL('**/#' + path);
  };
  try {
    await page.goto(app + '/#/personal');
    await page.getByText(/本月新增 0 条 · 未结束 7 条/).waitFor();
    await page.getByRole('link', { name: '全部 7 条', exact: true }).waitFor();
    assert.equal(await page.getByText('本月暂无新提醒。', { exact: true }).count(), 0);

    await go('/personal/cases');
    await page.getByText('PHQ-9 13/27', { exact: true }).waitFor();
    assert.match(await page.getByText('量表次数', { exact: true }).locator('..').innerText(), /1/);
    assert.match(await page.getByText('多模态记录', { exact: true }).locator('..').innerText(), /17/);
    assert.match(await page.getByText('预警事件', { exact: true }).locator('..').innerText(), /19/);
    assert.equal(await page.getByText('筛查次数', { exact: true }).count(), 0);

    console.log('PASS: 首页本月0/未结束7、档案状态量表1/多模态17/预警19');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
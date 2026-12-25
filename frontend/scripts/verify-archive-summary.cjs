const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const app = process.env.TEST_APP_URL || 'http://127.0.0.1:38982';
const token = 'e30.' + Buffer.from(JSON.stringify({ sub: 2, username: 'xiaoyu', role: 'user' })).toString('base64url') + '.test';
const overview = '这是合成模型综合量表、文字记录、语音线索与当前风险后返回的总体摘要。';
let mode = 'ready';
let pendingLeft = 3;
const requests = [];

(async () => {
  const browser = await chromium.launch({ headless: true, ...(process.env.TEST_BROWSER_PATH ? { executablePath: process.env.TEST_BROWSER_PATH } : {}) });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.addInitScript(value => localStorage.setItem('psych_token_persistent', value), token);
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    let result = {};
    if (path === '/api/personal/archive-summary') {
      requests.push(route.request().postDataJSON());
      if (pendingLeft > 0) {
        pendingLeft -= 1;
        result = { status: 'pending', message: '合成摘要正在生成' };
      } else {
        result = mode === 'ready' ? {
          status: 'ready', overview,
          highlights: ['量表与文字材料都提示近期需要关注。', '当前预警已纳入综合判断。'],
          suggestion: '保持规律记录，并在需要时联系学校心理中心。', model: 'synthetic-model',
          generatedAt: '2026-12-15T10:00:00+08:00',
          coverage: { windowDays: 30, scaleRecords: 1, multimodalRecords: 2, warnings: 1 },
        } : { status: 'unavailable', message: '合成模型暂不可用', coverage: {} };
      }
    } else if (path === '/api/personal/profile') {
      result = {
        screeningRecords: [{ id: 'S1', questionnaire: 'PHQ-9', date: '2026-12-15', score: 13, maxScore: 27, level: 'yellow', status: 'completed' }],
        warningEvents: [{ id: 'A1', level: 'yellow', title: '文字线索', reason: '', suggestion: '', status: 'new', createdAt: '2026-12-14 10:00' }],
        userProfile: { name: 'xiaoyu', age: 20, gender: '', campus: '', major: '', stage: '', emergencyContact: '' },
        personalTimeline: [],
      };
    } else if (path === '/api/personal/risk-summary') {
      result = { level: 'yellow', label: '需要关注', reasons: [], dimensions: [], safety: { status: 'not_identified' }, coverage: { records: 3 } };
    } else if (path === '/api/personal/supplements') {
      result = [{ id: 1, kind: 'text', text: '合成文字记录', createdAt: '2026-12-14' }];
    } else if (path === '/api/account') {
      result = { username: 'xiaoyu', avatar: '' };
    } else if (path === '/api/notifications') {
      result = { unread: 0, items: [] };
    }
    await route.fulfill({ status: 200, json: result });
  });
  try {
    await page.goto(app + '/#/personal/cases');
    await page.getByText(overview, { exact: true }).waitFor();
    await page.getByText(/综合近30天量表与多模态记录、预警及近30天综合风险/).waitFor();
    await page.getByText('AI 综合摘要', { exact: true }).waitFor();
    await page.getByText('量表 1 条', { exact: true }).waitFor();
    await page.getByText('多模态 2 条', { exact: true }).waitFor();
    assert.equal(await page.getByText(/最近一次PHQ-9/).count(), 0);
    assert.ok(requests.length >= 4, '连续 pending 时必须持续请求，直到获得 ready');
    const settledRequestCount = requests.length;
    await page.waitForTimeout(1800);
    assert.equal(requests.length, settledRequestCount, 'ready 后不得继续轮询');

    await page.getByRole('button', { name: '重新生成档案摘要', exact: true }).click();
    await page.getByText(overview, { exact: true }).waitFor();
    assert.equal(requests.at(-1).refresh, true);

    mode = 'unavailable';
    await page.getByRole('button', { name: '重新生成档案摘要', exact: true }).click();
    await page.getByText(/以下为规则摘要，不是大模型生成/).waitFor();
    const ruleSummary = page.getByText(/以下为规则摘要，不是大模型生成/).locator('..');
    const ruleText = await ruleSummary.innerText();
    console.log('RULE_SUMMARY:', ruleText.replace(/\n/g, ' | '));
    assert.match(ruleText, /得分 13\/27/);
    assert.equal(await page.getByText(overview, { exact: true }).count(), 0);
    assert.ok(requests.every(body => Object.keys(body).length === 1 && typeof body.refresh === 'boolean'));
    assert.deepEqual(errors, []);
    console.log('PASS: 连续pending持续轮询、ready后停止、AI综合摘要、强制刷新、请求不携带档案记录、失败明确降级');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });
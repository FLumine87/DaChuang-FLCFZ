import { expect, test, type Page } from '@playwright/test';

interface Notice {
  id: string;
  message: string;
  path: string;
  link_label: string;
  read_at: string | null;
}

function alert(id: string, description: string) {
  return {
    id, description, name: '测试用户', level: 'orange', status: 'pending',
    trigger: '待复核', assignee: '未分配', assigneeId: null, history: [],
  };
}

async function setup(page: Page, role: 'user' | 'admin', notices: Notice[], replies: Record<string, unknown>) {
  const encoded = (value: unknown) => Buffer.from(JSON.stringify(value)).toString('base64url');
  const token = `${encoded({ alg: 'HS256' })}.${encoded({ username: 'notice-test', role, exp: 9999999999 })}.sig`;
  await page.addInitScript((value) => localStorage.setItem('psych_token_persistent', value), token);
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    const read = path.match(/^\/api\/notifications\/([^/]+)\/read$/);
    if (read) {
      const item = notices.find((notice) => notice.id === decodeURIComponent(read[1]));
      if (item) item.read_at = '2026-12-04 12:01:00';
    }
    const data = path === '/api/notifications'
      ? { unread: notices.filter((item) => !item.read_at).length, items: notices }
      : replies[path] ?? {};
    await route.fulfill({ json: { code: 200, data } });
  });
}

test('管理端从当前预警跳到通知指定的预警详情', async ({ page }) => {
  await setup(page, 'admin', [{
    id: 'pending-alert:ALT-NEXT', message: '有一条筛查预警待复核。',
    path: '/admin/alerts?alert=ALT-NEXT', link_label: '查看预警详情', read_at: null,
  }], {
    '/api/agent-workspace': { tasks: [], departments: [] },
    '/api/admin/alerts': { items: [alert('ALT-FIRST', '列表首条预警')], total: 1, page: 1, pageSize: 4 },
    '/api/admin/alerts/ALT-FIRST': alert('ALT-FIRST', '列表首条预警'),
    '/api/admin/alerts/ALT-NEXT': alert('ALT-NEXT', '通知指定的预警详情'),
    '/api/admin/assignees': [],
  });
  await page.goto('/#/admin/agent-workbench?tab=alerts&scope=live&alert=ALT-FIRST');
  await expect(page.getByText('列表首条预警').last()).toBeVisible();
  await page.getByRole('button', { name: /站内通知，1 条未读/ }).click();
  const read = page.waitForRequest((request) => request.method() === 'PUT' && request.url().endsWith('/read'));
  await page.getByRole('link', { name: '查看预警详情 →' }).click();
  await read;
  await expect(page).toHaveURL(/alert=ALT-NEXT/);
  await expect(page.getByText('通知指定的预警详情')).toBeVisible();
  await expect(page.getByRole('button', { name: '站内通知', exact: true })).toBeVisible();
});

test('个人端通知能打开复核结果并定位到期计划', async ({ page }) => {
  await setup(page, 'user', [
    { id: 'resolved-alert:2', message: '工作人员已完成一条筛查预警的复核。',
      path: '/personal/alerts?alert=ALT-TARGET', link_label: '查看复核结果', read_at: null },
    { id: 'due-plan:27', message: '你设定的一项行动计划已到期。',
      path: '/personal/dashboard?plan=27', link_label: '查看行动计划', read_at: null },
  ], {
    '/api/personal/warnings': [
      { id: 'ALT-FIRST', title: '另一条预警', level: 'orange', status: 'new' },
      { id: 'ALT-TARGET', title: '通知对应的复核结果', reason: '已经人工复核的筛查', level: 'orange', status: 'resolved' },
    ],
    '/api/personal/plans': { pending: [
      { id: 11, title: '另一项计划', source: 'user', status: 'pending', dueAt: '2026-11-01 23:59:00' },
      { id: 27, title: '通知对应的行动计划', source: 'user', status: 'pending', dueAt: '2026-12-01 23:59:00' },
    ], archived: [] },
  });
  await page.goto('/#/personal/alerts');
  await expect(page.getByText('另一条预警').first()).toBeVisible();
  await page.getByRole('button', { name: /站内通知，2 条未读/ }).click();
  await page.getByRole('link', { name: '查看复核结果 →' }).click();
  await expect(page).toHaveURL(/alert=ALT-TARGET/);
  await expect(page.getByRole('complementary', { name: '详情' }).getByText('已经人工复核的筛查')).toBeVisible();
  await page.getByRole('button', { name: /站内通知，1 条未读/ }).click();
  await page.getByRole('link', { name: '查看行动计划 →' }).click();
  await expect(page).toHaveURL(/plan=27/);
  const plan = page.locator('.action-plan-card li[aria-current="true"]');
  await expect(plan).toContainText('通知对应的行动计划');
  await expect(plan).toBeFocused();
});

test('首页显示低分量表对应的综合等级，次数卡只展示活动统计', async ({ page }) => {
  const scale = { score: 0, max_score: 27, severity: '极少症状', source_id: 'scale:27', weight: 0, version: 'test' };
  const last = { id: 'SCR-27', questionnaire: 'PHQ-9', score: 0, maxScore: 27, level: 'green', status: 'completed', date: '2026-12-04' };
  await setup(page, 'user', [], {
    '/api/personal/dashboard': {
      screeningRecords: [last], latestInput: { id: 'scale:27', kind: 'scale', at: '2026-12-04T09:57:33+08:00', recordId: last.id, text: 'PHQ-9 0/27 分', scale: last },
      screeningActivity: { total: 36, byKind: { scale: 9, text: 13, audio: 4, image: 10 } },
    },
    '/api/personal/risk-summary': {
      level: 'green', window_days: 14, window_start: '2026-11-21', window_end: '2026-12-04',
      coverage: { records: 14, scales: 8, multimodal: 6, dimension_count: 1, incompatible: 0 },
      decisions: [{ code: 'PHQ-9', label: '抑郁相关症状', level: 'green', scale, record_days: [], qualifying_days: 0,
        reasons: [], missing: [] }],
      safety: { status: 'not_identified', flags: [] }, ai: { status: 'paused', findings: [] }, dimensions: [], reasons: [], evidence: [],
    },
  });
  await page.goto('/#/personal/dashboard');
  const summary = page.getByRole('region', { name: '近期综合风险' });
  await expect(summary.getByRole('heading', { name: '正常' })).toBeVisible();
  await expect(summary.getByText(/量表分数较低/)).toBeVisible();
  await summary.getByText('为什么是这个等级 · 查看维度与依据').click();
  await expect(summary.getByText(/PHQ-9 · 0\/27 分/)).toBeVisible();
  await expect(summary.getByText(/符合联合复核条件的记录/)).toHaveCount(0);
  const activity = page.getByText('这 30 天您完成了 36 次筛查').locator('..');
  await expect(activity).toBeVisible();
  await expect(activity.getByText('正常', { exact: true })).toHaveCount(0);
  await expect(page.getByText('尚未达到需要人工介入的等级')).toHaveCount(0);
});

test('文本采集先显示本地安全提示，普通报告与自愿补充使用同一条记录', async ({ page }) => {
  const assessment = {
    id: 'assessment-27', queryModality: 'text', supplementId: 27, analysisMode: 'retrieval',
    level: 'yellow', levelLabel: '本人线索 · 建议关注', status: 'ready',
    conclusion: '仅显示本次文本采集的结论。', safetyStatus: 'not_identified', references: [], trace: [], evidence: [],
    nextAction: { type: 'finish', label: '可自愿补充本人近况' },
    questions: [{ id: 'Q-ANXIETY', field: 'symptomStatus', domain: 'GAD-7', prompt: '近期是否反复担忧？' }],
  };
  await setup(page, 'user', [], {
    '/api/account/consent-prompt': { submitWithoutPrompt: true },
    '/api/personal/supplements': { id: 27, report: { supplementId: 27, modality: 'text', query: '我近期反复担忧', hits: [] } },
    '/api/personal/retrieval-screening': { assessment },
    '/api/personal/rag-report': { mock: true },
  });
  let submissions = 0;
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().endsWith('/api/personal/supplements')) submissions++;
  });
  await page.route('**/api/personal/retrieval-assessment', async (route) => {
    const payload = route.request().postDataJSON();
    expect(payload.supplementId).toBe(27);
    expect(payload.followupAnswers).toMatchObject({ symptomDomain: 'GAD-7', symptomStatus: 'present', duration: 'one_to_two_weeks' });
    await route.fulfill({ json: { code: 200, data: { assessment: {
      ...assessment, conclusion: '已保存这条记录的自愿补充。', followupAnswers: payload.followupAnswers,
    } } } });
  });
  await page.goto('/#/personal/screening?tab=text');
  const input = page.getByRole('textbox', { name: '文本采集内容' });
  const report = page.getByTestId('retrieval-assessment');
  await expect(input).toBeVisible();
  await expect(report).toHaveCount(0);
  await input.fill('我现在有自伤念头。');
  await expect(page.getByText('请现在寻求支持')).toBeVisible();
  expect(submissions).toBe(0);
  await input.fill('我近期反复担忧');
  await expect(page.getByText('请现在寻求支持')).toHaveCount(0);
  await page.getByRole('button', { name: '保存到我的档案' }).click();
  await expect(report.getByText(assessment.conclusion)).toBeVisible();
  expect(submissions).toBe(1);
  await report.getByText('补充本次近况（选填）').click();
  await report.getByLabel('您近期有这方面的困扰吗').selectOption('present');
  await report.getByLabel('持续时间').selectOption('one_to_two_weeks');
  await report.getByRole('button', { name: '保存补充信息' }).click();
  await expect(report.getByText('已保存这条记录的自愿补充。')).toBeVisible();
  await input.fill('另一条未提交的输入');
  await expect(report).toHaveCount(0);
});

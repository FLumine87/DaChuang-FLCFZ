import { test, expect, type Page } from '@playwright/test';

// Run backend/scripts/run_admin_acceptance.py against a fresh temporary DB.
// Proxy local Vite to that fixture. Neither role bypasses the login handlers.
test.use({ baseURL: 'http://127.0.0.1:5178' });

async function login(page: Page, admin: boolean) {
  await page.goto(admin ? '/#/login?panel=admin' : '/#/login?panel=user');
  await page.getByRole('button', { name: admin ? /管理端演示/ : /演示账号/ }).click();
  await expect(page.getByPlaceholder(/位字母/)).toHaveValue(/^[A-Z]{4}$/);
  const signedIn = page.waitForResponse(r => r.url().endsWith('/api/auth/login'));
  await page.getByRole('button', { name: admin ? '进入管理端' : '登录并进入系统', exact: true }).click();
  const response = await signedIn;
  expect(response.status()).toBe(200);
  if (admin) await expect(page.getByRole('heading', { name: '今日工作', exact: true })).toBeVisible();
  return (await response.json()).data.token as string;
}

test('真实后端：验证码登录、今日待办、预警历史和取消案例备注', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await login(page, true);
  const work = page.getByRole('region', { name: '今日工作' });
  await work.getByRole('combobox', { name: '任务范围' }).selectOption('overdue');
  await expect(work.getByText('已逾期', { exact: true }).filter({ visible: true }).first()).toBeVisible();
  await work.getByRole('link', { name: /进入处置/ }).click();
  await expect(page).toHaveURL(/agent-workbench\?scope=live&tab=tasks/);
  await expect(page.getByRole('heading', { name: '随访处置', exact: true })).toBeVisible();
  await page.goto('/#/admin/cases');
  await page.getByText('验收成员', { exact: true }).filter({ visible: true }).first().click();
  const detail = page.getByRole('dialog', { name: '案例详情' });
  await expect(detail.getByText('CASE-FLOW', { exact: false }).first()).toBeVisible();
  await detail.getByRole('button', { name: /跟进记录/ }).click();
  await expect(detail.getByText('ALT-FLOW', { exact: true })).toBeVisible();
  const note = detail.getByRole('textbox', { name: '案例备注' });
  await note.fill('合成临时备注');
  await detail.getByRole('button', { name: '取消修改', exact: true }).click();
  await expect(note).toHaveValue('');
  await detail.getByRole('button', { name: '关闭详情', exact: true }).first().click();
  await expect(detail).toBeHidden();
  expect(errors).toEqual([]);
});

test('真实后端：新增材料需要同意，复核后刷新快照', async ({ page, browser, request }) => {
  const person = await browser.newPage({ baseURL: 'http://127.0.0.1:5178' });
  try {
    const token = await login(person, false);
    const upload = (consent: boolean) => request.post('http://127.0.0.1:8016/api/personal/supplements', {
      headers: { Authorization: 'Bearer ' + token },
      data: { kind: 'text', text: '验收新增材料', consent },
    });
    expect((await upload(false)).status()).toBe(400);
    expect((await upload(true)).status()).toBe(200);
  } finally {
    await person.close();
  }

  await login(page, true);
  await page.goto('/#/admin/agent-workbench?scope=live&tab=tasks&caseId=CASE-REVIEW');
  const drawer = page.getByRole('dialog', { name: '个人研判档案' });
  await expect(drawer.getByText(/这份研判后新增 1 条、修改 0 条、移除 0 条/)).toBeVisible();
  await expect(drawer.locator('.aw-history').getByText('验收新增材料', { exact: true })).toBeVisible();
  const completed = page.waitForResponse(r => r.request().method() === 'POST' &&
    r.url().includes('/api/agent-workspace/cases/') && r.url().endsWith('/runs'));
  await drawer.getByRole('button', { name: '运行个案研判', exact: true }).click();
  const updated = await completed;
  expect(updated.status()).toBe(200);
  expect((await updated.json()).data.assessmentState.status).toBe('current');
  await expect(drawer.getByText(/这份研判后新增/)).toHaveCount(0);
  await page.reload();
  await expect(drawer.locator('.aw-history').getByText('验收新增材料', { exact: true })).toBeVisible();
  await expect(drawer.getByText(/这份研判后新增/)).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(drawer).not.toBeVisible();
});

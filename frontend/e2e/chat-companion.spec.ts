import { expect, test } from '@playwright/test';
import type { ChatRun, ChatThread } from '../src/services/steward';

test('uses the conversation history drawer on desktop and mobile', async ({ page }, testInfo) => {
  const threads = new Map<string, ChatThread>();
  const runs = new Map<string, ChatRun[]>();
  const retriedRunIds: string[] = [];
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const claims = Buffer.from(JSON.stringify({ sub: '901', username: 'chat-fixture', role: 'user' })).toString('base64url');
  await page.addInitScript(token => localStorage.setItem('psych_token_persistent', token), 'e30.' + claims + '.test');

  await page.route('**/api/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const root = '/api/v1/steward';
    let data: object = {};
    if (path === root) data = { settings: { enabled: true, chat: true }, evidence_count: 0 };
    else if (path === root + '/safety') data = { crisis_hits: [] };
    else if (path.endsWith('/checkin/present')) data = { checkin: null };
    else if (path.endsWith('/checkin/pending')) data = { pending: [] };
    else if (path === '/api/v1/chat/companion/stream') {
      expect(request.postDataJSON().temporary).toBe(true);
      await route.fulfill({ contentType: 'text/event-stream', body: 'data: {"delta":"这是临时回复。"}\n\ndata: [DONE]\n\n' });
      return;
    }
    else if (path === root + '/chat/threads') {
      if (request.method() === 'POST') {
        const { id } = request.postDataJSON();
        const newThread = { id, title: '', updated_at: new Date().toISOString() };
        threads.set(id, newThread);
        runs.set(id, []);
        data = newThread;
      } else data = Array.from(threads.values()).reverse();
    } else if (path.startsWith(root + '/chat/threads/')) {
      const id = path.split('/').at(-1)!;
      threads.delete(id);
      runs.delete(id);
      data = { deleted: true };
    } else if (path === root + '/chat/history') {
      data = runs.get(url.searchParams.get('thread_id') ?? '') ?? [];
    } else if (path === root + '/chat/runs') {
      const { thread_id, message, id } = request.postDataJSON();
      const target = threads.get(thread_id)!;
      const failFirstReply = message === '第一段合成对话';
      const run: ChatRun = {
        id, message, reply: failFirstReply ? '' : '已收到这条对话的测试消息。',
        status: failFirstReply ? 'failed' : 'done',
        error: failFirstReply ? '回复生成中断或模型暂不可用，可重试' : '',
        created_at: new Date().toISOString(),
      };
      target.title ||= message;
      target.updated_at = run.created_at;
      runs.get(thread_id)!.push(run);
      data = { id };
    } else if (path.startsWith(root + '/chat/runs/')) {
      const retry = request.method() === 'POST' && path.endsWith('/retry');
      const id = path.split('/').at(retry ? -2 : -1);
      const run = Array.from(runs.values()).flat().find(item => item.id === id);
      if (retry && run) {
        expect(run.status).toBe('failed');
        retriedRunIds.push(run.id);
        run.reply = '已在原消息上重新生成测试回复。';
        run.status = 'done';
        run.error = '';
        data = { queued: true };
      } else data = run ?? {};
    }
    await route.fulfill({ json: data });
  });

  await page.goto('/#/personal/me/chat');
  const history = page.getByRole('button', { name: '对话记录', exact: true });
  const list = page.getByRole('dialog', { name: '对话记录', exact: true });
  const search = list.getByRole('searchbox', { name: '搜索对话标题' });
  const composer = page.getByRole('textbox', { name: '输入消息' });
  const transcript = page.locator('.chat-transcript');
  async function send(text: string) {
    await composer.fill(text);
    await page.getByRole('button', { name: '发送', exact: true }).click();
    await expect(page.getByText('已收到这条对话的测试消息。', { exact: true })).toBeVisible();
  }

  await expect(history).toHaveAttribute('aria-expanded', 'false');
  await expect(list).toBeHidden();
  await expect(transcript).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  expect(await transcript.evaluate(element => getComputedStyle(element.parentElement!).borderTopWidth)).toBe('0px');
  await expect(page.getByRole('navigation', { name: '面包屑' }).getByText('AI 陪伴对话', { exact: true })).toBeVisible();
  await history.click();
  await expect(list.getByText('还没有保存的对话。')).toBeVisible();
  await list.getByRole('button', { name: '关闭对话记录' }).click();

  await composer.fill('第一段合成对话');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  const retryReply = transcript.getByRole('button', { name: '重新生成此回复', exact: true });
  await expect(retryReply).toBeVisible();
  const [originalRun] = Array.from(runs.values()).flat();
  expect(originalRun.status).toBe('failed');
  await retryReply.click();
  await expect(transcript.getByText('已在原消息上重新生成测试回复。', { exact: true })).toBeVisible();
  expect(retriedRunIds).toEqual([originalRun.id]);
  expect(Array.from(runs.values()).flat()).toHaveLength(1);
  await expect(transcript.getByText('第一段合成对话', { exact: true })).toHaveCount(1);
  await page.getByRole('button', { name: '新建对话' }).click();
  await expect(transcript.getByText('第一段合成对话', { exact: true })).toHaveCount(0);
  await send('第二段合成对话');
  await page.getByRole('button', { name: '临时对话', exact: true }).click();
  await composer.fill('本页临时消息');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  await expect(transcript.getByText('这是临时回复。', { exact: true })).toBeVisible();
  expect(threads.size).toBe(2);
  const past = new Date();
  past.setDate(past.getDate() - 2);
  threads.set('recent-fixture', { id: 'recent-fixture', title: '准备小组展示', updated_at: past.toISOString() });
  past.setDate(past.getDate() - 10);
  threads.set('old-fixture', { id: 'old-fixture', title: '聊聊周末安排', updated_at: past.toISOString() });

  await history.click();
  await page.goto('/#/personal/records');
  await expect(transcript).toBeHidden();
  await page.goto('/#/personal/me/chat');
  await expect(transcript).toBeVisible();
  await expect(transcript.getByText('本页临时消息', { exact: true })).toHaveCount(0);
  await expect(history).toHaveAttribute('aria-expanded', 'false');
  await composer.fill('保留这条未发送的草稿');
  await page.screenshot({ path: testInfo.outputPath('desktop-closed.png') });

  await history.click();
  await expect(list).toBeVisible();
  expect(await list.evaluate(element => element.matches(':modal'))).toBe(false);
  const openTranscript = (await transcript.boundingBox())!;
  const historyPanel = (await list.boundingBox())!;
  expect(openTranscript.x + openTranscript.width).toBeLessThan(historyPanel.x);
  await expect(transcript).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
  await expect(composer).toBeVisible();
  await expect(composer).toHaveValue('保留这条未发送的草稿');
  await expect(list.getByRole('heading', { name: '今天', exact: true })).toBeVisible();
  await expect(list.getByRole('heading', { name: '近 7 天', exact: true })).toBeVisible();
  await expect(list.getByRole('heading', { name: '更早', exact: true })).toBeVisible();
  await search.fill('找不到的对话');
  await expect(list.getByText('没有找到匹配的对话。')).toBeVisible();
  await search.fill('第一段');
  await expect(list.getByRole('button', { name: '第二段合成对话', exact: true })).toBeHidden();
  await list.getByRole('button', { name: '第一段合成对话', exact: true }).click();
  await expect(transcript.getByText('第一段合成对话', { exact: true })).toBeVisible();
  await expect(transcript.getByText('第二段合成对话', { exact: true })).toHaveCount(0);
  await expect(list).toBeVisible();
  await expect(list.getByRole('button', { name: '第一段合成对话', exact: true })).toHaveAttribute('aria-current', 'true');
  await search.clear();
  await page.screenshot({ path: testInfo.outputPath('desktop.png') });
  await page.keyboard.press('Escape');
  await expect(list).toBeHidden();
  await expect(history).toBeFocused();

  const dialog = page.getByRole('dialog', { name: '删除这段对话？' });
  await history.click();
  await list.getByRole('button', { name: '对话选项：第一段合成对话', exact: true }).click();
  await list.getByRole('button', { name: '删除对话：第一段合成对话', exact: true }).click();
  await expect(dialog).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  await expect(dialog.getByRole('button', { name: '取消', exact: true })).toBeFocused();
  await dialog.getByRole('button', { name: '取消', exact: true }).click();
  await expect(dialog).toBeHidden();
  await expect(list).toBeVisible();
  await expect.poll(() => list.evaluate(element => element.matches(':modal'))).toBe(true);
  const sheet = (await list.boundingBox())!;
  expect(sheet.y + sheet.height).toBeCloseTo(844, 0);
  await page.screenshot({ path: testInfo.outputPath('mobile.png') });
  await list.getByRole('button', { name: '第二段合成对话', exact: true }).click();
  await expect(list).toBeHidden();
  await expect(transcript.getByText('第二段合成对话', { exact: true })).toBeVisible();

  await history.click();
  await list.getByRole('button', { name: '对话选项：第一段合成对话', exact: true }).click();
  await list.getByRole('button', { name: '删除对话：第一段合成对话', exact: true }).click();
  await expect(dialog.getByText(/长期记忆/)).toBeVisible();
  await dialog.getByRole('button', { name: '确认删除' }).click();
  await expect(dialog).toHaveCount(0);
  await page.reload();
  await expect(history).toHaveAttribute('aria-expanded', 'false');
  await history.click();
  await expect(list.getByRole('button', { name: '第一段合成对话', exact: true })).toHaveCount(0);
  await list.getByRole('button', { name: '第二段合成对话', exact: true }).click();
  await expect(transcript.getByText('第二段合成对话', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  expect(errors).toEqual([]);
});

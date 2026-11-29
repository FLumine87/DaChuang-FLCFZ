import { expect, test } from '@playwright/test';
import type { ChatRun, ChatThread } from '../src/services/steward';

test('creates, switches and deletes conversations on desktop and mobile', async ({ page }, testInfo) => {
  const threads = new Map<string, ChatThread>();
  const runs = new Map<string, ChatRun[]>();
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
      const run = { id, message, reply: '已收到这条对话的测试消息。', status: 'done', error: '', created_at: new Date().toISOString() };
      target.title ||= message;
      target.updated_at = run.created_at;
      runs.get(thread_id)!.push(run);
      data = { id };
    } else if (path.startsWith(root + '/chat/runs/')) {
      const id = path.split('/').at(-1);
      data = Array.from(runs.values()).flat().find(run => run.id === id) ?? {};
    }
    await route.fulfill({ json: data });
  });

  await page.goto('/#/personal/me/chat');
  const list = page.getByRole('complementary', { name: '对话列表' });
  const composer = page.getByRole('textbox', { name: '输入消息' });
  const transcript = page.locator('.chat-transcript');
  async function send(text: string) {
    await composer.fill(text);
    await page.getByRole('button', { name: '发送', exact: true }).click();
    await expect(page.getByText('已收到这条对话的测试消息。', { exact: true })).toBeVisible();
  }

  await send('第一段合成对话');
  await list.getByRole('button', { name: '新建对话' }).click();
  await expect(transcript.getByText('第一段合成对话', { exact: true })).toHaveCount(0);
  await send('第二段合成对话');
  await list.getByRole('button', { name: '临时对话', exact: true }).click();
  await composer.fill('本页临时消息');
  await page.getByRole('button', { name: '发送', exact: true }).click();
  await expect(transcript.getByText('这是临时回复。', { exact: true })).toBeVisible();
  expect(threads.size).toBe(2);
  await page.goto('/#/personal/records');
  await expect(transcript).toBeHidden();
  await page.goto('/#/personal/me/chat');
  await expect(transcript).toBeVisible();
  await expect(transcript.getByText('本页临时消息', { exact: true })).toHaveCount(0);
  await list.getByRole('button', { name: '第一段合成对话', exact: true }).click();
  await expect(transcript.getByText('第一段合成对话', { exact: true })).toBeVisible();
  await expect(transcript.getByText('第二段合成对话', { exact: true })).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath('desktop.png') });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: '对话列表', exact: true }).click();
  await list.getByRole('button', { name: '删除对话：第一段合成对话' }).click();
  const dialog = page.getByRole('dialog', { name: '删除这段对话？' });
  await expect(dialog.getByText(/长期记忆/)).toBeVisible();
  await dialog.getByRole('button', { name: '确认删除' }).click();
  await expect(dialog).toHaveCount(0);
  await page.reload();
  await expect(page.locator('.chat-transcript').getByText('第二段合成对话', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '对话列表', exact: true }).click();
  await expect(list.getByRole('button', { name: '第一段合成对话', exact: true })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.screenshot({ path: testInfo.outputPath('mobile.png') });
  expect(errors).toEqual([]);
});

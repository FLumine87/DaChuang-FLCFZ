// scripts/verify_care.py supplies disposable test services and the account.
const { chromium } = require('@playwright/test');
for (const key of ['TEST_APP_URL', 'CARE_PERSONAL', 'CARE_MAIN']) {
  if (!['localhost', '127.0.0.1'].includes(new URL(process.env[key]).hostname))
    throw new Error('Local test services only');
}
const assert = require('node:assert/strict');
(async () => {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.TEST_BROWSER_PATH });
  const active = new Set();
  function proxy(route) {
    const u = new URL(route.request().url());
    const base = u.pathname.startsWith('/api/v1/') ? process.env.CARE_PERSONAL : process.env.CARE_MAIN;
    const request = route.fetch({url:base+u.pathname+u.search})
      .then(response=>route.fulfill({response}))
      .catch(error=>{ throw new Error(u.pathname + ': ' + error.message.split('\n')[0]); });
    active.add(request);
    return request.finally(()=>active.delete(request));
  }
  async function drain(page) {
    // Wait for all outstanding replies before detaching the browser's route handler.
    while (active.size) await Promise.all([...active]);
    await page.unrouteAll({behavior:'wait'});
  }
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(14500);
    page.on('pageerror', (e) => console.log('PAGE', e.message));
    page.on('response', (r) => {
      if (r.status() >= 400) console.log('HTTP', r.status(), new URL(r.url()).pathname);
    });
    await page.addInitScript(
      (token) => location.protocol==='http:' && localStorage.setItem('psych_token_persistent', token),
      process.env.CARE_TEST_TOKEN,
    );
    await page.route('**/api/**', proxy);
    const open = async (path) => page.goto(process.env.TEST_APP_URL + '/#/personal/' + path);
    const click = async (name) => page.getByRole('button', { name, exact: true }).first().click();
    await open('settings');
    await page.getByText('陪伴与主动关怀', { exact: true }).waitFor();
    const toggle = page.getByRole('switch', { name: '允许主动关怀' });
    assert.equal(await toggle.getAttribute('aria-checked'), 'false');
    await toggle.click();
    await page.getByText('已开启主动关怀', { exact: true }).waitFor();
    assert.equal(await toggle.getAttribute('aria-checked'), 'true');
    assert.equal(await page.getByText('默认交流方式').count(), 0);
    await page.getByText('管理提醒', { exact: true }).click();
    await click('约个时间');
    await page.locator('dialog input[name=title]').fill('周四模拟答辩');
    const future = new Date(Date.now() + 120000);
    await page
      .locator('dialog input[type=datetime-local]')
      .fill(new Date(+future - future.getTimezoneOffset() * 60000).toISOString().slice(0, 16));
    if (await page.locator('dialog input[name=override]').count())
      await page.locator('dialog input[name=override]').check();
    await click('确认安排');
    await page.getByText('已安排，可在设置中管理', { exact: true }).waitFor();
    console.log('CONFIRMED');
    await drain(page);
    await page.close();
    const header = {
      Authorization: 'Bearer ' + process.env.CARE_TEST_TOKEN,
      'Content-Type': 'application/json',
    };
    const url = process.env.CARE_PERSONAL + '/api/v1/steward';
    let inbox = await fetch(url + '/care', { headers: header }).then((r) => r.json());
    const task = inbox.followups[0];
    assert.equal(task.title, '周四模拟答辩');
    const edited = await fetch(url + '/followups/' + task.id, {
      headers: header,
      method: 'PATCH',
      body: JSON.stringify({
        action: 'reschedule',
        due: Date.now() / 1000 + 3,
        expires: task.expires,
        version: task.version,
        override_quiet: true,
      }),
    });
    assert.equal(edited.status, 200);
    const deadline = Date.now() + 50000;
    do {
      await new Promise((r) => setTimeout(r, 1000));
      inbox = await fetch(url + '/care', { headers: header }).then((r) => r.json());
    } while (!inbox.messages.length && Date.now() < deadline);
    assert.equal(inbox.messages.filter((m) => m.id === task.id).length, 1);
    console.log('DELIVERED WITH PAGE CLOSED');
    const p = await browser.newPage({ viewport: { width: 390, height: 844 } });
    p.setDefaultTimeout(18000);
    p.on('pageerror', (e) => console.log('ERROR', e.message));
    await p.addInitScript(
      (token) => location.protocol==='http:' && localStorage.setItem('psych_token_persistent', token),
      process.env.CARE_TEST_TOKEN,
    );
    await p.route('**/api/**', proxy);
    const reviews = ['a','b'].map((id,i) => ({
      id, message: '工作人员已完成一条筛查预警的复核。', created_at: new Date(Date.now()-i*86400000).toISOString(),
      read_at: null, link_label: '查看复核结果', path: '/personal/alerts?alert=' + id,
    }));
    await p.route('**/api/notifications',r => r.fulfill({json:{unread:2,items:[...reviews,reviews[0]]}}));
    await p.goto(process.env.TEST_APP_URL + '/#/personal/dashboard');
    await p.getByText('周四模拟答辩', { exact: true }).first().waitFor();
    await p.getByRole('button', { name: /站内通知/ }).click();
    const bell = p.getByLabel('站内通知列表');
    await bell.getByText('我的约定 · 周四模拟答辩', { exact: true }).waitFor();
    const group = bell.locator('details').filter({hasText:'筛查复核结果'});
    await group.getByText(/筛查复核结果 · 2 条/).click();
    assert.deepEqual(await group.locator('a').evaluateAll(links=>links.map(a=>a.hash)),reviews.map(item=>'#'+item.path));
    assert.equal(await group.getByText(reviews[0].message,{exact:true}).count(),1);
    await bell.getByText('聊一聊 →', { exact: true }).first().click();
    await p.getByRole('button', { name: '现在方便，开始吧' }).click();
    assert.equal(await p.getByLabel('输入消息').inputValue(), '现在方便，开始吧');
    assert.equal(await p.getByLabel('交流方式').count(), 0);
    inbox = await fetch(url + '/care', { headers: header }).then((r) => r.json());
    assert.equal(inbox.messages.find((m) => m.id === task.id)?.status, 'delivered');
    await p.getByLabel('输入消息').fill('今天想试着自己讲一遍');
    await p.getByRole('button', { name: '发送', exact: true }).click();
    await p.waitForURL((url) => !url.hash.includes('message='));
    await p.getByRole('button', { name: /站内通知/ }).click();
    await bell.waitFor();
    assert.equal(await bell.getByText('我的约定 · 周四模拟答辩').count(), 0);
    await bell.getByRole('button', {name:'关闭通知'}).click();
    await p.goto(process.env.TEST_APP_URL + '/#/personal/me/kg');
    await p.getByLabel('近期回顾').waitFor();
    assert.equal(await p.locator('[aria-label="MBTI人格倾向"] + [aria-label="近期回顾"]').count(), 1);
    assert.equal(await p.getByText(/每日简报|周回顾|成长月报/).count(), 0);
    const advice = {id:'synthetic-advice', kind:'care', topic:'行动建议', title:'新的建议',
      sent:Date.now()/1000, expires:Date.now()/1000+600, refs:[], version:2};
    await p.route('**/api/v1/steward/care',r=>r.fulfill({json:{...inbox,messages:[advice]}}));
    await p.route('**/api/v1/steward/messages/synthetic-advice/actions',r=>r.fulfill({json:{saved:true}}));
    await p.getByRole('button',{name:/站内通知/}).click();
    await bell.getByText('AI 行动建议 · 新的建议',{exact:true}).waitFor();
    await bell.getByText('查看建议 →',{exact:true}).click();
    await p.waitForURL(url=>url.hash==='#/personal/me/feed');
    await p.getByRole('button', { name: '加入行动计划', exact: true }).first().waitFor();
    assert.equal(await p.getByRole('button', { name: '加入行动计划', exact: true }).count(), 3);
    assert.equal(await p.getByLabel('近期目标').count(), 0);
    inbox = await fetch(url + '/care', { headers: header }).then((r) => r.json());
    assert.equal(inbox.messages.filter((m) => m.id === task.id).length, 0);
    // Exercise feedback routing without delaying a real completed plan for an hour.
    let completed = false;
    let opened = null;
    const reminder = {id:'synthetic-feedback', kind:'feedback', topic:'行动反馈', plan_id:678,
      title:'「模拟练习」做完后的感受如何？', sent:Date.now()/1000,expires:Date.now()/1000+6000,refs:[], version:2};
    await p.route('**/api/personal/plans',r=>r.fulfill({json:{pending:[],archived:[{
      id:678,title:'模拟练习',status:'done',source:'user',createdAt:'2026-12-20 15:00',completedAt:'2026-12-20 15:30'
    }]}}));
    await p.route('**/api/v1/steward/care',r=>r.fulfill({json:{...inbox,messages:completed?[]:[{...reminder,opened}]}}));
    await p.route('**/api/v1/steward/messages/synthetic-feedback/actions',r=>{
      const {action}=r.request().postDataJSON();
      if(action==='read') opened=Date.now()/1000;
      if(action==='complete') completed=true;
      return r.fulfill({json:{saved:true}});
    });
    await p.route('**/api/personal/steward/feedback',r=>r.fulfill({json:{saved:true}}));
    await p.getByRole('button',{name:/站内通知/}).click();
    await bell.getByText('反馈感受 →',{exact:true}).click();
    await p.waitForURL(url=>url.hash.includes('plan=678'));
    const selected = p.locator('li[aria-current=true]').filter({hasText:'模拟练习'});
    await selected.getByRole('button',{name:'有帮助',exact:true}).click();
    await selected.getByText('已记录 · 有帮助',{exact:true}).waitFor();
    assert.ok(completed);
    await p.getByRole('button',{name:/站内通知/}).click();
    await bell.waitFor();
    assert.equal(await bell.getByText('反馈感受 →',{exact:true}).count(),0);
    console.log('PASS preferences, offline delivery, mobile bell, draft, chat reply, recap layout, grouped reviews, AI notice, three suggestions, plan feedback');
  } finally {
    for (const context of browser.contexts()) {
      for (const page of context.pages()) {
            await drain(page);
      }
    }
    await browser.close();
  }
})().catch((e) => {
  console.error(e.message);
  process.exitCode = 1;
});

import { test, expect, type Page } from '@playwright/test';
import type { RetrievalAnalysisReport, RetrievalAssessment } from '../src/services/screeningAssessment';

const hint = '例如：最近入睡困难、白天无力、对课程提不起兴趣...';
const positive = '本次检索以积极情绪参考模式为主，暂未检出明显负性情绪匹配。';
const negative = '本次检索以负性情绪参考模式为主，提示需要关注情绪困扰线索。';
const archive = (page: Page) => page.getByRole('button', {name:'同意并保存', exact:true}).click();
function assessment(kind = 'positive', token = 'snapshot-all', supplementId?: number): RetrievalAssessment {
  return { id: 'retrieval-result', analysisMode: 'retrieval', retrievalToken: token, supplementId,
    status: 'ready', level: kind === 'positive' ? 'green' : 'yellow', levelLabel: kind === 'positive' ? '积极情绪匹配' : '负性情绪线索 · 建议关注',
    conclusion: kind === 'positive' ? positive : negative,
    evidence: [{ id: 'sources', label: '采用的检索结果', value: '3个单元 / 2条来源记录', source: '本次实际命中，经来源去重' }],
    missingFields: [], questions: [], recommendedScales: [], nextAction: { type: 'finish', label: '保留本次初筛结果' },
    references: [{ id: 'unit-1', recordId: 'reference-1', modality: 'text', similarity: .85, usage: 'screening', matchedDimensions: [], reason: '用于形成初筛结论', questionIds: [] }],
    trace: [{ step: '筛选与去重', detail: '根据本次返回结果汇总', referenceIds: ['unit-1'] }],
    repeatedNegative: { days: [], count: 0, threshold: 3, windowDays: 30 }, safetyStatus: 'not_identified', ruleVersion: 'retrieval-v1', updatedAt: '2026-11-07' };
}

type RagResponse = { report: RetrievalAnalysisReport | null; mock: boolean };
async function setup(page: Page, history = false, ragResponse: (body: Record<string, unknown>) => Promise<RagResponse> = async () => ({ report: null, mock: true })) {
  const b64 = (value: object) => Buffer.from(JSON.stringify(value)).toString('base64url');
  await page.addInitScript((token) => localStorage.setItem('psych_token_persistent', token), `${b64({alg:'HS256'})}.${b64({username:'test',role:'user',exp:9999999999})}.sig`);
  const requests: {path: string; body: Record<string, unknown>}[] = [];
  let saved = 0;
  let submitWithoutPrompt = false;
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    const body = route.request().postDataJSON() as Record<string, unknown> || {};
    requests.push({ path, body });
    let data: unknown = [];
    if (path === '/api/personal/search') {
      const kind = body.modality_filter === 'text' ? 'negative' : 'positive';
      const token = `snapshot-${body.modality_filter || 'all'}-${body.modality}`;
      data = { results: [{ id: 'unit-1', recordId:'reference-1', modality: body.modality || 'text', summary:'情绪参考模式', similarity:.85, tags:[], alertLevel:'unknown' }], assessment: assessment(kind, token), report: null };
    } else if (path === '/api/personal/supplements' && route.request().method() === 'POST') {
      saved++; data = { id:41, report:{ modality:'text', supplementId:41, assessment:assessment() } };
    } else if (path === '/api/personal/retrieval-screening') {
      const token = String(body.retrievalToken || 'snapshot-history');
      data = { assessment: assessment(token.includes('text-text') ? 'negative' : 'positive', token, body.supplementId as number | undefined) };
    } else if (path === '/api/personal/rag-report') data = await ragResponse(body);
    else if (path === '/api/account/consent-prompt') {
      if (route.request().method() === 'PUT') submitWithoutPrompt = body.submitWithoutPrompt === true;
      data = {submitWithoutPrompt};
    }
    else if (path === '/api/v1/steward') {
      await route.fulfill({json:{settings:{enabled:false}}});
      return;
    }
    else if (path === '/api/personal/supplements' && history) data = [{ id:41,kind:'text',text:'开心',analysis:{level:'green',hits:[],assessment:assessment('positive','snapshot-history',41)}}];
    await route.fulfill({ json:{ code:0,data } });
  });
  await page.goto('/#/personal/retrieval');
  await expect(page).toHaveURL(/screening\?tab=retrieval/);
  await expect(page.getByPlaceholder(hint)).toBeVisible();
  return { requests, saved:()=>saved };
}

async function openAnalysisPreferences(page: Page) {
  const summary = page.locator('summary').filter({ hasText: '检索与分析偏好' });
  await expect(summary).toBeVisible();
  if (!(await summary.evaluate(el => el.closest('details')?.open))) await summary.click();
}

test('设置开启后检索直接存档，关闭后恢复询问，关闭归档时仅检索', async ({page}) => {
  const calls = await setup(page);
  const settings = '/#/personal/settings';
  const preference = page.getByRole('checkbox', {name:'提交时不再询问（直接提交）', exact:true});
  const search = async (text: string) => {
    await page.goto('/#/personal/screening?tab=retrieval');
    await page.getByPlaceholder(hint).fill(text);
    await page.getByRole('button', {name:'开始检索', exact:true}).click();
    await expect(page.getByTestId('retrieval-assessment')).toBeVisible();
  };

  await page.goto(settings);
  await expect(preference).not.toBeChecked();
  await preference.check();
  await expect(page.getByText('已开启免确认，点击提交后会直接保存。')).toBeVisible();
  await search('同意直接保存');
  await expect.poll(calls.saved).toBe(1);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  expect(calls.requests.find(r=>r.path==='/api/personal/supplements' && r.body.text==='同意直接保存')?.body).toMatchObject({consent:true});

  await page.goto(settings);
  await expect(preference).toBeChecked();
  await openAnalysisPreferences(page);
  await page.getByRole('checkbox',{name:/送入检索数据/}).uncheck();
  await search('只做检索');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  expect(calls.saved()).toBe(1);

  await page.goto(settings);
  await openAnalysisPreferences(page);
  await page.getByRole('checkbox',{name:/送入检索数据/}).check();
  await preference.uncheck();
  await expect(page.getByText('已恢复每次提交前确认。')).toBeVisible();
  await search('恢复询问');
  await page.getByRole('button',{name:'仅检索', exact:true}).click();
  expect(calls.saved()).toBe(1);
});

test('检索结果直接形成置顶初筛结论，全程没有量表或追问入口', async ({page}) => {
  const calls = await setup(page);
  await page.getByPlaceholder(hint).fill('开心');
  await page.getByRole('button',{name:'开始检索'}).click();
  await archive(page);
  const card=page.getByTestId('retrieval-assessment');
  await expect(card.getByText(positive)).toBeVisible();
  await expect(card.getByTestId('retrieval-analysis')).toContainText('3个单元 / 2条来源记录');
  for (const name of ['1. 得出结论', '2. 参考依据', '3. 心理建议']) await expect(card.getByRole('heading', {name, exact:true})).toBeVisible();
  await expect(card.getByText('采用结果：unit-1')).toBeVisible();
  await expect(page.getByLabel('关联量表记录')).toHaveCount(0);
  await expect(page.getByText('可选扩展：量表自测')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'补充近况（可选）'})).toHaveCount(0);
  await expect.poll(()=>calls.saved()).toBe(1);
  expect(calls.requests.some(r=>r.path==='/api/personal/screenings')).toBe(false);
  await expect.poll(()=>calls.requests.some(r=>r.path==='/api/personal/rag-report' && r.body.analysisMode==='retrieval')).toBe(true);
  await expect(card.getByText('检索证据说明', {exact:true})).toBeVisible();
  await expect(card.getByRole('status')).toHaveCount(0);
  await expect(card.getByText(positive, {exact:true})).toHaveCount(1);
});

test('大模型生成状态及完成后的说明与建议都位于顶部筛查结论卡', async ({page}) => {
  const modelConclusion = '结合本次检索与本人描述，当前情绪呈积极倾向；仍应留意后续睡眠及生活状态的变化。';
  let finish!: () => void;
  const waiting = new Promise<void>((resolve) => { finish = resolve; });
  await setup(page, false, async () => {
    await waiting;
    return {mock:false, report:{summary:modelConclusion, riskLevel:'积极情绪匹配', sections:[{title:'参考依据', content:'本次文本与语音参考呈积极倾向，图像仅作为匹配参考。'}], recommendations:['可记录后续情绪变化，便于比较不同时间的检索结果。']}};
  });
  try {
    await page.getByPlaceholder(hint).fill('开心');
    await page.getByRole('button',{name:'开始检索'}).click();
    await archive(page);
    const card = page.getByTestId('retrieval-assessment');
    await expect(card.getByRole('heading',{name:'多模态心理筛查结论',exact:true})).toBeVisible();
    await expect(card.getByText(positive,{exact:true})).toBeVisible();
    await expect(card.getByRole('status')).toContainText('大模型思考中');
    await expect(card.getByTestId('psychological-advice')).not.toContainText('保留本次初筛结果');
    await expect(card.getByText('本次文本与语音参考呈积极倾向，图像仅作为匹配参考。')).toHaveCount(0);
    await expect(page.getByRole('heading',{name:'RAG 智能分析报告',exact:true})).toHaveCount(0);
    finish();
    await expect(card.getByText(modelConclusion,{exact:true})).toBeVisible();
    await expect(card.getByText('本次文本与语音参考呈积极倾向，图像仅作为匹配参考。')).toBeVisible();
    await expect(card.getByText('可记录后续情绪变化，便于比较不同时间的检索结果。')).toBeVisible();
    await expect(card.getByText('大模型综合分析',{exact:true})).toBeVisible();
    await expect(card.getByRole('status')).toHaveCount(0);
    await expect(card.getByText(positive,{exact:true})).not.toBeVisible();
  } finally { finish(); }
});

test('模型不可用时明确提示，心理建议不使用页面跳转文案且支持单独重试', async ({page}) => {
  let attempts = 0;
  const calls = await setup(page, false, async () => {
    attempts++;
    return attempts === 1
      ? {mock:true,report:{summary:positive,riskLevel:'low',sections:[{title:'参考依据',content:'采用本次检索单元。'}],recommendations:['查看专业复核建议']}}
      : {mock:false,report:{summary:'大模型重新生成的综合分析正文。',riskLevel:'low',sections:[{title:'参考依据',content:'依据本次已采用参考。'}],recommendations:['每天用几分钟记录情绪及睡眠变化。']}};
  });
  await page.getByPlaceholder(hint).fill('开心');
  await page.getByRole('button',{name:'开始检索'}).click();
  await archive(page);
  const card = page.getByTestId('retrieval-assessment');
  await expect(card.getByRole('alert')).toContainText('大模型分析未生成');
  await expect(card.getByTestId('psychological-advice')).toContainText('大模型尚未生成心理建议');
  await expect(card.getByTestId('psychological-advice')).not.toContainText('查看专业复核建议');
  await card.getByRole('button',{name:'重新生成报告',exact:true}).click();
  await expect(card.getByText('大模型重新生成的综合分析正文。',{exact:true})).toBeVisible();
  await expect(card.getByTestId('psychological-advice')).toContainText('每天用几分钟记录情绪及睡眠变化。');
  await expect(card.getByRole('alert')).toHaveCount(0);
  expect(calls.requests.filter(r=>r.path==='/api/personal/search')).toHaveLength(1);
  expect(calls.saved()).toBe(1);
});

test('再次检索后旧大模型报告不会覆盖当前结论卡', async ({page}) => {
  let finish!: () => void;
  const waiting = new Promise<void>((resolve) => { finish = resolve; });
  let oldResponseReturned = false;
  await setup(page, false, async (body) => {
    const isNew = String(body.retrievalToken).includes('text-text');
    if (!isNew) { await waiting; oldResponseReturned = true; }
    return {mock:false,report:{summary:isNew ? negative : positive, riskLevel:'参考匹配',sections:[{title:'参考依据',content:isNew ? '当前文本检索的负性参考说明' : '过时的积极参考说明'}],recommendations:[]}};
  });
  try {
    await page.getByPlaceholder(hint).fill('开心');
    await page.getByRole('button',{name:'开始检索'}).click();
    await archive(page);
    const card = page.getByTestId('retrieval-assessment');
    await expect(card.getByRole('status')).toContainText('大模型思考中');
    await page.getByRole('button',{name:'仅文本',exact:true}).click();
    await expect(card.getByText('当前文本检索的负性参考说明')).toBeVisible();
    const oldResponse = page.waitForResponse(async response => response.url().includes('/api/personal/rag-report') && (await response.json()).data.report.summary === positive);
    finish();
    await oldResponse;
    expect(oldResponseReturned).toBe(true);
    await expect(card.getByText(negative,{exact:true})).toBeVisible();
    await expect(card.getByText('过时的积极参考说明')).toHaveCount(0);
  } finally { finish(); }
});

test('切换检索范围后，结论采用本次结果而非旧记录缓存', async ({page}) => {
  const calls=await setup(page);
  await page.getByPlaceholder(hint).fill('开心');
  await page.getByRole('button',{name:'开始检索'}).click();
  await archive(page);
  await expect(page.getByTestId('retrieval-assessment').getByText(positive)).toBeVisible();
  await page.getByRole('button',{name:'仅文本',exact:true}).click();
  await expect(page.getByTestId('retrieval-assessment').getByText(negative)).toBeVisible();
  expect(calls.requests.filter(r=>r.path==='/api/personal/retrieval-screening').at(-1)?.body.retrievalToken).toBe('snapshot-text-text');
  expect(calls.saved()).toBe(1);
});

test('只上传图片且不保存，也能基于同次检索结果生成结论', async ({page}) => {
  const calls=await setup(page);
  await page.locator('input[type=file][accept^="image/"]').setInputFiles({name:'face.png',mimeType:'image/png',buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aX2sAAAAASUVORK5CYII=','base64')});
  await page.getByRole('button',{name:'开始检索'}).click();
  await page.getByRole('button',{name:'仅检索',exact:true}).click();
  await expect(page.getByTestId('retrieval-assessment').getByText(positive)).toBeVisible();
  expect(calls.saved()).toBe(0);
  expect(calls.requests.some(r=>r.path==='/api/upload')).toBe(false);
  await expect(page.getByTestId('retrieval-assessment').getByText('当前大模型不直接解读原始图片或语音，本次媒体线索依据检索结果分析。',{exact:true})).toBeVisible();
  expect(calls.requests.find(r=>r.path==='/api/personal/search')?.body.modality).toBe('image');
  expect(calls.requests.filter(r=>r.path==='/api/personal/retrieval-screening').at(-1)?.body.retrievalToken).toContain('image');
});

test('在设置关闭原文和归档后，已打开的检索页下一次请求立即生效', async ({page}) => {
  let finish!: () => void;
  const waiting = new Promise<void>((resolve) => { finish = resolve; });
  const withOriginal = '结合本人文字的旧综合结论';
  const withoutOriginal = '仅依据检索筛查结果形成的综合结论';
  const calls = await setup(page, false, async (body) => {
    const enabled = body.includeOriginalInput === true;
    if (enabled) await waiting;
    return {mock:false,report:{summary:enabled ? withOriginal : withoutOriginal,riskLevel:'积极情绪匹配',sections:[{title:'参考依据',content:'参考来自本次检索的已采用单元。'}],recommendations:['记录每日情绪变化。'],originalInput:{enabled,used:enabled,modality:'text',notice:enabled ? '已结合本次原始文字与检索筛查结果分析。' : '已关闭原始输入分析，仅依据检索筛查结果生成。'}}};
  });
  try {
    await page.getByPlaceholder(hint).fill('开心');
    await page.getByRole('button',{name:'开始检索'}).click();
    await archive(page);
    const card = page.getByTestId('retrieval-assessment');
    await expect(card.getByRole('status')).toContainText('大模型思考中');
    expect(calls.requests.find(r=>r.path==='/api/personal/rag-report')?.body).toMatchObject({includeOriginalInput:true,query:'开心'});
    await page.goto('/#/personal/settings');
    await openAnalysisPreferences(page);
    await page.getByRole('checkbox',{name:/结合本次原始输入分析/}).uncheck();
    await page.getByRole('checkbox',{name:/送入检索数据/}).uncheck();
    await page.goto('/#/personal/screening?tab=retrieval');
    await page.getByPlaceholder(hint).fill('修改偏好后的新输入');
    await page.getByRole('button',{name:'开始检索'}).click();
    await expect(card.getByText(withoutOriginal,{exact:true})).toBeVisible();
    await expect(card.getByText('已关闭原始输入分析，仅依据检索筛查结果生成。',{exact:true})).toBeVisible();
    expect(calls.requests.filter(r=>r.path==='/api/personal/rag-report').at(-1)?.body).toMatchObject({includeOriginalInput:false,query:''});
    expect(calls.requests.filter(r=>r.path==='/api/personal/search')).toHaveLength(2);
    expect(calls.saved()).toBe(1);
    const oldResponse = page.waitForResponse(async response => response.url().includes('/api/personal/rag-report') && (await response.json()).data.report.summary === withOriginal);
    finish(); await oldResponse;
    await expect(card.getByText(withoutOriginal,{exact:true})).toBeVisible();
    await expect(card.getByText(withOriginal,{exact:true})).toHaveCount(0);
    await card.getByText('查看检索到结论的依据链',{exact:true}).click();
    await expect(card.getByText(positive,{exact:true})).toBeVisible();
  } finally { finish(); }
});

test('慢上传和后续同模态检索分别保存对应的检索依据', async ({page}) => {
  const calls = await setup(page);
  let finish!: () => void;
  const firstUpload = new Promise<void>(resolve => { finish = resolve; });
  let uploadCount = 0;
  await page.route('**/api/upload', async route => {
    const first = ++uploadCount === 1;
    if (first) await firstUpload;
    const filename = first ? 'first.png' : 'second.png';
    await route.fulfill({json:{code:0,data:{file_path:`/uploads/${filename}`,file_name:filename,analysis:''}}});
  });
  await page.route('**/api/personal/search', async route => {
    const filename = route.request().postDataJSON().media_name;
    await route.fulfill({json:{code:0,data:{results:[],assessment:assessment('positive',filename)}}});
  });
  const media = page.locator('input[type=file][accept^="image/"]');
  const search = page.getByRole('button',{name:'开始检索'});
  try {
    for (const name of ['first.png','second.png']) {
      await media.setInputFiles({name,mimeType:'image/png',buffer:Buffer.from('synthetic')});
      await search.click();
      await archive(page);
      await expect.poll(()=>uploadCount).toBe(name === 'first.png' ? 1 : 2);
    }
    await expect.poll(()=>calls.saved()).toBe(1);
    finish();
    await expect.poll(()=>calls.saved()).toBe(2);
    expect(calls.requests.filter(r=>r.path==='/api/personal/supplements' && r.body.filename).map(r=>r.body)).toMatchObject([
      {filename:'second.png',retrievalToken:'second.png',consent:true},
      {filename:'first.png',retrievalToken:'first.png',consent:true},
    ]);
  } finally { finish(); }
});

test('历史记录恢复保存的检索证据，不读取旧量表', async ({page}) => {
  const calls=await setup(page,true);
  await page.getByRole('button',{name:/SUP-41.*我的检索记录/}).click();
  await expect(page.getByTestId('retrieval-assessment').getByText(positive)).toBeVisible();
  expect(calls.requests.some(r=>r.path==='/api/personal/search')).toBe(false);
  expect(calls.requests.some(r=>r.path==='/api/personal/screenings')).toBe(false);
  expect(calls.saved()).toBe(0);
});

test('筛查记录回填每条原始输入，删除确认紧邻该条记录的删除按钮', async ({page}) => {
  const calls = await setup(page);
  const items = [
    {id:41, kind:'text', text:'本人原始文字'},
    {id:42, kind:'image', filename:'saved-face.png', url:'/uploads/saved-face.png'},
    {id:43, kind:'audio', filename:'saved-voice.wav', url:'/uploads/saved-voice.wav'},
  ].map(item => ({...item, createdAt:'2026-11-07T12:00:00', description:'系统生成的特征说明',
    analysis:{modality:item.kind, query:'旧分析说明', level:'green', hits:[]}}));
  await page.route('**/api/personal/records', route => route.fulfill({json:{code:0, data:items.map(item => ({
    id:`media:${item.id}`, kind:item.kind, at:item.createdAt, supplement:item,
  }))}}));
  await page.route('**/uploads/saved-*', route => route.fulfill({
    contentType:route.request().url().endsWith('.png') ? 'image/png' : 'audio/wav',
    body:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aX2sAAAAASUVORK5CYII=', 'base64'),
  }));
  for (const item of items) {
    await page.goto('/#/personal/records');
    const link = page.getByRole('link', {name:'用这条去检索'}).and(page.locator(`a[href*="assessmentSupplementId=${item.id}"]`));
    if (item.kind === 'text') {
      const entry = link.locator('xpath=ancestor::article');
      await entry.getByRole('button', {name:'删除这条记录'}).click();
      const confirm = entry.getByRole('button', {name:'确定删除', exact:true});
      await expect(confirm).toBeVisible();
      const deleteBox = await entry.getByRole('button', {name:'删除这条记录'}).boundingBox();
      const confirmBox = await confirm.boundingBox();
      expect(Math.abs(confirmBox!.y - deleteBox!.y)).toBeLessThan(70);
      await entry.getByRole('button', {name:'取消', exact:true}).click();
      await expect(confirm).toHaveCount(0);
    }
    await link.click();
    await expect(page.getByTestId('retrieval-assessment').getByText(positive)).toBeVisible();
    if (item.kind === 'text') {
      await expect(page.getByPlaceholder(hint)).toHaveValue(item.text!);
    } else {
      await expect(page.getByPlaceholder(/可选：补充一句文字描述/)).toHaveValue('');
      const label = item.kind === 'image' ? '图像线索' : '语音线索';
      await expect(page.getByText(`${label}：${item.filename}`, {exact:true})).toBeVisible();
    }
    expect(calls.requests.filter(r => r.path === '/api/personal/retrieval-screening').at(-1)?.body.supplementId).toBe(item.id);
  }
  expect(calls.requests.some(r => r.path === '/api/personal/search')).toBe(false);
  expect(calls.saved()).toBe(0);
});

test('检索未完成时打开一条历史记录，可以继续发起检索', async ({page}) => {
  const calls = await setup(page, true);
  let finish!: () => void;
  const pending = new Promise<void>(resolve => { finish = resolve; });
  await page.route('**/api/personal/search', async route => {
    if (route.request().postDataJSON()?.query === '另一段输入') await pending;
    await route.fallback();
  });
  try {
    await page.getByPlaceholder(hint).fill('另一段输入');
    const started = page.waitForRequest('**/api/personal/search');
    await page.getByRole('button', {name:'开始检索'}).click();
    await started;
    await page.goto('/#/personal/screening?tab=retrieval&assessmentSupplementId=41');
    await expect(page.getByPlaceholder(hint)).toHaveValue('开心');
    await expect(page.getByTestId('retrieval-assessment').getByText(positive)).toBeVisible();
    const searchButton = page.getByRole('button',{name:'开始检索'});
    await expect(searchButton).toBeEnabled();
    const oldResponse = page.waitForResponse(response => response.url().endsWith('/api/personal/search')
      && response.request().postDataJSON()?.query === '另一段输入');
    finish();
    await oldResponse;
    await expect(page.getByTestId('retrieval-assessment').getByText(positive)).toBeVisible();
    expect(calls.saved()).toBe(0);

    const nextSearch = page.waitForRequest(request => request.url().endsWith('/api/personal/search')
      && request.postDataJSON()?.query === '开心');
    await searchButton.click();
    await nextSearch;
  } finally { finish(); }
});

for (const modality of ['text', 'audio', 'image'] as const) {
  test(`${modality}采集仅在本次提交后显示结论，忽略历史报告`, async ({page}) => {
    const calls = await setup(page, false, async () => ({mock:false,report:{summary:'采集记录的大模型综合结论',riskLevel:'low',sections:[{title:'参考依据',content:'采用该次采集的实际命中。'}],recommendations:['记录情绪变化并安排适当休息。']}}));
    const report = {modality,query:modality === 'text' ? '开心' : '',supplementId:41,level:'green',levelLabel:'积极情绪匹配',isAlert:false,reason:'本次命中',conclusion:positive,
      hits:[{id:'unit-1',recordId:'reference-1',modality,summary:'本次采集的参考素材',similarity:.85,tags:[],alertLevel:'unknown',media:modality === 'text' ? undefined : 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aX2sAAAAASUVORK5CYII=',mediaKind:modality === 'audio' ? 'speech_pcm16' : 'image'}]};
    await page.route('**/api/personal/supplements', route => route.fulfill({json:{code:0,data:[{id:41,kind:modality,text:report.query,analysis:report}]}}));
    await page.goto(`/#/personal/screening?tab=${modality}`);
    await page.reload();
    const card = page.getByTestId('retrieval-assessment');
    await expect(card).toHaveCount(0);
    expect(calls.requests.some(r=>r.path==='/api/personal/rag-report')).toBe(false);
    expect(calls.requests.some(r=>r.path==='/api/personal/retrieval-screening')).toBe(false);
    const submissions: Record<string,unknown>[] = [];
    await page.route('**/api/personal/supplements', async route => {
      if (route.request().method() === 'POST') {
        submissions.push(route.request().postDataJSON());
        report.query = String(submissions.at(-1)?.text ?? '');
        await route.fulfill({json:{code:0,data:{id:41,report}}});
      } else await route.fulfill({json:{code:0,data:[]}});
    });
    let uploads = 0;
    await page.route('**/api/upload', route => {
      uploads++;
      return route.fulfill({json:{code:0,data:{file_path:'/uploads/current-file',file_name:'current-file',file_id:'current-file',analysis:''}}});
    });
    if (modality === 'text') {
      await page.getByLabel('文本采集内容').fill('本次新输入');
    } else {
      await page.locator(`input[type=file][accept^="${modality}/"]`).setInputFiles({name:modality === 'image' ? 'current.png' : 'current.wav',mimeType:modality === 'image' ? 'image/png' : 'audio/wav',buffer:Buffer.from('test-file')});
    }
    await expect(card).toHaveCount(0);
    const submit = page.getByRole('button',{name:modality === 'text' ? '保存到我的档案' : '送入动态哈希引擎',exact:true});
    await submit.click();
    const consent = page.getByRole('dialog');
    await expect(consent).toBeVisible();
    expect(uploads).toBe(0);
    await consent.getByRole('button',{name:'不同意，不提交',exact:true}).click();
    await expect(consent).toHaveCount(0);
    await expect(card).toHaveCount(0);
    expect(submissions).toHaveLength(0);
    await page.route('**/api/account/consent-prompt', route => route.fulfill({json:{code:0,data:{submitWithoutPrompt:true}}}));
    await submit.click();
    await expect(card.getByRole('heading',{name:'多模态心理筛查结论',exact:true})).toBeVisible();
    await expect(consent).toHaveCount(0);
    await expect(card.getByText('采集记录的大模型综合结论',{exact:true})).toBeVisible();
    await expect(card.getByTestId('psychological-advice')).toContainText('记录情绪变化并安排适当休息。');
    await expect(page.getByText('本次采集的参考素材',{exact:true})).toBeVisible();
    await expect(page.getByRole('heading',{name:/检索参考/})).toBeVisible();
    expect(calls.requests.filter(r=>r.path==='/api/personal/rag-report').map(r=>r.body)).toMatchObject([
      {supplementId:41,includeOriginalInput:true,query:modality === 'text' ? '本次新输入' : ''},
    ]);
    if (modality === 'audio') await expect(page.getByAltText('语音梅尔频谱')).toBeVisible();
    if (modality === 'image') await expect(page.getByAltText('面部图像')).toBeVisible();
    expect(calls.requests.some(r=>r.path==='/api/personal/search')).toBe(false);
    expect(calls.requests.some(r=>r.path==='/api/personal/screenings')).toBe(false);
    expect(submissions).toHaveLength(1);
    expect(uploads).toBe(modality === 'text' ? 0 : 1);
    expect(submissions[0]).toMatchObject({kind:modality,analysisMode:'retrieval',consent:true});
    await page.getByRole('button',{name:modality === 'text' ? '语音采集' : '文本采集',exact:true}).click();
    await expect(card).not.toBeVisible();
    const tabName = {text:'文本采集',audio:'语音采集',image:'图像采集'}[modality];
    await page.getByRole('button',{name:tabName,exact:true}).click();
    await expect(card).toBeVisible();
    if (modality === 'text') {
      await page.getByLabel('文本采集内容').clear();
    } else {
      await page.locator(`input[type=file][accept^="${modality}/"]`).setInputFiles({
        name:modality === 'image' ? 'replacement.png' : 'replacement.wav',
        mimeType:modality === 'image' ? 'image/png' : 'audio/wav',
        buffer:Buffer.from('replacement-file'),
      });
    }
    await expect(card).toHaveCount(0);
    await page.reload();
    await expect(card).toHaveCount(0);
  });
}

test('文本采集保存后原地生成同款结果，不绑定量表或重复保存', async ({page}) => {
  await setup(page, false, async () => ({mock:false,report:{summary:'新采集的大模型综合结论',riskLevel:'low',sections:[{title:'参考依据',content:'本次采集的检索证据。'}],recommendations:['保持规律休息并记录近期感受。']}}));
  const savedBodies: Record<string,unknown>[] = [];
  await page.route('**/api/personal/supplements', async route => {
    if (route.request().method() === 'POST') {
      savedBodies.push(route.request().postDataJSON());
      await route.fulfill({json:{code:0,data:{id:41,report:{modality:'text',query:'今天开心',supplementId:41,level:'green',hits:[{id:'unit-1',modality:'text',summary:'新采集参考',similarity:.85,tags:[],alertLevel:'unknown'}],assessment:assessment()}}}});
    } else await route.fulfill({json:{code:0,data:[]}});
  });
  await page.goto('/#/personal/screening?tab=text');
  await page.getByPlaceholder('今天感觉……最近睡眠……人际上……').fill('今天开心');
  await page.getByRole('button',{name:'保存到我的档案',exact:true}).click();
  await page.getByRole('dialog').getByRole('button',{name:'同意并提交',exact:true}).click();
  await expect(page.getByTestId('retrieval-assessment').getByText('新采集的大模型综合结论',{exact:true})).toBeVisible();
  await expect(page.getByText('新采集参考',{exact:true})).toBeVisible();
  expect(savedBodies).toEqual([{kind:'text',text:'今天开心',analysisMode:'retrieval',consent:true}]);
  await expect(page).toHaveURL(/tab=text/);
});

test('提交尚未完成时清空文字，迟到的保存响应不能显示旧结论', async ({page}) => {
  const calls = await setup(page);
  let release!: () => void;
  const waiting = new Promise<void>(resolve => { release = resolve; });
  let started = false;
  await page.route('**/api/personal/supplements', async route => {
    if (route.request().method() === 'POST') {
      started = true;
      await waiting;
      await route.fulfill({json:{code:0,data:{id:41,report:{modality:'text',query:'旧输入',supplementId:41,hits:[],assessment:assessment()}}}});
    } else await route.fulfill({json:{code:0,data:[]}});
  });
  try {
    await page.goto('/#/personal/screening?tab=text');
    const input = page.getByLabel('文本采集内容');
    await input.fill('旧输入');
    await page.getByRole('button',{name:'保存到我的档案',exact:true}).click();
    await page.getByRole('dialog').getByRole('button',{name:'同意并提交',exact:true}).click();
    await expect.poll(()=>started).toBe(true);
    await input.clear();
    release();
    await expect(page.getByRole('button',{name:'保存到我的档案',exact:true})).toBeDisabled();
    await expect(page.getByTestId('retrieval-assessment')).toHaveCount(0);
    expect(calls.requests.some(r=>r.path==='/api/personal/rag-report')).toBe(false);
  } finally { release(); }
});

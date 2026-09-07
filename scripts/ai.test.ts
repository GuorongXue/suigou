import assert from 'node:assert/strict';
import test from 'node:test';
import { extractIntent } from '../src/engine/extract';
import { parseExtraction } from '../src/engine/extraction-schema';
import { runIntentTurn } from '../src/app/use-cases/intent-turn';
import { presetSpec } from '../src/app/use-cases/presets';
import { loadKbNode } from './kb-node';

const kb = loadKbNode();
const extraction = { productType: 'cabinet', dimensions: { width: 670, depth: 400, height: 810, unit: 'mm' },
  load: { totalKg: 20, type: 'distributed', description: '' }, scene: 'diy-furniture', mobility: 'fixed',
  panels: [], _explicitFields: [], _missing: [], _assumptions: [], _riskFlags: [] };
const response = (value: unknown = extraction, reasoning = false) => new Response(JSON.stringify({ choices: [{ message: { [reasoning ? 'reasoning_content' : 'content']: JSON.stringify(value) } }] }), { status: 200 });

async function mocked<T>(fetcher: typeof fetch, action: () => Promise<T>): Promise<T> {
  const original = globalThis.fetch;
  const key = process.env.LONGCAT_API_KEY;
  globalThis.fetch = fetcher;
  process.env.LONGCAT_API_KEY = 'offline-test-not-a-real-key';
  try { return await action(); }
  finally {
    globalThis.fetch = original;
    if (key === undefined) delete process.env.LONGCAT_API_KEY; else process.env.LONGCAT_API_KEY = key;
  }
}

test('AI 结构校验拒绝空对象、字符串数字、无限值、非数组与超大层数', () => {
  for (const value of [{}, { ...extraction, dimensions: { width: '670', depth: 400, height: 810 } },
    { ...extraction, panels: {} }, { ...extraction, layers: 100000 }, { ...extraction, load: { totalKg: Infinity, type: 'distributed' } }]) {
    assert.throws(() => parseExtraction(value));
  }
});

test('厘米/米转换一次到毫米，并兼容简写显式字段', () => {
  const result = parseExtraction({ ...extraction, dimensions: { width: 67, depth: 40, height: 81, unit: 'cm' }, _explicitFields: ['width'] });
  assert.deepEqual(result.dimensions, extraction.dimensions);
  assert.deepEqual(result._explicitFields, ['dimensions.width']);
  assert.equal(parseExtraction({ ...extraction, dimensions: { width: 1.2, depth: null, height: 0.74, unit: 'm' } }).dimensions.width, 1200);
  assert.throws(() => parseExtraction({ ...extraction, dimensions: { width: 5, depth: 1, height: 1, unit: 'm' } }));
});

test('推理字段回退与不支持response_format的有界降级', async () => {
  let calls = 0;
  await mocked(async (_url, init) => {
    calls++;
    const payload = JSON.parse(String(init?.body));
    if (calls === 1) return new Response('response_format unsupported', { status: 400 });
    assert.equal(payload.response_format, undefined);
    return response(extraction, true);
  }, async () => assert.equal((await extractIntent('测试')).productType, 'cabinet'));
  assert.equal(calls, 2);
});

test('鉴权/限流不自动重试也不泄露服务响应内容', async () => {
  for (const status of [400, 401, 403, 429, 500]) {
    let calls = 0;
    await mocked(async () => { calls++; return new Response('sensitive-response-content', { status }); }, async () => {
      await assert.rejects(extractIntent('测试'), error => error instanceof Error && error.message.includes(String(status)) && !error.message.includes('sensitive-response-content'));
    });
    assert.equal(calls, 1);
  }
});

test('网络错误、错误JSON返回可操作提示', async () => {
  await mocked(async () => { throw new TypeError('fetch failed'); }, async () => assert.rejects(extractIntent('测试'), /网络或跨域/));
  await mocked(async () => response({ nope: true }), async () => assert.rejects(extractIntent('测试'), /结构要求/));
  await mocked(async () => new Response(JSON.stringify({ choices: [{ message: { content: '{broken' } }] })), async () => assert.rejects(extractIntent('测试'), /无法解析/));
});

test('请求超时和用户取消都中止fetch', async () => {
  const pending: typeof fetch = async (_url, init) => new Promise((_resolve, reject) => {
    const abort = () => reject(new DOMException('aborted', 'AbortError'));
    if (init?.signal?.aborted) abort(); else init?.signal?.addEventListener('abort', abort, { once: true });
  });
  await mocked(pending, async () => {
    await assert.rejects(extractIntent('测试', [], { timeoutMs: 10 }), /超时/);
    const controller = new AbortController();
    const request = extractIntent('测试', [], { signal: controller.signal });
    controller.abort();
    await assert.rejects(request, /取消/);
  });
});

test('修改宽度不丢失分区、梁截面、脚轮、板材等已有参数，当前输入不混入状态数据', async () => {
  const spec = { ...presetSpec('🗄️ 工具柜'), beamSectionId: 'eu-2040' };
  // 避免较粗梁下原4层抽屉几何冲突，本测试使用3层。
  spec.centerColumn!.left = { type: 'drawer', count: 3 };
  await mocked(async (_url, init) => {
    const messages = JSON.parse(String(init?.body)).messages;
    assert.equal(messages.at(-1).content, '宽改为700毫米');
    const state = messages.find((m: { role: string; content: string }) => m.role === 'system' && m.content.startsWith('以下是现有方案数据'));
    assert.ok(state.content.includes('"offsetRatio":0.67'));
    assert.ok(state.content.includes('"beamSectionId":"eu-2040"'));
    return response({ ...extraction, dimensions: { ...extraction.dimensions, width: 700 }, _explicitFields: ['dimensions.width'] });
  }, async () => {
    const turn = await runIntentTurn({ userMsg: '宽改为700毫米', chat: [], spec, hasActivePlan: true,
      unsupportedSaved: [], manualChanges: new Map(), lastProductType: 'cabinet' }, kb);
    assert.equal(turn.guarded.width, 700);
    for (const key of ['centerColumn', 'beamSectionId', 'mobility', 'shelfPanel', 'topPanel'] as const) assert.deepEqual(turn.guarded[key], spec[key]);
  });
});

test('未明确提出的宽度变化不能越过手动锁定', async () => {
  const spec = presetSpec('🗄️ 工具柜');
  await mocked(async () => response({ ...extraction, dimensions: { ...extraction.dimensions, width: 999 } }), async () => {
    const turn = await runIntentTurn({ userMsg: '继续', chat: [], spec, hasActivePlan: true, unsupportedSaved: [],
      manualChanges: new Map([['width', '总宽=670']]), lastProductType: 'cabinet' }, kb);
    assert.equal(turn.guarded.width, 670);
    assert.equal(turn.nextManual.has('width'), true);
  });
});

test('样例/恢复方案没有产品类型记忆时，切换产品也不继承旧分区', async () => {
  const spec = presetSpec('🗄️ 工具柜');
  await mocked(async () => response({ ...extraction, productType: 'workbench', scene: 'workbench',
    dimensions: { width: 1000, depth: 600, height: 740, unit: 'mm' } }), async () => {
    const turn = await runIntentTurn({ userMsg: '改做电脑桌', chat: [], spec, hasActivePlan: true, unsupportedSaved: ['旧需求'],
      manualChanges: new Map([['width', '总宽670']]), lastProductType: null }, kb);
    assert.equal(turn.newProduct, true);
    assert.equal(turn.guarded.centerColumn, undefined);
    assert.equal(turn.nextManual.size, 0);
    assert.equal(turn.result.unsupported.includes('旧需求'), false);
  });
});

test('续聊保留此前不支持需求，不因本轮模型漏报而消失', async () => {
  await mocked(async () => response(extraction), async () => {
    const turn = await runIntentTurn({ userMsg: '继续', chat: [], spec: presetSpec('🗄️ 工具柜'), hasActivePlan: true,
      unsupportedSaved: ['曲面'], manualChanges: new Map(), lastProductType: 'cabinet' }, kb);
    assert.ok(turn.result.unsupported.includes('曲面'));
  });
});
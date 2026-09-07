import assert from 'node:assert/strict';
import test from 'node:test';
import { loadKbNode } from './kb-node';
import { presetSpec } from '../src/app/use-cases/presets';
import { DRAFT_KEY, MAX_PROJECT_BYTES, parseProject, projectText, restoreDraft, type Draft } from '../src/app/use-cases/project';
import { readStored, writeStored } from '../src/app/use-cases/storage';

const kb = loadKbNode();
const draft: Draft = { spec: { ...presetSpec('💻 电脑桌'), width: 1342, depth: 545, shelfCount: 0 },
  chat: [{ role: 'user', text: '按实物尺寸设计' }], manual: [['depth', '总深=545']], unsupported: ['曲面'], hasActivePlan: true };

test('备份恢复保留实物尺寸及层数，不强制改为550mm或加隔板', () => {
  const restored = parseProject(projectText(draft, kb), kb);
  assert.deepEqual(restored, draft);
});

test('全部样例可无损保存恢复，包括分区和光轴', () => {
  for (const label of ['💻 电脑桌', '📦 置物架', '🗄️ 工具柜', '🛒 小推车']) {
    const d = { ...draft, spec: presetSpec(label) };
    assert.deepEqual(parseProject(projectText(d, kb), kb), d);
  }
});

test('拒绝损坏JSON、未来版本、错误类型、未知截面与过大文件', () => {
  assert.throws(() => parseProject('{', kb));
  const file = JSON.parse(projectText(draft, kb));
  assert.throws(() => parseProject(JSON.stringify({ ...file, version: 99 }), kb));
  for (const patch of [{ width: '1200' }, { shelfCount: 1e9 }, { sectionId: 'unknown' },
    { partitions: { ratios: [0.5, 0.9], cols: [null, null] } }]) {
    assert.throws(() => parseProject(JSON.stringify({ ...file, draft: { ...file.draft, spec: { ...file.draft.spec, ...patch } } }), kb));
  }
  assert.throws(() => parseProject(' '.repeat(MAX_PROJECT_BYTES + 1), kb));
});

test('方案文件不携带根部凭据及非白名单的手动锁定', () => {
  const text = projectText({ ...draft, apiKey: 'test-secret', manual: [...draft.manual, ['__proto__', 'bad']] } as Draft, kb);
  assert.equal(text.includes('test-secret'), false);
  assert.equal(text.includes('__proto__'), false);
});

test('受限Storage不会白屏；旧草稿迁移不变更尺寸；坏缓存不写回', () => {
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  try {
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, get() { throw new Error('SecurityError'); } });
    assert.ok(readStored(DRAFT_KEY).error);
    assert.ok(writeStored(DRAFT_KEY, '{}'));
    assert.equal(restoreDraft(kb).draft, null);
    let raw = JSON.stringify({ ...draft, hasActivePlan: undefined });
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => raw, setItem() { throw new Error('unexpected write'); } } });
    assert.equal(restoreDraft(kb).draft?.spec.depth, 545);
    assert.equal(restoreDraft(kb).draft?.hasActivePlan, true);
    raw = '{broken';
    assert.ok(restoreDraft(kb).error);
    assert.equal(raw, '{broken');
  } finally {
    if (descriptor) Object.defineProperty(globalThis, 'localStorage', descriptor);
    else Reflect.deleteProperty(globalThis, 'localStorage');
  }
});
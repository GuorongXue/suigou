import assert from 'node:assert/strict';
import test from 'node:test';
import { generateFrame } from '../src/engine/generate';
import { presetSpec } from '../src/app/use-cases/presets';
import { memberLengthTarget, resizeMember, sectionPatch } from '../src/app/use-cases/manual-edit';
import { loadKbNode } from './kb-node';

const kb = loadKbNode();

test('默认电脑桌无柜体误报并通过结构规则', () => {
  const model = generateFrame(presetSpec('💻 电脑桌'), kb);
  assert.equal(model.status, 'valid');
  assert.equal(model.checks.some(c => c.ruleId === 'val-workbench-topology'), false);
});

test('应用推荐截面会同步回退兼容连接件', () => {
  const spec = presetSpec('🗄️ 工具柜');
  const next = { ...spec, ...sectionPatch(spec, 'eu-3030', kb) };
  assert.notEqual(next.connectorId, 'internal-slot-20');
  assert.equal(generateFrame(next, kb).checks.some(c => c.ruleId === 'compat-001'), false);
});

test('光轴梁反解不减柱宽；光轴柱反解保留130mm轮组堆叠', () => {
  const model = generateFrame(presetSpec('🛒 小推车'), kb);
  const beam = model.members.find(m => m.role === 'beam-x')!;
  const post = model.members.find(m => m.role === 'post')!;
  assert.deepEqual(resizeMember(model, beam, 400, kb), { width: 400 });
  assert.deepEqual(resizeMember(model, post, 800, kb), { height: 930 });
});

test('中柱、分区短梁及斜撑不可用整尺寸公式反改', () => {
  const model = generateFrame({ ...presetSpec('🗄️ 工具柜'), brace: true }, kb);
  const middle = model.members.find(m => m.role === 'post' && m.length < model.spec.height)!;
  const brace = model.members.find(m => m.role === 'brace')!;
  assert.equal(memberLengthTarget(model, middle, kb), null);
  assert.equal(memberLengthTarget(model, brace, kb), null);
  assert.throws(() => resizeMember(model, middle, 700, kb));
});
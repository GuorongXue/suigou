import assert from 'node:assert/strict';
import test from 'node:test';
import { loadKbNode } from './kb-node';
import { generateFrame } from '../src/engine/generate';
import { validateFrame } from '../src/engine/validate';
import { presetSpec } from '../src/app/use-cases/presets';

const kb = loadKbNode();
const base = { ...presetSpec('📦 置物架'), sectionId: 'eu-2020', connectorId: 'internal-slot-20', shelfCount: 0 };

test('仅升级横梁不能提高立柱的 Euler 允许载荷', () => {
  const a = generateFrame(base, kb);
  const b = generateFrame({ ...base, beamSectionId: 'eu-2040' }, kb);
  assert.deepEqual(a.checks.find(c => c.ruleId === 'val-004'), b.checks.find(c => c.ruleId === 'val-004'));
});

test('不落地中柱不能分摊落地立柱的载荷', () => {
  const a = generateFrame(base, kb);
  const b = generateFrame({ ...base, centerColumn: { offsetRatio: 0.5 } }, kb);
  assert.equal(a.checks.find(c => c.ruleId === 'val-004')?.message, b.checks.find(c => c.ruleId === 'val-004')?.message);
});

test('中柱分区不能缩短 Z 向梁的有效跨度', () => {
  const m = generateFrame({ ...base, width: 800, depth: 1400, height: 800, loadKg: 40,
    partitions: { ratios: [0.25, 0.25, 0.25, 0.25], cols: [null, null, null, null] } }, kb);
  const deflection = m.checks.find(c => c.ruleId === 'val-002');
  assert.equal(deflection?.level, 'error');
  assert.ok(deflection?.memberIds?.every(id => m.members.find(x => x.id === id)?.role === 'beam-z'));
  assert.equal(m.checks.find(c => c.ruleId === 'val-001')?.level, 'error');
});

test('FEA 无法求解时必须显式提示而不是静默当作通过', () => {
  const model = generateFrame(base, kb);
  const checks = validateFrame({ ...model, spec: { ...model.spec, brace: true }, members: [], joints: [] }, kb);
  assert.equal(checks.find(c => c.ruleId === 'val-007-unavailable')?.level, 'warn');
  assert.equal(checks.some(c => c.ruleId === 'val-007' && c.level === 'pass'), false);
});
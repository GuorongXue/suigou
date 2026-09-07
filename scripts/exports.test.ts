import assert from 'node:assert/strict';
import test from 'node:test';
import { loadKbNode } from './kb-node';
import { generateFrame } from '../src/engine/generate';
import { presetSpec } from '../src/app/use-cases/presets';
import { bomRows, csvText, cutListRows, assemblyText, dxfBlob } from '../src/app/use-cases/exports';
import { manufacturingGate } from '../src/app/use-cases/export-gate';

const kb = loadKbNode();
const spec = { ...presetSpec('📦 置物架'), width: 400, depth: 400, height: 800, loadKg: 5,
  sectionId: 'eu-2020', beamSectionId: 'eu-2040', connectorId: 'internal-slot-20', shelfCount: 1 };

test('混合截面逐件计价计重，不全部按立柱截面', () => {
  const m = generateFrame(spec, kb);
  const expectedPrice = m.members.reduce((sum, member) => sum + member.length / 1000 * kb.sections.find(s => s.section.id === member.sectionId)!.section.price.perMeter!, 0);
  const expectedWeight = m.members.reduce((sum, member) => sum + member.length / 1000 * kb.sections.find(s => s.section.id === member.sectionId)!.section.weightPerMeter!, 0);
  assert.equal(m.totals.cost.profile, Math.round(expectedPrice * 100) / 100);
  assert.ok(Math.abs(m.totals.weightKg! - expectedWeight - m.accessories.reduce((s, a) => s + a.weightKg, 0)) < 1e-9);
  const rows = bomRows(spec, m, kb).rows;
  const profileSum = rows.filter(r => r[0] === '型材').reduce((s, r) => s + Number(r[3]), 0);
  assert.ok(Math.abs(profileSum - expectedPrice) < 0.04);
});

test('BOM 有价分项合计与引擎估价一致（允许分项分币舍入）且包含脚轮', () => {
  for (const s of [spec, presetSpec('🗄️ 工具柜'), presetSpec('🛒 小推车')]) {
    const m = generateFrame(s, kb);
    const rows = bomRows(s, m, kb).rows;
    const total = rows.filter(r => r[0] !== '合计' && r[0] !== '说明').reduce((sum, r) => sum + Number(r[3]), 0);
    assert.ok(Math.abs(total - m.totals.cost.total) < 0.1, `${s.sectionId}: ${total} vs ${m.totals.cost.total}`);
    for (const a of m.accessories.filter(a => !!a.sku)) assert.ok(rows.some(r => r[0] === '附件' && r[1] === a.sku));
  }
});

test('CSV 引号、逗号、换行正确转义，文本公式不执行', () => {
  assert.equal(csvText(['名称', '数量'], [['含,逗号"和\n换行', 2], ['=1+1', 1], ['  @SUM(A1)', -2]]),
    '\ufeff名称,数量\r\n"含,逗号""和\n换行",2\r\n\'=1+1,1\r\n\'  @SUM(A1),-2');
});

test('无效和不完整方案在所有内容导出入口阻断', () => {
  const m = generateFrame(spec, kb);
  for (const status of ['invalid', 'incomplete'] as const) {
    const bad = { ...m, status };
    assert.equal(manufacturingGate(bad).blocked, true);
    assert.throws(() => bomRows(spec, bad, kb));
    assert.throws(() => cutListRows(spec, bad));
    assert.throws(() => assemblyText(spec, bad, []));
    assert.throws(() => dxfBlob(spec, bad, kb));
  }
  assert.equal(manufacturingGate(null).blocked, true);
  assert.ok(manufacturingGate({ ...m, warnings: ['尚未确认配件'] }).warnings.includes('尚未确认配件'));
});
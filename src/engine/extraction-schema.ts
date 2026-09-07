import { z } from 'zod';
import type { Extraction } from './extract';

const nullableNumber = z.number().finite().nonnegative().nullable();
const texts = z.array(z.string().max(4000)).max(100).default([]);
const schema = z.object({
  productType: z.enum(['workbench', 'shelf', 'cabinet', 'frame', 'enclosure', 'cart', 'other']),
  materialSystem: z.enum(['aluminum', 'shaft', 'unknown']).optional(),
  dimensions: z.object({ width: nullableNumber, depth: nullableNumber, height: nullableNumber, unit: z.enum(['mm', 'cm', 'm']).default('mm') }),
  load: z.object({ totalKg: nullableNumber, type: z.enum(['distributed', 'concentrated', 'unknown']), description: z.string().max(4000).default('') }),
  scene: z.string().max(80), mobility: z.enum(['fixed', 'caster', 'leveling-feet', 'unknown']),
  stiffnessNeed: z.string().max(80).default('unknown'),
  environment: z.object({ humid: z.boolean().nullable().default(null), outdoor: z.boolean().nullable().default(null), vibration: z.boolean().nullable().default(null) }).default({ humid: null, outdoor: null, vibration: null }),
  panels: z.array(z.object({ material: z.string().max(80), position: z.string().max(80) })).max(40).default([]),
  appearance: z.object({ color: z.string().max(80).nullable().default(null), hiddenConnectorsPreferred: z.boolean().nullable().default(null) }).default({ color: null, hiddenConnectorsPreferred: null }),
  budgetSensitivity: z.string().max(80).default('unknown'),
  layers: z.number().int().min(0).max(12).nullable().default(null), hangRail: z.boolean().nullable().optional(),
  _explicitFields: z.array(z.string().max(80)).max(60).default([]),
  _missing: texts, _assumptions: texts, _riskFlags: texts,
});

/** JSON.parse 的类型断言不是校验；单位只在边界转换一次。 */
export function parseExtraction(value: unknown): Extraction {
  const parsed = schema.safeParse(value);
  if (!parsed.success) throw new Error(`AI 参数不符合结构要求（${parsed.error.issues[0]?.path.join('.')}），未修改当前方案。请重试或明确说明尺寸和载荷。`);
  const ex = parsed.data;
  const factor = { mm: 1, cm: 10, m: 1000 }[ex.dimensions.unit];
  for (const field of ['width', 'depth', 'height'] as const) {
    const n = ex.dimensions[field];
    if (n !== null) {
      const mm = n * factor;
      if (!Number.isFinite(mm) || mm <= 0 || mm > 3000) throw new Error('AI 返回尺寸超出当前 0~3000mm 设计范围，请确认单位与宽深高。');
      ex.dimensions[field] = mm;
    }
  }
  ex.dimensions.unit = 'mm';
  const aliases: Record<string, string> = { width: 'dimensions.width', depth: 'dimensions.depth', height: 'dimensions.height', loadKg: 'load.totalKg', loadType: 'load.type', shelfCount: 'layers' };
  ex._explicitFields = ex._explicitFields.map(f => aliases[f] ?? f);
  return ex;
}
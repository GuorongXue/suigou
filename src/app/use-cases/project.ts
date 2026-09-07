import { z } from 'zod';
import type { KnowledgeBase } from '../../knowledge/types';
import { readStored } from './storage';

export const DRAFT_KEY = 'suigou_draft_v1';
export const MAX_PROJECT_BYTES = 512 * 1024;
const material = z.enum(['none', 'wood', 'glass', 'acrylic', 'pegboard', 'wire-mesh']);
const dimension = z.number().finite().positive().max(3000);
const count = z.number().int().min(0).max(12);
const column = z.discriminatedUnion('type', [
  z.object({ type: z.literal('drawer'), count: count.min(1), kind: z.enum(['turnover-box', 'ready-made']).optional() }),
  z.object({ type: z.literal('shelf'), count }),
  z.object({ type: z.literal('cabinet'), count, hinge: z.enum(['left', 'right']).optional() }),
]);

/** 外部文件/本地缓存是运行时不可信输入；白名单解析防止坏值进入拓扑与 React。 */
export const frameSpecSchema = z.object({
  width: dimension, depth: dimension, height: dimension,
  sectionId: z.string().min(1).max(80), beamSectionId: z.string().min(1).max(80).optional(), connectorId: z.string().min(1).max(80),
  shelfCount: count, loadKg: z.number().finite().nonnegative().max(10000), loadType: z.enum(['distributed', 'concentrated']),
  scene: z.enum(['diy-furniture', 'industrial-rack', 'workbench', 'precision']), highRisk: z.boolean(),
  mobility: z.enum(['fixed', 'leveling-feet', 'caster']),
  topPanel: material, shelfPanel: material, bottomPanel: material.default('none'),
  backPanel: material.default('none'), leftPanel: material.default('none'), rightPanel: material.default('none'), brace: z.boolean().default(false),
  workbenchLowerZoneRatio: z.number().min(0).max(1).optional(),
  workbenchDeskTopHeightMm: dimension.optional(), workbenchUpperShelfDepthRatio: z.number().positive().max(1).optional(),
  drawerCount: count.optional(), drawerKind: z.enum(['turnover-box', 'ready-made']).optional(),
  archetype: z.string().max(80).optional(), vibration: z.boolean().optional(),
  topPanelMode: z.enum(['overlay', 'recessed']).optional(),
  centerColumn: z.object({ offsetRatio: z.number().positive().lt(1), left: column.optional(), right: column.optional() }).optional(),
  partitions: z.object({ ratios: z.array(z.number().positive().max(1)).min(2).max(6), cols: z.array(column.nullable()).min(2).max(6) })
    .refine(p => p.ratios.length === p.cols.length && Math.abs(p.ratios.reduce((s, r) => s + r, 0) - 1) < 0.001, '分区比例必须与列数一致且合计为1').optional(),
  profileColor: z.enum(['silver', 'black', 'gold']).optional(), ledStrip: z.boolean().optional(), hangRail: z.boolean().optional(),
  doorPanel: material.optional(), doorHinge: z.enum(['left', 'right']).optional(),
});
const texts = z.array(z.string().max(20000)).max(100);
const draftSchema = z.object({
  spec: frameSpecSchema,
  chat: z.array(z.object({ role: z.enum(['user', 'ai', 'system']), text: z.string().max(20000) })).max(100).default([]),
  manual: z.array(z.tuple([z.string().max(80), z.string().max(1000)])).max(60).default([]),
  unsupported: texts.default([]), productType: z.string().max(80).optional(),
  hasActivePlan: z.boolean().default(true),
  intent: z.object({ assumptions: texts, questions: texts, riskFlags: texts }).optional(),
});
export type Draft = z.infer<typeof draftSchema>;
export type ChatMsg = Draft['chat'][number];
const fileSchema = z.object({ format: z.literal('suigou-project'), version: z.literal(1), draft: draftSchema });

function validateDraft(value: unknown, kb: KnowledgeBase): Draft {
  const parsed = draftSchema.safeParse(value);
  if (!parsed.success) throw new Error(`方案数据不合法：${parsed.error.issues[0]?.path.join('.')}。请使用完整的随构方案备份。`);
  const draft = parsed.data;
  const { spec } = draft;
  for (const id of [spec.sectionId, spec.beamSectionId].filter(Boolean)) {
    if (!kb.sections.some(s => s.section.id === id)) throw new Error(`当前知识库没有截面 ${id}，无法恢复。`);
  }
  if (!kb.connectors.some(c => c.connector.id === spec.connectorId)) throw new Error(`当前知识库没有连接件 ${spec.connectorId}，无法恢复。`);
  draft.manual = draft.manual.filter(([key]) => Object.hasOwn(frameSpecSchema.shape, key));
  // 不运行尺寸归一化，不改动已保存的 545mm 桌深等实物锚点。
  return draft;
}

export function parseProject(text: string, kb: KnowledgeBase): Draft {
  if (new Blob([text]).size > MAX_PROJECT_BYTES) throw new Error('方案文件超过 512KB 限制。');
  let value: unknown;
  try { value = JSON.parse(text); } catch { throw new Error('不是有效的 JSON 方案文件。'); }
  const parsed = fileSchema.safeParse(value);
  if (!parsed.success) throw new Error('方案文件格式或版本不受支持，请选择随构导出的方案 JSON。');
  return validateDraft(parsed.data.draft, kb);
}

export function projectText(draft: Draft, kb: KnowledgeBase): string {
  const text = JSON.stringify({ format: 'suigou-project', version: 1, savedAt: new Date().toISOString(), draft: validateDraft(draft, kb) }, null, 2);
  if (new Blob([text]).size > MAX_PROJECT_BYTES) throw new Error('方案对话内容超过512KB备份限制，请先另行保留历史对话后精简。');
  return text;
}

export function restoreDraft(kb: KnowledgeBase): { draft: Draft | null; error: string | null } {
  const stored = readStored(DRAFT_KEY);
  if (stored.error || !stored.value) return { draft: null, error: stored.error };
  try { return { draft: validateDraft(JSON.parse(stored.value), kb), error: null }; }
  catch { return { draft: null, error: '本地草稿损坏或版本不兼容，已安全打开样例，原缓存未覆盖。可导入备份或新建方案。' }; }
}

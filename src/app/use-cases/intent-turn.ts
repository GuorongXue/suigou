import type { KnowledgeBase } from '../../knowledge/types';
import type { FrameSpec } from '../../engine/types';
import { extractIntent } from '../../engine/extract';
import { intentToSpec, type IntentResult } from '../../engine/intent';

/**
 * AI 意图对话用例（Application 层，架构17§六）：一轮用户输入 → 上下文组装（多句记忆/
 * 降级历史/手动锁定）→ LLM 抽取 → 意图落 spec → 锁定守护 + 新物件重置 → 回复文案。
 * 纯函数 DTO 进出，不触碰 React 状态——UI 只负责 setState。
 */

/** 手动锁定字段 → 抽取结果路径（本轮明确改口才解锁） */
const FIELD_TO_PATH: Record<string, string> = {
  width: 'dimensions.width', depth: 'dimensions.depth', height: 'dimensions.height',
  loadKg: 'load.totalKg', loadType: 'load.type', mobility: 'mobility',
  shelfCount: 'layers', scene: 'scene', highRisk: 'scene',
  topPanel: 'panels', shelfPanel: 'panels',
  hangRail: 'hangRail',
};

export interface IntentTurnInput {
  userMsg: string;
  chat: { role: 'user' | 'ai' | 'system'; text: string }[];
  spec: FrameSpec;
  /** 已有生效方案（aiResult 非空）才回传方案状态，避免首轮污染 */
  hasActivePlan: boolean;
  unsupportedSaved: string[];
  manualChanges: Map<string, string>;
  lastProductType: string | null;
}

export interface IntentTurnOutput {
  guarded: FrameSpec;
  result: IntentResult;
  nextManual: Map<string, string>;
  newProduct: boolean;
  /** 更新后的产品类型记忆（other/空不覆盖） */
  productType: string | null;
  aiReply: string;
}

export async function runIntentTurn(input: IntentTurnInput, kb: KnowledgeBase): Promise<IntentTurnOutput> {
  const { userMsg, chat, spec, hasActivePlan, unsupportedSaved, manualChanges, lastProductType } = input;
  // 多句记忆：近10轮对话 + 完整方案状态（含抽屉/中柱/颜色）+ 降级历史，模型可跨轮指代
  const history = chat.slice(-10).map((m) => ({
    role: (m.role === 'ai' ? 'assistant' : 'user') as 'assistant' | 'user',
    content: m.text,
  }));
  const stateJson = hasActivePlan ? `\n[当前方案参数] ${JSON.stringify({
    width: spec.width, depth: spec.depth, height: spec.height,
    loadKg: spec.loadKg, loadType: spec.loadType, mobility: spec.mobility,
    layers: spec.shelfCount + 1, topPanel: spec.topPanel, shelfPanel: spec.shelfPanel,
    drawerCount: spec.drawerCount, drawerKind: spec.drawerKind,
    centerColumn: spec.partitions ? `${spec.partitions.cols.length}列分区(${spec.partitions.cols.map((c) => c?.type ?? '空').join('/')})`
      : spec.centerColumn ? `双列分区(左${spec.centerColumn.left?.type ?? '空'}/右${spec.centerColumn.right?.type ?? '空'})` : undefined,
    profileColor: spec.profileColor, archetype: spec.archetype,
    hangRail: spec.hangRail,
    workbenchDeskTopHeightMm: spec.workbenchDeskTopHeightMm,
    workbenchLowerZoneRatio: spec.workbenchLowerZoneRatio,
    workbenchUpperShelfDepthRatio: spec.workbenchUpperShelfDepthRatio,
  })}` : '';
  const unsupNote = unsupportedSaved.length > 0
    ? `\n[此前已降级记录（用户再提及时告知仍不支持或按新能力生成）：${unsupportedSaved.join('，')}]`
    : '';
  const manualNote = manualChanges.size > 0
    ? `\n[用户手动锁定项，除非本轮明确改口否则保持：${[...manualChanges.values()].join('，')}]`
    : '';
  const extraction = await extractIntent(userMsg + stateJson + unsupNote + manualNote, history);
  const result = intentToSpec(extraction, kb);
  // 新物件判定：产品类型变化 = 全新方案，解除旧锁定/降级历史，防止旧手动值污染新方案
  const newProduct = lastProductType != null && extraction.productType !== 'other'
    && !!extraction.productType && extraction.productType !== lastProductType;
  const productType = extraction.productType && extraction.productType !== 'other'
    ? extraction.productType : lastProductType;
  const explicit = new Set(extraction._explicitFields ?? []);
  const guarded = { ...result.spec };
  const nextManual = newProduct ? new Map<string, string>() : new Map(manualChanges);
  if (!newProduct) {
    for (const key of manualChanges.keys()) {
      const path = FIELD_TO_PATH[key];
      if (path && explicit.has(path)) {
        nextManual.delete(key);
      } else {
        (guarded as unknown as Record<string, unknown>)[key] = spec[key as keyof FrameSpec];
      }
    }
  }
  const aiReply = [
    `已更新方案：宽${guarded.width}×深${guarded.depth}×高${guarded.height}mm，${guarded.sectionId}，载荷${guarded.loadKg}kg`,
    newProduct && manualChanges.size > 0 ? '🔓 检测到新物件类型，已解除此前手动锁定项' : '',
    result.unsupported.length ? `🚧 已存入方案草稿但当前版本暂不支持：${result.unsupported.join('、')}` : '',
    result.riskFlags.length ? `⚠ ${result.riskFlags[0]}` : '',
    result.questions.length ? `❓ ${result.questions[0]}` : '参数已齐，可微调或导出清单',
  ].filter(Boolean).join('\n');
  return { guarded, result, nextManual, newProduct, productType, aiReply };
}

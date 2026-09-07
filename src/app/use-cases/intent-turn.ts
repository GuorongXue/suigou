import type { KnowledgeBase } from '../../knowledge/types';
import type { FrameSpec } from '../../engine/types';
import { extractIntent } from '../../engine/extract';
import { intentToSpec, type IntentResult } from '../../engine/intent';
import { generateFrame } from '../../engine/generate';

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

export async function runIntentTurn(input: IntentTurnInput, kb: KnowledgeBase, signal?: AbortSignal): Promise<IntentTurnOutput> {
  const { userMsg, chat, spec, hasActivePlan, unsupportedSaved, manualChanges, lastProductType } = input;
  // 多句记忆：近10轮对话 + 完整方案状态（含抽屉/中柱/颜色）+ 降级历史，模型可跨轮指代
  const history = chat.filter(m => m.role !== 'system').slice(-20).map((m) => ({
    role: (m.role === 'ai' ? 'assistant' : 'user') as 'assistant' | 'user',
    content: m.text,
  }));
  const stateJson = hasActivePlan ? `\n[当前方案参数] ${JSON.stringify({
    ...spec,
    productType: lastProductType,
    width: spec.width, depth: spec.depth, height: spec.height,
    loadKg: spec.loadKg, loadType: spec.loadType, mobility: spec.mobility,
    layers: spec.shelfCount + 1, topPanel: spec.topPanel, shelfPanel: spec.shelfPanel,
    drawerCount: spec.drawerCount, drawerKind: spec.drawerKind,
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
  const extraction = await extractIntent(userMsg, history, { signal, context: stateJson + unsupNote + manualNote });
  const result = intentToSpec(extraction, kb);
  // 新物件判定：产品类型变化 = 全新方案，解除旧锁定/降级历史，防止旧手动值污染新方案
  const currentType = lastProductType ?? (hasActivePlan ? (spec.scene === 'workbench' ? 'workbench'
    : spec.sectionId === 'shaft-8' ? 'cart' : spec.centerColumn || spec.partitions || spec.drawerCount ? 'cabinet'
    : spec.shelfCount > 0 ? 'shelf' : 'frame') : null);
  const newProduct = currentType != null && extraction.productType !== 'other'
    && !!extraction.productType && extraction.productType !== currentType;
  const productType = extraction.productType && extraction.productType !== 'other'
    ? extraction.productType : lastProductType;
  if (!newProduct) result.unsupported = [...new Set([...unsupportedSaved, ...result.unsupported])];
  const explicit = new Set(extraction._explicitFields ?? []);
  const guarded = { ...result.spec };
  if (hasActivePlan && !newProduct) {
    // Extraction 无法表达分区比例、梁截面等全部编辑参数。未明确提及的字段必须原样保留，
    // 不能靠 LLM 复述上下文后再用 intent 默认值重建整个方案。
    const preserve: Partial<Record<keyof FrameSpec, string>> = {
      width: 'dimensions.width', depth: 'dimensions.depth', height: 'dimensions.height',
      loadKg: 'load.totalKg', loadType: 'load.type', mobility: 'mobility', scene: 'scene',
      shelfCount: 'layers', hangRail: 'hangRail', topPanel: 'panels', shelfPanel: 'panels', bottomPanel: 'panels',
      backPanel: 'panels', leftPanel: 'panels', rightPanel: 'panels', doorPanel: 'panels',
      drawerCount: 'panels', drawerKind: 'panels', profileColor: 'appearance.color',
      vibration: 'environment.vibration',
    };
    for (const [key, path] of Object.entries(preserve)) {
      if (!explicit.has(path)) (guarded as unknown as Record<string, unknown>)[key] = spec[key as keyof FrameSpec];
    }
    for (const key of ['beamSectionId', 'centerColumn', 'partitions', 'brace', 'ledStrip', 'topPanelMode', 'doorHinge',
      'workbenchDeskTopHeightMm', 'workbenchLowerZoneRatio', 'workbenchUpperShelfDepthRatio'] as const) {
      (guarded as unknown as Record<string, unknown>)[key] = spec[key];
    }
    if (explicit.has('panels') && (spec.partitions || spec.centerColumn)) {
      result.unsupported.push('本轮保留现有分区结构；分区抽屉/搁板数量与列宽请在参数面板修改');
    }
    // 不允许无依据降级原有高风险标记；截面重选仍受手动锁定守护。
    guarded.highRisk = spec.highRisk || result.spec.highRisk;
    guarded.archetype = spec.archetype ?? result.spec.archetype;
    const structuralChange = ['dimensions.width', 'dimensions.depth', 'dimensions.height', 'load.totalKg', 'load.type', 'scene', 'mobility', 'materialSystem'].some(k => explicit.has(k));
    if (!structuralChange || spec.beamSectionId || spec.partitions || spec.centerColumn) {
      guarded.sectionId = spec.sectionId;
      guarded.connectorId = spec.connectorId;
    }
  }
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
  // 在提交 UI 状态之前验证几何可生成；失败保留旧方案而非把画布清空。
  generateFrame(guarded, kb);
  result.spec = guarded;
  const aiReply = [
    `已更新方案：宽${guarded.width}×深${guarded.depth}×高${guarded.height}mm，${guarded.sectionId}，载荷${guarded.loadKg}kg`,
    newProduct && manualChanges.size > 0 ? '🔓 检测到新物件类型，已解除此前手动锁定项' : '',
    result.unsupported.length ? `🚧 已存入方案草稿但当前版本暂不支持：${result.unsupported.join('、')}` : '',
    result.riskFlags.length ? `⚠ ${result.riskFlags[0]}` : '',
    result.questions.length ? `❓ ${result.questions[0]}` : '方案已生成，请复核结构校验与实际加工条件后导出参考清单',
  ].filter(Boolean).join('\n');
  return { guarded, result, nextManual, newProduct, productType, aiReply };
}

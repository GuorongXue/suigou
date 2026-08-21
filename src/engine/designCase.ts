import type { KnowledgeBase } from '../knowledge/types';
import type { FrameSpec } from './types';

/**
 * DesignCase：统一计算口径（架构17§七）。
 * 选型、校验、连接推荐与解释文本共享同一载荷派生，消除"校验按75kg、推荐仍按30kg"的口径漂移。
 */
export interface DesignCase {
  /** 用户口径服务载荷 kg */
  serviceLoadKg: number;
  /** val-003 高风险场景 2.0 */
  safetyFactor: number;
  /** con-005 脚轮越门槛冲击 2.5 */
  impactFactor: number;
  /** 设计载荷 = 服务载荷 × 安全系数 × 冲击系数（校验口径） */
  designLoadKg: number;
  designLoadN: number;
  loadType: 'distributed' | 'concentrated';
  /** 场景挠度限值分母 L/x（validation.yaml deflectionLimits） */
  deflectionLimitRatio: number;
  vibration: boolean;
  mobility: FrameSpec['mobility'];
  highRisk: boolean;
}

export function deriveDesignCase(
  spec: Pick<FrameSpec, 'loadKg' | 'loadType' | 'highRisk' | 'mobility' | 'scene' | 'vibration'>,
  kb: KnowledgeBase,
): DesignCase {
  const safetyFactor = spec.highRisk ? 2.0 : 1.0;
  const impactFactor = spec.mobility === 'caster' ? 2.5 : 1.0;
  const designLoadKg = spec.loadKg * safetyFactor * impactFactor;
  const validation = kb.rules['validation'] as { deflectionLimits?: Record<string, string> } | undefined;
  const limitStr = validation?.deflectionLimits?.[spec.scene] ?? 'L/300';
  return {
    serviceLoadKg: spec.loadKg,
    safetyFactor,
    impactFactor,
    designLoadKg,
    designLoadN: designLoadKg * 9.81,
    loadType: spec.loadType === 'concentrated' ? 'concentrated' : 'distributed',
    deflectionLimitRatio: Number(limitStr.split('/')[1] ?? 300),
    vibration: !!spec.vibration,
    mobility: spec.mobility,
    highRisk: spec.highRisk,
  };
}

/** selection.yaml engine 档位表（sel-001~003 数据化投影，select 与 val-001 单源） */
export interface SelectionEngine {
  seriesOrder: string[];
  concentratedSpanFactor: number;
  spanBands: Record<string, { maxKg: number; maxSpan: number; ruleId: string }[]>;
}

export function getSelectionEngine(kb: KnowledgeBase): SelectionEngine {
  const e = (kb.rules['selection'] as { engine?: SelectionEngine } | undefined)?.engine;
  if (!e?.seriesOrder?.length || !e.spanBands || !e.concentratedSpanFactor) {
    throw new Error('selection.yaml 缺少 engine 档位表（seriesOrder/spanBands/concentratedSpanFactor）');
  }
  return e;
}

/** val-001 口径：给定截面 + 设计载荷 → 最大允许跨度（0 = 该载荷下不适用） */
export function allowedSpan(engine: SelectionEngine, sectionId: string, loadKg: number, loadType: string): number {
  const spans = (engine.spanBands[sectionId] ?? [])
    .filter((b) => loadKg <= b.maxKg)
    .map((b) => b.maxSpan);
  const base = spans.length ? Math.max(...spans) : 0;
  return base * (loadType === 'concentrated' ? engine.concentratedSpanFactor : 1);
}

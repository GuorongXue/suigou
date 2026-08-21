/**
 * 选型建议引擎（M3）：selection.yaml / connection.yaml 行家 verified 规则的正向推荐。
 * 档位表与 validate.ts val-001 同源（selection.yaml engine，经 designCase.ts 装载）。
 */
import type { KnowledgeBase } from '../knowledge/types';
import { getSelectionEngine, type SelectionEngine } from './designCase';

const upgradeSeries = (engine: SelectionEngine, id: string) => {
  const i = engine.seriesOrder.indexOf(id);
  if (i < 0) return id;   // 升级链外体系（如光轴）不升级
  return engine.seriesOrder[Math.min(i + 1, engine.seriesOrder.length - 1)];
};

/** sel-001~003 文案（ruleId → 人读依据，与 selection.yaml rationale 同源语义） */
const RULE_TEXT: Record<string, string> = {
  'sel-001': '短跨轻载，2020定位轻型框架',
  'sel-001b': '长跨极轻载，2020可用',
  'sel-002': '行家闭眼边界1000@50均布',
  'sel-002b': '中跨中载主力系列',
  'sel-003': '4040核心优势是刚度更大挠度更小',
};

/** 截面对应的最强主承重连接件（跨截面失配回退，intent 与 UI 同源）；
 * 强度并列时偏好隐藏式内置（真实案例：2020 整柜用内置角槽承重） */
export function fallbackConnectorId(kb: KnowledgeBase, sectionId: string): string | undefined {
  const sec = kb.sections.find((s) => s.section.id === sectionId)?.section;
  if (!sec) return undefined;
  return kb.connectors
    .filter((c) => c.connector.compatible.series.includes(sectionId)
      && c.connector.compatible.slotWidths.includes(sec.slot.width)
      && c.connector.loadRole === 'primary')
    .sort((a, b) => (b.connector.strengthClass - a.connector.strengthClass)
      || (Number(b.connector.category === 'internal') - Number(a.connector.category === 'internal')))[0]
    ?.connector.id;
}

/**
 * 截面选型（固定点）：梁长 = max(宽,深) − 2×截面尺寸。截面尺寸越大净跨越小，
 * 选型与净跨互相依赖。从小型材开始，逐一校验"若用该型材，其真实净跨能否承受"，
 * 取首个满足者（最小适用截面）。
 * 避免 intent.ts 固定减 60（假设 3030）在 2020/4040 下的偏差。
 */
export function selectSectionFixedPoint(inp: {
  width: number;
  depth: number;
  loadKg: number;
  loadType?: 'distributed' | 'concentrated';
  highRisk?: boolean;
  vibration?: boolean;
  precision?: boolean;
}, kb: KnowledgeBase): SelectResult {
  const { width, depth, loadKg, loadType, highRisk, vibration, precision } = inp;
  const engine = getSelectionEngine(kb);
  const topSeries = engine.seriesOrder[engine.seriesOrder.length - 1];

  if (vibration || precision) {
    if (highRisk) {
      return { use: topSeries, ruleIds: ['sel-003'], rationale: '4040 刚度更大挠度更小；高风险场景已是最高截面' };
    }
    return { use: topSeries, ruleIds: ['sel-003'], rationale: '4040 刚度更大挠度更小' };
  }

  const maxWD = Math.max(width, depth);
  const conc = loadType === 'concentrated';

  for (const id of engine.seriesOrder) {
    const size = kb.sections.find((s) => s.section.id === id)?.section.size[0];
    if (size == null) continue;
    const span = maxWD - 2 * size;
    if (span <= 0) continue;
    const r = selectSection({ span, loadKg, loadType, highRisk: false, vibration: false, precision: false }, kb);
    if (engine.seriesOrder.indexOf(r.use) <= engine.seriesOrder.indexOf(id)) {
      let use = id;
      let rationale = r.use === id ? r.rationale
        : `${id} 可承受其真实净跨约 ${Math.round(span)}mm（${loadKg}kg ${conc ? '集中' : '均布'}）`;
      const ruleIds = r.use === id ? [...r.ruleIds] : [];
      if (highRisk) {
        const upgraded = upgradeSeries(engine, use);
        if (upgraded !== use) {
          use = upgraded;
          ruleIds.push('sel-004');
          rationale += '；高风险场景升一级';
        }
      }
      return { use, ruleIds, rationale };
    }
  }

  return { use: topSeries, ruleIds: ['sel-003'], rationale: '4040 刚度更大挠度更小' };
}

export interface SectionSelectInput {
  span: number;
  loadKg: number;
  loadType?: 'distributed' | 'concentrated';
  /** 高风险场景（水族/儿童/头顶）→ sel-004 升一级 */
  highRisk?: boolean;
  vibration?: boolean;
  precision?: boolean;
}

export interface SelectResult {
  use: string;
  ruleIds: string[];
  rationale: string;
}

export function selectSection(inp: SectionSelectInput, kb: KnowledgeBase): SelectResult {
  const engine = getSelectionEngine(kb);
  const topSeries = engine.seriesOrder[engine.seriesOrder.length - 1];
  const ruleIds: string[] = [];
  let span = inp.span;
  if (inp.loadType === 'concentrated') {   // sel-005 集中载荷跨度降一档（≈阈值×0.75）
    span = inp.span / engine.concentratedSpanFactor;
    ruleIds.push('sel-005');
  }

  let use: string;
  let rationale: string;
  if (inp.vibration || inp.precision) {
    use = topSeries; ruleIds.push('sel-003');
    rationale = RULE_TEXT['sel-003'];
  } else {
    // 从小到大扫升级链：首个同时满足载荷与跨度档位的截面（档位顺序=规则判定次序）
    const hit = (() => {
      for (const id of engine.seriesOrder) {
        const band = (engine.spanBands[id] ?? []).find((b) => inp.loadKg <= b.maxKg && span <= b.maxSpan);
        if (band) return { id, band };
      }
      return null;
    })();
    if (hit) {
      use = hit.id; ruleIds.push(hit.band.ruleId);
      rationale = RULE_TEXT[hit.band.ruleId] ?? `档位 ${hit.band.ruleId}：≤${hit.band.maxKg}kg @ ≤${hit.band.maxSpan}mm`;
    } else {
      use = topSeries; ruleIds.push('sel-003');
      rationale = '超出3030适用域，保守升级';
    }
  }

  if (inp.highRisk) {
    const upgraded = upgradeSeries(engine, use);
    if (upgraded !== use) {
      use = upgraded; ruleIds.push('sel-004');
      rationale += '；高风险场景升一级';
    }
  }
  return { use, ruleIds, rationale };
}

export interface ConnectorSelectInput {
  joint?: 'corner-90' | 'end-to-face';
  load: 'light' | 'medium' | 'heavy';
  hiddenRequired?: boolean;
  mobility?: 'fixed' | 'caster' | 'leveling-feet';
  frameRole?: 'mainFrame' | 'general';
  alignedCoreHole?: boolean;
}

// strengthClass 升档路径：角码(3) → 锚式(4) → 端攻(5)
const CONN_UPGRADE: Record<string, string> = {
  'internal-30': 'corner-bracket-30',
  'corner-bracket-30': 'anchor-30',
  'anchor-30': 'screw-joint-30',
  'screw-joint-30': 'screw-joint-30',
};

export function selectConnector(inp: ConnectorSelectInput): SelectResult {
  const ruleIds: string[] = [];
  let use: string;
  let rationale: string;

  if (inp.joint === 'end-to-face' && inp.alignedCoreHole) {
    use = 'screw-joint-30'; ruleIds.push('con-004');
    rationale = '端面攻丝为四类中抗弯最强（轴向预紧）';
  } else if (inp.frameRole === 'mainFrame') {
    use = 'screw-joint-30'; ruleIds.push('con-007');
    rationale = '主框架惯例端面攻丝——刚度最高不易松';
  } else if (inp.load === 'heavy') {
    use = 'anchor-30'; ruleIds.push('con-003');
    rationale = '强度优先隐藏式';
  } else if (inp.hiddenRequired) {
    // con-002 修正（M5 req-010）：单连接件体系下内置件禁止主承重（val-006），隐藏式需求推锚式
    use = 'anchor-30'; ruleIds.push('con-002', 'val-006');
    rationale = '隐藏式且可主承重（内置件仅限定位/辅助，不可单独主承重）';
  } else {
    use = 'corner-bracket-30'; ruleIds.push('con-001');
    rationale = '便宜免加工可拆，轻载首选';
  }

  if (inp.mobility === 'caster') {   // con-005 脚轮升一级
    const upgraded = CONN_UPGRADE[use] ?? use;
    if (upgraded !== use) {
      use = upgraded; ruleIds.push('con-005');
      rationale += '；脚轮工况连接升一级';
    }
  }
  return { use, ruleIds, rationale };
}

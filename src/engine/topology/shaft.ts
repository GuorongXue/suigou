import type { PanelSpecDef } from '../../knowledge/types';
import type { FrameSpec, Member, Joint, PanelItem, MountItem, AccessoryItem, PanelMaterial } from '../types';

/**
 * 光轴体系拓扑（随构/21 案例7 小推车）：圆棒+十字夹持，与铝型材范式的差异集中在此模块——
 * 梁长=外尺寸全长、错层搭接（Z轨=X轨+一杆径）、柱不落地（caster 堆叠130）、搁轨板零打孔、接线器+M10轮免攻牙。
 * generateFrame 主干通过显式 ctx 分派，不再散布光轴分支块（架构17§四 拓扑策略渐进拆分第一步）。
 */
export interface ShaftCtx {
  spec: FrameSpec;
  W: number; D: number; H: number;
  /** 杆径（=截面尺寸） */
  s: number;
  secId: string;
  /** 柱底脚轮堆叠高（caster=130，总高=最长光轴+13cm 案例公式） */
  shaftStack: number;
  shelfLevels: number[];
  xLeft: number; xRight: number; zBack: number; zFront: number;
  postAt: Map<string, string>;
  panelSpec: Record<string, PanelSpecDef>;
  addMember: (m: Omit<Member, 'id'>) => string;
  addJoint: (j: Omit<Joint, 'id' | 'connectorId'>) => void;
  nextPanelId: () => string;
  nextMountId: () => string;
  panels: PanelItem[];
  mounts: MountItem[];
  accessories: AccessoryItem[];
}

/** 能力边界：分区/抽屉物理不可行 → 阻断；软能力诚实降级 warning（绝不静默丢弃） */
export function assertShaftCapability(spec: FrameSpec, hasPartitions: boolean, warnings: string[]): void {
  if (hasPartitions || Math.floor(spec.drawerCount ?? 0) > 0) {
    throw new Error('光轴体系不支持分区中柱/抽屉（圆棒无T槽，轨道与中柱无法固定），请改用铝型材');
  }
  const drop: string[] = [];
  if (spec.backPanel !== 'none' || spec.leftPanel !== 'none' || spec.rightPanel !== 'none') drop.push('侧围板');
  if (spec.doorPanel && spec.doorPanel !== 'none') drop.push('门板');
  if (spec.brace) drop.push('背面斜撑');
  if (spec.ledStrip) drop.push('LED灯条');
  if (spec.mobility === 'leveling-feet') drop.push('调平地脚(仅支持万向轮/落地)');
  if (drop.length) warnings.push(`光轴体系暂不支持：${drop.join('、')}（圆棒无T槽可固定），已忽略`);
}

/** 单层横轨（错层搭接）：X轨贴柱内侧切向偏一杆径，Z轨高一杆径避角部相撞；每个轨×柱交叠点=1十字件 */
function addShaftLayer(ctx: ShaftCtx, y: number): void {
  const { W, D, s, secId, xLeft, xRight, zBack, zFront, postAt, addMember, addJoint } = ctx;
  for (const zPost of [zBack, zFront]) {
    const zRail = zPost - Math.sign(zPost) * s;
    const beamId = addMember({ role: 'beam-x', sectionId: secId, length: W, position: [0, y, zRail], axis: 'x' });
    for (const outward of [1, -1] as const) {
      const px = outward * (W / 2 - s / 2);
      addJoint({ position: [px, y, (zPost + zRail) / 2], beamAxis: 'x', outward, ySide: 1,
        beamMemberId: beamId, postMemberId: postAt.get(`${px},${zPost}`)! });
    }
  }
  for (const xPost of [xLeft, xRight]) {
    const xRail = xPost - Math.sign(xPost) * s;
    const beamId = addMember({ role: 'beam-z', sectionId: secId, length: D, position: [xRail, y + s, 0], axis: 'z' });
    for (const outward of [1, -1] as const) {
      const pz = outward * (D / 2 - s / 2);
      addJoint({ position: [(xPost + xRail) / 2, y + s, pz], beamAxis: 'z', outward, ySide: 1,
        beamMemberId: beamId, postMemberId: postAt.get(`${xPost},${pz}`)! });
    }
  }
}

/** 全部横轨层：底层轨贴柱底 + 隔层 + 顶层轨齐柱顶（Z轨顶=柱顶） */
export function buildShaftLayers(ctx: ShaftCtx): void {
  const { s, H, shaftStack, shelfLevels } = ctx;
  for (const ly of [shaftStack + s / 2, ...shelfLevels, H - 3 * s / 2]) addShaftLayer(ctx, ly);
}

/** 2.0 版挂杆横轨（案例7 BOM：35cm 轨+1、十字件+2）：前柱外侧全长 X 轨，挂物悬空不碰层板 */
export function addShaftHangRail(ctx: ShaftCtx): void {
  const { spec, W, H, s, secId, zFront, postAt, addMember, addJoint } = ctx;
  if (!spec.hangRail) return;
  const y = H - 3 * s / 2 - 80;   // 顶层 X 轨下方 80mm：S 钩/挂桶有悬挂净空
  const zRail = zFront + s;       // 柱外侧（层轨在内侧，挂轨向外错一杆径）
  const beamId = addMember({ role: 'beam-x', sectionId: secId, length: W, position: [0, y, zRail], axis: 'x' });
  for (const outward of [1, -1] as const) {
    const px = outward * (W / 2 - s / 2);
    addJoint({ position: [px, y, (zFront + zRail) / 2], beamAxis: 'x', outward, ySide: 1,
      beamMemberId: beamId, postMemberId: postAt.get(`${px},${zFront}`)! });
  }
}

/** 板材搁在双轨上（重力定位+防滑垫，零打孔，案例：藤编篮搁轨） */
export function addShaftPanels(ctx: ShaftCtx): void {
  const { spec, W, D, s, H, shaftStack, shelfLevels, panelSpec, panels, mounts, nextPanelId, nextMountId } = ctx;
  const addOne = (material: PanelMaterial, layerY: number, label: string) => {
    if (material === 'none') return;
    const ps = panelSpec[material];
    const pw = W - 2 * s - 4;   // 避开角柱
    const pd = D - 2 * s - 4;
    if (pw <= 0 || pd <= 0) return;
    const topY = layerY + 3 * s / 2;   // Z轨上表面
    const panelId = nextPanelId();
    panels.push({ id: panelId, material, size: [pw, pd, ps.thickness], boxSize: [pw, ps.thickness, pd],
      position: [0, topY + ps.thickness / 2, 0], mode: 'shelf-overlap',
      mountNote: `${label}(搁轨式)：搁在双横轨上，重力定位+防滑硬胶垫（光轴体系零打孔）`, holes: [] });
    mounts.push({ id: nextMountId(), targetType: 'panel', targetId: panelId, method: 'shelf-support',
      note: '搁在双横轨上（重力+防滑垫，免固定件）', fasteners: [],
      points: [[-pw / 2, topY, -pd / 2], [pw / 2, topY, -pd / 2], [-pw / 2, topY, pd / 2], [pw / 2, topY, pd / 2]] });
  };
  addOne(spec.bottomPanel, shaftStack + s / 2, '底层板');
  for (const ly of shelfLevels) addOne(spec.shelfPanel, ly, '隔板');
  addOne(spec.topPanel, H - 3 * s / 2, '顶层板');
}

/** 光轴脚轮（案例：钢丝绳接线器夹柱底 + M10万向轮，堆叠130=总高−最长光轴）：免攻牙 */
export function addShaftCasters(ctx: ShaftCtx): void {
  const { shaftStack, postAt, accessories, mounts, nextMountId } = ctx;
  let an = 0;
  for (const [key, postId] of postAt) {
    const [x, z] = key.split(',').map(Number);
    const cpId = `ac-cp-${an + 1}`;
    accessories.push({ id: cpId, kind: 'shaft-coupler', sku: 'shaft-coupler-8', position: [x, shaftStack - 33, z], weightKg: 0.05, boxSize: [16, 66, 16] });
    const accId = `ac-${++an}`;
    accessories.push({ id: accId, kind: 'caster', sku: 'caster-stem-m10-38', position: [x, 25, z], weightKg: 0.25 });
    mounts.push({
      id: nextMountId(), targetType: 'accessory', targetId: accId,
      method: 'caster-stem', note: `钢丝绳接线器夹持立柱(${postId})底端 + M10万向轮拧入（光轴体系免攻牙）`,
      fasteners: [{ sku: 'shaft-coupler-8', qty: 1 }, { sku: 'caster-stem-m10-38', qty: 1 }],
      points: [[x, shaftStack, z]],
    });
    mounts.push({
      id: nextMountId(), targetType: 'accessory', targetId: cpId,
      method: 'caster-stem', note: '接线器两颗顶丝锁紧柱底（计价已计入脚轮 Mount）',
      fasteners: [],
      points: [[x, shaftStack - 33, z]],
    });
  }
}

import type { KnowledgeBase } from '../knowledge/types';
import type { FrameSpec, FrameModel, Member, Joint, MachiningOp, PanelItem, PanelMaterial, MountItem, AccessoryItem, PanelListItem, PartOp, CenterColumnType } from './types';
import { validateFrame } from './validate';

/**
 * 确定性生成器（M2）：参数 → 正交工作台框架构件图。
 * 下料长度推导与 Golden 用例 t-cut-001 同源：梁长 = 总尺寸 − 2×立柱截面 + 2×连接件修正。
 */
export function generateFrame(spec: FrameSpec, kb: KnowledgeBase): FrameModel {
  const warnings: string[] = [];

  const sectionRecord = kb.sections.find((s) => s.section.id === spec.sectionId);
  if (!sectionRecord) throw new Error(`知识库中不存在截面 ${spec.sectionId}`);
  const sec = sectionRecord.section;
  const s = sec.size[0];
  // 光轴体系（随构/21 案例7）：圆棒+十字夹持，梁长=外尺寸全长、错层搭接、零加工
  const isShaft = sec.shape === 'round';

  // 层框梁截面（2040 矩形梁立放增强抗弯）：宽=柱宽（槽对齐），高可更大
  const beamRecord = spec.beamSectionId
    ? kb.sections.find((r) => r.section.id === spec.beamSectionId)
    : sectionRecord;
  if (!beamRecord) throw new Error(`知识库中不存在梁截面 ${spec.beamSectionId}`);
  const beamSec = beamRecord.section;
  if (beamSec.size[0] !== s) {
    throw new Error(`梁截面宽 ${beamSec.size[0]}mm 必须等于立柱宽 ${s}mm（槽对齐约束）`);
  }
  const bh = beamSec.size[1];             // 梁高（立放）
  const beamDrop = (bh - s) / 2;          // 顶/底对齐时梁中心偏移（方形梁为 0）

  const connectorRecord = kb.connectors.find((c) => c.connector.id === spec.connectorId);
  if (!connectorRecord) throw new Error(`知识库中不存在连接件 ${spec.connectorId}`);
  const conn = connectorRecord.connector;

  // 兼容性是原子约束：不兼容组合 = 不可装配方案，error 级阻断导出（9.2.1）
  const incompatible = !conn.compatible.series.includes(sec.id)
    || !conn.compatible.slotWidths.includes(sec.slot.width);
  if (conn.loadRole === 'positioning-aesthetic') {
    warnings.push(`${conn.name} 仅限定位/外观用途，禁止单独主承重（行家规则 val-006）`);
  }

  const { width: W, depth: D, height: H } = spec;
  // 内部结构 y 基准：底框梁顶 = bh（底对齐），顶框梁底 = H − bh（顶对齐）；方形梁时退化为 s/H−s
  const innerBottomY = bh;
  const innerClearH = H - 2 * bh;
  if (![W, D, H, spec.loadKg].every(Number.isFinite)) {
    throw new Error('尺寸与载荷必须是有限数值');
  }
  if (!Number.isFinite(spec.shelfCount)
    || (spec.workbenchDeskTopHeightMm != null && !Number.isFinite(spec.workbenchDeskTopHeightMm))
    || (spec.workbenchUpperShelfDepthRatio != null && !Number.isFinite(spec.workbenchUpperShelfDepthRatio))) {
    throw new Error('层数与工作台人体工学参数必须是有限数值');
  }
  if (W <= 0 || D <= 0 || H <= 0) {
    throw new Error('宽、深、高必须大于 0');
  }
  if (spec.scene === 'workbench' && D < 500) {
    throw new Error('电脑桌/工作桌深度至少需要 500mm（显示器桌推荐 600~700）');
  }
  const isPureDesk = spec.scene === 'workbench' && H <= 800;
  if (spec.scene === 'workbench' && !isPureDesk && H < 1100) {
    throw new Error('电脑桌总高 801~1099mm 既不符合纯桌面，也不足以容纳上架');
  }
  if (isShaft && spec.scene === 'workbench') {
    throw new Error('光轴体系刚度不足（EI≈2020铝型材的9%），不适用于电脑桌/工作台，请改用铝型材截面');
  }
  // 总高 = 最长光轴 + 13cm（案例原文）：柱不落地，柱底钢丝绳接线器+万向轮堆叠
  const shaftStack = isShaft && spec.mobility === 'caster' ? 130 : 0;
  if (isShaft && H <= shaftStack + 100) throw new Error(`总高 ${H}mm 不足：脚轮堆叠已占 ${shaftStack}mm`);
  const beamX = isShaft ? W : W - 2 * s + 2 * conn.lengthOffset;
  const beamZ = isShaft ? D : D - 2 * s + 2 * conn.lengthOffset;
  if (beamX <= 0 || beamZ <= 0) throw new Error('总尺寸过小，扣除立柱截面后梁长为负');

  const members: Member[] = [];
  const joints: Joint[] = [];
  const panels: PanelItem[] = [];
  const mounts: MountItem[] = [];
  const accessories: AccessoryItem[] = [];
  const PANEL_SPEC = kb.panels;   // knowledge/panels.yaml：厚度/面密度/单价/固定方式/孔径
  let n = 0;
  let jn = 0;
  let pn = 0;
  let mtn = 0;
  const add = (m: Omit<Member, 'id'>) => members.push({ id: `m-${++n}`, ...m });
  const addJoint = (j: Omit<Joint, 'id' | 'connectorId'>) =>
    joints.push({ id: `j-${++jn}`, connectorId: conn.id, ...j });

  // 梁层：底框 + 顶框 + 隔板层（工作台场景优先保证主桌面绝对高度）
  const clampRatio = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
  const shelfLevels: number[] = (() => {
    const count = Math.floor(spec.scene === 'workbench' ? Math.max(1, spec.shelfCount) : Math.max(0, spec.shelfCount));
    if (count <= 0) return [];
    if (isShaft) {
      // 层基准在 [底层轨, 顶层轨] 间均分（柱从 shaftStack 起）
      const lo = shaftStack + s / 2;
      const hi = H - 3 * s / 2;
      return Array.from({ length: count }, (_, i) => lo + ((hi - lo) * (i + 1)) / (count + 1));
    }
    if (spec.scene !== 'workbench') {
      return Array.from({ length: count }, (_, i) => (H * (i + 1)) / (count + 1));
    }
    const panelKey = isPureDesk && spec.topPanel !== 'none'
      ? spec.topPanel
      : (spec.shelfPanel !== 'none' ? spec.shelfPanel : 'wood');
    const panelT = PANEL_SPEC[panelKey].thickness;
    const deskTop = isPureDesk ? H : Math.min(800, Math.max(680, spec.workbenchDeskTopHeightMm ?? 740));
    const deskLevel = Math.min(
      isPureDesk ? H - s / 2 : H - s - 90,
      Math.max(s + 60, isPureDesk ? H - s / 2 : deskTop - (s / 2 + panelT)),
    );
    if (isPureDesk) return [deskLevel];
    if (count === 1) return [deskLevel];
    const upperCount = count - 1;
    const upperStart = deskLevel + 240;
    const upperEnd = H - s - 90;
    if (upperCount > 0 && upperEnd - deskLevel < upperCount * 170) {
      throw new Error(`总高 ${H}mm 无法容纳 ${count} 层桌面/搁板（层间净距至少 170mm）`);
    }
    const uppers = Array.from({ length: upperCount }, (_, i) => {
      const t = (i + 1) / (upperCount + 1);
      return upperStart + (upperEnd - upperStart) * t;
    }).map((y) => Math.min(H - s - 70, Math.max(deskLevel + 170, y)));
    return [deskLevel, ...uppers];
  })();
  const levels: number[] = [s / 2, H - s / 2, ...shelfLevels];

  const postAt = new Map<string, string>();   // "x,z" -> memberId
  const groundPostIds = new Set<string>();
  const addPost = (x: number, z: number, yStart: number, yEnd: number) => {
    if (!Number.isFinite(yStart) || !Number.isFinite(yEnd) || yEnd <= yStart) {
      throw new Error(`立柱高度无效：${yStart}~${yEnd}mm`);
    }
    add({ role: 'post', sectionId: sec.id, length: yEnd - yStart, position: [x, (yStart + yEnd) / 2, z], axis: 'y' });
    const postId = `m-${n}`;
    postAt.set(`${x},${z}`, postId);
    if (yStart === 0) groundPostIds.add(postId);
  };
  const xLeft = -W / 2 + s / 2;
  const xRight = W / 2 - s / 2;
  const zBack = -D / 2 + s / 2;
  const zFront = D / 2 - s / 2;
  const upperDepthRatio = clampRatio(spec.workbenchUpperShelfDepthRatio ?? 0.55, 0.35, 0.95);
  const upperOuterDepth = Math.min(D, Math.max(180, Math.round(D * upperDepthRatio)));
  const zUpperFront = -D / 2 + upperOuterDepth - s / 2;

  if (spec.scene === 'workbench' && isPureDesk) {
    // 案例实证拓扑（随构/21 极简桌）：腿全高=桌面顶，板凹嵌顶框内
    addPost(xLeft, zBack, 0, H);
    addPost(xRight, zBack, 0, H);
    addPost(xLeft, zFront, 0, H);
    addPost(xRight, zFront, 0, H);
  } else if (spec.scene === 'workbench') {
    const deskY = shelfLevels[0];
    addPost(xLeft, zBack, 0, H);
    addPost(xRight, zBack, 0, H);
    addPost(xLeft, zFront, 0, deskY + s / 2);
    addPost(xRight, zFront, 0, deskY + s / 2);
    addPost(xLeft, zUpperFront, deskY + s / 2, H);
    addPost(xRight, zUpperFront, deskY + s / 2, H);
  } else {
    for (const [x, z] of [[xLeft, zBack], [xRight, zBack], [xLeft, zFront], [xRight, zFront]]) {
      addPost(x, z, isShaft ? shaftStack : 0, H);
    }
  }

  const drawerBoxes: { y: number; pitch: number; colWidth?: number; xCenter?: number }[] = [];  // 抽屉盒位置（分区塔/普通抽屉塔共用）

  // 多列分区归一：centerColumn（两列特例）→ partitions；N 列 = N−1 根中柱
  const partitions = spec.partitions
    ?? (spec.centerColumn ? {
      ratios: [spec.centerColumn.offsetRatio, 1 - spec.centerColumn.offsetRatio],
      cols: [spec.centerColumn.left ?? null, spec.centerColumn.right ?? null],
    } : null);
  if (partitions) {
    if (partitions.ratios.length !== partitions.cols.length || partitions.ratios.length < 2) {
      throw new Error('分区配置非法：ratios 与 cols 长度必须一致且至少 2 列');
    }
    const sum = partitions.ratios.reduce((a, b) => a + b, 0);
    if (Math.abs(sum - 1) > 0.01) throw new Error(`分区宽度占比和应为 1，实际 ${sum.toFixed(2)}`);
  }

  // 光轴体系能力边界：分区/抽屉需要 T 槽固定中柱与轨道，圆棒无法实现 → 阻断；软能力诚实降级
  if (isShaft) {
    if (partitions || Math.floor(spec.drawerCount ?? 0) > 0) {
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

  // 中柱分区（工具柜/异构柜）：在框架内部加立柱，将内腔分列
  // 变高立柱（锚点①实证 810外/775中）：顶梁通长架中柱顶，中柱高 = H − 顶板厚 − 梁高
  const centerTopPanelT = partitions && spec.topPanel !== 'none' && spec.topPanelMode === 'recessed'
    ? PANEL_SPEC[spec.topPanel].thickness : 0;
  const centerTopBeamY = H - centerTopPanelT - s / 2;
  const xCenters: number[] = [];
  if (partitions) {
    const innerW = W - 2 * s;
    let acc = 0;
    const centerPostTop = centerTopBeamY - s / 2 - 2 * beamDrop;   // 中柱顶 = 顶梁底
    for (let i = 0; i < partitions.ratios.length - 1; i++) {
      acc += partitions.ratios[i];
      const xc = -W / 2 + s + innerW * acc;
      xCenters.push(xc);
      // 中柱夹在顶底梁之间（骑底梁顶）：顶底梁均通长，件数/接头最少、下料最省
      addPost(xc, zBack, bh, centerPostTop);
      addPost(xc, zFront, bh, centerPostTop);
    }
  }

  const addRectLayer = (y: number, outerDepth: number, centerZ = 0, opts?: { split?: boolean }) => {
    const ySide: 1 | -1 = y <= s ? 1 : -1;   // 底框角码朝上，其余朝下
    // 矩形梁对齐：底框底对齐（梁底=0），其余层顶对齐（梁顶/板位不变）；方形梁 beamDrop=0 无影响
    const yB = y + (ySide === 1 ? beamDrop : -beamDrop);
    const layerBeamZ = outerDepth - 2 * s + 2 * conn.lengthOffset;
    const layerBack = centerZ - outerDepth / 2 + s / 2;
    const layerFront = centerZ + outerDepth / 2 - s / 2;
    // 断梁仅限中间层（中柱穿过其平面）；底层/顶层通长（中柱夹在顶底梁之间，接头最少）
    const split = (opts?.split ?? (ySide !== 1)) && xCenters.length > 0;
    for (const z of [layerBack, layerFront]) {
      if (split) {
        // 中柱：横梁在每根中柱处断开为 N 段，段两端各连接相邻立柱
        const cuts = [xLeft, ...xCenters, xRight];
        for (let i = 0; i < cuts.length - 1; i++) {
          const segLen = cuts[i + 1] - cuts[i] - s + 2 * conn.lengthOffset;
          const segCenter = (cuts[i] + cuts[i + 1]) / 2;
          add({ role: 'beam-x', sectionId: beamSec.id, length: segLen, position: [segCenter, yB, z], axis: 'x' });
          const beamId = `m-${n}`;
          // 左端（outward=-1）与右端（outward=1）：角柱缝在框缘、中柱缝在柱面
          const ends: [number, 1 | -1, number][] = [
            [cuts[i], -1, i === 0 ? -(W / 2 - s) : cuts[i] + s / 2],
            [cuts[i + 1], 1, i === cuts.length - 2 ? (W / 2 - s) : cuts[i + 1] - s / 2],
          ];
          for (const [px, outward, jointX] of ends) {
            const postId = postAt.get(`${px},${z}`)!;
            addJoint({ position: [jointX, yB, z], beamAxis: 'x', outward, ySide,
              beamMemberId: beamId, postMemberId: postId });
          }
        }
      } else {
        add({ role: 'beam-x', sectionId: beamSec.id, length: beamX, position: [0, yB, z], axis: 'x' });
        const beamId = `m-${n}`;
        for (const outward of [1, -1] as const) {
          const postId = postAt.get(`${outward * (W / 2 - s / 2)},${z}`)!;
          addJoint({ position: [outward * (W / 2 - s), yB, z], beamAxis: 'x', outward, ySide,
            beamMemberId: beamId, postMemberId: postId });
        }
      }
    }
    for (const x of [xLeft, xRight]) {
      add({ role: 'beam-z', sectionId: beamSec.id, length: layerBeamZ, position: [x, yB, centerZ], axis: 'z' });
      const beamId = `m-${n}`;
      for (const outward of [1, -1] as const) {
        const z = outward === -1 ? layerBack : layerFront;
        const postId = postAt.get(`${x},${z}`)!;
        addJoint({ position: [x, yB, centerZ + outward * (outerDepth / 2 - s)], beamAxis: 'z', outward, ySide,
          beamMemberId: beamId, postMemberId: postId });
      }
    }
  };

  // 光轴层（错层搭接，案例实证）：X轴横轨贴柱内侧切向（偏一个杆径），Z轴横轨高一个杆径错层避角部相撞；每个轨×柱交叩点 = 1 十字夹
  const addShaftLayer = (y: number) => {
    for (const zPost of [zBack, zFront]) {
      const zRail = zPost - Math.sign(zPost) * s;
      add({ role: 'beam-x', sectionId: sec.id, length: W, position: [0, y, zRail], axis: 'x' });
      const beamId = `m-${n}`;
      for (const outward of [1, -1] as const) {
        const px = outward * (W / 2 - s / 2);
        addJoint({ position: [px, y, (zPost + zRail) / 2], beamAxis: 'x', outward, ySide: 1,
          beamMemberId: beamId, postMemberId: postAt.get(`${px},${zPost}`)! });
      }
    }
    for (const xPost of [xLeft, xRight]) {
      const xRail = xPost - Math.sign(xPost) * s;
      add({ role: 'beam-z', sectionId: sec.id, length: D, position: [xRail, y + s, 0], axis: 'z' });
      const beamId = `m-${n}`;
      for (const outward of [1, -1] as const) {
        const pz = outward * (D / 2 - s / 2);
        addJoint({ position: [(xPost + xRail) / 2, y + s, pz], beamAxis: 'z', outward, ySide: 1,
          beamMemberId: beamId, postMemberId: postAt.get(`${xPost},${pz}`)! });
      }
    }
  };

  if (spec.scene === 'workbench' && isPureDesk) {
    addRectLayer(H - s / 2, D);
    // 桌下底撑（2026-08-21 人体工学裁决）：后长撑 + 左右侧短撑，正面完全开放——
    // 前底撑会挡椅子五爪推入（实物案例双长撑是站立吧台用法，坐姿桌不适用）
    const footY = Math.min(120, H / 4);
    add({ role: 'beam-x', sectionId: sec.id, length: beamX, position: [0, footY, zBack], axis: 'x' });
    const rearId = `m-${n}`;
    for (const outward of [1, -1] as const) {
      addJoint({ position: [outward * (W / 2 - s), footY, zBack], beamAxis: 'x', outward, ySide: 1,
        beamMemberId: rearId, postMemberId: postAt.get(`${outward * (W / 2 - s / 2)},${zBack}`)! });
    }
    for (const x of [xLeft, xRight]) {
      add({ role: 'beam-z', sectionId: sec.id, length: beamZ, position: [x, footY, 0], axis: 'z' });
      const sideId = `m-${n}`;
      for (const outward of [1, -1] as const) {
        const z = outward === -1 ? zBack : zFront;
        addJoint({ position: [x, footY, outward * (D / 2 - s)], beamAxis: 'z', outward, ySide: 1,
          beamMemberId: sideId, postMemberId: postAt.get(`${x},${z}`)! });
      }
    }
    // 跨度>1200 顶框加中横梁（案例：1302 跨中点加撑防桌板下挠）
    if (W > 1200) {
      add({ role: 'beam-z', sectionId: sec.id, length: D - 2 * s, position: [0, H - s / 2, 0], axis: 'z' });
      mounts.push({
        id: `mt-${++mtn}`, targetType: 'member', targetId: `m-${n}`,
        method: 't-nut-screw', note: '顶框中横梁：角码两端固定于长梁内侧（跨度>1200 防桌板下挠）',
        fasteners: [{ sku: 'corner-bracket-30-body', qty: 2 }, { sku: 't-nut-m6', qty: 4 }, { sku: 'bolt-m6-l16', qty: 4 }],
        points: [[0, H - s / 2, -D / 2 + s], [0, H - s / 2, D / 2 - s]],
      });
    }
  } else if (spec.scene === 'workbench') {
    // 桌下正面完全开放：底部仅保留后横撑，不做前梁和两侧落地围框。
    add({ role: 'beam-x', sectionId: sec.id, length: beamX, position: [0, s / 2, zBack], axis: 'x' });
    const bottomRearId = `m-${n}`;
    for (const outward of [1, -1] as const) {
      addJoint({ position: [outward * (W / 2 - s), s / 2, zBack], beamAxis: 'x', outward, ySide: 1,
        beamMemberId: bottomRearId, postMemberId: postAt.get(`${outward * (W / 2 - s / 2)},${zBack}`)! });
    }
    addRectLayer(shelfLevels[0], D);
    const upperCenterZ = -D / 2 + upperOuterDepth / 2;
    for (const y of shelfLevels.slice(1)) addRectLayer(y, upperOuterDepth, upperCenterZ);
    addRectLayer(H - s / 2, upperOuterDepth, upperCenterZ);
  } else if (isShaft) {
    // 光轴小推车：底层轨贴柱底 + 隔层 + 顶层轨齐柱顶（Z轨顶=柱顶）
    for (const ly of [shaftStack + s / 2, ...shelfLevels, H - 3 * s / 2]) addShaftLayer(ly);
  } else {
    const topY = H - s / 2;
    for (const y of levels) {
      if (partitions && y === topY) {
        // 顶层：通长梁架中柱顶上（不断开），有凹陷顶板时梁下沉板厚
        addRectLayer(centerTopBeamY, D, 0, { split: false });
      } else {
        addRectLayer(y, D);
      }
    }
  }

  // 抽屉塔（随构/21 三抽屉柜实证）：顶底框 + 每层双深向轨道梁 + 抽屉盒
  const drawerCount = Math.floor(spec.drawerCount ?? 0);
  if (spec.drawerCount != null && !Number.isFinite(spec.drawerCount)) {
    throw new Error('抽屉层数必须是有限数值');
  }

  if (drawerCount > 0 && spec.scene !== 'workbench' && !partitions) {
    const pitch = innerClearH / drawerCount;
    if (pitch < 120) {
      throw new Error(`总高 ${H}mm 装不下 ${drawerCount} 层抽屉（节距 ${Math.round(pitch)} < 120mm；案例档位 160~230）`);
    }
    for (let i = 0; i < drawerCount; i++) {
      const y = innerBottomY + i * pitch + 20;   // 轨道梁在每层底部上方（案例：角码固定于柱）
      for (const x of [xLeft, xRight]) {   // 与立柱共面，梁端对接前后柱（真实案例构造）
        add({ role: 'beam-z', sectionId: sec.id, length: beamZ, position: [x, y, 0], axis: 'z' });
        mounts.push({
          id: `mt-${++mtn}`, targetType: 'member', targetId: `m-${n}`,
          method: 't-nut-screw', note: `抽屉轨道梁：角码两端固定于前后柱（案例实证 角码×2/梁）`,
          fasteners: [{ sku: 'corner-bracket-30-body', qty: 2 }, { sku: 't-nut-m6', qty: 4 }, { sku: 'bolt-m6-l16', qty: 4 }],
          points: [[x, y, zBack], [x, y, zFront]],
        });
      }
      drawerBoxes.push({ y, pitch, colWidth: W - 2 * s, xCenter: 0 });
    }
  }

  // 板材构件（9.2.3 修复：真实搭接几何 + Mount 固定关系，不再悬空）
  // 板材固定档位分派（安装工艺谱系：随构/21）：方式→紧固件 BOM
  const supportSku = s >= 30 ? 'shelf-support-30' : 'shelf-support-20';
  const mountFasteners = (mount: string): { sku: string; qty: number }[] => {
    switch (mount) {
      case 'gasket-clamp': return [{ sku: 'epdm-gasket-pad', qty: 4 }, { sku: 'clamp-strip-200', qty: 4 }];
      case 'shelf-support': return [{ sku: supportSku, qty: 4 }, { sku: 'selftap-m4-10', qty: 8 }];
      case 'corner-flat': return [{ sku: 'flat-corner-plate', qty: 4 }, { sku: 'screw-m4-10-pan', qty: 8 }, { sku: 't-nut-m4', qty: 8 }];
      default: return [{ sku: 't-nut-m6', qty: 4 }, { sku: 'bolt-m6-l16', qty: 4 }];
    }
  };
  const addPanel = (
    material: PanelMaterial,
    beamTopY: number,
    isTop: boolean,
    opts?: { depthRatio?: number; align?: 'center' | 'back' | 'front' },
  ) => {
    if (material === 'none') return;
    const ps = PANEL_SPEC[material];
    // 顶面板：overlay=覆盖整框（W×D 齐平框外缘）；recessed=凹陷嵌框内（W−2s×D−2s 坐落在框梁上）；隔板：四边各搭 15mm 在梁上表面
    const overlap = 15;
    const recessed = isTop && spec.topPanelMode === 'recessed';
    // 搭接次序（家具封边工艺）：顶板盖住侧板/背板顶端面，接缝藏顶板底面
    const coverT = (m: PanelMaterial) => (m !== 'none' ? PANEL_SPEC[m].thickness : 0);
    const capSides = isTop && !recessed && spec.scene !== 'workbench';
    const capL = capSides ? coverT(spec.leftPanel) : 0;
    const capR = capSides ? coverT(spec.rightPanel) : 0;
    const capB = capSides ? coverT(spec.backPanel) : 0;
    const ratio = clampRatio(opts?.depthRatio ?? 1, 0.35, 1);
    const fullPd = isTop && !recessed ? D : D - 2 * s + 2 * overlap;
    const pw = isTop && !recessed ? W + capL + capR : (recessed ? W - 2 * s : W - 2 * s + 2 * overlap);
    const pd = recessed ? D - 2 * s
      : isTop && spec.scene !== 'workbench' ? D + capB
      : Math.min(fullPd, Math.max(Math.round(fullPd * ratio), Math.round(overlap + 120)));
    const xShift = (capR - capL) / 2;
    const zShift = (() => {
      if (capB) return -capB / 2;
      const free = Math.max(0, fullPd - pd);
      if (opts?.align === 'back') return -free / 2;
      if (opts?.align === 'front') return free / 2;
      return 0;
    })();
    if (pw <= 0 || pd <= 0) return;
    const panelId = `pn-${++pn}`;
    // 固定孔（板局部坐标）：顶板孔心落梁中心线距边 s/2；隔板落搭接区中心距边 overlap/2
    const inset = isTop ? s / 2 : overlap / 2;
    const holes = ps.mount === 't-nut-screw' || ps.mount === 'corner-flat'
      ? [[inset, inset], [pw - inset, inset], [inset, pd - inset], [pw - inset, pd - inset]]
        .map(([x, y]) => ({ x, y, diameter: ps.holeDiameter }))
      : [];
    panels.push({
      id: panelId, material,
      size: [pw, pd, ps.thickness],
      boxSize: [pw, ps.thickness, pd],
      position: [xShift, beamTopY + ps.thickness / 2, zShift],   // 底面落在梁上表面
      mode: recessed ? 'top-recessed' : isTop ? 'top-overlay' : 'shelf-overlap',
      mountNote: (recessed ? '顶部置物板(凹陷嵌框内)：' : isTop ? '顶部置物板：' : '隔板(搭梁式)：') + ps.mountNote
        + (capL + capR + capB > 0 ? '；盖住侧/背板顶端面，接缝封边条或密封胶处理' : '')
        + (pd < fullPd ? `；浅搁板深度 ${Math.round((pd / fullPd) * 100)}%` : ''),
      holes,
    });
    // 固定点：四角内缩，落在梁中心线上方
    const px = pw / 2 - inset;
    const pz = pd / 2 - inset;
    const points: [number, number, number][] = [
      [-px, beamTopY, zShift - pz], [px, beamTopY, zShift - pz],
      [-px, beamTopY, zShift + pz], [px, beamTopY, zShift + pz],
    ];
    mounts.push({
      id: `mt-${++mtn}`, targetType: 'panel', targetId: panelId,
      method: ps.mount,
      note: ps.mountNote,
      fasteners: mountFasteners(ps.mount),
      points,
    });
  };

  // 辅助函数：中柱分区的单列结构（抽屉/搁板/柜门）
  const addCenterColStructure = (colXLeft: number, colXRight: number, colWidth: number, col: CenterColumnType) => {
    if (colWidth <= 0) return;
    // 列内横梁与立柱共面（同层框梁语义）：梁端面对接前后柱内侧，角码连接，齐平美观
    const leftInnerX = colXLeft;
    const rightInnerX = colXRight;
    // 列中心 = 两立柱中心的中点（colWidth 是柱间净宽=中心距−s，不能直接 colXLeft+colWidth/2，否则偏 s/2）
    const colCenterX = (colXLeft + colXRight) / 2;
    // 列内隔板：按列宽自建（cabinet/shelf 共用），绝不用全宽 addPanel 避免横穿中柱
    const addColShelfPanel = (y: number) => {
      if (spec.shelfPanel === 'none') return;
      const ps = PANEL_SPEC[spec.shelfPanel];
      const pw = colWidth + 30;        // 每边搭深向梁 15mm（梁与柱共面，梁内缘=柱内面）
      const pd = D - 10;               // 深度通至背板/前缘（各留5）：层间完全隔离
      const notchW = 20, notchD = s + 5;   // 四角切口包柱（宽=搭梁15+缝5，深=柱侵入段）
      const panelId = `pn-${++pn}`;
      panels.push({ id: panelId, material: spec.shelfPanel, size: [pw, pd, ps.thickness], boxSize: [pw, ps.thickness, pd],
        position: [colCenterX, y + ps.thickness / 2, 0], mode: 'shelf-overlap',
        mountNote: `隔板(${ps.name})：搭左右深向梁各 15mm，深度齐背板（层间全隔离）；四角切口 ${notchW}×${notchD}mm 包柱`, holes: [] });
      const inset = 7.5;
      const px = pw / 2 - inset;
      const pz = pd / 2 - inset;
      mounts.push({ id: `mt-${++mtn}`, targetType: 'panel', targetId: panelId, method: ps.mount, note: ps.mountNote,
        fasteners: mountFasteners(ps.mount),
        points: [[colCenterX - px, y, -pz], [colCenterX + px, y, -pz], [colCenterX - px, y, pz], [colCenterX + px, y, pz]] });
    };
    if (col.type === 'drawer') {
      const pitch = innerClearH / col.count;
      if (pitch < 120) {
        throw new Error(`中柱列总高 ${H}mm 装不下 ${col.count} 层抽屉（节距 ${Math.round(pitch)} < 120mm；案例档位 160~230）`);
      }
      for (let d = 0; d < col.count; d++) {
        const y = innerBottomY + d * pitch + 20;
        for (const x of [leftInnerX, rightInnerX]) {
          add({ role: 'beam-z', sectionId: sec.id, length: D - 2 * s + 2 * conn.lengthOffset, position: [x, y, 0], axis: 'z' });
          const beamId = `m-${n}`;
          for (const outward of [1, -1] as const) {
            const z = outward === -1 ? zBack : zFront;
            const postId = postAt.get(`${x},${z}`)!;
            addJoint({ position: [x, y, z], beamAxis: 'z', outward, ySide: -1, beamMemberId: beamId, postMemberId: postId });
          }
        }
        drawerBoxes.push({ y, pitch, colWidth, xCenter: colCenterX });
      }
    } else if (col.type === 'cabinet') {
      const shelfPitch = innerClearH / (col.count + 1);
      for (let sh = 0; sh < col.count; sh++) {
        const y = innerBottomY + (sh + 1) * shelfPitch;
        for (const x of [leftInnerX, rightInnerX]) {
          add({ role: 'beam-z', sectionId: sec.id, length: D - 2 * s + 2 * conn.lengthOffset, position: [x, y, 0], axis: 'z' });
          const beamId = `m-${n}`;
          for (const outward of [1, -1] as const) {
            const z = outward === -1 ? zBack : zFront;
            const postId = postAt.get(`${x},${z}`)!;
            addJoint({ position: [x, y, z], beamAxis: 'z', outward, ySide: -1, beamMemberId: beamId, postMemberId: postId });
          }
        }
        addColShelfPanel(y);
      }
      const dw = colWidth + s - 3;         // 门宽 = 立柱中心距 − 3mm 缝（缝落柱中线，与邻列抽屉前脸共面对接）
      const dh = H - 2 * s;                // 门高 = 立柱间净高
      if (dw > 50 && dh > 50) {
        // 门材质：只跟全局门板选择（左栏"门"），否则木板——不耦合隔板材质
        const doorMaterial = (spec.doorPanel && spec.doorPanel !== 'none') ? spec.doorPanel : 'wood';
        const ps = PANEL_SPEC[doorMaterial];
        const panelId = `pn-${++pn}`;
        const hingeLeftHole = (col.hinge ?? spec.doorHinge ?? 'left') === 'left';
        panels.push({ id: panelId, material: doorMaterial, size: [dw, dh, ps.thickness], boxSize: [dw, dh, ps.thickness],
          position: [colCenterX, H / 2, D / 2 + ps.thickness / 2], mode: 'door-front',
          mountNote: `柜门(${(col.hinge ?? 'left') === 'left' ? '左铰右开' : '右铰左开'})：合页×2 + 把手 + 磁吸`,
          holes: [{ x: hingeLeftHole ? dw - 40 : 40, y: dh / 2 - 48, diameter: 5 }, { x: hingeLeftHole ? dw - 40 : 40, y: dh / 2 + 48, diameter: 5 }] });
        const hingeLeft = (col.hinge ?? spec.doorHinge ?? 'left') === 'left';
        const hingeX = hingeLeft ? colXLeft + s / 2 : colXRight - s / 2;   // 铰链侧立柱
        const catchX = hingeLeft ? colXRight - s / 2 : colXLeft + s / 2;   // 磁吸在开启侧立柱
        const handleX = colCenterX + (hingeLeft ? 1 : -1) * (dw / 2 - 40); // 把手在开启侧门缘
        mounts.push({ id: `mt-${++mtn}`, targetType: 'panel', targetId: panelId, method: 'hinge',
          note: `柜门合页×2 入${hingeLeft ? '左' : '右'}柱槽 + 磁吸扣${hingeLeft ? '右' : '左'}柱中部 + 把手孔距96`,
          fasteners: [{ sku: 'hinge-slot-30', qty: 2 }, { sku: 't-nut-m6', qty: 4 }, { sku: 'bolt-m6-l12', qty: 4 }, { sku: 'magnetic-catch', qty: 1 }, { sku: 'handle-96', qty: 1 }],
          points: [[hingeX, s + dh / 5, D / 2], [hingeX, s + dh * 4 / 5, D / 2], [catchX, H / 2, D / 2]] });
        // 硬件实体（sku 空串：计价已走上方 mount fasteners，避免重计）
        for (const [hi, hy] of [[1, s + dh / 5], [2, s + dh * 4 / 5]] as const) {
          accessories.push({ id: `${panelId}-hg${hi}`, kind: 'hinge', sku: '', weightKg: 0.06, hostId: panelId,
            position: [hingeX, hy, D / 2 + 2], boxSize: [40, 55, 10] });
        }
        accessories.push({ id: `${panelId}-hd`, kind: 'handle', sku: '', weightKg: 0.12, hostId: panelId,
          position: [handleX, H / 2, D / 2 + ps.thickness], lengthMm: 96, boxSize: [14, 136, 14] });
        accessories.push({ id: `${panelId}-mc`, kind: 'magnetic-catch', sku: '', weightKg: 0.03, hostId: panelId,
          position: [catchX, H / 2, D / 2 - 7], boxSize: [30, 16, 14] });
      }
    } else {
      const shelfPitch = innerClearH / (col.count + 1);
      for (let sh = 0; sh < col.count; sh++) {
        const y = innerBottomY + (sh + 1) * shelfPitch;
        for (const x of [leftInnerX, rightInnerX]) {
          add({ role: 'beam-z', sectionId: sec.id, length: D - 2 * s + 2 * conn.lengthOffset, position: [x, y, 0], axis: 'z' });
          const beamId = `m-${n}`;
          for (const outward of [1, -1] as const) {
            const z = outward === -1 ? zBack : zFront;
            const postId = postAt.get(`${x},${z}`)!;
            addJoint({ position: [x, y, z], beamAxis: 'z', outward, ySide: -1, beamMemberId: beamId, postMemberId: postId });
          }
        }
        // 隔板面板：居中于所在列（colCenterX），而非框架中心
        addColShelfPanel(y);
      }
    }
  };

  // 中柱分区：左右两列独立结构（可为空=开放空间）
  // 多列分区：各列独立结构（可为空=开放空间），列边界 = [角柱, 中柱..., 角柱]
  if (partitions) {
    const cuts = [xLeft, ...xCenters, xRight];
    for (let i = 0; i < partitions.cols.length; i++) {
      const col = partitions.cols[i];
      if (!col) continue;
      const colW = cuts[i + 1] - cuts[i] - s;
      addCenterColStructure(cuts[i], cuts[i + 1], colW, col);
    }
    // 竖隔断板：相邻列含柜门必须封隔；搁板列与抽屉列相邻也需挡板（防物品掉入抽屉列）
    for (let i = 0; i < xCenters.length; i++) {
      const a = partitions.cols[i]?.type;
      const b = partitions.cols[i + 1]?.type;
      const needDivider = a === 'cabinet' || b === 'cabinet'
        || (a === 'shelf' && b === 'drawer') || (a === 'drawer' && b === 'shelf');
      if (!needDivider) continue;
      const dm = 'wood' as const;
      const ps = PANEL_SPEC[dm];
      const dh2 = H - 2 * bh;
      const dd = D - 2 * s;
      const panelId = `pn-${++pn}`;
      panels.push({ id: panelId, material: dm, size: [dd, dh2, ps.thickness], boxSize: [ps.thickness, dh2, dd],
        position: [xCenters[i], bh + dh2 / 2, 0], mode: 'divider-vertical',
        mountNote: '竖隔断板：嵌前后中柱内侧槽（柜门列封隔）', holes: [] });
      mounts.push({ id: `mt-${++mtn}`, targetType: 'panel', targetId: panelId, method: 't-nut-screw',
        note: '竖隔断板四角固定于前后中柱槽（T型螺母+平直角件）',
        fasteners: [{ sku: 'flat-corner-plate', qty: 4 }, { sku: 'screw-m4-10-pan', qty: 8 }, { sku: 't-nut-m4', qty: 8 }],
        points: [[xCenters[i], bh + 30, -dd / 2 + 20], [xCenters[i], bh + 30, dd / 2 - 20], [xCenters[i], bh + dh2 - 30, -dd / 2 + 20], [xCenters[i], bh + dh2 - 30, dd / 2 - 20]] });
    }
  }

  // 光轴体系板材：搁在双轨上（重力定位+防滑垫，零打孔，案例：藤编篮搁轨）
  const addShaftPanel = (material: PanelMaterial, layerY: number, label: string) => {
    if (material === 'none') return;
    const ps = PANEL_SPEC[material];
    const pw = W - 2 * s - 4;   // 避开角柱
    const pd = D - 2 * s - 4;
    if (pw <= 0 || pd <= 0) return;
    const topY = layerY + 3 * s / 2;   // Z轨上表面
    const panelId = `pn-${++pn}`;
    panels.push({ id: panelId, material, size: [pw, pd, ps.thickness], boxSize: [pw, ps.thickness, pd],
      position: [0, topY + ps.thickness / 2, 0], mode: 'shelf-overlap',
      mountNote: `${label}(搁轨式)：搁在双横轨上，重力定位+防滑硬胶垫（光轴体系零打孔）`, holes: [] });
    mounts.push({ id: `mt-${++mtn}`, targetType: 'panel', targetId: panelId, method: 'shelf-support',
      note: '搁在双横轨上（重力+防滑垫，免固定件）', fasteners: [],
      points: [[-pw / 2, topY, -pd / 2], [pw / 2, topY, -pd / 2], [-pw / 2, topY, pd / 2], [pw / 2, topY, pd / 2]] });
  };
  if (isShaft) {
    addShaftPanel(spec.bottomPanel, shaftStack + s / 2, '底层板');
    for (const ly of shelfLevels) addShaftPanel(spec.shelfPanel, ly, '隔板');
    addShaftPanel(spec.topPanel, H - 3 * s / 2, '顶层板');
  }

  if (!isPureDesk && !isShaft) addPanel(spec.topPanel, H - centerTopPanelT, true, spec.scene === 'workbench'
    ? { depthRatio: upperDepthRatio, align: 'back' }
    : undefined);
  if (!isShaft) addPanel(spec.bottomPanel, s + 2 * beamDrop, false);   // 底框梁上表面（底对齐矩形梁 = 梁高，方形 = s）
  if (isPureDesk) {
    // 纯桌桌面凹嵌顶框内（案例：板顶=腿顶，平面直角连接件固定）
    const material = spec.topPanel !== 'none' ? spec.topPanel : (spec.shelfPanel !== 'none' ? spec.shelfPanel : 'wood');
    const ps = PANEL_SPEC[material];
    const gap = 1;
    const pw = W - 2 * s - 2 * gap;
    const pd = D - 2 * s - 2 * gap;
    const panelId = `pn-${++pn}`;
    panels.push({
      id: panelId, material,
      size: [pw, pd, ps.thickness],
      boxSize: [pw, ps.thickness, pd],
      position: [0, H - ps.thickness / 2, 0],
      mode: 'top-inset',
      mountNote: `桌面板(凹嵌顶框内)：板顶与型材齐平；平面直角连接件下方固定`,
      holes: [],
    });
    mounts.push({
      id: `mt-${++mtn}`, targetType: 'panel', targetId: panelId,
      method: 'corner-flat',
      note: '平面直角连接件×4 下方托板并锁入梁槽（案例实证固定方式）',
      fasteners: [{ sku: 'flat-corner-plate', qty: 4 }, { sku: 'screw-m4-10-pan', qty: 8 }, { sku: 't-nut-m4', qty: 8 }],
      points: [
        [-W / 2 + s, H - ps.thickness, -D / 2 + s], [W / 2 - s, H - ps.thickness, -D / 2 + s],
        [-W / 2 + s, H - ps.thickness, D / 2 - s], [W / 2 - s, H - ps.thickness, D / 2 - s],
      ],
    });
  } else if (!isShaft) {
    for (let i = 0; i < shelfLevels.length; i++) {
      const depthRatio = spec.scene === 'workbench' && i > 0 ? upperDepthRatio : 1;
      addPanel(spec.shelfPanel, shelfLevels[i] + s / 2, false, {
        depthRatio,
        align: spec.scene === 'workbench' ? 'back' : 'center',
      });
    }
  }

  // 侧围板（背/左/右）：贴在框架外侧面，兼作抗侧向体系（val-lateral 解药）
  const addSidePanel = (material: PanelMaterial, side: 'back' | 'left' | 'right') => {
    if (material === 'none' || isShaft) return;
    const ps = PANEL_SPEC[material];
    const panelId = `pn-${++pn}`;
    const isBack = side === 'back';
    const backT = !isBack && spec.backPanel !== 'none' ? PANEL_SPEC[spec.backPanel].thickness : 0;
    const pw = isBack ? W : D + backT;   // 侧板向后延伸盖背板侧缘（竖角缝藏侧面）
    const partialWorkbenchBack = spec.scene === 'workbench' && isBack && material === 'pegboard';
    const deskTop = spec.workbenchDeskTopHeightMm ?? 740;
    const ph = partialWorkbenchBack ? H - deskTop : H;
    const boxSize: [number, number, number] = isBack
      ? [W, H, ps.thickness] : [ps.thickness, H, D + backT];
    const position: [number, number, number] = isBack
      ? [0, partialWorkbenchBack ? (deskTop + H) / 2 : H / 2, -D / 2 - ps.thickness / 2]
      : [side === 'left' ? -W / 2 - ps.thickness / 2 : W / 2 + ps.thickness / 2, H / 2, -backT / 2];
    if (partialWorkbenchBack) boxSize[1] = ph;
    // 固定孔（板局部坐标，沿板宽×板高）：孔心落柱中心线，横向距边 s/2，纵向距上下边 s
    const holes = ps.mount === 't-nut-screw' || ps.mount === 'corner-flat'
      ? [[s / 2, s], [pw - s / 2, s], [s / 2, ph - s], [pw - s / 2, ph - s]]
        .map(([x, y]) => ({ x, y, diameter: ps.holeDiameter }))
      : [];
    panels.push({
      id: panelId, material,
      size: [pw, ph, ps.thickness], boxSize, position,
      mode: isBack ? 'back-overlay' : 'side-overlay',
      mountNote: `${isBack ? '背板' : side === 'left' ? '左侧板' : '右侧板'}(外贴式)：${ps.mountNote}；兼作抗剪体系`,
      holes,
    });
    // 固定点：四角柱上
    const points: [number, number, number][] = isBack
      ? [[-W / 2 + s / 2, partialWorkbenchBack ? deskTop : s, -D / 2], [W / 2 - s / 2, partialWorkbenchBack ? deskTop : s, -D / 2], [-W / 2 + s / 2, H - s, -D / 2], [W / 2 - s / 2, H - s, -D / 2]]
      : (() => {
        const x = side === 'left' ? -W / 2 : W / 2;
        return [[x, s, -D / 2 + s / 2], [x, s, D / 2 - s / 2], [x, H - s, -D / 2 + s / 2], [x, H - s, D / 2 - s / 2]] as [number, number, number][];
      })();
    // 外挂薄板用垂直角码（真实案例：4mm 海洋板侧挂），其余按档位分派；洞洞板附挂钩套装（挂架功能本体）
    const sideFasteners = ps.mount === 'corner-flat'
      ? [{ sku: 'vertical-bracket-20', qty: 4 }, { sku: 'screw-m4-10-pan', qty: 8 }, { sku: 't-nut-m4', qty: 8 }]
      : mountFasteners(ps.mount);
    if (material === 'pegboard') sideFasteners.push({ sku: 'pegboard-hook-kit', qty: 1 });
    mounts.push({
      id: `mt-${++mtn}`, targetType: 'panel', targetId: panelId,
      method: ps.mount,
      note: `侧围板四角固定于立柱外侧槽${material === 'pegboard' ? '；附挂钩套装 10 只（混装，工具挂架）' : ''}`,
      fasteners: sideFasteners,
      points,
    });
  };
  addSidePanel(spec.backPanel, 'back');
  addSidePanel(spec.leftPanel, 'left');
  addSidePanel(spec.rightPanel, 'right');

  // 正面单开门：槽装合页（左柱铰接）+ 磁吸 + 把手；门是可开启件，不计入抗剪体系
  if (spec.doorPanel && spec.doorPanel !== 'none' && !isShaft) {
    const material = spec.doorPanel;
    const ps = PANEL_SPEC[material];
    const gap = 3;   // 每边开启间隙
    const dw = W - 2 * s - 2 * gap;
    const dh = H - 2 * s - 2 * gap;
    if (dw > 100 && dh > 100) {
      const panelId = `pn-${++pn}`;
      const soft = ps.mount === 'gasket-clamp';
      const gHingeLeft = (spec.doorHinge ?? 'left') === 'left';
      // 把手孔：硬质门开启侧缘合40mm、中高孔距96；软质门（玻璃/亚克力）用粘贴把手免钻
      const holes = soft ? [] : [
        { x: gHingeLeft ? dw - 40 : 40, y: dh / 2 - 48, diameter: 5 },
        { x: gHingeLeft ? dw - 40 : 40, y: dh / 2 + 48, diameter: 5 },
      ];
      panels.push({
        id: panelId, material,
        size: [dw, dh, ps.thickness],
        boxSize: [dw, dh, ps.thickness],
        position: [0, H / 2, D / 2 + ps.thickness / 2],
        mode: 'door-front',
        mountNote: `正面单开门(${soft ? '玻璃门铰夹式+粘贴把手' : '槽装合页+拉手96'})：${gHingeLeft ? '左铰右开' : '右铰左开'}，每边留 ${gap}mm 间隙；${ps.mountNote}`,
        holes,
      });
      // 铰接点：铰链侧前柱上下 1/5 门高处；磁吸在开启侧柱中部
      const hx = gHingeLeft ? -W / 2 + s / 2 : W / 2 - s / 2;
      const catchGX = gHingeLeft ? W / 2 - s / 2 : -W / 2 + s / 2;
      const hz = D / 2;
      const hingePts: [number, number, number][] = [
        [hx, s + gap + dh / 5, hz], [hx, s + gap + dh * 4 / 5, hz],
      ];
      mounts.push({
        id: `mt-${++mtn}`, targetType: 'panel', targetId: panelId,
        method: 'hinge',
        note: soft ? `玻璃门铰×2 夹持门板${gHingeLeft ? '左' : '右'}缘，磁吸扣${gHingeLeft ? '右' : '左'}柱中部，粘贴式把手` : `槽装合页×2 入${gHingeLeft ? '左' : '右'}前柱前槽（T型螺母固定），磁吸扣${gHingeLeft ? '右' : '左'}柱中部，拉手孔距96`,
        fasteners: soft
          ? [{ sku: 'glass-hinge', qty: 2 }, { sku: 'magnetic-catch', qty: 1 }, { sku: 'handle-adhesive', qty: 1 }]
          : [{ sku: 'hinge-slot-30', qty: 2 }, { sku: 't-nut-m6', qty: 4 }, { sku: 'bolt-m6-l12', qty: 4 },
             { sku: 'magnetic-catch', qty: 1 }, { sku: 'handle-96', qty: 1 }],
        points: [...hingePts, [catchGX, H / 2, hz]],
      });
      // 硬件实体（与分区门同源）：sku 空串防重计价，hostId 爆炸跟随
      for (let hi = 0; hi < hingePts.length; hi++) {
        accessories.push({ id: `${panelId}-hg${hi}`, kind: 'hinge', sku: '', weightKg: 0.06, hostId: panelId,
          position: [hx, hingePts[hi][1], D / 2 + 2], boxSize: [40, 55, 10] });
      }
      if (!soft) {
        accessories.push({ id: `${panelId}-hd`, kind: 'handle', sku: '', weightKg: 0.12, hostId: panelId,
          position: [gHingeLeft ? dw / 2 - 40 : -(dw / 2 - 40), H / 2, D / 2 + ps.thickness], lengthMm: 96, boxSize: [14, 136, 14] });
      }
      accessories.push({ id: `${panelId}-mc`, kind: 'magnetic-catch', sku: '', weightKg: 0.03, hostId: panelId,
        position: [catchGX, H / 2, D / 2 - 7], boxSize: [30, 16, 14] });
      if (dw > 600) {
        warnings.push(`门宽 ${dw}mm > 600mm：单开门铰链下垂风险，建议改双开或加第三合页`);
      }
    }
  }

  // 背面对角斜撑（val-005 解药）：按层分段（之字形）避开隔板横梁，每段两端斜切+端孔压接
  const braceEndHoles: { memberId: string; position: [number, number, number] }[] = [];
  if (spec.brace && !isShaft) {
    const sorted = [...levels].sort((a, b) => a - b);
    const bx = W - 2 * s;
    const angles = new Set<string>();
    for (let i = 0; i < sorted.length - 1; i++) {
      const yLo = sorted[i] + s / 2;
      const yHi = sorted[i + 1] - s / 2;
      const by = yHi - yLo;
      if (by < 100) continue;   // 层间净空太矮不放撑
      const dir = i % 2 === 0 ? 1 : -1;   // 交替方向成之字形
      const segLen = Math.round(Math.hypot(bx, by));
      const tilt = Math.atan2(by, bx) * dir;
      add({
        role: 'brace', sectionId: sec.id, length: segLen,
        position: [0, (yLo + yHi) / 2, -D / 2 + s / 2], axis: 'x', tilt,
      });
      const braceId = `m-${n}`;
      // 端面斜切角 = 90° − 杆件倾角（嘉立创非标斜切范围 30~150°）
      angles.add((90 - Math.abs(tilt * 180 / Math.PI)).toFixed(1));
      // 两端固定：斜撑端孔 M6 螺栓 → 柱/梁槽内 T 型螺母压接
      const pLo: [number, number, number] = [-dir * bx / 2, yLo, -D / 2 + s / 2];
      const pHi: [number, number, number] = [dir * bx / 2, yHi, -D / 2 + s / 2];
      braceEndHoles.push({ memberId: braceId, position: pLo }, { memberId: braceId, position: pHi });
      mounts.push({
        id: `mt-${++mtn}`, targetType: 'member', targetId: braceId,
        method: 't-nut-screw',
        note: `斜撑段端部压接：M6螺栓穿端孔入柱/梁槽内T型螺母`,
        fasteners: [{ sku: 't-nut-m6', qty: 2 }, { sku: 'bolt-m6-l16', qty: 2 }],
        points: [pLo, pHi],
      });
    }
    if (angles.size) {
      warnings.push(`斜撑分 ${braceEndHoles.length / 2} 段（避开隔板横梁），两端斜切 ${[...angles].join('/')}°（嘉立创非标斜切 30~150° 可加工）`);
    }
  }

  // 脚轮附件（9.2.4 修复：进模型/BOM/重量；丝杆脚轮 → 柱底端面攻牙加工）
  // 中柱不落地装轮/地脚（载荷经底框梁传角柱）；宽 ≥1500 才补中部支撑
  const isCornerPost = (x: number) => Math.abs(Math.abs(x) - (W / 2 - s / 2)) < 1;
  // 调平地脚（真实案例高频：三抽屉柜/展示柜）：落地柱底端 M8 拧入
  if (spec.mobility === 'leveling-feet' && !isShaft) {
    let fn = 0;
    for (const [key, postId] of postAt) {
      if (!groundPostIds.has(postId)) continue;
      const [x, z] = key.split(',').map(Number);
      if (W < 1500 && !isCornerPost(x)) continue;
      const accId = `af-${++fn}`;
      accessories.push({ id: accId, kind: 'leveling-foot', sku: 'leveling-foot-m8', position: [x, -25, z], weightKg: 0.1 });
      mounts.push({
        id: `mt-${++mtn}`, targetType: 'accessory', targetId: accId,
        method: 'foot-stem', note: `调平地脚拧入立柱(${postId})底端面 M8 攻牙`,
        fasteners: [{ sku: 'leveling-foot-m8', qty: 1 }],
        points: [[x, 0, z]],
      });
    }
  }
  if (spec.mobility === 'caster' && !isShaft) {
    let an = 0;
    for (const [key, postId] of postAt) {
      if (!groundPostIds.has(postId)) continue;
      const [x, z] = key.split(',').map(Number);
      if (W < 1500 && !isCornerPost(x)) continue;
      const accId = `ac-${++an}`;
      accessories.push({ id: accId, kind: 'caster', sku: 'caster-stem-m8-50', position: [x, -35, z], weightKg: 0.35 });
      mounts.push({
        id: `mt-${++mtn}`, targetType: 'accessory', targetId: accId,
        method: 'caster-stem', note: `丝杆脚轮拧入立柱(${postId})底端面 M8 攻牙`,
        fasteners: [{ sku: 'caster-stem-m8-50', qty: 1 }],
        points: [[x, 0, z]],
      });
    }
  }
  // 光轴脚轮（案例：钢丝绳接线器夹柱底 + M10万向轮，堆叠 130 = 总高−最长光轴）：免攻牙
  if (spec.mobility === 'caster' && isShaft) {
    let an = 0;
    for (const [key, postId] of postAt) {
      const [x, z] = key.split(',').map(Number);
      const cpId = `ac-cp-${an + 1}`;
      accessories.push({ id: cpId, kind: 'shaft-coupler', sku: 'shaft-coupler-8', position: [x, shaftStack - 33, z], weightKg: 0.05, boxSize: [16, 66, 16] });
      const accId = `ac-${++an}`;
      accessories.push({ id: accId, kind: 'caster', sku: 'caster-stem-m10-38', position: [x, 25, z], weightKg: 0.25 });
      mounts.push({
        id: `mt-${++mtn}`, targetType: 'accessory', targetId: accId,
        method: 'caster-stem', note: `钢丝绳接线器夹持立柱(${postId})底端 + M10万向轮拧入（光轴体系免攻牙）`,
        fasteners: [{ sku: 'shaft-coupler-8', qty: 1 }, { sku: 'caster-stem-m10-38', qty: 1 }],
        points: [[x, shaftStack, z]],
      });
      mounts.push({
        id: `mt-${++mtn}`, targetType: 'accessory', targetId: cpId,
        method: 'caster-stem', note: '接线器两颗顶丝锁紧柱底（计价已计入脚轮 Mount）',
        fasteners: [],
        points: [[x, shaftStack - 33, z]],
      });
    }
  }

  // 端面盖板（真实产品必装：防尘+美观+安全）：外露柱顶端面敲入
  // 外露 = 柱顶无 overlay 顶板覆盖且非变高中柱（被通长梁压住）
  {
    const capSku = s >= 30 ? 'end-cap-30' : 'end-cap-20';
    const topCovered = spec.topPanel !== 'none' && (spec.topPanelMode ?? 'overlay') === 'overlay' && !isPureDesk;
    const exposedTops: [number, number, number][] = [];
    if (!topCovered && !isShaft) {
      for (const m of members) {
        if (m.role !== 'post') continue;
        const topY = m.position[1] + m.length / 2;
        if (Math.abs(topY - H) < 1) exposedTops.push([m.position[0], topY, m.position[2]]);   // 全高柱顶（变高中柱不到 H）
      }
    }
    if (exposedTops.length) {
      mounts.push({
        id: `mt-${++mtn}`, targetType: 'member', targetId: members.find((m) => m.role === 'post')!.id,
        method: 'end-cap', note: `端面盖板×${exposedTops.length}：敲入外露柱顶端面（防尘/美观/安全）`,
        fasteners: [{ sku: capSku, qty: exposedTops.length }],
        points: exposedTops,
      });
    }
  }

  // 抽屉盒附件：周转箱+三折轨道（工具）或 成品抽屉+反弹轨道（家具，无拉手）
  if (drawerBoxes.length) {
    const kind = spec.drawerKind ?? 'ready-made';
    const boxSku = kind === 'turnover-box' ? 'turnover-box-148' : 'drawer-box-ready';
    const slideSku = kind === 'turnover-box' ? 'drawer-slide-350' : 'rebound-slide-350';
    let dn = 0;
    for (const { y, pitch, colWidth, xCenter } of drawerBoxes) {
      const accId = `ad-${++dn}`;
      // 盒宽 = 柱间净宽 − 轨道厚（梁与柱共面，净空 = 列宽；轨道每侧 ~13）
      const bw = (colWidth ?? W - 2 * s) - 26;
      // 盒底 = 层底+30（轨道+托底），盒顶须低于层顶 ≥15mm（抽拉不刮上层梁/前脸）→ 盒高 ≤ pitch−45
      const bh2 = Math.min(kind === 'turnover-box' ? 155 : Infinity, pitch - 45);
      // 盒深：前壁贴框架前缘（=前脸背面），后壁离后内缘仅留 10mm（充分利用进深）
      const bd = D - s - 10;
      const boxZ = D / 2 - bd / 2;
      accessories.push({
        id: accId, kind: 'drawer-box', sku: boxSku,
        position: [xCenter ?? 0, y + 10 + bh2 / 2, boxZ], weightKg: kind === 'turnover-box' ? 1.2 : 3.0,   // 前壁贴框架前缘=前脸背面（M4 反锁）
        boxSize: [bw, bh2, bd],
      });
      // 滑轨一副（左右两条，渲染对称）：计价走本 accessory（drawer-slide mount 的 fasteners 已被排除避免重计）
      accessories.push({
        id: `${accId}-sl`, kind: 'drawer-slide', sku: slideSku, hostId: accId,
        position: [xCenter ?? 0, y + 22, boxZ], weightKg: 0.5,   // 与盒体对中，轨道贴盒侧不外露
        boxSize: [bw + 26, 35, Math.min(350, bd)],
      });
      mounts.push({
        id: `mt-${++mtn}`, targetType: 'accessory', targetId: accId,
        method: 'drawer-slide',
        note: kind === 'turnover-box'
          ? '周转箱+底托放三折轨道上（轨道 M4 半圆头螺丝入梁槽）'
          : '成品抽屉盒装反弹轨道（按压开启无拉手，轨道 M4 半圆头螺丝入梁槽）',
        fasteners: [{ sku: boxSku, qty: 1 }, { sku: slideSku, qty: 1 }, { sku: 'screw-m4-10-pan', qty: 8 }, { sku: 't-nut-m4', qty: 8 }],
        points: [[-W / 2 + s, y, 0], [W / 2 - s, y, 0]],
      });
      // 成品抽屉前脸板：与柜门共面，居中于层区间，层间既有 4mm 工艺缝（反弹轨按压开启）
      if (kind === 'ready-made') {
        // 前脸材质：与门同面材（家具一致性），不耦合隔板材质
        const fMat = (spec.doorPanel && spec.doorPanel !== 'none') ? spec.doorPanel : 'wood';
        const fs = PANEL_SPEC[fMat];
        const fw = (colWidth ?? W - 2 * s) + s - 3;   // 柱中线到柱中线 − 3mm 缝
        const fh = pitch - 4;                          // 上下各 2mm 工艺缝
        const fy = (y - 20) + pitch / 2;               // 居中于层区间
        const panelId = `pn-${++pn}`;
        panels.push({ id: panelId, material: fMat, size: [fw, fh, fs.thickness], boxSize: [fw, fh, fs.thickness],
          position: [xCenter ?? 0, fy, D / 2 + fs.thickness / 2], mode: 'drawer-front',
          mountNote: '抽屉前脸板：盒内 M4 螺丝反锁前脸，与柜门共面；横拉手开启（孔距96）', holes: [
            { x: fw / 2 - 48, y: fh / 2, diameter: 5 }, { x: fw / 2 + 48, y: fh / 2, diameter: 5 },
          ] });
        mounts.push({ id: `mt-${++mtn}`, targetType: 'panel', targetId: panelId, method: 't-nut-screw',
          note: '前脸板盒内反锁 M4×4 + 横拉手孔距96（家具标准做法）',
          fasteners: [{ sku: 'screw-m4-10-pan', qty: 4 }, { sku: 'handle-96', qty: 1 }],
          points: [[(xCenter ?? 0) - fw / 4, fy, D / 2], [(xCenter ?? 0) + fw / 4, fy, D / 2]] });
        // 横拉手实体（前脸正中）：计价已走上方 mount fasteners
        accessories.push({ id: `${panelId}-hd`, kind: 'handle', sku: '', weightKg: 0.12, hostId: panelId,
          position: [xCenter ?? 0, fy, D / 2 + fs.thickness], lengthMm: 96, boxSize: [136, 14, 14] });
      }
    }
  }

  // LED 灯条：顶框前梁下槽内嵌（mat-004），电源线沿立柱槽走线
  if (spec.ledStrip && !isShaft) {
    const ledY = H - s;
    const ledZ = D / 2 - s / 2;
    const accId = 'ac-led';
    accessories.push({ id: accId, kind: 'led-strip', sku: 'led-strip-m', position: [0, ledY - 4, ledZ], weightKg: 0.2, lengthMm: beamX });
    mounts.push({
      id: `mt-${++mtn}`, targetType: 'accessory', targetId: accId,
      method: 'slot-embed', note: 'LED灯条嵌入顶框前梁下槽（mat-004 槽内嵌），电源线沿立柱槽走线至底部',
      fasteners: [{ sku: 'led-strip-m', qty: Math.ceil(beamX / 1000) }, { sku: 'led-psu-24w', qty: 1 }],
      points: [[-beamX / 2, ledY, ledZ], [beamX / 2, ledY, ledZ]],
    });
  }

  // 加工特征派生：连接件 machining 声明 → 每个接点的孔位（位置/方向/规格）
  const machining: MachiningOp[] = [];
  let mn = 0;
  const T = sec.slotWallThickness ?? sec.wallThickness ?? 2;   // 锚式公式 G=19-T+2 用槽口壁厚 T
  for (const j of joints) {
    const [jx, jy, jz] = j.position;
    const inward = -j.outward;   // 从梁端指向梁内部
    const at = (d: number): [number, number, number] =>
      j.beamAxis === 'x' ? [jx + inward * d, jy, jz] : [jx, jy, jz + inward * d];
    for (const op of conn.machining) {
      const id = `mc-${++mn}`;
      switch (op.type) {
        case 'through-hole': {   // 锚式：梁上距端 G=19-T+2 处打通孔（源:工艺页公式）
          const G = 19 - T + 2;
          const c = at(G);
          const d = Number(op.diameter);
          machining.push({ id, jointId: j.id, memberId: j.beamMemberId, type: 'through-hole', spec: `Φ${d}`,
            position: c, axis: 'y', diameter: d, length: s,
            discs: [
              { position: [c[0], jy + s / 2 + 0.15, c[2]], axis: 'y', dir: 1, d },
              { position: [c[0], jy - s / 2 - 0.15, c[2]], axis: 'y', dir: -1, d },
            ] });
          break;
        }
        case 'end-tap':          // 端面攻丝：梁端中心孔攻牙（贴柱面被遮挡，不出孔口片）
          machining.push({ id, jointId: j.id, memberId: j.beamMemberId, type: 'end-tap', spec: `${op.thread}×${op.depth}`,
            position: at(Number(op.depth) / 2), axis: j.beamAxis, diameter: 8, length: Number(op.depth),
            discs: [] });
          break;
        case 'counterbore': {    // 沉头孔：穿过立柱，沿梁轴，孔口在立柱外侧面
          const pos: [number, number, number] = j.beamAxis === 'x'
            ? [jx + j.outward * (s / 2), jy, jz] : [jx, jy, jz + j.outward * (s / 2)];
          const outer: [number, number, number] = j.beamAxis === 'x'
            ? [jx + j.outward * (s + 0.15), jy, jz] : [jx, jy, jz + j.outward * (s + 0.15)];
          machining.push({ id, jointId: j.id, memberId: j.postMemberId, type: 'counterbore', spec: `Φ${op.d}沉Φ${op.D}×${op.depth}`,
            position: pos, axis: j.beamAxis, diameter: Number(op.d), length: s,
            discs: [{ position: outer, axis: j.beamAxis, dir: j.outward, d: Number(op.d), D: Number(op.D) }] });
          break;
        }
        case 'wrench-hole': {    // 内置：梁上扳手操作孔（可见面单侧开口）
          const c = at(s * 0.75);
          const dir = (-j.ySide) as 1 | -1;
          const d = Number(op.diameter);
          machining.push({ id, jointId: j.id, memberId: j.beamMemberId, type: 'wrench-hole', spec: `Φ${d}`,
            position: c, axis: 'y', diameter: d, length: s,
            discs: [{ position: [c[0], jy + dir * (s / 2 + 0.15), c[2]], axis: 'y', dir, d }] });
          break;
        }
      }
    }
  }

  // 件号系统：长度+完整加工特征签名（含局部位置/加工面/方向，防镜像件误合并，9.2.5）
  // 脚轮/地脚丝杆 → 立柱底端面 M8 攻牙加工（装配关系派生加工特征）；光轴靠夹持零加工
  if (!isShaft && (spec.mobility === 'caster' || spec.mobility === 'leveling-feet')) {
    const tag = spec.mobility === 'caster' ? '脚轮' : '调平地脚';
    for (const [key, postId] of postAt) {
      if (!groundPostIds.has(postId)) continue;
      const [x, z] = key.split(',').map(Number);
      machining.push({
        id: `mc-${++mn}`, jointId: '-', memberId: postId, type: 'end-tap', spec: `M8×20(${tag})`,
        position: [x, 10, z], axis: 'y', diameter: 8, length: 20, discs: [] });
    }
  }

  // 斜撑段端部固定孔（装配关系派生：每端 Φ7 通孔穿 M6 螺栓）
  for (const h of braceEndHoles) {
    machining.push({
      id: `mc-${++mn}`, jointId: '-', memberId: h.memberId, type: 'through-hole', spec: 'Φ7(斜撑端)',
      position: h.position, axis: 'z', diameter: 7, length: s, discs: [] });
  }

  const machBy = new Map<string, string[]>();
  const opsBy = new Map<string, PartOp[]>();
  const memberById = new Map(members.map((m) => [m.id, m]));
  for (const mc of machining) {
    const m = memberById.get(mc.memberId)!;
    // 构件局部坐标：沿构件轴距起端距离 + 加工方向轴相对构件的面
    const axisIdx = m.axis === 'x' ? 0 : m.axis === 'y' ? 1 : 2;
    const fromStart = Math.round(mc.position[axisIdx] - (m.position[axisIdx] - m.length / 2));
    const face = mc.axis === m.axis ? 'end' : `${mc.axis}${mc.discs[0]?.dir ?? ''}`;
    (machBy.get(mc.memberId) ?? machBy.set(mc.memberId, []).get(mc.memberId)!)
      .push(`${mc.type}:${mc.spec}@${fromStart}/${face}`);
    (opsBy.get(mc.memberId) ?? opsBy.set(mc.memberId, []).get(mc.memberId)!)
      .push({ type: mc.type, spec: mc.spec, fromStart, face, diameter: mc.diameter });
  }
  const partKey = (m: Member) => `${m.sectionId}|${m.length}|${(machBy.get(m.id) ?? []).sort().join(',')}`;
  const partNoByKey = new Map<string, string>();
  const cutAgg = new Map<string, { sectionId: string; length: number; qty: number; machiningNote: string; ops: PartOp[] }>();
  for (const m of members) {
    const key = partKey(m);
    if (!partNoByKey.has(key)) partNoByKey.set(key, `P${partNoByKey.size + 1}`);
    m.partNo = partNoByKey.get(key)!;
    const agg = cutAgg.get(key);
    if (agg) agg.qty++;
    else {
      const ops = machBy.get(m.id) ?? [];
      const noteMap = new Map<string, number>();
      for (const o of ops) noteMap.set(o.split('@')[0], (noteMap.get(o.split('@')[0]) ?? 0) + 1);
      const machiningNote = [...noteMap.entries()]
        .map(([o, c]) => `${o.split(':')[1]}×${c}`).join(' ');
      cutAgg.set(key, { sectionId: m.sectionId, length: m.length, qty: 1, machiningNote, ops: (opsBy.get(m.id) ?? []).sort((a, b) => a.fromStart - b.fromStart) });
    }
  }
  const cutList = [...cutAgg.entries()]
    .map(([key, v]) => ({ partNo: partNoByKey.get(key)!, ...v }))
    .sort((a, b) => b.length - a.length);

  // 板材下料清单（件号 B1..）：同材质+尺寸+孔位合并；单件估价 = 面积×单价 + 钻孔费
  const mprice = (((kb.rules.pricing as Record<string, unknown>)?.machiningPrice ?? {}) as Record<string, number>);
  const panelAgg = new Map<string, PanelListItem>();
  for (const p of panels) {
    const key = `${p.material}|${p.size.join('x')}|${p.holes.map((h) => `${h.x},${h.y}`).join(';')}`;
    const hit = panelAgg.get(key);
    if (hit) { hit.qty++; p.partNo = hit.partNo; continue; }
    const ps = PANEL_SPEC[p.material as Exclude<PanelMaterial, 'none'>];
    const partNo = `B${panelAgg.size + 1}`;
    p.partNo = partNo;
    const area = (p.size[0] / 1000) * (p.size[1] / 1000);
    panelAgg.set(key, {
      partNo, material: p.material, materialName: ps?.name ?? p.material, size: p.size, qty: 1,
      holeNote: p.holes.length ? `Φ${p.holes[0].diameter}×${p.holes.length}孔@四角` : '免钻孔(胶垫压条)',
      priceCny: +(area * (ps?.pricePerM2 ?? 0) + p.holes.length * (mprice['panel-hole'] ?? 0)).toFixed(2),
    });
  }
  const panelList = [...panelAgg.values()];

  const totalLengthMm = members.reduce((sum, m) => sum + m.length, 0);
  // 重量 = 型材 + 板材（面密度）+ 脚轮（9.2.4：可见零件必须计重）
  const panelKg = panels.reduce((sum, p) => {
    const kgPerM2 = PANEL_SPEC[p.material as Exclude<PanelMaterial, 'none'>]?.kgPerM2 ?? 10;
    return sum + (p.size[0] / 1000) * (p.size[1] / 1000) * kgPerM2;
  }, 0);
  const accKg = accessories.reduce((sum, a) => sum + a.weightKg, 0);
  const weightKg = sec.weightPerMeter != null
    ? (totalLengthMm / 1000) * sec.weightPerMeter + panelKg + accKg : null;

  // 全 BOM 价格明细（未税估价）：型材/板材/连接件/紧固件/加工费/附件
  const fprice = (sku: string) => kb.fasteners[sku]?.price ?? 0;
  const r2 = (v: number) => Math.round(v * 100) / 100;
  const profile = r2(sec.price.perMeter != null ? (totalLengthMm / 1000) * sec.price.perMeter : 0);
  const panelsCost = r2(panelList.reduce((sum, p) => sum + p.priceCny * p.qty, 0));
  const connectorsCost = r2(joints.length * conn.bom.reduce((sum, b) => sum + (b.priceUntaxed ?? fprice(b.sku)) * b.qty, 0));
  // 脚轮/LED 的 mount 紧固件即附件本体，归入附件项避免重计
  const fastenersCost = r2(mounts.filter((mt) => mt.method !== 'caster-stem' && mt.method !== 'foot-stem' && mt.method !== 'drawer-slide' && mt.method !== 'slot-embed')
    .reduce((sum, mt) => sum + mt.fasteners.reduce((a, f) => a + fprice(f.sku) * f.qty, 0), 0));
  const machiningCost = r2(machining.reduce((sum, mc) => sum + (mprice[mc.type] ?? 0), 0)
    + members.filter((m) => m.role === 'brace').length * 2 * (mprice['miter-cut'] ?? 0));
  const accessoriesCost = r2(accessories.reduce((sum, a) => {
    if (a.kind === 'led-strip') return sum + fprice('led-strip-m') * Math.ceil((a.lengthMm ?? 1000) / 1000) + fprice('led-psu-24w');
    return sum + fprice(a.sku);
  }, 0));
  const cost = {
    profile, panels: panelsCost, connectors: connectorsCost,
    fasteners: fastenersCost, machining: machiningCost, accessories: accessoriesCost,
    total: r2(profile + panelsCost + connectorsCost + fastenersCost + machiningCost + accessoriesCost),
  };
  const priceCny = cost.total > 0 ? cost.total : null;

  const model: FrameModel = {
    spec,
    members,
    joints,
    machining,
    panels,
    mounts,
    accessories,
    cutList,
    panelList,
    checks: [],
    status: 'valid',
    totals: { memberCount: members.length, totalLengthMm, weightKg, priceCny, cost },
    warnings,
  };
  model.checks = validateFrame(model, kb);
  if (incompatible) {
    model.checks.unshift({
      level: 'error', ruleId: 'compat-001',
      message: `不兼容组合：${conn.name}（适配系列${conn.compatible.series.join('/')}，槽宽${conn.compatible.slotWidths.join('/')}）不适用于 ${sec.name}，无法装配。请更换连接件或截面`,
    });
  }
  // 导出闸门状态派生：error→invalid（禁导出），warn→needs-confirmation
  model.status = model.checks.some((c) => c.level === 'error') ? 'invalid'
    : model.checks.some((c) => c.level === 'warn') ? 'needs-confirmation'
    : 'valid';
  return model;
}

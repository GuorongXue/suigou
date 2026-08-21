import type { FrameSpec, Member, Joint, MountItem } from '../types';

/**
 * 铝型材拓扑（正交框架三形态）：纯桌 / 带上架桌 / 货架柜体（含分区中柱、抽屉塔轨道）。
 * generateFrame 主干通过显式 ctx 分派（架构17§四 拓扑策略拆分第二步，与 topology/shaft.ts 对称）。
 * 构件创建顺序 = 角柱 → 分区中柱 → 层框 → 抽屉轨道（件号 id 保序，勿调整）。
 */
export interface AlumCtx {
  spec: FrameSpec;
  W: number; D: number; H: number;
  /** 柱截面边长 */
  s: number;
  /** 层框梁高（2040 立放=40）与对齐偏移 */
  bh: number; beamDrop: number;
  secId: string; beamSecId: string;
  lengthOffset: number;
  beamX: number; beamZ: number;
  innerBottomY: number; innerClearH: number;
  isPureDesk: boolean;
  shelfLevels: number[];
  levels: number[];
  xLeft: number; xRight: number; zBack: number; zFront: number;
  upperOuterDepth: number; zUpperFront: number;
  /** 多列分区（已归一）；顶梁基准 y（凹陷顶板时下沉板厚） */
  partitions: { ratios: number[]; cols: unknown[] } | null;
  centerTopBeamY: number;
  postAt: Map<string, string>;
  addPost: (x: number, z: number, yStart: number, yEnd: number) => void;
  addMember: (m: Omit<Member, 'id'>) => string;
  addJoint: (j: Omit<Joint, 'id' | 'connectorId'>) => void;
  nextMountId: () => string;
  mounts: MountItem[];
  drawerBoxes: { y: number; pitch: number; colWidth?: number; xCenter?: number }[];
}

/** 分区中柱 x 坐标（变高立柱：夹在顶底通长梁之间，锚点①实证 810外/775中） */
export function buildCenterPosts(ctx: AlumCtx): number[] {
  const { W, s, bh, beamDrop, zBack, zFront, partitions, centerTopBeamY, addPost } = ctx;
  const xCenters: number[] = [];
  if (!partitions) return xCenters;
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
  return xCenters;
}

/** 矩形层框（一层 2×X 梁 + 2×Z 梁 + 8 接点）；分区时中间层 X 梁按中柱断段 */
export function makeRectLayer(ctx: AlumCtx, xCenters: number[]) {
  const { W, s, beamDrop, beamSecId, lengthOffset, beamX, xLeft, xRight, postAt, addMember, addJoint } = ctx;
  return (y: number, outerDepth: number, centerZ = 0, opts?: { split?: boolean }) => {
    const ySide: 1 | -1 = y <= s ? 1 : -1;   // 底框角码朝上，其余朝下
    // 矩形梁对齐：底框底对齐（梁底=0），其余层顶对齐（梁顶/板位不变）；方形梁 beamDrop=0 无影响
    const yB = y + (ySide === 1 ? beamDrop : -beamDrop);
    const layerBeamZ = outerDepth - 2 * s + 2 * lengthOffset;
    const layerBack = centerZ - outerDepth / 2 + s / 2;
    const layerFront = centerZ + outerDepth / 2 - s / 2;
    // 断梁仅限中间层（中柱穿过其平面）；底层/顶层通长（中柱夹在顶底梁之间，接头最少）
    const split = (opts?.split ?? (ySide !== 1)) && xCenters.length > 0;
    for (const z of [layerBack, layerFront]) {
      if (split) {
        // 中柱：横梁在每根中柱处断开为 N 段，段两端各连接相邻立柱
        const cuts = [xLeft, ...xCenters, xRight];
        for (let i = 0; i < cuts.length - 1; i++) {
          const segLen = cuts[i + 1] - cuts[i] - s + 2 * lengthOffset;
          const segCenter = (cuts[i] + cuts[i + 1]) / 2;
          const beamId = addMember({ role: 'beam-x', sectionId: beamSecId, length: segLen, position: [segCenter, yB, z], axis: 'x' });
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
        const beamId = addMember({ role: 'beam-x', sectionId: beamSecId, length: beamX, position: [0, yB, z], axis: 'x' });
        for (const outward of [1, -1] as const) {
          const postId = postAt.get(`${outward * (W / 2 - s / 2)},${z}`)!;
          addJoint({ position: [outward * (W / 2 - s), yB, z], beamAxis: 'x', outward, ySide,
            beamMemberId: beamId, postMemberId: postId });
        }
      }
    }
    for (const x of [xLeft, xRight]) {
      const beamId = addMember({ role: 'beam-z', sectionId: beamSecId, length: layerBeamZ, position: [x, yB, centerZ], axis: 'z' });
      for (const outward of [1, -1] as const) {
        const z = outward === -1 ? layerBack : layerFront;
        const postId = postAt.get(`${x},${z}`)!;
        addJoint({ position: [x, yB, centerZ + outward * (outerDepth / 2 - s)], beamAxis: 'z', outward, ySide,
          beamMemberId: beamId, postMemberId: postId });
      }
    }
  };
}

/**
 * 铝拓扑总装：角柱（三形态）→ 分区中柱 → 层框 → 抽屉塔轨道。
 * 返回 xCenters（分区结构/校验用）与 addRectLayer（后续无调用者，仅保持接口封闭）。
 */
export function buildAluminumTopology(ctx: AlumCtx): { xCenters: number[] } {
  const { spec, W, D, H, s, secId, beamX, beamZ, innerBottomY, innerClearH, isPureDesk,
    shelfLevels, levels, xLeft, xRight, zBack, zFront, upperOuterDepth, zUpperFront,
    partitions, centerTopBeamY, postAt, addPost, addMember, addJoint, nextMountId, mounts, drawerBoxes } = ctx;

  // ── 角柱 ──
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
      addPost(x, z, 0, H);
    }
  }

  // ── 分区中柱 + 层框 ──
  const xCenters = buildCenterPosts(ctx);
  const addRectLayer = makeRectLayer(ctx, xCenters);

  if (spec.scene === 'workbench' && isPureDesk) {
    addRectLayer(H - s / 2, D);
    // 桌下底撑（2026-08-21 人体工学裁决）：后长撑 + 左右侧短撑，正面完全开放——
    // 前底撑会挡椅子五爪推入（实物案例双长撑是站立吧台用法，坐姿桌不适用）
    const footY = Math.min(120, H / 4);
    const rearId = addMember({ role: 'beam-x', sectionId: secId, length: beamX, position: [0, footY, zBack], axis: 'x' });
    for (const outward of [1, -1] as const) {
      addJoint({ position: [outward * (W / 2 - s), footY, zBack], beamAxis: 'x', outward, ySide: 1,
        beamMemberId: rearId, postMemberId: postAt.get(`${outward * (W / 2 - s / 2)},${zBack}`)! });
    }
    for (const x of [xLeft, xRight]) {
      const sideId = addMember({ role: 'beam-z', sectionId: secId, length: beamZ, position: [x, footY, 0], axis: 'z' });
      for (const outward of [1, -1] as const) {
        const z = outward === -1 ? zBack : zFront;
        addJoint({ position: [x, footY, outward * (D / 2 - s)], beamAxis: 'z', outward, ySide: 1,
          beamMemberId: sideId, postMemberId: postAt.get(`${x},${z}`)! });
      }
    }
    // 跨度>1200 顶框加中横梁（案例：1302 跨中点加撑防桌板下挠）
    if (W > 1200) {
      const midId = addMember({ role: 'beam-z', sectionId: secId, length: D - 2 * s, position: [0, H - s / 2, 0], axis: 'z' });
      mounts.push({
        id: nextMountId(), targetType: 'member', targetId: midId,
        method: 't-nut-screw', note: '顶框中横梁：角码两端固定于长梁内侧（跨度>1200 防桌板下挠）',
        fasteners: [{ sku: 'corner-bracket-30-body', qty: 2 }, { sku: 't-nut-m6', qty: 4 }, { sku: 'bolt-m6-l16', qty: 4 }],
        points: [[0, H - s / 2, -D / 2 + s], [0, H - s / 2, D / 2 - s]],
      });
    }
  } else if (spec.scene === 'workbench') {
    // 桌下正面完全开放：底部仅保留后横撑，不做前梁和两侧落地围框。
    const bottomRearId = addMember({ role: 'beam-x', sectionId: secId, length: beamX, position: [0, s / 2, zBack], axis: 'x' });
    for (const outward of [1, -1] as const) {
      addJoint({ position: [outward * (W / 2 - s), s / 2, zBack], beamAxis: 'x', outward, ySide: 1,
        beamMemberId: bottomRearId, postMemberId: postAt.get(`${outward * (W / 2 - s / 2)},${zBack}`)! });
    }
    addRectLayer(shelfLevels[0], D);
    const upperCenterZ = -D / 2 + upperOuterDepth / 2;
    for (const y of shelfLevels.slice(1)) addRectLayer(y, upperOuterDepth, upperCenterZ);
    addRectLayer(H - s / 2, upperOuterDepth, upperCenterZ);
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

  // ── 抽屉塔轨道（随构/21 三抽屉柜实证）：每层双深向轨道梁 ──
  const drawerCount = Math.floor(spec.drawerCount ?? 0);
  if (drawerCount > 0 && spec.scene !== 'workbench' && !partitions) {
    const pitch = innerClearH / drawerCount;
    if (pitch < 120) {
      throw new Error(`总高 ${H}mm 装不下 ${drawerCount} 层抽屉（节距 ${Math.round(pitch)} < 120mm；案例档位 160~230）`);
    }
    for (let i = 0; i < drawerCount; i++) {
      const y = innerBottomY + i * pitch + 20;   // 轨道梁在每层底部上方（案例：角码固定于柱）
      for (const x of [xLeft, xRight]) {   // 与立柱共面，梁端对接前后柱（真实案例构造）
        const railId = addMember({ role: 'beam-z', sectionId: secId, length: beamZ, position: [x, y, 0], axis: 'z' });
        mounts.push({
          id: nextMountId(), targetType: 'member', targetId: railId,
          method: 't-nut-screw', note: `抽屉轨道梁：角码两端固定于前后柱（案例实证 角码×2/梁）`,
          fasteners: [{ sku: 'corner-bracket-30-body', qty: 2 }, { sku: 't-nut-m6', qty: 4 }, { sku: 'bolt-m6-l16', qty: 4 }],
          points: [[x, y, zBack], [x, y, zFront]],
        });
      }
      drawerBoxes.push({ y, pitch, colWidth: W - 2 * s, xCenter: 0 });
    }
  }

  return { xCenters };
}

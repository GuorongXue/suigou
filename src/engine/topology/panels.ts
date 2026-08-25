import type { PanelSpecDef } from '../../knowledge/types';
import type { FrameSpec, PanelItem, PanelMaterial, MountItem, AccessoryItem } from '../types';

/**
 * 板材拓扑（架构17§四 拓扑策略渐进拆分第三步）：顶/底/凹嵌桌面/隔板/侧围板/正面门的
 * 搭接几何 + Mount 固定关系 + 紧固件分派全部收拢于此。generateFrame 主干通过显式 ctx 分派。
 * 创建顺序 = 件号顺序（pn-/mt- 保序），与拆分前逐字节等价（golden 四锚点为证）。
 */
export interface PanelsCtx {
  spec: FrameSpec;
  W: number; D: number; H: number;
  /** 立柱截面宽 */
  s: number;
  /** 顶/底对齐时梁中心偏移（2040 立放；方形梁为 0） */
  beamDrop: number;
  isPureDesk: boolean;
  shelfLevels: number[];
  upperDepthRatio: number;
  /** 分区凹陷顶板厚（顶梁下沉基准），无分区或非 recessed 为 0 */
  centerTopPanelT: number;
  panelSpec: Record<string, PanelSpecDef>;
  mountFasteners: (mount: string) => { sku: string; qty: number }[];
  nextPanelId: () => string;
  nextMountId: () => string;
  panels: PanelItem[];
  mounts: MountItem[];
  accessories: AccessoryItem[];
  warnings: string[];
}

/** 板材固定档位分派（安装工艺谱系：随构/21）：方式→紧固件 BOM；shelf-support SKU 随截面系列 */
export const makeMountFasteners = (s: number) => {
  const supportSku = s >= 30 ? 'shelf-support-30' : 'shelf-support-20';
  return (mount: string): { sku: string; qty: number }[] => {
    switch (mount) {
      case 'gasket-clamp': return [{ sku: 'epdm-gasket-pad', qty: 4 }, { sku: 'clamp-strip-200', qty: 4 }];
      case 'shelf-support': return [{ sku: supportSku, qty: 4 }, { sku: 'selftap-m4-10', qty: 8 }];
      case 'corner-flat': return [{ sku: 'flat-corner-plate', qty: 4 }, { sku: 'screw-m4-10-pan', qty: 8 }, { sku: 't-nut-m4', qty: 8 }];
      default: return [{ sku: 't-nut-m6', qty: 4 }, { sku: 'bolt-m6-l16', qty: 4 }];
    }
  };
};

const clampRatio = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

/** 铝型材体系板材：顶板（覆盖/凹陷）/底板/凹嵌桌面/隔板 + 侧围板 + 正面单开门（光轴走 topology/shaft.ts） */
export function buildPanels(ctx: PanelsCtx): void {
  const { spec, W, D, H, s, beamDrop, isPureDesk, shelfLevels, upperDepthRatio, centerTopPanelT,
    panelSpec: PANEL_SPEC, mountFasteners, nextPanelId, nextMountId, panels, mounts, accessories, warnings } = ctx;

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
    const panelId = nextPanelId();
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
      id: nextMountId(), targetType: 'panel', targetId: panelId,
      method: ps.mount,
      note: ps.mountNote,
      fasteners: mountFasteners(ps.mount),
      points,
    });
  };

  if (!isPureDesk) addPanel(spec.topPanel, H - centerTopPanelT, true, spec.scene === 'workbench'
    ? { depthRatio: upperDepthRatio, align: 'back' }
    : undefined);
  addPanel(spec.bottomPanel, s + 2 * beamDrop, false);   // 底框梁上表面（底对齐矩形梁 = 梁高，方形 = s）
  if (isPureDesk) {
    // 纯桌桌面凹嵌顶框内（案例：板顶=腿顶，平面直角连接件固定）
    const material = spec.topPanel !== 'none' ? spec.topPanel : (spec.shelfPanel !== 'none' ? spec.shelfPanel : 'wood');
    const ps = PANEL_SPEC[material];
    const gap = 1;
    const pw = W - 2 * s - 2 * gap;
    const pd = D - 2 * s - 2 * gap;
    const panelId = nextPanelId();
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
      id: nextMountId(), targetType: 'panel', targetId: panelId,
      method: 'corner-flat',
      note: '平面直角连接件×4 下方托板并锁入梁槽（案例实证固定方式）',
      fasteners: [{ sku: 'flat-corner-plate', qty: 4 }, { sku: 'screw-m4-10-pan', qty: 8 }, { sku: 't-nut-m4', qty: 8 }],
      points: [
        [-W / 2 + s, H - ps.thickness, -D / 2 + s], [W / 2 - s, H - ps.thickness, -D / 2 + s],
        [-W / 2 + s, H - ps.thickness, D / 2 - s], [W / 2 - s, H - ps.thickness, D / 2 - s],
      ],
    });
  } else {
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
    if (material === 'none') return;
    const ps = PANEL_SPEC[material];
    const panelId = nextPanelId();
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
      id: nextMountId(), targetType: 'panel', targetId: panelId,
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
  if (spec.doorPanel && spec.doorPanel !== 'none') {
    const material = spec.doorPanel;
    const ps = PANEL_SPEC[material];
    const gap = 3;   // 每边开启间隙
    const dw = W - 2 * s - 2 * gap;
    const dh = H - 2 * s - 2 * gap;
    if (dw > 100 && dh > 100) {
      const panelId = nextPanelId();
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
        id: nextMountId(), targetType: 'panel', targetId: panelId,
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
}

import type { FrameSpec } from '../../engine/types';

/** 样例预设（header 快捷按钮）：返回完整 FrameSpec（替换而非合并，确保解耦） */
export const presetSpec = (label: string): FrameSpec => {
  const base = {
    sectionId: 'eu-3030', connectorId: 'corner-bracket-30', loadKg: 30, loadType: 'distributed' as const,
    highRisk: false, mobility: 'fixed' as const, topPanel: 'none' as const, shelfPanel: 'none' as const,
    bottomPanel: 'none' as const, backPanel: 'none' as const, leftPanel: 'none' as const, rightPanel: 'none' as const,
    brace: false,
  };
  switch (label) {
    case '💻 电脑桌':
      return {
        ...base, scene: 'workbench' as const, width: 1200, depth: 600, height: 740, shelfCount: 1,
        workbenchDeskTopHeightMm: 740, workbenchLowerZoneRatio: 0.62, workbenchUpperShelfDepthRatio: 0.55,
        sectionId: 'eu-4040-s8', connectorId: 'corner-bracket-30',
      };
    case '📦 置物架':
      return { ...base, scene: 'diy-furniture' as const, width: 800, depth: 400, height: 1500, shelfCount: 3 };
    case '🗄️ 工具柜':
      // 黄金锚点①：真实工具收纳柜 670×400×810 中柱双列（左4抽屉+右2搁板）；周转箱轻载 20kg=2020 档位上限
      return {
        ...base, scene: 'diy-furniture' as const, width: 670, depth: 400, height: 810, shelfCount: 0, loadKg: 20,
        sectionId: 'eu-2020', connectorId: 'internal-slot-20', mobility: 'leveling-feet' as const,
        topPanel: 'wood' as const, topPanelMode: 'recessed' as const, shelfPanel: 'wood' as const, bottomPanel: 'wood' as const,
        centerColumn: { offsetRatio: 0.67, left: { type: 'drawer', count: 4, kind: 'turnover-box' }, right: { type: 'shelf', count: 2 } },
      };
    case '🛒 小推车':
      // 黄金锚点④：光轴夹缝推车 350×260×880（柱75cm+脚轮堆叠13cm，随构/21 案例7）
      return {
        ...base, scene: 'diy-furniture' as const, width: 350, depth: 260, height: 880, shelfCount: 2,
        sectionId: 'shaft-8', connectorId: 'cross-clamp-8', mobility: 'caster' as const,
        loadKg: 8, shelfPanel: 'wood' as const, bottomPanel: 'wood' as const,
      };
    default:
      return { ...base, scene: 'workbench' as const, width: 700, depth: 650, height: 1100, shelfCount: 1 };
  }
};

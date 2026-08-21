import type { FrameModel, FrameSpec } from '../../engine/types';
import type { KnowledgeBase } from '../../knowledge/types';
import type { AssemblyStep } from '../../engine/assembly';
import { cutListToDxf } from '../../engine/dxf';

/**
 * 导出用例（架构17§4.2 Application 层第一步）：制造文件内容构建为纯函数，DTO 进出，
 * 不依赖 React 状态；质量闸门交互（alert/confirm）保留在 Presentation 层。
 */

export function download(name: string, blob: Blob): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = name; a.click();
  URL.revokeObjectURL(url);
}

export function downloadCsv(name: string, header: string[], rows: (string | number)[][]): void {
  const csv = '\ufeff' + [header, ...rows].map((r) => r.join(',')).join('\n');
  download(name, new Blob([csv], { type: 'text/csv;charset=utf-8' }));
}

/** 装配说明 TXT 内容 */
export function assemblyText(spec: FrameSpec, model: FrameModel, steps: AssemblyStep[]): string {
  return [
    `随构 · 装配说明（${spec.width}×${spec.depth}×${spec.height}mm · ${spec.sectionId}）`,
    `生成时间：${new Date().toLocaleString()} · 方案状态：${model.status}`,
    '',
    ...steps.flatMap((s) => [
      `【第 ${s.step} 步】${s.title}`,
      s.parts.length ? `  用件：${s.parts.join('、')}` : '',
      s.fasteners.length ? `  紧固件：${s.fasteners.join('、')}` : '',
      s.tools.length ? `  工具：${s.tools.join('、')}` : '',
      `  说明：${s.note}`,
      '',
    ]).filter((l) => l !== ''),
    '⚠ 本说明由方案装配关系自动生成；高风险场景请保留安全冗余并自行确认装配质量。',
  ].join('\n');
}

/** DXF 加工图 Blob */
export function dxfBlob(spec: FrameSpec, model: FrameModel, kb: KnowledgeBase): Blob {
  const secW = kb.sections.find((s) => s.section.id === spec.sectionId)?.section.size[0] ?? 30;
  return new Blob([cutListToDxf(model.cutList, secW)], { type: 'application/dxf' });
}

/** 下料公差档位：精密场景收紧，长件放宽 */
export const tolOf = (scene: FrameSpec['scene'], len: number) =>
  scene === 'precision' ? '+0/-0.2' : len <= 1000 ? '±0.3' : '±0.5';

/** 切割清单 CSV 行 */
export function cutListRows(spec: FrameSpec, model: FrameModel): { header: string[]; rows: (string | number)[][] } {
  const processOf = (note: string) => {
    if (!note) return '切割→去毛刺';
    if (note.includes('沉')) return '切割→钻孔→沉头→去毛刺';
    if (note.includes('M8')) return '切割→去毛刺→端面攻丝M8×1.25';
    if (note.includes('Φ')) return '切割→钻孔→去毛刺';
    return '切割→去毛刺';
  };
  return {
    header: ['件号', '截面/材质', '下料尺寸mm', '公差', '数量', '加工', '工序链', '去毛刺'],
    rows: [
      ...model.cutList.map((c) => [c.partNo, c.sectionId, c.length, tolOf(spec.scene, c.length), c.qty, c.machiningNote || '无', processOf(c.machiningNote), '孔口双面去毛刺+锐边倒铝'] as (string | number)[]),
      ...model.panelList.map((p) => [p.partNo, p.materialName, `${p.size[0]}×${p.size[1]}×${p.size[2]}`, '±1.0', p.qty, p.holeNote, '开料→钻孔→修边', ''] as (string | number)[]),
    ],
  };
}

/** 全 BOM CSV 行（型材/连接件/配件/板材/附件/加工费/合计） */
export function bomRows(spec: FrameSpec, model: FrameModel, kb: KnowledgeBase): { header: string[]; rows: (string | number)[][] } {
  const conn = kb.connectors.find((c) => c.connector.id === spec.connectorId)!.connector;
  const sec = kb.sections.find((s) => s.section.id === spec.sectionId)!.section;
  const secPrice = (len: number) => (sec.price.perMeter != null ? (sec.price.perMeter * len) / 1000 : null);
  const rows: (string | number)[][] = model.cutList.map((c) => ['型材', `${c.sectionId} L${c.length}`, c.qty, secPrice(c.length) != null ? (secPrice(c.length)! * c.qty).toFixed(2) : '待补']);
  rows.push(['连接件', conn.name, model.joints.length, '']);
  const bomAgg = new Map<string, number>();
  for (const b of conn.bom) bomAgg.set(b.sku, (bomAgg.get(b.sku) ?? 0) + b.qty * model.joints.length);
  for (const mt of model.mounts.filter((m) => m.method !== 'caster-stem' && m.method !== 'foot-stem' && m.method !== 'drawer-slide' && m.method !== 'slot-embed')) {
    for (const f of mt.fasteners) bomAgg.set(f.sku, (bomAgg.get(f.sku) ?? 0) + f.qty);
  }
  for (const [sku, qty] of bomAgg) rows.push(['配件', sku, qty, (kb.fasteners[sku] ? (kb.fasteners[sku].price * qty).toFixed(2) : '待补')]);
  for (const p of model.panelList) rows.push(['板材', `${p.partNo} ${p.materialName} ${p.size[0]}×${p.size[1]}×${p.size[2]} ${p.holeNote}`, p.qty, (p.priceCny * p.qty).toFixed(2)]);
  for (const a of model.accessories) {
    if (a.kind === 'led-strip') {
      const m = Math.ceil((a.lengthMm ?? 1000) / 1000);
      rows.push(['附件', `LED灯条套件 ${m}m+电源`, 1, ((kb.fasteners['led-strip-m']?.price ?? 0) * m + (kb.fasteners['led-psu-24w']?.price ?? 0)).toFixed(2)]);
      continue;
    }
    if (!a.sku) continue;   // 视觉硬件（合页/把手/磁吸）：计价已在 mount 紧固件行
    rows.push(['附件', a.sku, 1, (kb.fasteners[a.sku]?.price ?? 0).toFixed(2)]);
  }
  rows.push(['加工费', '型材打孔/攻牙/斜切合计', '', model.totals.cost.machining.toFixed(2)]);
  rows.push(['合计', '（未税估价，以平台实际报价为准）', '', model.totals.cost.total.toFixed(2)]);
  return { header: ['类别', '名称/规格', '数量', '估价CNY'], rows };
}

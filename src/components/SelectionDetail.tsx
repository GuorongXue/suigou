import type { RenderMember } from '../viewer/Viewer';
import type { KnowledgeBase } from '../knowledge/types';
import type { FrameSpec, CutListItem, Joint } from '../engine/types';
import { PartDrawing } from './PartDrawing';

/** 选中构件/连接件/板材的详情浮层面板 */
export function SelectionDetail({
  selectedMember, selectedJoint, selectedConnector,
  panel, cutListItem, kb, spec, tolOf,
  commitLength, lengthEditable, lengthTarget, onClosePartDetail,
}: {
  selectedMember: RenderMember | null;
  selectedJoint: Joint | null;
  selectedConnector: { connector: { name: string; strengthClass: number; visibility: string; machining: unknown[] } } | null;
  panel: { partNo?: string; material: string; size: [number, number, number]; mode: string } | null;
  cutListItem: CutListItem | null;
  kb: KnowledgeBase;
  spec: FrameSpec;
  tolOf: (scene: FrameSpec['scene'], length: number) => string;
  commitLength: (raw: string) => void;
  lengthEditable: boolean;
  lengthTarget: Record<string, string>;
  onClosePartDetail: () => void;
}) {
  const roleName: Record<string, string> = { post: '立柱', 'beam-x': '横梁(X向)', 'beam-z': '纵梁(Z向)', brace: '斜撑' };

  if (selectedMember) {
    return (
      <div className="anim-pop" style={panelStyle}>
        <div style={{ fontWeight: 600, marginBottom: 3, color: '#1e6fff' }}>{roleName[selectedMember.role] ?? selectedMember.role} · {selectedMember.id}</div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>下料长度：<input aria-label="选中构件下料长度" disabled={!lengthEditable} key={selectedMember.id + ':' + selectedMember.length} type="number" defaultValue={selectedMember.length} min={40} max={3000} step={10} style={{ width: 60, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3 }} onKeyDown={(e) => { if (e.key === 'Enter') commitLength((e.target as HTMLInputElement).value); }} onBlur={(e) => { if (Number(e.target.value) !== selectedMember.length) commitLength(e.target.value); }} /> mm</div>
        <div style={{ color: '#888', fontSize: 11 }}>{lengthEditable ? `回车确认，${lengthTarget[selectedMember.role]}` : '长度由分区或层高派生，请在参数面板调整。'}</div>
        <div>米重：{selectedMember.section.weightPerMeter != null ? `${selectedMember.section.weightPerMeter} kg/m` : '待补'}</div>
        <div>单根约：{selectedMember.section.price.perMeter != null ? `¥${((selectedMember.section.price.perMeter * selectedMember.length) / 1000).toFixed(2)}` : '待补'}</div>
      </div>
    );
  }

  if (selectedJoint && selectedConnector) {
    return (
      <div className="anim-pop" style={panelStyle}>
        <div style={{ fontWeight: 600, marginBottom: 3, color: '#1e6fff' }}>连接件 · {selectedJoint.id}</div>
        <div>{selectedConnector.connector.name}</div>
        <div>强度等级：{selectedConnector.connector.strengthClass} / 5</div>
        <div>安装：{selectedConnector.connector.visibility === 'hidden' ? '隐藏式' : '外露式'}{selectedConnector.connector.machining.length > 0 && ` · 需加工 ${selectedConnector.connector.machining.length} 项`}</div>
      </div>
    );
  }

  if (panel) {
    const ps = kb.panels[panel.material];
    const kgPerM2 = ps?.kgPerM2 ?? 10;
    const wt = (panel.size[0] / 1000) * (panel.size[1] / 1000) * kgPerM2;
    return (
      <div className="anim-pop" style={panelStyle}>
        <div style={{ fontWeight: 600, marginBottom: 3, color: '#1e6fff' }}>板材 · {panel.partNo}</div>
        <div>材质：{ps?.name ?? panel.material}</div>
        <div>尺寸：{panel.size[0]}×{panel.size[1]}×{panel.size[2]} mm</div>
        <div>重量：{wt.toFixed(2)} kg</div>
        <div>位置：{panel.mode}</div>
      </div>
    );
  }

  if (cutListItem) {
    const ss = kb.sections.find((s) => s.section.id === cutListItem.sectionId)?.section.size[0] ?? 30;
    return <PartDrawing item={cutListItem} sectionSize={ss} tolerance={tolOf(spec.scene, cutListItem.length)} onClose={onClosePartDetail} />;
  }

  return null;
}

const panelStyle: React.CSSProperties = {
  position: 'absolute', top: 56, right: 12, width: 220, background: 'rgba(255,255,255,.95)',
  borderRadius: 8, padding: '10px 12px', boxShadow: '0 4px 16px rgba(0,0,0,.12)', fontSize: 12, lineHeight: 1.8,
};

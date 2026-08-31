import type { FrameSpec, CenterColumnType } from '../engine/types';
import { Section } from './PanelSection';

/** 中柱子组件（两列特例，三列+升级用 PartitionsConfig） */
export function CenterColumnConfig({ cc, onChange }: {
  cc: NonNullable<FrameSpec['centerColumn']>;
  onChange: (patch: Partial<typeof cc>) => void;
}) {
  if (!cc?.left && !cc?.right) return null;
  const inputStyle = { width: '100%', marginTop: 2, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10 } as const;
  return (
    <Section title="中柱分区" icon="▐▌" defaultOpen={true}>
      <div style={{ marginBottom: 8 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 2 }}>
          <span style={{ fontSize: 10, color: '#6b7280' }}>中柱位置</span>
          <span style={{ fontSize: 11, color: '#3769b2', fontWeight: 600 }}>{Math.round(cc.offsetRatio * 100)}%</span>
        </div>
        <input type="range" min={20} max={80} step={1} value={Math.round(cc.offsetRatio * 100)} onChange={(e) => onChange({ offsetRatio: Number(e.target.value) / 100 })} style={{ width: '100%', height: 3 }} />
      </div>
      <div style={{ display: 'flex', gap: 6 }}>
        <label style={{ flex: 1 }}>
          <span style={{ fontSize: 10, color: '#8a90a0' }}>左列</span>
          <select value={cc.left?.type ?? ''} onChange={(e) => onChange({ left: e.target.value === '' ? undefined : { type: e.target.value as 'drawer' | 'shelf' | 'cabinet', count: cc.left?.count ?? 2 } })} style={inputStyle}>
            <option value="">空</option>
            <option value="drawer">抽屉</option>
            <option value="shelf">隔板</option>
            <option value="cabinet">柜门</option>
          </select>
          {cc.left && <input type="number" min={1} max={6} value={cc.left.count} onChange={(e) => onChange({ left: { ...cc.left, count: Number(e.target.value) || 1 } as CenterColumnType })} style={inputStyle} />}
          {cc.left?.type === 'cabinet' && (
            <select value={cc.left.hinge ?? 'left'} onChange={(e) => onChange({ left: { ...cc.left, hinge: e.target.value as 'left' | 'right' } as CenterColumnType })} style={inputStyle}>
              <option value="left">左铰右开</option><option value="right">右铰左开</option>
            </select>
          )}
        </label>
        <label style={{ flex: 1 }}>
          <span style={{ fontSize: 10, color: '#8a90a0' }}>右列</span>
          <select value={cc.right?.type ?? ''} onChange={(e) => onChange({ right: e.target.value === '' ? undefined : { type: e.target.value as 'drawer' | 'shelf' | 'cabinet', count: cc.right?.count ?? 2 } })} style={inputStyle}>
            <option value="">空</option>
            <option value="drawer">抽屉</option>
            <option value="shelf">隔板</option>
            <option value="cabinet">柜门</option>
          </select>
          {cc.right && <input type="number" min={1} max={6} value={cc.right.count} onChange={(e) => onChange({ right: { ...cc.right, count: Number(e.target.value) || 1 } as CenterColumnType })} style={inputStyle} />}
          {cc.right?.type === 'cabinet' && (
            <select value={cc.right.hinge ?? 'left'} onChange={(e) => onChange({ right: { ...cc.right, hinge: e.target.value as 'left' | 'right' } as CenterColumnType })} style={inputStyle}>
              <option value="left">左铰右开</option><option value="right">右铰左开</option>
            </select>
          )}
        </label>
      </div>
    </Section>
  );
}

import type { FrameModel, ModelStatus } from '../engine/types';
import type { KnowledgeBase } from '../knowledge/types';
import type { NestingResult } from '../engine/nesting';
import type { AssemblyStep } from '../engine/assembly';

const LEVEL_STYLE: Record<string, { color: string; bg: string; icon: string }> = {
  error: { color: '#c0392b', bg: '#fdf0ee', icon: '✖' },
  warn: { color: '#b7791f', bg: '#fffbeb', icon: '⚠' },
  info: { color: '#2b6cb0', bg: '#ebf4ff', icon: 'ℹ' },
  pass: { color: '#2f855a', bg: '#f0fff4', icon: '✓' },
};

interface CompareA {
  spec: import('../engine/types').FrameSpec;
  total: number;
  weightKg: number | null;
  members: number;
  status: ModelStatus;
}

/** 右侧栏结果面板：方案对比 + 校验 + 切割清单 + 下料 + 板材 + 价格 + 装配 */
export function ResultPanel({
  model, kb, nesting, assembly, compareA, levelStyle: levelStyleProp,
  highlightedPartNo, highlightedCheck, warnings,
  onHighlightPart, onHighlightCheck, onCompare, onClearCompare, onRestoreCompare,
}: {
  model: FrameModel;
  kb: KnowledgeBase;
  nesting: NestingResult | null;
  assembly: AssemblyStep[];
  compareA: CompareA | null;
  levelStyle?: typeof LEVEL_STYLE;
  highlightedPartNo: string | null;
  highlightedCheck: string | null;
  warnings: string[];
  onHighlightPart: (partNo: string | null) => void;
  onHighlightCheck: (ruleId: string | null) => void;
  onCompare: () => void;
  onClearCompare: () => void;
  onRestoreCompare: () => void;
}) {
  const ls = levelStyleProp ?? LEVEL_STYLE;

  return (
    <div style={{ padding: 12, overflowY: 'auto', fontSize: 12, lineHeight: 1.6 }}>
      {/* 方案 A/B 对比 */}
      {compareA ? (
        <div style={{ background: '#f0f6ff', border: '1px solid #c9dcf5', borderRadius: 5, padding: '6px 8px', marginBottom: 8, fontSize: 11 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 3 }}>
            <b style={{ color: '#1e5eb2' }}>⚖ 对比 A 已定格</b>
            <span>
              <span onClick={onRestoreCompare} style={{ cursor: 'pointer', color: '#1e6fff', marginRight: 8 }}>恢复A</span>
              <span onClick={onClearCompare} style={{ cursor: 'pointer', color: '#c0392b' }}>清除</span>
            </span>
          </div>
          {([
            ['价格', `¥${compareA.total.toFixed(0)}`, `¥${model.totals.cost.total.toFixed(0)}`, model.totals.cost.total - compareA.total, (d: number) => `¥${Math.abs(d).toFixed(0)}`],
            ['重量', compareA.weightKg != null ? `${compareA.weightKg.toFixed(1)}kg` : '?', model.totals.weightKg != null ? `${model.totals.weightKg.toFixed(1)}kg` : '?', (model.totals.weightKg ?? 0) - (compareA.weightKg ?? 0), (d: number) => `${Math.abs(d).toFixed(1)}kg`],
            ['构件', `${compareA.members}根`, `${model.totals.memberCount}根`, model.totals.memberCount - compareA.members, (d: number) => `${Math.abs(d)}根`],
          ] as const).map(([label, a, b, d, fmt]) => (
            <div key={label} style={{ display: 'flex', justifyContent: 'space-between' }}>
              <span style={{ color: '#666' }}>{label}</span>
              <span>A {a} → 当前 {b}{Math.abs(d) > 0.05 && <b style={{ color: d > 0 ? '#c0392b' : '#2f855a', marginLeft: 4 }}>{d > 0 ? '↑' : '↓'}{fmt(d)}</b>}</span>
            </div>
          ))}
          <div style={{ display: 'flex', justifyContent: 'space-between' }}>
            <span style={{ color: '#666' }}>状态</span><span>A {compareA.status} → {model.status}</span>
          </div>
        </div>
      ) : (
        <button onClick={onCompare}
          title="定格当前方案为对比基准 A，之后改参数实时看价格/重量/构件差值，可一键回滚"
          style={{ width: '100%', marginBottom: 8, padding: '4px 0', border: '1px dashed #c9d2e0', borderRadius: 5, background: '#fff', color: '#3769b2', cursor: 'pointer', fontSize: 11 }}>⚖ 定格当前方案为对比 A</button>
      )}

      {/* 警告 */}
      {warnings.map((w) => (
        <div key={w} style={{ display: 'flex', gap: 6, alignItems: 'baseline', color: '#b7791f', borderLeft: '2px solid #b7791f', padding: '4px 6px 4px 8px', marginBottom: 4, fontSize: 11, lineHeight: 1.5 }}><span style={{ fontWeight: 700 }}>⚠</span><span>{w}</span></div>
      ))}

      {/* 结构校验 */}
      <h3 className="rp-h" style={{ marginTop: 0 }}>结构校验</h3>
      {model.checks.reduce<{ check: typeof model.checks[number]; count: number }[]>((acc, c) => {
        // 同规则同文案合并计数，去重刷屏（板材类提示逐板产生）
        const dup = acc.find((g) => g.check.ruleId === c.ruleId && g.check.message === c.message && g.check.level === c.level);
        if (dup) dup.count += 1; else acc.push({ check: c, count: 1 });
        return acc;
      }, []).map(({ check: c, count }, i) => {
        const st = ls[c.level];
        const hasMembers = c.memberIds != null && c.memberIds.length > 0;
        const focused = highlightedCheck === c.ruleId;
        return (
          <div key={i} onClick={() => hasMembers && onHighlightCheck(focused ? null : c.ruleId)} style={{
            display: 'flex', gap: 6, alignItems: 'baseline', padding: '4px 6px 4px 8px', marginBottom: 1, fontSize: 11, lineHeight: 1.5,
            borderLeft: `2px solid ${st.color}`, background: focused ? st.bg : 'transparent', borderRadius: '0 3px 3px 0',
            cursor: hasMembers ? 'pointer' : 'default', color: 'var(--c-text-secondary)',
          }}>
            <span style={{ color: st.color, fontWeight: 700, flexShrink: 0 }}>{st.icon}</span>
            <span style={{ minWidth: 0 }}>
              <b style={{ color: st.color, fontFamily: 'var(--font-mono)', fontWeight: 600, fontSize: 10 }}>{c.ruleId}</b> {c.message}
              {count > 1 && <span style={{ fontSize: 9, marginLeft: 4, opacity: 0.6, fontFamily: 'var(--font-mono)' }}>×{count}</span>}
              {hasMembers && <span style={{ fontSize: 9, marginLeft: 4, opacity: 0.6 }}>●高亮</span>}
            </span>
          </div>
        );
      })}

      {/* 切割清单 */}
      <h3 className="rp-h">切割清单</h3>
      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11 }}>
        <thead><tr style={{ borderBottom: '1px solid #d8dce2', color: '#666' }}><th style={{ padding: '3px 0' }}>件号</th><th style={{ textAlign: 'right' }}>长度</th><th style={{ textAlign: 'right' }}>数量</th></tr></thead>
        <tbody>
          {model.cutList.map((c) => (
            <tr key={c.partNo} onClick={() => onHighlightPart(highlightedPartNo === c.partNo ? null : c.partNo)} title="点击高亮对应构件" style={{ borderBottom: '1px solid #f0f2f5', cursor: 'pointer', background: highlightedPartNo === c.partNo ? '#e8f4ff' : 'transparent' }}>
              <td style={{ padding: '3px 0', color: '#1e6fff', textDecoration: 'underline', fontFamily: 'var(--font-mono)' }}>{c.partNo}</td><td style={{ textAlign: 'right', fontFamily: 'var(--font-mono)' }}>{c.length}</td><td style={{ textAlign: 'right', fontFamily: 'var(--font-mono)' }}>×{c.qty}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {/* 下料方案 */}
      {nesting && (
        <>
          <h3 className="rp-h">下料方案</h3>
          <div style={{ fontSize: 11, color: '#555', marginBottom: 3 }}>原料 {nesting.stockLengthMm}mm × {nesting.totalStockBars} 根 · 利用率 {(nesting.utilization * 100).toFixed(1)}%</div>
          {nesting.bars.map((b, i) => (
            <NestingBar key={i} bar={b} stock={nesting.stockLengthMm} highlightedPartNo={highlightedPartNo} onHighlight={onHighlightPart} />
          ))}
        </>
      )}

      {/* 板材清单 */}
      {model.panelList.length > 0 && (
        <>
          <h3 className="rp-h">板材清单</h3>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11 }}>
            <thead><tr style={{ borderBottom: '1px solid #d8dce2', color: '#666' }}><th style={{ padding: '3px 0', textAlign: 'left' }}>件号</th><th style={{ textAlign: 'left' }}>材质</th><th style={{ textAlign: 'right' }}>长×宽×厚</th><th style={{ textAlign: 'right' }}>重量</th><th style={{ textAlign: 'right' }}>数量</th></tr></thead>
            <tbody>
              {model.panelList.map((p) => {
                const kgPerM2 = kb.panels[p.material]?.kgPerM2 ?? 10;
                const wt = ((p.size[0] / 1000) * (p.size[1] / 1000) * kgPerM2 * p.qty);
                const dim = (v: number) => Math.round(v * 10) / 10; // 剪掉浮点残渣
                return (
                  <tr key={p.partNo} style={{ borderBottom: '1px solid #f0f2f5' }}>
                    <td style={{ padding: '3px 0', fontFamily: 'var(--font-mono)' }}>{p.partNo}</td><td>{p.materialName}</td><td style={{ textAlign: 'right', fontSize: 10, fontFamily: 'var(--font-mono)' }}>{dim(p.size[0])}×{dim(p.size[1])}×{dim(p.size[2])}</td><td style={{ textAlign: 'right', fontFamily: 'var(--font-mono)' }}>{wt.toFixed(1)}kg</td><td style={{ textAlign: 'right', fontFamily: 'var(--font-mono)' }}>×{p.qty}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <div style={{ fontSize: 10, color: '#999', marginTop: '3px' }}>板材总重 {model.panelList.reduce((s, p) => { const k = kb.panels[p.material]?.kgPerM2 ?? 10; return s + (p.size[0] / 1000) * (p.size[1] / 1000) * k * p.qty; }, 0).toFixed(1)}kg · {model.panelList.map((p) => p.holeNote).join(' · ')}</div>
        </>
      )}

      {/* 价格明细 */}
      <h3 className="rp-h">价格明细</h3>
      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11 }}>
        <tbody>
          {([['型材', model.totals.cost.profile], ['板材', model.totals.cost.panels], ['连接件', model.totals.cost.connectors], ['紧固件', model.totals.cost.fasteners], ['加工', model.totals.cost.machining], ['附件', model.totals.cost.accessories]] as const).filter(([, v]) => v > 0).map(([label, v]) => (
            <tr key={label} style={{ borderBottom: '1px solid #f0f2f5' }}><td style={{ padding: '2px 0', color: '#666' }}>{label}</td><td style={{ textAlign: 'right', fontFamily: 'var(--font-mono)' }}>¥{v.toFixed(2)}</td></tr>
          ))}
          <tr><td style={{ padding: '3px 0', fontWeight: 600 }}>合计</td><td style={{ textAlign: 'right', fontWeight: 600, fontFamily: 'var(--font-mono)' }}>¥{model.totals.cost.total.toFixed(2)}</td></tr>
        </tbody>
      </table>

      {/* 装配步骤 */}
      {assembly.length > 0 && (
        <details style={{ marginTop: 8 }}>
          <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600 }}>装配步骤（{assembly.length} 步）</summary>
          {assembly.map((s) => (
            <div key={s.step} style={{ padding: '4px 0', borderBottom: '1px solid #f0f2f5', fontSize: 11 }}>
              <b>{s.step}. {s.title}</b>
              {s.parts.length > 0 && <div style={{ color: '#555' }}>用件：{s.parts.join('、')}</div>}
              {s.note && <div style={{ color: '#999', fontSize: 10 }}>{s.note}</div>}
            </div>
          ))}
        </details>
      )}
    </div>
  );
}

/** 单根原料排布条 */
function NestingBar({ bar, stock, highlightedPartNo, onHighlight }: {
  bar: import('../engine/nesting').StockBar;
  stock: number;
  highlightedPartNo: string | null;
  onHighlight: (partNo: string | null) => void;
}) {
  const palette = ['#5b8ff9', '#5ad8a6', '#f6bd16', '#e8684a', '#6dc8ec', '#9270ca', '#ff9d4d', '#269a99'];
  const colorOf = (partNo: string) => palette[(parseInt(partNo.slice(1)) || 0) % palette.length];
  return (
    <div style={{ padding: '3px 0', borderBottom: '1px solid #f0f2f5' }}>
      <div style={{ display: 'flex', height: 16, borderRadius: 3, overflow: 'hidden', border: '1px solid #d8dce2', background: '#f5f6f8' }}>
        {bar.cuts.map((c, j) => (
          <div key={j} onClick={() => onHighlight(highlightedPartNo === c.partNo ? null : c.partNo)}
            title={`${c.partNo} ${c.length}mm（点击高亮构件）`}
            style={{ width: `${(c.length / stock) * 100}%`, background: colorOf(c.partNo), borderRight: '1px solid rgba(255,255,255,.7)',
              fontSize: 8, color: '#fff', textAlign: 'center', lineHeight: '16px', overflow: 'hidden', whiteSpace: 'nowrap', cursor: 'pointer',
              outline: highlightedPartNo === c.partNo ? '2px solid #1e2a3a' : 'none', outlineOffset: -2 }}>
            {c.length >= stock * 0.06 ? c.partNo : ''}
          </div>
        ))}
      </div>
      <div style={{ fontSize: 10, color: '#999', marginTop: 1 }}> · {bar.cuts.length} 件 · 余料 {bar.remnantMm}mm</div>
    </div>
  );
}

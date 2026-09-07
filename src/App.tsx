import { useEffect, useMemo, useRef, useState } from 'react';
import { loadKnowledgeBase } from './knowledge/loader';
import { generateFrame } from './engine/generate';
import { selectSectionFixedPoint } from './engine/select';
import { getApiKey } from './engine/extract';
import { type IntentResult } from './engine/intent';
import { nestCutList } from './engine/nesting';
import { download, downloadCsv, assemblyText, dxfBlob, cutListRows, bomRows, tolOf } from './app/use-cases/exports';
import { runIntentTurn } from './app/use-cases/intent-turn';
import { presetSpec } from './app/use-cases/presets';
import { manufacturingGate } from './app/use-cases/export-gate';
import { DRAFT_KEY, MAX_PROJECT_BYTES, parseProject, projectText, restoreDraft, type Draft, type ChatMsg } from './app/use-cases/project';
import { readStored, writeStored } from './app/use-cases/storage';
import { memberLengthTarget, resizeMember, sectionPatch } from './app/use-cases/manual-edit';
import { buildAssemblySteps } from './engine/assembly';
import type { FrameSpec, ModelStatus } from './engine/types';
import { Viewer, type RenderMember, type RenderJoint, type RenderMachining, type RenderPanel, type RenderAccessory, type RenderMountPoint, type RenderDim, type RenderBubble, type Selection } from './viewer/Viewer';
import { Section } from './components/PanelSection';
import { PartitionsConfig } from './components/PartitionsConfig';
import { CenterColumnConfig } from './components/CenterColumnConfig';
import { SelectionDetail } from './components/SelectionDetail';
import { ResultPanel } from './components/ResultPanel';
import { ApiKeySettings } from './components/ApiKeySettings';

type ViewMode = 'appearance' | 'structure' | 'drawing';

const FIELD_NAMES: Record<string, string> = {
  width: '总宽', depth: '总深', height: '总高', shelfCount: '隔板层数', loadKg: '载荷',
  loadType: '载荷分布', scene: '场景', highRisk: '高风险', mobility: '移动性',
  workbenchDeskTopHeightMm: '主桌面高度', workbenchUpperShelfDepthRatio: '上层浅搁板深度占比',
  sectionId: '截面', connectorId: '连接件', topPanel: '顶面板', shelfPanel: '隔板材质', bottomPanel: '底板', doorPanel: '门板',
  hangRail: '挂杆横轨', brace: '斜撑', drawerCount: '抽屉层数', ledStrip: 'LED灯条', profileColor: '型材颜色',
};

export default function App() {
  const kb = useMemo(() => loadKnowledgeBase(), []);
  const restored = useMemo(() => restoreDraft(kb), [kb]);
  const draft = restored.draft;
  const [spec, setSpec] = useState<FrameSpec>(draft?.spec ?? presetSpec('💻 电脑桌'));
  const [hasActivePlan, setHasActivePlan] = useState(draft?.hasActivePlan ?? false);
  const [saveEnabled, setSaveEnabled] = useState(!restored.error);
  const [storageError, setStorageError] = useState<string | null>(restored.error);
  const [projectNotice, setProjectNotice] = useState<string | null>(null);
  const projectInput = useRef<HTMLInputElement>(null);
  const planRevision = useRef(0);
  const aiRequest = useRef<AbortController | null>(null);
  useEffect(() => () => aiRequest.current?.abort(), []);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [mode, setMode] = useState<ViewMode>('appearance');
  // 爆炸图系数 0~1：从形心乘性外扩（CAD 标准做法），图纸模式不可用
  const [explodeK, setExplodeK] = useState(0);
  const [aiText, setAiText] = useState('');
  const [aiBusy, setAiBusy] = useState(false);
  const [aiError, setAiError] = useState<string | null>(null);
  const [aiResult, setAiResult] = useState<IntentResult | null>(draft?.intent ? { ...draft.intent, spec: draft.spec, unsupported: draft.unsupported } : null);
  const [chat, setChat] = useState<ChatMsg[]>(draft?.chat ?? []);
  const [manualChanges, setManualChanges] = useState<Map<string, string>>(new Map(draft?.manual ?? []));
  const [unsupportedSaved, setUnsupportedSaved] = useState<string[]>(draft?.unsupported ?? []);
  const [lastProductType, setLastProductType] = useState<string | null>(draft?.productType ?? null);
  const [hasKey, setHasKey] = useState(() => !!getApiKey());
  const [leftOpen, setLeftOpen] = useState(true);
  const [rightOpen, setRightOpen] = useState(true);
  const [compactPane, setCompactPane] = useState<'parameters' | 'viewer' | 'results'>('viewer');
  const [fitSeq, setFitSeq] = useState(0);
  // 深色模式（22号 P2）：整站反色+色相回旋，3D 画布二次反色还原真实渲染色
  const [dark, setDark] = useState(() => readStored('suigou_dark').value === '1');
  useEffect(() => { writeStored('suigou_dark', dark ? '1' : '0'); }, [dark]);
  // 方案 A/B 对比（22号 P2）：定格当前方案为 A，改参后与当前方案差值对比，可一键回滚
  const [compareA, setCompareA] = useState<{ spec: FrameSpec; total: number; weightKg: number | null; members: number; status: ModelStatus } | null>(null);

  const currentDraft = (): Draft => ({ spec, chat: chat.slice(-100), manual: [...manualChanges],
    unsupported: aiResult?.unsupported ?? unsupportedSaved, productType: lastProductType ?? undefined, hasActivePlan,
    intent: aiResult ? { assumptions: aiResult.assumptions, questions: aiResult.questions, riskFlags: aiResult.riskFlags } : undefined });
  useEffect(() => {
    if (!saveEnabled) return;
    setStorageError(writeStored(DRAFT_KEY, JSON.stringify(currentDraft())));
  }, [spec, chat, manualChanges, aiResult, unsupportedSaved, lastProductType, hasActivePlan, saveEnabled]);
  useEffect(() => {
    if (!storageError) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [storageError]);

  const replaceProject = (next: Draft) => {
    aiRequest.current?.abort(); aiRequest.current = null; setAiBusy(false);
    planRevision.current++;
    setSpec(next.spec); setChat(next.chat); setManualChanges(new Map(next.manual));
    setUnsupportedSaved(next.unsupported); setLastProductType(next.productType ?? null);
    setAiResult(next.intent ? { ...next.intent, spec: next.spec, unsupported: next.unsupported } : null);
    setHasActivePlan(next.hasActivePlan); setSaveEnabled(true); setAiText(''); setAiError(null);
    setSelection(null); setCompareA(null); setExplodeK(0); setPartDetail(null); setHighlightedPartNo(null); setHighlightedCheck(null);
    setFitSeq(n => n + 1);
  };
  const startPreset = (label: string) => {
    if ((hasActivePlan || chat.length) && !confirm('替换当前方案并清除旧对话及锁定？需要保留时请先下载方案备份。')) return;
    replaceProject({ spec: presetSpec(label), chat: [], manual: [], unsupported: [], hasActivePlan: true });
    setProjectNotice('已打开新方案，旧对话及锁定已清除。');
  };
  const exportProject = () => {
    try {
      download(`随构方案-${spec.width}x${spec.depth}x${spec.height}.json`, new Blob([projectText(currentDraft(), kb)], { type: 'application/json' }));
      setProjectNotice('方案备份已下载（含参数与对话，不含 API Key）。');
    } catch (e) { setProjectNotice((e as Error).message); }
  };
  const importProject = async (file: File) => {
    const revision = planRevision.current;
    try {
      if (file.size > MAX_PROJECT_BYTES) throw new Error('方案文件超过 512KB 限制。');
      const next = parseProject(await file.text(), kb);
      if (revision !== planRevision.current) throw new Error('读取期间方案已修改，请重新选择文件。');
      if (!confirm('导入将替换当前参数及对话。已下载备份或不需要保留当前方案？')) return;
      replaceProject(next);
      setProjectNotice('方案已恢复，尺寸保持原样；请查看当前知识库的校验结果。');
    } catch (e) { setProjectNotice(`导入失败：${(e as Error).message} 当前方案未改变。`); }
  };

  /** AI 意图一轮（用例逻辑在 app/use-cases/intent-turn.ts）：UI 只负责状态更新 */
  const runIntent = async () => {
    if (!aiText.trim() || aiRequest.current) return;
    const userMsg = aiText.trim();
    const revision = planRevision.current;
    const controller = new AbortController();
    aiRequest.current = controller;
    setAiBusy(true);
    setAiError(null);
    setAiText('');
    try {
      const turn = await runIntentTurn({
        userMsg, chat, spec, hasActivePlan,
        unsupportedSaved, manualChanges, lastProductType,
      }, kb, controller.signal);
      if (aiRequest.current !== controller || controller.signal.aborted) return;
      if (revision !== planRevision.current) {
        setAiError('方案已发生修改，本次 AI 结果未应用。请重新发送。');
        setAiText(text => text || userMsg); return;
      }
      planRevision.current++;
      setLastProductType(turn.productType);
      setManualChanges(turn.nextManual);
      setSpec(turn.guarded);
      setHasActivePlan(true); setSaveEnabled(true);
      setAiResult(turn.result);
      if (turn.newProduct || turn.result.unsupported.length) setUnsupportedSaved(turn.result.unsupported);
      setChat((c) => [...c, { role: 'user', text: userMsg }, { role: 'ai', text: turn.aiReply }].slice(-100) as ChatMsg[]);
      setSelection(null);
    } catch (e) {
      if (aiRequest.current !== controller) return;
      setAiError((e as Error).message);
      setAiText(text => text || userMsg);
    } finally {
      if (aiRequest.current === controller) { aiRequest.current = null; setAiBusy(false); }
    }
  };

  const result = useMemo(() => {
    try {
      return { model: generateFrame(spec, kb), error: null };
    } catch (e) {
      return { model: null, error: (e as Error).message };
    }
  }, [spec, kb]);

  const items: RenderMember[] = useMemo(() => {
    if (!result.model) return [];
    return result.model.members.map((m) => ({
      id: m.id, role: m.role, section: kb.sections.find((s) => s.section.id === m.sectionId)!.section,
      length: m.length, position: m.position, axis: m.axis, tilt: m.tilt, partNo: m.partNo,
    }));
  }, [result, kb]);

  // 爆炸位移：newPos = center + (pos - center) × (1 + k)，Y 向加权拉开层次
  const explode = explodeK > 0 && mode !== 'drawing' ? explodeK : 0;
  const explodePos = useMemo(() => {
    const cy = spec.height / 2;
    return (p: [number, number, number]): [number, number, number] => explode === 0 ? p : [
      p[0] * (1 + explode * 0.9),
      cy + (p[1] - cy) * (1 + explode * 1.5),
      p[2] * (1 + explode * 0.9),
    ];
  }, [explode, spec.height]);
  const shownItems = useMemo(() => explode === 0 ? items
    : items.map((m) => ({ ...m, position: explodePos(m.position) })), [items, explode, explodePos]);

  const joints: RenderJoint[] = useMemo(() => {
    if (!result.model) return [];
    const sec = kb.sections.find((s) => s.section.id === result.model!.spec.sectionId)!.section;
    return result.model.joints.map((j) => {
      const conn = kb.connectors.find((c) => c.connector.id === j.connectorId)!.connector;
      return { id: j.id, connectorId: j.connectorId, position: j.position, beamAxis: j.beamAxis, outward: j.outward, ySide: j.ySide, hidden: conn.visibility === 'hidden', size: sec.size[0], category: conn.category };
    });
  }, [result, kb]);
  // 爆炸时连接件跟随所属梁位移（角码装在梁端的装配语义）
  const shownJoints = useMemo(() => {
    if (explode === 0 || !result.model) return joints;
    const memberPos = new Map(result.model.members.map((m) => [m.id, m.position]));
    return joints.map((j, i) => {
      const bp = memberPos.get(result.model!.joints[i].beamMemberId);
      if (!bp) return j;
      const ep = explodePos(bp);
      return { ...j, position: [j.position[0] + ep[0] - bp[0], j.position[1] + ep[1] - bp[1], j.position[2] + ep[2] - bp[2]] as [number, number, number] };
    });
  }, [joints, explode, explodePos, result]);

  const machining: RenderMachining[] = useMemo(() => {
    if (!result.model) return [];
    return result.model.machining.flatMap((m) =>
      m.discs.map((disc) => ({ position: disc.position, axis: disc.axis, dir: disc.dir, d: disc.d, D: disc.D })));
  }, [result]);

  const panels: RenderPanel[] = useMemo(() => {
    if (!result.model) return [];
    return result.model.panels.map((p) => ({ id: p.id, material: p.material, boxSize: p.boxSize, position: p.position, mode: p.mode }));
  }, [result]);
  const shownPanels = useMemo(() => explode === 0 ? panels
    : panels.map((p) => ({ ...p, position: explodePos(p.position) })), [panels, explode, explodePos]);

  const accessories: RenderAccessory[] = useMemo(() => {
    if (!result.model) return [];
    return result.model.accessories.map((a) => ({ kind: a.kind, position: a.position, lengthMm: a.lengthMm, boxSize: a.boxSize }));
  }, [result]);
  const shownAccessories = useMemo(() => {
    if (explode === 0 || !result.model) return accessories;
    // 爆炸时附件跟随宿主位移（合页/把手/磁吸跟门，拉手跟前脸，滑轨跟抽屉盒）
    const centers = new Map<string, [number, number, number]>();
    for (const p of result.model.panels) centers.set(p.id, p.position);
    for (const a of result.model.accessories) centers.set(a.id, a.position);
    return accessories.map((a, i) => {
      const hostId = result.model!.accessories[i]?.hostId;
      const hc = hostId ? centers.get(hostId) : undefined;
      if (!hc) return { ...a, position: explodePos(a.position) };
      const ep = explodePos(hc);
      return { ...a, position: [a.position[0] + ep[0] - hc[0], a.position[1] + ep[1] - hc[1], a.position[2] + ep[2] - hc[2]] as [number, number, number] };
    });
  }, [accessories, explode, explodePos, result]);

  const mountPoints: RenderMountPoint[] = useMemo(() => {
    if (!result.model) return [];
    const methodName: Record<string, string> = { 't-nut-screw': 'T型螺母+螺栓', 'gasket-clamp': '胶垫+压条', 'shelf-support': '层板托平嵌', 'corner-flat': '平面直角件', 'caster-stem': '丝杆拧入', 'foot-stem': '地脚拧入', 'drawer-slide': '抽屉轨道' };
    return result.model.mounts.flatMap((m, i) => m.points.map((p) => ({
      position: p, label: `M${i + 1}`,
      note: `${methodName[m.method] ?? m.method}｜${m.fasteners.map((f) => `${f.sku}×${f.qty}`).join(' ')}｜${m.note}`,
    })));
  }, [result]);

  const warnMemberIds = useMemo(() => {
    if (!result.model) return [];
    return [...new Set(result.model.checks
      .filter((c) => (c.level === 'error' || c.level === 'warn') && c.memberIds)
      .flatMap((c) => c.memberIds!))];
  }, [result]);

  // 校验条目点击 → 高亮关联构件（取第一个构件的件号）
  const memberById = useMemo(() => {
    const m = new Map<string, string>();
    if (result.model) for (const mem of result.model.members) m.set(mem.id, mem.partNo ?? '');
    return m;
  }, [result]);

  const recommendation = useMemo(() => {
    if (kb.sections.find(s => s.section.id === spec.sectionId)?.section.shape === 'round' || spec.beamSectionId || spec.centerColumn || spec.partitions) return null;
    const r = selectSectionFixedPoint({ width: spec.width, depth: spec.depth, loadKg: spec.loadKg, loadType: spec.loadType, highRisk: spec.highRisk, vibration: spec.vibration, precision: spec.scene === 'precision' }, kb);
    return r.use !== spec.sectionId ? r : null;
  }, [spec, kb]);

  const nesting = useMemo(() => (result.model ? nestCutList(result.model.cutList, kb) : null), [result, kb]);
  const assembly = useMemo(() => (result.model ? buildAssemblySteps(result.model, kb) : []), [result, kb]);

  const exportAssembly = () => {
    if (!model || !exportGate()) return;
    download('装配说明.txt', new Blob(['\ufeff' + assemblyText(spec, model, assembly)], { type: 'text/plain;charset=utf-8' }));
  };

  const exportDxf = () => {
    if (!model || !exportGate()) return;
    download('加工图.dxf', dxfBlob(spec, model, kb));
  };

  const [stepBusy, setStepBusy] = useState(false);
  const exportStep = async () => {
    if (!model || !exportGate() || stepBusy) return;
    setStepBusy(true);
    try {
      const { exportStepBlob } = await import('./export/step');
      const blob = await exportStepBlob(model, kb);
      download('方案模型.step', blob);
    } catch (e) {
      alert(`STEP 导出失败：${(e as Error).message}`);
    } finally {
      setStepBusy(false);
    }
  };

  const set = (patch: Partial<FrameSpec>) => {
    planRevision.current++;
    setHasActivePlan(true); setSaveEnabled(true);
    setSpec((s) => {
      const next = { ...s, ...patch };
      if (next.scene === 'workbench') {
        if (next.workbenchDeskTopHeightMm == null) next.workbenchDeskTopHeightMm = 740;
        if (next.workbenchLowerZoneRatio == null) next.workbenchLowerZoneRatio = 0.62;
        if (next.workbenchUpperShelfDepthRatio == null) next.workbenchUpperShelfDepthRatio = 0.55;
      }
      return next;
    });
    if (chat.length > 0) {
      setManualChanges((mc) => {
        const next = new Map(mc);
        for (const [k, v] of Object.entries(patch)) {
          next.set(k, `${FIELD_NAMES[k] ?? k}=${v}`);
        }
        return next;
      });
    }
  };
  const model = result.model;

  const selectedMember = selection?.type === 'member' ? items.find((i) => i.id === selection.id) ?? null : null;
  const selectedJoint = selection?.type === 'joint' && model ? model.joints.find((j) => j.id === selection.id) ?? null : null;
  const selectedConnector = selectedJoint ? kb.connectors.find((c) => c.connector.id === selectedJoint.connectorId) ?? null : null;
  const selectedPanel = selection?.type === 'panel' && model ? model.panels.find((p) => p.id === selection.id) ?? null : null;

  const dims: RenderDim[] = useMemo(() => {
    const out: RenderDim[] = [];
    const { width: W, depth: D, height: H } = spec;
    // 尺寸标注仅图纸模式显示（外观模式保持干净看造型）
    if (mode === 'drawing') {
      out.push({ a: [-W / 2, 2, D / 2], b: [W / 2, 2, D / 2], offset: [0, 0, 110], label: `W ${W}` });
      out.push({ a: [W / 2, 2, D / 2], b: [W / 2, 2, -D / 2], offset: [110, 0, 0], label: `D ${D}` });
      out.push({ a: [-W / 2, 0, -D / 2], b: [-W / 2, H, -D / 2], offset: [-110, 0, 0], label: `H ${H}` });
    }
    if (selectedMember) {
      const s = selectedMember.section.size[0];
      const along: [number, number, number] = selectedMember.axis === 'x' ? [1, 0, 0] : selectedMember.axis === 'y' ? [0, 1, 0] : [0, 0, 1];
      const p = selectedMember.position;
      const off: [number, number, number] = selectedMember.axis === 'y' ? [Math.sign(p[0] || 1) * s * 1.6, 0, 0] : [0, s * 1.6, 0];
      out.push({
        a: [p[0] - along[0] * selectedMember.length / 2, p[1] - along[1] * selectedMember.length / 2, p[2] - along[2] * selectedMember.length / 2],
        b: [p[0] + along[0] * selectedMember.length / 2, p[1] + along[1] * selectedMember.length / 2, p[2] + along[2] * selectedMember.length / 2],
        offset: off, label: `${selectedMember.length} mm`,
      });
    }
    // 面板选中时显示尺寸（长×宽两条尺寸线，统一偏移 60mm）
    if (selectedPanel) {
      const sp = selectedPanel.position;
      const sx = selectedPanel.boxSize[0], sy = selectedPanel.boxSize[1], sz = selectedPanel.boxSize[2];
      const off = 60;   // 统一偏移距离，与主尺寸链一致
      if (sy < sx && sy < sz) {
        // 水平板（厚度沿 Y）：长(X)前伸、宽(Z)左伸
        out.push({ a: [sp[0] - sx / 2, sp[1], sp[2] - sz / 2], b: [sp[0] + sx / 2, sp[1], sp[2] - sz / 2], offset: [0, 0, -off], label: `${sx}` });
        out.push({ a: [sp[0] - sx / 2, sp[1], sp[2] - sz / 2], b: [sp[0] - sx / 2, sp[1], sp[2] + sz / 2], offset: [-off, 0, 0], label: `${sz}` });
      } else {
        // 竖直板（厚度沿 Z）：宽(X)右伸、高(Y)上伸
        out.push({ a: [sp[0] - sx / 2, sp[1] - sy / 2, sp[2]], b: [sp[0] + sx / 2, sp[1] - sy / 2, sp[2]], offset: [off, 0, 0], label: `${sx}` });
        out.push({ a: [sp[0] - sx / 2, sp[1] - sy / 2, sp[2]], b: [sp[0] - sx / 2, sp[1] + sy / 2, sp[2]], offset: [0, off, 0], label: `${sy}` });
      }
    }
    return out;
  }, [mode, spec, model, selectedMember, selectedPanel, kb]);

  const bubbles: RenderBubble[] = useMemo(() => {
    if (mode !== 'drawing' || !model) return [];
    const seen = new Set<string>();
    const out: RenderBubble[] = [];
    for (const m of model.members) {
      if (!m.partNo || seen.has(m.partNo)) continue;
      seen.add(m.partNo);
      out.push({ position: [m.position[0], m.position[1], m.position[2]], label: m.partNo });
    }
    return out;
  }, [mode, model]);

  const [partDetail, setPartDetail] = useState<string | null>(null);
  const [highlightedPartNo, setHighlightedPartNo] = useState<string | null>(null);
  const [highlightedCheck, setHighlightedCheck] = useState<string | null>(null);

  const commitLength = (raw: string) => {
    if (!selectedMember || !model) return;
    const newLen = Math.round(Number(raw));
    const member = model.members.find(m => m.id === selectedMember.id)!;
    try { set(resizeMember(model, member, newLen, kb)); }
    catch (e) { setProjectNotice((e as Error).message); }
  };
  const lengthTarget: Record<string, string> = { post: '总高 H 同步调整', 'beam-x': '总宽 W 同步调整', 'beam-z': '总深 D 同步调整' };

  const exportGate = (): boolean => {
    const gate = manufacturingGate(model);
    if (gate.blocked) { alert(gate.reason); return false; }
    const warnings = [...gate.warnings, ...(aiResult?.unsupported ?? unsupportedSaved).map(s => `未实现的需求：${s}`)];
    if (warnings.length) return confirm(`以下事项尚需复核：\n${warnings.join('\n')}\n\n文件仅供设计/试装参考，非承重认证。确认已知晓并继续导出？`);
    return true;
  };

  // 校验条目点击 → 高亮关联构件 + 相机飞向首个问题构件
  const [focusRequest, setFocusRequest] = useState<{ position: [number, number, number]; seq: number } | null>(null);
  useEffect(() => {
    if (highlightedCheck && result.model) {
      const check = result.model.checks.find((c) => c.ruleId === highlightedCheck);
      const firstMemberId = check?.memberIds?.[0];
      if (firstMemberId) {
        const partNo = memberById.get(firstMemberId);
        if (partNo) setHighlightedPartNo(partNo);
        const m = result.model.members.find((x) => x.id === firstMemberId);
        if (m) setFocusRequest((p) => ({ position: m.position, seq: (p?.seq ?? 0) + 1 }));
      }
    }
  }, [highlightedCheck, result, memberById]);

  // 键盘快捷键（Fusion 360 / Figma 式专业体验）
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.key === '1') setMode('appearance');
      else if (e.key === '2') setMode('structure');
      else if (e.key === '3') setMode('drawing');
      else if (e.key === 'r' || e.key === 'R') setSelection(null);
      else if (e.key === 'Escape') { setSelection(null); setHighlightedPartNo(null); setHighlightedCheck(null); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const exportCutList = () => {
    if (!model || !exportGate()) return;
    const { header, rows } = cutListRows(spec, model);
    downloadCsv('切割清单.csv', header, rows);
  };

  const exportBom = () => {
    if (!model || !exportGate()) return;
    const { header, rows } = bomRows(spec, model, kb);
    downloadCsv('BOM清单.csv', header, rows);
  };


  const errCount = model?.checks.filter((c) => c.level === 'error').length ?? 0;
  const warnCount = model?.checks.filter((c) => c.level === 'warn').length ?? 0;
  // 导出灰显引导（22号 P0#7）：hover 显示阻断原因，指引右栏校验定位修复
  const exportBlockReason = useMemo(() => {
    const gate = manufacturingGate(model);
    return gate.blocked ? gate.reason : null;
  }, [model]);

  const statusColor = model?.status === 'valid'
    ? { bg: 'var(--c-success-bg)', fg: 'var(--c-success)', icon: '✓', text: '规则通过' }
    : model?.status === 'needs-confirmation'
    ? { bg: 'var(--c-warning-bg)', fg: 'var(--c-warning)', icon: '⚠', text: `${warnCount} 警告` }
    : model?.status === 'invalid'
    ? { bg: 'var(--c-error-bg)', fg: 'var(--c-error)', icon: '✖', text: `${errCount} 错误` }
    : null;

  const exportDisabled = manufacturingGate(model).blocked;
  const exportBtnStyle = (disabled: boolean) => ({
    fontSize: 11, padding: '4px 8px', border: '1px solid var(--c-border)', borderRadius: 'var(--r-md)' as const,
    background: 'var(--c-surface-elevated)', color: disabled ? 'var(--c-text-muted)' : 'var(--c-text-secondary)',
    cursor: disabled ? 'not-allowed' as const : 'pointer' as const,
  });

  return (
    <div className={`workbench-root${dark ? ' dark-root' : ''}`} style={{ display: 'flex', flexDirection: 'column', width: '100%', height: '100dvh', background: 'var(--c-surface)' }}>
      {/* ═══════ 顶栏：品牌 + 预设 + 状态 + 导出 ═══════ */}
      <header style={{ minHeight: 44, display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8, rowGap: 4, padding: '4px 14px', background: 'var(--c-surface-elevated)', borderBottom: '1px solid var(--c-border)', flexShrink: 0, boxShadow: 'var(--shadow-sm)' }}>
        {/* 品牌：型材截面轮廓签名 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true" style={{ flexShrink: 0 }}>
            <path d="M3 8 L8 8 L8 3 L16 3 L16 8 L21 8 L21 16 L16 16 L16 21 L8 21 L8 16 L3 16 Z" stroke="var(--c-primary)" strokeWidth="1.8" fill="var(--c-primary-bg)" strokeLinejoin="round"/>
            <circle cx="12" cy="12" r="2.5" fill="var(--c-primary)"/>
          </svg>
          <div style={{ display: 'flex', flexDirection: 'column', lineHeight: 1.2 }}>
            <b style={{ fontSize: 14, fontWeight: 700, color: 'var(--c-text)', letterSpacing: '-0.01em' }}>随构</b>
            <span style={{ fontSize: 9, color: 'var(--c-text-muted)', letterSpacing: '0.02em' }}>SUIGOU</span>
          </div>
        </div>

        <div style={{ width: 1, height: 20, background: 'var(--c-border)', margin: '0 4px' }} />

        {/* 预设样例 */}
        <span style={{ fontSize: 9, letterSpacing: '0.1em', color: 'var(--c-text-muted)' }}>样例</span>
        <div style={{ display: 'flex', gap: 3 }}>
          {([['💻 电脑桌', '电脑桌'], ['📦 置物架', '置物架'], ['🗄️ 工具柜', '工具柜'], ['🛒 小推车', '小推车']] as const).map(([key, name]) => (
            <button key={key} onClick={() => startPreset(key)} style={{ padding: '4px 10px', border: '1px solid var(--c-border)', borderRadius: 'var(--r-md)', background: 'var(--c-surface)', cursor: 'pointer', fontSize: 11, color: 'var(--c-text-secondary)', whiteSpace: 'nowrap' }}>{name}</button>
          ))}
        </div>

        <div style={{ flex: 1 }} />

        {/* 状态 + 摘要：工程图纸标题栏（分格+小标签+等宽数值） */}
        {model && statusColor && (
          <div style={{ display: 'flex', alignItems: 'stretch', height: 32, border: '1px solid var(--c-border-strong)', borderRadius: 'var(--r-sm)', overflow: 'hidden', background: 'var(--c-surface-elevated)' }}>
            <div style={{ display: 'flex', flexDirection: 'column', justifyContent: 'center', padding: '0 10px', background: statusColor.bg }}>
              <span style={{ fontSize: 8, letterSpacing: '0.12em', color: statusColor.fg, opacity: 0.7, lineHeight: 1.3 }}>状态</span>
              <span style={{ fontSize: 11, fontWeight: 700, color: statusColor.fg, lineHeight: 1.3, whiteSpace: 'nowrap' }}>{statusColor.icon} {statusColor.text}</span>
            </div>
            {([
              ['构件', `${model.totals.memberCount} 根`],
              ['重量', `${model.totals.weightKg?.toFixed(1) ?? '?'} kg`],
              ['估价', `¥${model.totals.priceCny?.toFixed(0) ?? '?'}`],
            ] as const).map(([label, value]) => (
              <div key={label} style={{ display: 'flex', flexDirection: 'column', justifyContent: 'center', padding: '0 10px', borderLeft: '1px solid var(--c-border)' }}>
                <span style={{ fontSize: 8, letterSpacing: '0.12em', color: 'var(--c-text-muted)', lineHeight: 1.3 }}>{label}</span>
                <span style={{ fontSize: 11, fontWeight: 600, fontFamily: 'var(--font-mono)', color: 'var(--c-text-secondary)', lineHeight: 1.3, whiteSpace: 'nowrap' }}>{value}</span>
              </div>
            ))}
          </div>
        )}

        <div style={{ width: 1, height: 20, background: 'var(--c-border)', margin: '0 4px' }} />

        {/* 操作按钮 */}
        <button onClick={() => setDark((d) => !d)} aria-label={dark ? '切回浅色模式' : '切换深色模式'} title={dark ? '切回浅色模式' : '切换深色模式'} style={{ fontSize: 13, padding: '4px 8px', border: '1px solid var(--c-border)', borderRadius: 'var(--r-md)', background: 'var(--c-surface-elevated)', cursor: 'pointer', lineHeight: 1 }}>{dark ? '☀️' : '🌙'}</button>
        <button onClick={() => startPreset('💻 电脑桌')} style={exportBtnStyle(false)}>新建</button>
        <button onClick={exportProject} style={exportBtnStyle(false)} title="下载可恢复的方案文件，含对话，不含 API Key">保存方案</button>
        <button onClick={() => projectInput.current?.click()} style={exportBtnStyle(false)}>打开方案</button>
        <input ref={projectInput} type="file" accept=".json,application/json" aria-label="打开方案文件" hidden onChange={(e) => {
          const file = e.currentTarget.files?.[0]; e.currentTarget.value = ''; if (file) void importProject(file);
        }} />
        <div style={{ display: 'flex', gap: 2 }}>
          <button onClick={exportCutList} disabled={exportDisabled} title={exportBlockReason ?? '导出切割清单 CSV'} style={exportBtnStyle(exportDisabled)}>切割</button>
          <button onClick={exportDxf} disabled={exportDisabled} title={exportBlockReason ?? '导出 DXF 图纸（R12，全件号平铺）'} style={exportBtnStyle(exportDisabled)}>DXF</button>
          <button onClick={exportStep} disabled={exportDisabled || stepBusy} title={exportBlockReason ?? 'B-rep 实体模型（首次导出需加载几秒 CAD 内核）'} style={{ ...exportBtnStyle(exportDisabled || stepBusy), opacity: stepBusy ? 0.6 : 1 }}>{stepBusy ? 'STEP…' : 'STEP'}</button>
          <button onClick={exportAssembly} disabled={exportDisabled} title={exportBlockReason ?? '导出装配说明书 TXT'} style={exportBtnStyle(exportDisabled)}>装配</button>
          <button onClick={exportBom} disabled={exportDisabled} title={exportBlockReason ?? '导出全 BOM CSV（型材/板材/连接件/紧固件/附件）'} style={{ fontSize: 11, padding: '4px 10px', border: 'none', borderRadius: 'var(--r-md)', background: exportDisabled ? 'var(--c-border)' : 'var(--c-primary)', color: exportDisabled ? 'var(--c-text-muted)' : '#fff', cursor: exportDisabled ? 'not-allowed' : 'pointer', fontWeight: 600 }}>BOM</button>
        </div>
      </header>

      {(storageError || projectNotice) && <div role="status" aria-live="polite" style={{ padding: '6px 14px', fontSize: 12, background: storageError ? 'var(--c-warning-bg)' : 'var(--c-primary-bg)', color: 'var(--c-text)' }}>
        {storageError ?? projectNotice}
        <button onClick={() => setProjectNotice(null)} aria-label="关闭方案提示" style={{ marginLeft: 8 }} hidden={!!storageError}>×</button>
      </div>}
      <div style={{ padding: '4px 14px', fontSize: 11, color: 'var(--c-text-secondary)', borderBottom: '1px solid var(--c-border)' }}>
        设计辅助 · 非承重认证。下单前请复核截面、孔位、五金与载荷；STEP 仅含型材/板材外形（不含加工孔及连接件），DXF 为孔位投影参考。
      </div>

      {/* ═══════ 主区域：左栏 + 3D画布 + 右栏 ═══════ */}
      <nav className="compact-tabs" aria-label="工作台面板">
        {([['parameters', '参数与 AI'], ['viewer', '3D 预览'], ['results', '校验与清单']] as const).map(([pane, label]) => (
          <button key={pane} aria-pressed={compactPane === pane} onClick={() => { setCompactPane(pane); if (pane === 'parameters') setLeftOpen(true); if (pane === 'results') setRightOpen(true); }}>{label}</button>
        ))}
      </nav>
      <div className="workbench-body" data-pane={compactPane} style={{ display: 'flex', flex: 1, minHeight: 0 }}>

        {/* ── 左侧栏：参数 ── */}
        {leftOpen && (
          <aside className="anim-slide-l parameter-pane" style={{ width: 280, display: 'flex', flexDirection: 'column', background: '#fff', borderRight: '1px solid #e2e5ea', flexShrink: 0 }}>
            <button className="pane-collapse" onClick={() => setLeftOpen(false)} style={{ padding: '7px 12px', border: 'none', borderBottom: '1px solid #eef0f3', background: '#f7f8fa', cursor: 'pointer', fontSize: 11, color: '#6b7280', display: 'flex', alignItems: 'center', gap: 6 }}>
              <span>⟨</span><span>收起参数</span>
            </button>
            <div style={{ padding: 12, overflowY: 'auto', fontSize: 12, lineHeight: 1.6 }}>
              {/* AI 意图输入 */}
              <ApiKeySettings hasKey={hasKey} onChange={(enabled) => { if (!enabled) aiRequest.current?.abort(); setHasKey(enabled); }} />
              {hasKey && (
                <div style={{ marginBottom: 12, border: '1px solid var(--c-primary-light)', borderRadius: 'var(--r-lg)', background: 'var(--c-primary-bg)', padding: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 6 }}>
                    <span style={{ width: 6, height: 6, borderRadius: 1, background: 'var(--c-primary)', display: 'inline-block' }} />
                    <span style={{ fontSize: 9, letterSpacing: '0.14em', color: 'var(--c-primary)', fontWeight: 700 }}>AI 设计台</span>
                    <span style={{ fontSize: 9, color: 'var(--c-text-muted)', marginLeft: 'auto' }}>一句话→设计草案</span>
                  </div>
                  {chat.length > 0 && (
                    <div style={{ maxHeight: 180, overflowY: 'auto', marginBottom: 6, display: 'flex', flexDirection: 'column', gap: 4 }}>
                      {chat.map((m, i) => (
                        <div key={i} className="anim-rise" style={{ alignSelf: m.role === 'user' ? 'flex-end' : 'flex-start', maxWidth: '88%', padding: '5px 8px', borderRadius: 8, fontSize: 11, whiteSpace: 'pre-wrap', lineHeight: 1.5, background: m.role === 'user' ? 'var(--c-primary)' : '#fff', color: m.role === 'user' ? '#fff' : 'var(--c-text)', border: m.role === 'user' ? 'none' : '1px solid var(--c-border)' }}>{m.text}</div>
                      ))}
                      {aiBusy && <div style={{ alignSelf: 'flex-start', color: '#999', fontSize: 11, padding: '2px 8px' }}>AI 理解中…</div>}
                    </div>
                  )}
                  <textarea aria-label="设计需求" maxLength={8000} value={aiText} onChange={(e) => setAiText(e.target.value)} placeholder={chat.length ? '回答追问或补充需求…' : '例：想要一个放3D打印机的架子，宽大概一米，带轮子方便移动…'} rows={2} style={{ width: '100%', padding: '7px 9px', border: '1px solid var(--c-border)', borderRadius: 'var(--r-md)', resize: 'vertical', fontFamily: 'inherit', fontSize: 12, background: '#fff' }} onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void runIntent(); } }} />
                  <button onClick={runIntent} disabled={aiBusy || !aiText.trim()} style={{ width: '100%', marginTop: 5, padding: '7px 0', border: 'none', borderRadius: 'var(--r-md)', background: aiBusy ? '#9db8e8' : 'var(--c-primary)', color: '#fff', cursor: aiBusy ? 'wait' : 'pointer', fontSize: 12, fontWeight: 600 }}>{aiBusy ? 'AI 理解中…' : aiError ? '重新发送' : chat.length ? '发送' : '生成方案'}</button>
                  {aiBusy && <button onClick={() => aiRequest.current?.abort()} style={{ width: '100%', marginTop: 4 }}>取消请求</button>}
                  {aiError && <div role="alert" style={{ color: '#c0392b', fontSize: 11, marginTop: 4 }}>✖ {aiError}</div>}
                  {manualChanges.size > 0 && (
                    <div style={{ color: '#8a7a3a', fontSize: 10, marginTop: 6, display: 'flex', flexWrap: 'wrap', gap: 4, alignItems: 'center' }}>
                      <span>已锁定</span>
                      {[...manualChanges.entries()].map(([key, label]) => (
                        <span key={key} style={{ background: '#fff', border: '1px solid var(--c-border)', borderRadius: 8, padding: '1px 6px', display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                          {label}
                          <span onClick={() => setManualChanges((mc) => { const next = new Map(mc); next.delete(key); return next; })}
                            title="解锁：下次 AI 理解可覆盖此项"
                            style={{ cursor: 'pointer', color: '#b0a468', fontWeight: 700 }}>×</span>
                        </span>
                      ))}
                      <span onClick={() => setManualChanges(new Map())} style={{ cursor: 'pointer', color: 'var(--c-primary)', marginLeft: 'auto' }}>全部解锁</span>
                    </div>
                  )}
                </div>
              )}
              {(aiResult?.unsupported.length || unsupportedSaved.length) ? (
                <div style={{ color: '#8a7a3a', borderLeft: '2px solid #d8c68a', padding: '4px 8px', fontSize: 11, marginBottom: 8, lineHeight: 1.5 }}>
                  已存入草稿但暂不支持：{(aiResult?.unsupported ?? unsupportedSaved).join('、')}
                </div>
              ) : null}
              {aiResult && (
                <details style={{ fontSize: 11, color: '#666', marginBottom: 8 }}>
                  <summary style={{ cursor: 'pointer' }}>AI 假设与选型依据（{aiResult.assumptions.length}）</summary>
                  {aiResult.assumptions.map((a) => <div key={a} style={{ padding: '1px 0' }}>· {a}</div>)}
                </details>
              )}

              {/* 快速尺寸 */}
              <Section title="快速尺寸" defaultOpen={true}>
                {([['总宽 W', 'width', 200, 3000], ['总深 D', 'depth', 200, 3000], ['总高 H', 'height', 200, 3000]] as const).map(([label, key, min, max]) => (
                  <div key={key} style={{ marginBottom: 4 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginBottom: 1 }}>
                      <span style={{ fontSize: 10, color: '#6b7280', flex: 1 }}>{label}</span>
                      <input aria-label={label} type="number" value={spec[key]} min={min} max={max} step={1} onChange={(e) => { const v = Number(e.target.value); if (v >= min && v <= max) set({ [key]: v } as Partial<FrameSpec>); }} style={{ width: 64, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 11, textAlign: 'right' }} />
                      <span style={{ fontSize: 10, color: '#9ca3af' }}>mm</span>
                    </div>
                    <input aria-label={`${label}滑杆`} type="range" min={min} max={max} step={10} value={spec[key]} onChange={(e) => set({ [key]: Number(e.target.value) } as Partial<FrameSpec>)} style={{ width: '100%', height: 3 }} />
                  </div>
                ))}
              </Section>

              {/* 板材与封板 */}
              <Section title="板材与封板" defaultOpen={false}>
                <div style={{ display: 'flex', gap: 4, marginBottom: 6 }}>
                  {([['顶', 'topPanel'], ['隔板', 'shelfPanel'], ['底', 'bottomPanel']] as const).map(([label, key]) => (
                    <label key={key} style={{ flex: 1 }}>
                      <span style={{ fontSize: 10, color: '#8a90a0' }}>{label}</span>
                      <select value={spec[key]} onChange={(e) => set({ [key]: e.target.value } as Partial<FrameSpec>)} style={{ width: '100%', marginTop: 1, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10, background: spec[key] !== 'none' ? '#f0f7ff' : '#fff' }}>
                        <option value="none">无</option><option value="wood">木板</option><option value="glass">玻璃</option><option value="acrylic">亚克力</option><option value="pegboard">洞洞板</option>
                      </select>
                    </label>
                  ))}
                </div>
                {spec.scene !== 'workbench' && spec.topPanel !== 'none' && (
                  <div style={{ marginBottom: 6 }}>
                    <span style={{ fontSize: 10, color: '#8a90a0' }}>顶板模式</span>
                    <select value={spec.topPanelMode ?? 'overlay'} onChange={(e) => set({ topPanelMode: e.target.value as FrameSpec['topPanelMode'] })} style={{ width: '100%', marginTop: 1, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10 }}>
                      <option value="overlay">全覆盖</option><option value="recessed">凹陷嵌框</option>
                    </select>
                  </div>
                )}
                <div style={{ display: 'flex', gap: 4 }}>
                  {([['背', 'backPanel'], ['左', 'leftPanel'], ['右', 'rightPanel']] as const).map(([label, key]) => (
                    <label key={key} style={{ flex: 1 }}>
                      <span style={{ fontSize: 10, color: '#8a90a0' }}>{label}</span>
                      <select value={spec[key]} onChange={(e) => set({ [key]: e.target.value } as Partial<FrameSpec>)} style={{ width: '100%', marginTop: 1, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10, background: spec[key] !== 'none' ? '#f0f7ff' : '#fff' }}>
                        <option value="none">无</option><option value="wood">木板</option><option value="acrylic">亚克力</option><option value="pegboard">洞洞板</option><option value="wire-mesh">围网</option>
                      </select>
                    </label>
                  ))}
                  <label style={{ flex: 1 }}>
                    <span style={{ fontSize: 10, color: '#8a90a0' }}>门</span>
                    <select value={spec.doorPanel ?? 'none'} onChange={(e) => set({ doorPanel: e.target.value as FrameSpec['doorPanel'] })} style={{ width: '100%', marginTop: 1, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10, background: (spec.doorPanel ?? 'none') !== 'none' ? '#f0f7ff' : '#fff' }}>
                      <option value="none">无</option><option value="wood">木门</option><option value="glass">玻璃门</option><option value="acrylic">亚克力门</option>
                    </select>
                    {((spec.doorPanel ?? 'none') !== 'none' || spec.centerColumn || spec.partitions) && (
                      <select value={spec.doorHinge ?? 'left'} onChange={(e) => set({ doorHinge: e.target.value as FrameSpec['doorHinge'] })} title="门开向（全局门与分区门默认共用）" style={{ width: '100%', marginTop: 2, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10 }}>
                        <option value="left">左铰右开</option><option value="right">右铰左开</option>
                      </select>
                    )}
                  </label>
                </div>
              </Section>

              {/* 结构与外观 */}
              <Section title="结构与外观" defaultOpen={false}>
                <div style={{ marginBottom: 6 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 1 }}>
                    <span style={{ fontSize: 10, color: '#6b7280' }}>{spec.scene === 'workbench' ? '桌面高度' : '隔板层数'}</span>
                    <span style={{ fontSize: 11, color: '#3769b2', fontWeight: 600 }}>{spec.scene === 'workbench' ? `${spec.workbenchDeskTopHeightMm ?? 740} mm` : spec.shelfCount}</span>
                  </div>
                  {spec.scene === 'workbench' ? (
                    <input type="range" min={680} max={800} step={10} value={spec.workbenchDeskTopHeightMm ?? 740} onChange={(e) => set({ workbenchDeskTopHeightMm: Number(e.target.value) })} style={{ width: '100%', height: 3 }} />
                  ) : (
                    <input type="range" min={0} max={4} step={1} value={spec.shelfCount} onChange={(e) => set({ shelfCount: Number(e.target.value) })} style={{ width: '100%', height: 3 }} />
                  )}
                </div>
                {spec.scene !== 'workbench' && (
                  <div style={{ marginBottom: 6 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 1 }}>
                      <span style={{ fontSize: 10, color: '#6b7280' }}>抽屉层数</span>
                      <span style={{ fontSize: 11, color: '#3769b2', fontWeight: 600 }}>{spec.drawerCount ?? 0}</span>
                    </div>
                    <input type="range" min={0} max={5} step={1} value={spec.drawerCount ?? 0} onChange={(e) => set({ drawerCount: Number(e.target.value) })} style={{ width: '100%', height: 3 }} />
                    {(spec.drawerCount ?? 0) > 0 && (
                      <select value={spec.drawerKind ?? 'ready-made'} onChange={(e) => set({ drawerKind: e.target.value as FrameSpec['drawerKind'] })} style={{ width: '100%', marginTop: 3, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10 }}>
                        <option value="ready-made">成品抽屉</option><option value="turnover-box">周转箱</option>
                      </select>
                    )}
                  </div>
                )}
                <div style={{ display: 'flex', gap: 4 }}>
                  <label style={{ flex: 1 }}>
                    <span style={{ fontSize: 10, color: '#8a90a0' }}>截面</span>
                    <select value={spec.sectionId} onChange={(e) => {
                      set(sectionPatch(spec, e.target.value, kb));
                    }} style={{ width: '100%', marginTop: 1, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10 }}>
                      {kb.sections.filter((s) => s.section.size[0] === s.section.size[1]).map((s) => (<option key={s.section.id} value={s.section.id}>{s.section.name}</option>))}
                    </select>
                  </label>
                  <label style={{ flex: 1 }}>
                    <span style={{ fontSize: 10, color: '#8a90a0' }}>梁截面</span>
                    <select value={spec.beamSectionId ?? ''} onChange={(e) => set({ beamSectionId: e.target.value || undefined })} style={{ width: '100%', marginTop: 1, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10 }}>
                      <option value="">同立柱</option>
                      {kb.sections.filter((s) => {
                        const post = kb.sections.find((r) => r.section.id === spec.sectionId)!.section;
                        return s.section.size[0] === post.size[0] && s.section.size[1] > s.section.size[0];
                      }).map((s) => (<option key={s.section.id} value={s.section.id}>{s.section.name}</option>))}
                    </select>
                  </label>
                </div>
                <div style={{ display: 'flex', gap: 4, marginTop: 4 }}>
                  <label style={{ flex: 1 }}>
                    <span style={{ fontSize: 10, color: '#8a90a0' }}>连接件</span>
                    <select value={spec.connectorId} onChange={(e) => set({ connectorId: e.target.value })} style={{ width: '100%', marginTop: 1, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10 }}>
                      {kb.connectors.map((c) => {
                        const sec = kb.sections.find((s) => s.section.id === spec.sectionId)!.section;
                        const ok = c.connector.compatible.series.includes(sec.id) && c.connector.compatible.slotWidths.includes(sec.slot.width);
                        return (<option key={c.connector.id} value={c.connector.id} disabled={!ok}>{c.connector.name}{ok ? '' : ' ⚠'}</option>);
                      })}
                    </select>
                  </label>
                </div>
                <div style={{ display: 'flex', gap: 4, marginTop: 4 }}>
                  <label style={{ flex: 1 }}>
                    <span style={{ fontSize: 10, color: '#8a90a0' }}>颜色</span>
                    <select value={spec.profileColor ?? 'silver'} onChange={(e) => set({ profileColor: e.target.value as FrameSpec['profileColor'] })} style={{ width: '100%', marginTop: 1, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10 }}>
                      <option value="silver">银白</option><option value="black">哑光黑</option><option value="gold">香槟金</option>
                    </select>
                  </label>
                  <label style={{ flex: 1 }}>
                    <span style={{ fontSize: 10, color: '#8a90a0' }}>底部</span>
                    <select value={spec.mobility} onChange={(e) => set({ mobility: e.target.value as FrameSpec['mobility'] })} style={{ width: '100%', marginTop: 1, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10 }}>
                      <option value="fixed">落地</option><option value="leveling-feet">调平脚</option><option value="caster">脚轮</option>
                    </select>
                  </label>
                </div>
                <div style={{ display: 'flex', gap: 6, marginTop: 6 }}>
                  <label style={{ fontSize: 10, display: 'flex', alignItems: 'center', gap: 3 }}><input type="checkbox" checked={spec.brace} onChange={(e) => set({ brace: e.target.checked })} style={{ margin: 0 }} /> 斜撑</label>
                  {spec.sectionId === 'shaft-8' && <label style={{ fontSize: 10, display: 'flex', alignItems: 'center', gap: 3 }} title="光轴 2.0 版：前柱外侧全长横轨 +1、十字件 +2，挂 S 钩/挂桶/毛巾"><input type="checkbox" checked={spec.hangRail ?? false} onChange={(e) => set({ hangRail: e.target.checked || undefined })} style={{ margin: 0 }} /> 挂杆</label>}
                  <label style={{ fontSize: 10, display: 'flex', alignItems: 'center', gap: 3 }}>
                    <input type="checkbox" checked={!!spec.centerColumn || !!spec.partitions} onChange={(e) => {
                      if (!e.target.checked) {
                        // 取消：只清除当前激活的分区模式
                        set(spec.partitions ? { partitions: undefined } : { centerColumn: undefined });
                      } else {
                        // 勾选：默认创建双列中柱
                        set({ centerColumn: { offsetRatio: 0.5, left: { type: 'drawer', count: 3 }, right: { type: 'drawer', count: 3 } }, partitions: undefined });
                      }
                    }} style={{ margin: 0 }} /> 中柱
                    {spec.partitions && <span style={{ fontSize: 9, color: 'var(--c-text-muted)' }}>({spec.partitions.cols.length}列)</span>}
                  </label>
                  <label style={{ fontSize: 10, display: 'flex', alignItems: 'center', gap: 3 }}><input type="checkbox" checked={spec.highRisk} onChange={(e) => set({ highRisk: e.target.checked })} style={{ margin: 0 }} /> 高风险</label>
                </div>
              </Section>

              {/* 中柱分区配置（勾选中柱后显示） */}
              {spec.partitions
                ? <PartitionsConfig pt={spec.partitions} onChange={(next) => set({ partitions: next })} />
                : spec.centerColumn && (
                  <>
                    <CenterColumnConfig cc={spec.centerColumn} onChange={(patch) => set({ centerColumn: { ...spec.centerColumn!, ...patch } })} />
                    <button onClick={() => {
                      const r = spec.centerColumn!.offsetRatio;
                      const mid = 0.3;
                      set({
                        partitions: {
                          ratios: [r * (1 - mid), mid, (1 - r) * (1 - mid)],
                          cols: [spec.centerColumn!.left ?? null, null, spec.centerColumn!.right ?? null],
                        }, centerColumn: undefined,
                      });
                    }} style={{ width: '100%', marginTop: 4, padding: '3px 0', border: '1px dashed var(--c-border)', borderRadius: 'var(--r-md)', background: '#fff', color: 'var(--c-primary)', cursor: 'pointer', fontSize: 10 }}>＋ 第三列（升级多列分区）</button>
                  </>
                )}

              {/* 高级 */}
              <Section title="高级" defaultOpen={false}>
                <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 1 }}>
                  <span style={{ fontSize: 10, color: '#6b7280' }}>载荷</span>
                  <span style={{ fontSize: 11, color: '#3769b2', fontWeight: 600 }}>{spec.loadKg} kg</span>
                </div>
                <input type="range" min={5} max={200} step={5} value={spec.loadKg} onChange={(e) => set({ loadKg: Number(e.target.value) })} style={{ width: '100%', height: 3, marginBottom: 6 }} />
                <div style={{ display: 'flex', gap: 4 }}>
                  <label style={{ flex: 1 }}>
                    <span style={{ fontSize: 10, color: '#8a90a0' }}>分布</span>
                    <select value={spec.loadType} onChange={(e) => set({ loadType: e.target.value as FrameSpec['loadType'] })} style={{ width: '100%', marginTop: 1, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10 }}>
                      <option value="distributed">均布</option><option value="concentrated">集中</option>
                    </select>
                  </label>
                  <label style={{ flex: 1 }}>
                    <span style={{ fontSize: 10, color: '#8a90a0' }}>场景</span>
                    <select value={spec.scene} onChange={(e) => set({ scene: e.target.value as FrameSpec['scene'] })} style={{ width: '100%', marginTop: 1, padding: '2px 4px', border: '1px solid #c9d2e0', borderRadius: 3, fontSize: 10 }}>
                      <option value="diy-furniture">家具</option><option value="workbench">工作台</option><option value="industrial-rack">机架</option><option value="precision">精密</option>
                    </select>
                  </label>
                </div>
                <div style={{ display: 'flex', gap: 6, marginTop: 6 }}>
                  <label style={{ fontSize: 10, display: 'flex', alignItems: 'center', gap: 3 }}><input type="checkbox" checked={spec.vibration ?? false} onChange={(e) => set({ vibration: e.target.checked })} style={{ margin: 0 }} /> 振动</label>
                  <label style={{ fontSize: 10, display: 'flex', alignItems: 'center', gap: 3 }}><input type="checkbox" checked={spec.ledStrip ?? false} onChange={(e) => set({ ledStrip: e.target.checked })} style={{ margin: 0 }} /> LED</label>
                </div>
              </Section>

              {recommendation && (
                <div style={{ borderLeft: '2px solid var(--c-primary)', color: 'var(--c-text-secondary)', padding: '4px 8px', marginTop: 8, fontSize: 11 }}>
                  推荐 <b style={{ color: 'var(--c-primary)' }}>{kb.sections.find((s) => s.section.id === recommendation.use)?.section.name}</b>
                  <button onClick={() => set(sectionPatch(spec, recommendation.use, kb))} style={{ marginLeft: 6, border: '1px solid var(--c-primary)', background: '#fff', color: 'var(--c-primary)', borderRadius: 3, padding: '1px 6px', cursor: 'pointer', fontSize: 10 }}>应用</button>
                </div>
              )}
            </div>
          </aside>
        )}
        {!leftOpen && (
          <button className="pane-rail" onClick={() => setLeftOpen(true)} title="展开参数" style={{ width: 36, background: '#e8edf4', cursor: 'pointer', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 3, flexShrink: 0, border: 'none', borderRight: '1px solid #dde1e8' }}>
            <span style={{ fontSize: 14, color: '#3769b2' }}>⟩</span>
            <span style={{ writingMode: 'vertical-rl', fontSize: 9, color: '#3769b2', letterSpacing: 1 }}>参数</span>
          </button>
        )}

        {/* ── 3D 画布（主导区域） ── */}
        {/* minWidth:0 防 canvas 固有宽度撑住 flex 项，把右栏挤出屏幕 */}
        <main className="viewer-pane" style={{ flex: 1, minWidth: 0, position: 'relative', background: '#f5f6f8' }}>
          {result.error && <div role="alert" style={{ position: 'absolute', top: 115, left: 16, right: 16, zIndex: 2, padding: 12, borderRadius: 6, background: 'var(--c-error-bg)', color: 'var(--c-error)', fontSize: 13 }}>无法生成方案：{result.error}。请在参数面板修正，或选择样例重新开始。</div>}
          <Viewer fitRequest={fitSeq} items={shownItems} joints={mode === 'structure' ? shownJoints : []} machining={mode !== 'appearance' && explode === 0 ? machining : []} panels={shownPanels} accessories={shownAccessories} mountPoints={mode === 'structure' && explode === 0 ? mountPoints : []} dims={explode === 0 ? dims : []} drawing={mode === 'drawing'} bubbles={explode === 0 ? bubbles : []} focusRequest={focusRequest} focusY={spec.height / 2} onSelect={setSelection} selection={selection} warnMemberIds={warnMemberIds} profileColor={spec.profileColor} highlightedPartNo={highlightedPartNo} />
          {/* 视图模式工具条 — 三模式明确分工 */}
          <div style={{ position: 'absolute', top: 12, left: '50%', transform: 'translateX(-50%)', textAlign: 'center' }}>
            <div style={{ display: 'flex', gap: 2, background: 'rgba(255,255,255,.94)', padding: 3, borderRadius: 'var(--r-lg)', boxShadow: 'var(--shadow-md)', backdropFilter: 'blur(8px)' }}>
              {([
                ['appearance', '外观', '1'],
                ['structure', '结构', '2'],
                ['drawing', '图纸', '3'],
              ] as const).map(([m, name, key]) => (
                <button key={m} onClick={() => setMode(m)} title={`切换到${name}模式`} style={{
                  border: 'none', borderRadius: 'var(--r-md)', padding: '6px 14px', cursor: 'pointer', fontSize: 'var(--t-base)',
                  background: mode === m ? 'var(--c-primary)' : 'transparent', color: mode === m ? '#fff' : 'var(--c-text-secondary)',
                  display: 'flex', alignItems: 'center', gap: 4, fontWeight: mode === m ? 600 : 400,
                }}>
                  <span>{name}</span>
                  <sup style={{ fontSize: 8, opacity: 0.5, fontWeight: 400 }}>{key}</sup>
                </button>
              ))}
            </div>
            {mode !== 'drawing' && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 6, background: 'rgba(255,255,255,.94)', padding: '5px 12px', borderRadius: 'var(--r-lg)', boxShadow: 'var(--shadow-md)', backdropFilter: 'blur(8px)', fontSize: 'var(--t-sm)', color: 'var(--c-text-secondary)' }}>
                <span style={{ whiteSpace: 'nowrap' }}>爆炸 {Math.round(explodeK * 100)}%</span>
                <input aria-label="爆炸视图" type="range" min={0} max={100} step={5} value={Math.round(explodeK * 100)}
                  onChange={(e) => setExplodeK(Number(e.target.value) / 100)} style={{ width: 100 }} />
                {explodeK > 0 && <button onClick={() => setExplodeK(0)} style={{ border: 'none', background: 'transparent', color: 'var(--c-primary)', cursor: 'pointer', fontSize: 'var(--t-sm)', fontWeight: 500 }}>复位</button>}
              </div>
            )}
          </div>
          <button onClick={() => setFitSeq(n => n + 1)} style={{ position: 'absolute', bottom: 45, left: 12, padding: '6px 10px', border: '1px solid var(--c-border)', borderRadius: 6, background: '#fff' }}>适合窗口</button>
          <SelectionDetail
            selectedMember={selectedMember}
            selectedJoint={selectedJoint}
            selectedConnector={selectedConnector}
            panel={selection?.type === 'panel' && model ? model.panels.find((p) => p.id === selection.id) ?? null : null}
            cutListItem={partDetail && model ? model.cutList.find((c) => c.partNo === partDetail) ?? null : null}
            kb={kb}
            spec={spec}
            tolOf={tolOf}
            commitLength={commitLength}
            lengthEditable={!!(selectedMember && model && memberLengthTarget(model, model.members.find(m => m.id === selectedMember.id)!, kb))}
            lengthTarget={lengthTarget}
            onClosePartDetail={() => setPartDetail(null)}
          />
        </main>

        {/* ── 右侧栏：结果 ── */}
        {rightOpen && (
          <aside className="anim-slide-r result-pane" style={{ width: 300, display: 'flex', flexDirection: 'column', background: '#fff', borderLeft: '1px solid #e2e5ea', flexShrink: 0 }}>
            <button className="pane-collapse" onClick={() => setRightOpen(false)} style={{ padding: '7px 12px', border: 'none', borderBottom: '1px solid #eef0f3', background: '#f7f8fa', cursor: 'pointer', fontSize: 11, color: '#6b7280', display: 'flex', alignItems: 'center', gap: 6 }}>
              <span>⟩</span><span>收起结果</span>
            </button>
            {model ? (
              <ResultPanel
                model={model}
                kb={kb}
                nesting={nesting}
                assembly={assembly}
                compareA={compareA}
                highlightedPartNo={highlightedPartNo}
                highlightedCheck={highlightedCheck}
                warnings={model.warnings}
                onHighlightPart={setHighlightedPartNo}
                onHighlightCheck={setHighlightedCheck}
                onCompare={() => setCompareA({ spec, total: model.totals.cost.total, weightKg: model.totals.weightKg, members: model.totals.memberCount, status: model.status })}
                onClearCompare={() => setCompareA(null)}
                onRestoreCompare={() => { set(compareA!.spec); setSelection(null); }}
              />
            ) : (
              <div style={{ padding: 12, fontSize: 12, lineHeight: 1.6, color: '#999' }}>左栏用一句话描述需求，或直接调参数——方案生成后这里显示校验、清单与价格</div>
            )}
          </aside>
        )}
        {!rightOpen && (
          <button className="pane-rail" onClick={() => setRightOpen(true)} title="展开结果" style={{ width: 36, background: '#e8edf4', cursor: 'pointer', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 3, flexShrink: 0, border: 'none', borderLeft: '1px solid #dde1e8' }}>
            <span style={{ fontSize: 14, color: '#3769b2' }}>⟨</span>
            <span style={{ writingMode: 'vertical-rl', fontSize: 9, color: '#3769b2', letterSpacing: 1 }}>结果</span>
          </button>
        )}
      </div>
    </div>
  );
}

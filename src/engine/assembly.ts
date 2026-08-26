import type { FrameModel } from './types';
import type { KnowledgeBase } from '../knowledge/types';

/** 装配步骤（从 Joint/Mount/Fastener 派生的安装顺序编排） */
export interface AssemblyStep {
  step: number;
  title: string;
  /** 本步用件（件号×数量 / 板件号 / 附件名） */
  parts: string[];
  /** 本步紧固件（人读名×数量） */
  fasteners: string[];
  tools: string[];
  note: string;
}

/** 装配说明书编排：底框→立柱→隔层→顶框→斜撑→水平板→围护→门→脚轮→LED→终检 */
export function buildAssemblySteps(model: FrameModel, kb: KnowledgeBase): AssemblyStep[] {
  const conn = kb.connectors.find((c) => c.connector.id === model.spec.connectorId)?.connector;
  const fname = (sku: string) => kb.fasteners[sku]?.name ?? sku;
  const memberById = new Map(model.members.map((m) => [m.id, m]));
  const panelById = new Map(model.panels.map((p) => [p.id, p]));

  const uniq = (ids: string[]) => [...new Set(ids)];
  const partOf = (ids: string[]) => {
    const cnt = new Map<string, number>();
    for (const id of ids) {
      const p = memberById.get(id)?.partNo ?? panelById.get(id)?.partNo ?? id;
      cnt.set(p, (cnt.get(p) ?? 0) + 1);
    }
    return [...cnt.entries()].map(([p, c]) => (c > 1 ? `${p}×${c}` : p));
  };
  const aggFast = (mts: FrameModel['mounts']) => {
    const cnt = new Map<string, number>();
    for (const mt of mts) for (const f of mt.fasteners) cnt.set(f.sku, (cnt.get(f.sku) ?? 0) + f.qty);
    return [...cnt.entries()].map(([sku, c]) => `${fname(sku)}×${c}`);
  };
  const connFast = (jointCount: number) =>
    (conn?.bom ?? []).map((b) => `${fname(b.sku)}×${b.qty * jointCount}`);
  // 工具推导：M8 端攻/沉头需 6mm 内六角，其余 M6 体系 5mm
  const connTools = (conn?.bom ?? []).some((b) => /m8|edla/.test(b.sku))
    ? ['内六角扳手 6mm'] : ['内六角扳手 5mm'];
  // 滑块/弹珠螺母预装约束：连接件用 T 型螺母时，螺母必须在校装前滑入梁端槽内
  const usesTnut = (conn?.bom ?? []).some((b) => b.sku.startsWith('t-nut'));

  const steps: AssemblyStep[] = [];
  let n = 0;
  const add = (title: string, parts: string[], fasteners: string[], tools: string[], note: string) =>
    steps.push({ step: ++n, title, parts, fasteners, tools, note });

  // 光轴体系专属流程（随构/21 案例7 图上原文 1~6 步）：十字件是贯穿孔，必须先全部穿入再锁紧
  const sec = kb.sections.find((s) => s.section.id === model.spec.sectionId)?.section;
  if (sec?.shape === 'round') {
    const clampCount = model.joints.length;
    const casterMts = model.mounts.filter((m) => m.method === 'caster-stem' && m.fasteners.length);
    const restPanels = model.mounts.filter((m) => m.targetType === 'panel');
    // 挂杆横轨（2.0）：前柱外侧（|z| 超出框外缘），不参与层配对，单独成步
    const hangRails = model.members.filter((m) => m.role === 'beam-x' && Math.abs(m.position[2]) > model.spec.depth / 2);
    const hangYs = new Set(hangRails.map((m) => Math.round(m.position[1])));
    const layerYs = [...new Set(model.joints.map((j) => Math.round(j.position[1])))]
      .filter((y) => !hangYs.has(y)).sort((a, b) => a - b);
    add('识别与清点', model.cutList.map((c) => `${c.partNo}×${c.qty}`), [],
      [], '对照切割清单核对光轴根数与长度（光轴零打孔零攻牙，无需验孔）；清点十字连接件与顶丝螺钉');
    if (casterMts.length) {
      add('柱底接线器', [`钢丝绳接线器×${casterMts.length}`], aggFast(casterMts).filter((f) => f.includes('接线器')),
        ['内六角手升2mm'], '先装最下面的连接器：接线器套入四根立柱底端，顶丝预锁定位（案例步骤 1）');
    }
    add('十字连接件全部穿入', [`十字连接件×${clampCount}`], connFast(clampCount),
      [], `⚠ 预装约束：十字件是贯穿孔套接，必须把每根柱需要的全部十字件一次性穿入（每柱 ${Math.round(clampCount / 4)} 个）再组装，锁紧后无法补装（案例步骤 2）`);
    if (layerYs.length) {
      const topY = layerYs[layerYs.length - 1];
      const tj = model.joints.filter((j) => Math.round(j.position[1]) >= topY - 8);
      add('先固定最上层（整体定位）', partOf(uniq(tj.map((j) => j.beamMemberId))), [],
        ['内六角手升2mm'], `顶层 X/Z 向横轨先锁（错层搭接：Z 轨比 X 轨高一个杆径），确定整体方正后其余层才有基准（案例步骤 3）`);
      // 每层占两个接点高度（X 轨 y / Z 轨 y+8），自上而下按层配对
      for (let i = layerYs.length - 4; i >= 0; i -= 2) {
        const y = layerYs[i];
        const js = model.joints.filter((j) => Math.abs(Math.round(j.position[1]) - y) <= 8);
        add(`横轨层（高 ${y}mm）`, partOf(uniq(js.map((j) => j.beamMemberId))), [],
          ['内六角手升2mm'], `自上而下逐层锁紧（接点×${js.length}）；锁前量层高一致（案例步骤 4~5）`);
      }
    }
    if (hangRails.length) {
      add('挂杆横轨（2.0）', partOf(hangRails.map((m) => m.id)), [],
        ['内六角手升2mm'], '前柱外侧全长横轨锁紧（顶层下方 80mm）：挂 S 钩/挂桶/毛巾；十字件已在步骤 2 穿入');
    }
    if (casterMts.length) {
      add('万向轮', [`M10 万向轮×${casterMts.length}`], aggFast(casterMts).filter((f) => f.includes('万向轮')),
        ['扳手 17mm(可选)'], '最后装万向轮：M10 丝杆拧入接线器底端，落地后顶丝二次锁紧（案例步骤 6；总高=最长光轴+13cm）');
    }
    if (restPanels.length) {
      add('层板/篮筐搁轨', partOf(restPanels.map((m) => m.targetId)), [],
        [], '板材直接搁在双横轨上（重力定位），可加防滑硬胶垫；零打孔');
    }
    add('终检', [], [], ['卷尺'],
      '对角线复测；全部十字件顶丝二次紧固（使用一周后建议再紧一次）；推行测试无晕摆');
    return steps;
  }

  add('识别与清点', model.cutList.map((c) => `${c.partNo}×${c.qty}`),
    [], [], `对照切割清单与单件加工图核对件号/长度/孔位，确认孔口已去毛刺${usesTnut ? '；清点滑块(T型螺母)数量，确认规格与连接件匹配' : ''}`);

  // 按接点高度分层：底框 → 中间层 → 顶框
  const ys = [...new Set(model.joints.map((j) => Math.round(j.position[1])))].sort((a, b) => a - b);
  if (ys.length) {
    const layer = (y: number) => model.joints.filter((j) => Math.round(j.position[1]) === y);
    const bj = layer(ys[0]);
    const postCount = model.members.filter((m) => m.role === 'post').length;
    add('底框与立柱', [...partOf(uniq(bj.map((j) => j.beamMemberId))), ...partOf(uniq(bj.map((j) => j.postMemberId)))],
      connFast(bj.length), connTools,
      `${postCount} 根立柱平放，底层横梁用${conn?.name ?? '连接件'}连接（接点×${bj.length}）${usesTnut ? '——⚠ 滑块(T型螺母)必须在校装前从梁端面滑入槽内，连接封闭后无法补装' : ''}；先不完全拧紧，留校方余地`);
    for (const y of ys.slice(1, -1)) {
      const js = layer(y);
      add(`隔板层横梁（高 ${y}mm）`, partOf(uniq(js.map((j) => j.beamMemberId))),
        connFast(js.length), connTools, `在 ${y}mm 高度装本层横梁（接点×${js.length}）`);
    }
    if (ys.length > 1) {
      const tj = layer(ys[ys.length - 1]);
      add('顶框', partOf(uniq(tj.map((j) => j.beamMemberId))), connFast(tj.length), connTools,
        `顶层横梁（接点×${tj.length}）；量两条对角线差 ≤2mm 校方后，全部接点二次拧紧`);
    }
  }

  const braceMounts = model.mounts.filter((m) => m.targetType === 'member');
  if (braceMounts.length) {
    add('背面斜撑', partOf(braceMounts.map((m) => m.targetId)), aggFast(braceMounts),
      ['内六角扳手 5mm'], braceMounts[0].note);
  }

  const pm = (modes: string[]) => model.mounts.filter((m) =>
    m.targetType === 'panel' && modes.includes(panelById.get(m.targetId)?.mode ?? ''));
  const flat = pm(['top-overlay', 'top-inset', 'shelf-overlap']);
  if (flat.length) {
    add('水平板材（顶板/隔板/底板）', partOf(flat.map((m) => m.targetId)), aggFast(flat),
      ['内六角扳手 5mm'], '板孔对准梁中心槽，T型螺母入槽固定；软材质用胶垫承托+压条，禁止硬压');
  }
  const wrap = pm(['back-overlay', 'side-overlay']);
  if (wrap.length) {
    add('背板/侧板/围网', partOf(wrap.map((m) => m.targetId)), aggFast(wrap),
      ['内六角扳手 5mm'], '外贴于框架侧面，四角固定于立柱槽；围网先 U 型包边');
  }
  const door = pm(['door-front']);
  if (door.length) {
    add('门板', partOf(door.map((m) => m.targetId)), aggFast(door),
      ['内六角扳手 5mm', '十字螺丝刀'], door[0].note + '；先装合页侧，调平后装磁吸与把手');
  }
  const drawers = model.mounts.filter((m) => m.method === 'drawer-slide');
  if (drawers.length) {
    add('抽屉与轨道', [`抽屉×${drawers.length}`], aggFast(drawers), ['十字螺丝刀', '内六角扳手 3mm'],
      drawers[0].note + '；先装轨道外轨于梁槽，抽屉带内轨推入；逐层试拉顺畅后锁紧');
  }
  const fronts = pm(['drawer-front']);
  if (fronts.length) {
    add('抽屉前脸与拉手', partOf(fronts.map((m) => m.targetId)), aggFast(fronts), ['十字螺丝刀'],
      '前脸板从盒内 M4 反锁（先点固调缝：与邻列门板共面、层间缝均匀后锁紧）；横拉手穿前脸 Φ5 孔孔距96 螺丝固定');
  }
  const casters = model.mounts.filter((m) => m.method === 'caster-stem');
  if (casters.length) {
    add('脚轮', [`丝杆脚轮×${casters.length}`], aggFast(casters), ['扳手 13mm(可选)'],
      '整体翻转，丝杆拧入立柱底端面 M8 攻牙至根部；落地后测试锁定');
  }
  const feet = model.mounts.filter((m) => m.method === 'foot-stem');
  if (feet.length) {
    add('调平地脚', [`调平地脚×${feet.length}`], aggFast(feet), ['扳手 13mm(可选)'],
      '整体翻转，地脚拧入立柱底端面 M8 攻牙；落地后旋调各脚消除晃动');
  }
  const led = model.mounts.filter((m) => m.method === 'slot-embed');
  if (led.length) {
    add('LED 灯条', ['LED 灯条+电源'], aggFast(led), [],
      led[0].note);
  }
  const caps = model.mounts.filter((m) => m.method === 'end-cap');
  if (caps.length) {
    add('端面盖板', [], aggFast(caps), ['橡胶锤(可选)'], caps[0].note);
  }
  add('终检', [], [], ['卷尺'],
    '对角线复测；全部螺栓二次紧固；活动件（门/脚轮）开合顺畅；高风险场景核对结构校验清单');
  return steps;
}

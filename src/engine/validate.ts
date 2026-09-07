import type { KnowledgeBase } from '../knowledge/types';
import type { FrameModel, CheckResult } from './types';
import { deriveDesignCase, getSelectionEngine, allowedSpan } from './designCase';
import { solveFEA } from './fea';

/**
 * 校验管道（M3）：行家评审 v0.6 规则包的可执行子集。
 * 载荷口径经 DesignCase 单源派生（架17§七）；跨度档位与选型引擎共享 selection.yaml engine。
 */
export function validateFrame(model: FrameModel, kb: KnowledgeBase): CheckResult[] {
  const checks: CheckResult[] = [];
  const { spec, members } = model;
  const sec = kb.sections.find((s) => s.section.id === spec.sectionId)!.section;
  const beamSec = (spec.beamSectionId
    ? kb.sections.find((s) => s.section.id === spec.beamSectionId)
    : undefined)?.section ?? sec;
  const beamH = beamSec.size[1];                   // 梁高（立放，2040=40）
  const conn = kb.connectors.find((c) => c.connector.id === spec.connectorId)!.connector;

  const E = sec.mechanics.elasticModulus;          // MPa = N/mm²

  // 统一计算口径：安全系数/冲击系数/设计载荷/挠度限值单源派生
  const dc = deriveDesignCase(spec, kb);
  const limitRatio = dc.deflectionLimitRatio;
  const designLoadN = dc.designLoadN;
  if (spec.highRisk) {
    checks.push({ level: 'info', ruleId: 'val-003', message: '高风险场景：设计载荷已按安全系数 2.0 放大，挠度校验强制执行' });
  }
  if (spec.mobility === 'caster') {
    checks.push({ level: 'info', ruleId: 'con-005', message: '脚轮工况：设计载荷已按冲击系数 2.5 放大' });
  }

  // ---- val-002 挠度校验：手挠公式（单梁简支假设，保守） ----
  // 分区中柱是横梁的中间支点：有效跨度 = 最大列净跨（val-001/002 共用）
  const parts = spec.partitions ?? (spec.centerColumn
    ? { ratios: [spec.centerColumn.offsetRatio, 1 - spec.centerColumn.offsetRatio] } : null);
  const innerW = spec.width - 2 * sec.size[0];
  const maxColSpan = parts ? Math.max(...parts.ratios.map((r) => innerW * r)) : Infinity;
  // 中柱仅支承 X 向通长梁；Z 向梁的跨度不能随分区数量缩短。
  const effectiveSpan = (m: FrameModel['members'][number]) =>
    m.role === 'beam-x' ? Math.min(m.length, maxColSpan) : m.length;
  const targetDeskTop = spec.workbenchDeskTopHeightMm ?? Math.min(spec.height, 740);
  const desktop = spec.scene === 'workbench'
    ? model.panels.filter((p) => p.mode === 'shelf-overlap' || p.mode === 'top-inset')
      .sort((a, b) => {
        const aTop = a.position[1] + a.boxSize[1] / 2;
        const bTop = b.position[1] + b.boxSize[1] / 2;
        return Math.abs(aTop - targetDeskTop) - Math.abs(bTop - targetDeskTop);
      })[0]
    : undefined;
  const loadBeamY = desktop
    ? (desktop.mode === 'top-inset'
      ? spec.height - beamH / 2
      : desktop.position[1] - desktop.boxSize[1] / 2 - beamH / 2)
    : spec.height - beamH / 2;
  const topBeams = members.filter((m) => (m.role === 'beam-x' || m.role === 'beam-z') && Math.abs(m.position[1] - loadBeamY) < 1);
  const beamChecks = topBeams.map((m) => {
    const beam = kb.sections.find((s) => s.section.id === m.sectionId)!.section;
    const L = effectiveSpan(m);
    const P = designLoadN / 2;
    const deflection = spec.loadType === 'concentrated'
      ? (P * L ** 3) / (48 * beam.mechanics.elasticModulus * beam.mechanics.momentOfInertia.ix)
      : (5 * P * L ** 3) / (384 * beam.mechanics.elasticModulus * beam.mechanics.momentOfInertia.ix);
    const limit = L / limitRatio;
    return { m, deflection, limit, utilization: deflection / limit };
  }).sort((a, b) => b.utilization - a.utilization);
  const worstBeam = beamChecks[0];
  if (worstBeam) {
    const { deflection, limit } = worstBeam;
    const spanNote = parts && worstBeam.m.role === 'beam-x' ? '（分区中柱支承，按最大列跨）' : '';
    const affected = beamChecks.filter((c) => c.utilization >= worstBeam.utilization - 1e-9).map((c) => c.m.id);
    if (deflection > limit) {
      checks.push({
        level: 'error', ruleId: 'val-002', memberIds: affected,
        message: `挠度超限：估算 ${deflection.toFixed(2)}mm > 允许 ${limit.toFixed(2)}mm（${spec.scene} 档 L/${limitRatio}）${spanNote}。建议升级截面、缩短跨度或加中柱`,
      });
    } else if (deflection > limit * 0.7) {
      checks.push({
        level: 'warn', ruleId: 'val-002', memberIds: affected,
        message: `挠度接近限值：估算 ${deflection.toFixed(2)}mm / 允许 ${limit.toFixed(2)}mm（余量不足30%）${spanNote}`,
      });
    } else {
      checks.push({ level: 'pass', ruleId: 'val-002', message: `挠度校验通过：${deflection.toFixed(2)}mm ≤ ${limit.toFixed(2)}mm（L/${limitRatio}）${spanNote}` });
    }
  }

  // ---- val-007 应力/强度校核：仅有斜撑/围板时执行 FEA ----
  const hasShearSystem = spec.brace || (() => {
    const sp = (m: string) => m !== 'none' && m !== 'wire-mesh';
    return sp(spec.backPanel) || sp(spec.leftPanel) || sp(spec.rightPanel);
  })();
  if (hasShearSystem && kb.sections.find((s) => s.section.id === spec.sectionId)?.section.shape !== 'round') {
    const fea = solveFEA(model, kb, dc);
    if (fea.ok && fea.elementResults.length > 0) {
      const safetyFactor = spec.highRisk ? 2.0 : 1.5;
      const maxUtil = fea.maxUtilization;
      const criticalElems = fea.elementResults.filter((el) => el.utilization > 0.8);
      const criticalMemberIds = criticalElems.map((el) => el.memberId);
      if (maxUtil > 1.0) {
        const worst = fea.elementResults.reduce((a, b) => (b.utilization > a.utilization ? b : a));
        checks.push({
          level: 'error', ruleId: 'val-007', memberIds: criticalMemberIds,
          message: `应力超限：最危险构件 ${worst.memberId} 应力 ${worst.maxStress.toFixed(1)}MPa > 允许 ${(worst.maxStress / worst.utilization).toFixed(1)}MPa（利用率 ${(worst.utilization * 100).toFixed(0)}%，安全系数 ${safetyFactor}）。建议升级截面或降低载重`,
        });
      } else if (maxUtil > 0.8) {
        checks.push({
          level: 'warn', ruleId: 'val-007', memberIds: criticalMemberIds,
          message: `应力接近限值：最大利用率 ${(maxUtil * 100).toFixed(0)}%（安全系数 ${safetyFactor}），${criticalElems.length} 个构件余量不足20%`,
        });
      } else {
        checks.push({ level: 'pass', ruleId: 'val-007', message: `应力校核通过：最大利用率 ${(maxUtil * 100).toFixed(0)}%（安全系数 ${safetyFactor}）· FEA ${fea.nodeCount}节点/${fea.elementCount}单元` });
      }
    } else {
      checks.push({ level: 'warn', ruleId: 'val-007-unavailable', message: 'FEA 应力校核未完成，不能据此认定强度通过；请人工复核连接约束与承载能力' });
    }
  }

  // ---- val-004 立柱 Euler 屈曲（触发：柱高≥800；K=1.0；安全系数3，行家 verified） ----
  const posts = members.filter((m) => m.role === 'post');
  if (spec.height >= 800 && posts.length > 0) {
    const K = 1.0;
    // 梁升级不改变立柱截面；不落地的中柱/上架前柱不能分摊地面反力。
    const lowestBase = Math.min(...posts.map((p) => p.position[1] - p.length / 2));
    const supportPosts = posts.filter((p) => Math.abs(p.position[1] - p.length / 2 - lowestBase) < 1);
    const postI = Math.min(sec.mechanics.momentOfInertia.ix, sec.mechanics.momentOfInertia.iy);
    const postLength = Math.max(...supportPosts.map((p) => p.length));
    const Pcr = (Math.PI ** 2 * E * postI) / (K * postLength) ** 2;
    const pAllow = Pcr / 3;
    const perPost = designLoadN / supportPosts.length;
    if (perPost > pAllow) {
      checks.push({
        level: 'error', ruleId: 'val-004', memberIds: posts.map((p) => p.id),
        message: `立柱屈曲风险：单柱载荷 ${(perPost / 9.81).toFixed(0)}kg > 允许 ${(pAllow / 9.81).toFixed(0)}kg（Pcr/3）。建议升级截面或加横撑`,
      });
    } else {
      checks.push({ level: 'pass', ruleId: 'val-004', message: `屈曲校验通过：单柱 ${(perPost / 9.81).toFixed(0)}kg ≤ 允许 ${(pAllow / 9.81).toFixed(0)}kg` });
    }
  }

  // ---- val-postband 超高档（行家档位 postHeightBands：>2000 需加横撑，M5 req-009） ----
  if (spec.height > 2000) {
    checks.push({
      level: 'warn', ruleId: 'val-postband',
      message: `高度 ${spec.height}mm 超过 2000mm（行家档位）：建议中部加一圈横撑降低屈曲有效长度；当前隔板层横梁可兼作横撑，但层间距>1200mm 时仍需补撑`,
    });
  }

  // ---- val-workbench 工作台形态语义：档位来自 knowledge/archetypes.yaml computer-desk ----
  if (spec.scene === 'workbench') {
    const desk = kb.archetypes['computer-desk'];
    const hMin = desk?.overallHeightMm?.hutchMin ?? 1100;
    const hMax = desk?.overallHeightMm?.hutchMax ?? 1800;
    const pMin = desk?.deskTopHeightMm?.min ?? 680;
    const pMax = desk?.deskTopHeightMm?.max ?? 800;
    const isPureDesk = spec.height >= pMin && spec.height <= pMax;
    if (!isPureDesk && (spec.height < hMin || spec.height > hMax)) {
      checks.push({
        level: 'warn', ruleId: 'val-workbench-height',
        message: `电脑桌合理总高：纯桌面 ${pMin}~${pMax}mm 或带上架 ${hMin}~${hMax}mm，当前 ${spec.height}mm 偏离常用区间；请确认是否仍是电脑桌语义`,
      });
    }
    const deskTopMin = desk?.deskTopHeightMm?.min ?? 680;
    const deskTopMax = desk?.deskTopHeightMm?.max ?? 800;
    if (!isPureDesk && ((spec.workbenchDeskTopHeightMm ?? 740) < deskTopMin || (spec.workbenchDeskTopHeightMm ?? 740) > deskTopMax)) {
      checks.push({
        level: 'warn', ruleId: 'val-workbench-desk-top',
        message: `主桌面高度建议 ${deskTopMin}~${deskTopMax}mm，当前 ${(spec.workbenchDeskTopHeightMm ?? 740)}mm 可能影响坐姿与键鼠操作舒适度`,
      });
    }
    const dpMin = desk?.depthMm?.min ?? 550;
    if (spec.depth < dpMin) {
      checks.push({
        level: 'warn', ruleId: 'val-workbench-depth',
        message: `桌面深度 ${spec.depth}mm < ${dpMin}mm：显示器距离过近伤眼、键盘无处安放（真实电脑桌深度≥550，舒适线600）`,
      });
    }
    const hasEnclosure = spec.bottomPanel !== 'none' || (spec.doorPanel ?? 'none') !== 'none'
      || (spec.backPanel !== 'none' && spec.backPanel !== 'pegboard')
      || spec.leftPanel !== 'none' || spec.rightPanel !== 'none';
    if (hasEnclosure) {
      checks.push({
        level: 'warn', ruleId: 'val-workbench-topology',
        message: '当前为工作台场景但存在底板/门板/全高侧背板，形态更接近柜体；若目标是电脑桌，建议保持开放式拓扑',
      });
    }
  }

  // ---- val-archetype 其余物件档位（knowledge/archetypes.yaml，公开资料采集） ----
  if (spec.archetype === 'storage-rack') {
    const rack = kb.archetypes['storage-rack'];
    const hMax = rack?.overallHeightMm?.max ?? 2000;
    if (spec.height > 1600 && spec.mobility !== 'caster') {
      checks.push({
        level: 'warn', ruleId: 'val-rack-tipover',
        message: `落地置物架高 ${spec.height}mm > 1600mm：建议上墙固定防倾倒（真实档位：常见 1500~1800，上限 ${hMax}）`,
      });
    }
    const dMax = rack?.depthMm?.max ?? 600;
    if (spec.depth > dMax) {
      checks.push({
        level: 'info', ruleId: 'val-rack-depth',
        message: `置物架深度 ${spec.depth}mm 超过常见上限 ${dMax}mm：里侧物品难以取放，建议分两排或减深`,
      });
    }
  }
  if (spec.archetype === 'wardrobe') {
    const w = kb.archetypes['wardrobe'];
    const dMin = w?.depthMm?.min ?? 550;
    const dMax = w?.depthMm?.max ?? 630;
    if (spec.depth < dMin || spec.depth > dMax) {
      checks.push({
        level: 'warn', ruleId: 'val-wardrobe-depth',
        message: `衣柜深度建议 ${dMin}~${dMax}mm（<${dMin} 厚外套挂不下，>${dMax} 浪费空间），当前 ${spec.depth}mm`,
      });
    }
  }
  if (spec.archetype === 'aquarium-stand') {
    const aq = kb.archetypes['aquarium-stand'];
    const factor = (aq?.loadFactorVsWater as number | undefined) ?? 1.5;
    const minKg = (aq?.minHouseholdKg as number | undefined) ?? 200;
    checks.push({
      level: 'warn', ruleId: 'val-aquarium-load',
      message: `鱼缸架承重必须≥满水总重×${factor}（含缸体/底砂/造景）；家用通常≥${minKg}kg，当前设计载荷 ${spec.loadKg}kg，请确认已按满水状态核算，禁止点状支撑`,
    });
    const hMin = (aq?.standHeightMm as { min?: number } | undefined)?.min ?? 700;
    const hMax = (aq?.standHeightMm as { max?: number } | undefined)?.max ?? 900;
    if (spec.height < hMin || spec.height > hMax) {
      checks.push({
        level: 'info', ruleId: 'val-aquarium-height',
        message: `鱼缸底架常见高度 ${hMin}~${hMax}mm（含缸总高宜 1200~1400），当前 ${spec.height}mm`,
      });
    }
  }

  // ---- val-005 斜撑触发器（五触发，行家 verified）；已加斜撑/背板则通过 ----
  const hasBrace = spec.brace;
  // 围网是围护件非剪力板（16号评测：区分围护板与结构剪力板），不计入抗剪体系
  const shearPanel = (m: string) => m !== 'none' && m !== 'wire-mesh';
  const hasShear = shearPanel(spec.backPanel) || shearPanel(spec.leftPanel) || shearPanel(spec.rightPanel);
  const aspectW = spec.height / spec.width;
  const aspectD = spec.height / spec.depth;
  const braceTriggers: string[] = [];
  if (spec.height > 1000) braceTriggers.push('高度>1000mm');
  if (aspectW > 3 || aspectD > 3) braceTriggers.push(`高宽比${Math.max(aspectW, aspectD).toFixed(1)}>3`);
  if (spec.mobility === 'caster') braceTriggers.push('脚轮工况');
  if (spec.vibration) braceTriggers.push('设备振动工况');
  if (braceTriggers.length > 0 && !hasBrace && !hasShear) {
    checks.push({
      level: 'warn', ruleId: 'val-005',
      message: sec.shape === 'round'
        ? `整体抗剪依赖十字夹持力（${braceTriggers.join('、')}）：光轴体系无斜撑/背板可加，请控制载重与高宽比，夹持螺钉定期紧固`
        : `建议加斜撑/背板：${braceTriggers.join('、')}。晃不是型材不够强，是整体抗剪不足`,
    });
  } else if (braceTriggers.length > 0) {
    checks.push({
      level: 'pass', ruleId: 'val-005',
      message: `斜撑触发条件存在（${braceTriggers.join('、')}），已配置${hasBrace ? '背面斜撑' : ''}${hasBrace && hasShear ? '+' : ''}${hasShear ? '侧围板抗剪' : ''}`,
    });
  }

  // ---- val-001 跨度阈值（单源：selection.yaml engine 档位表，与选型引擎共享；集中载荷按 sel-005 降档） ----
  const engine = getSelectionEngine(kb);
  const maxBeam = Math.max(...members.filter((m) => m.role === 'beam-x' || m.role === 'beam-z').map(effectiveSpan));
  const effLoad = dc.designLoadKg;
  const allowSpan = allowedSpan(engine, sec.id, effLoad, spec.loadType);
  if (allowSpan === 0) {
    checks.push({
      level: 'error', ruleId: 'val-001',
      message: `${sec.name} 不适用于 ${effLoad.toFixed(0)}kg 设计载荷（超出选型规则上限），建议升级截面`,
    });
  } else if (maxBeam > allowSpan) {
    checks.push({
      level: 'warn', ruleId: 'val-001',
      message: `跨度 ${maxBeam}mm 超出 ${sec.name} 在 ${effLoad.toFixed(0)}kg 下的建议值 ${allowSpan.toFixed(0)}mm（sel 规则），建议升级或加中柱`,
    });
  }

  // ---- val-006 禁忌组合：内置连接件单独主承重 ----
  if (conn.loadRole === 'positioning-aesthetic') {
    checks.push({
      level: 'error', ruleId: 'val-006',
      message: `${conn.name} 仅限定位/外观用途，禁止单独主承重。建议改用角码/锚式/端攻，或与角码组合（con-006）`,
    });
  }

  // ---- val-008 连接强度匹配 ----
  if (effLoad > 50 && conn.strengthClass <= 2) {
    checks.push({
      level: 'warn', ruleId: 'val-008',
      message: `设计载荷 ${effLoad.toFixed(0)}kg 较大而连接件强度等级仅 ${conn.strengthClass}/5，建议升级连接方式`,
    });
  }

  // ---- val-lateral 侧向稳定性状态（16号评测：只验竖向挠度会制造"全绿=安全"假象） ----
  const slenderH = spec.height > 800 || spec.height / Math.min(spec.width, spec.depth) > 2;
  if (hasBrace || hasShear) {
    checks.push({
      level: 'pass', ruleId: 'val-lateral',
      message: `已有抗侧向体系（${[hasBrace ? '背面斜撑' : '', hasShear ? '侧围板' : ''].filter(Boolean).join('+')}），侧向刚度显著改善`,
    });
  } else {
    checks.push({
      level: slenderH ? 'warn' : 'info',
      ruleId: 'val-lateral',
      message: sec.shape === 'round'
        ? (slenderH
          ? '侧向稳定性依赖十字夹持力：细高光轴架建议减小高宽比或靠墙放置（无斜撑/背板可加）'
          : '侧向稳定性未验证（光轴矮架风险较低）：整体抗剪依赖十字夹持螺钉锁紧力')
        : slenderH
          ? '侧向稳定性未验证：无斜撑/背板体系，竖向校验通过不代表不会晃。可勾选背面斜撑或添加侧围板'
          : '侧向稳定性未验证（矮框架风险较低）：本版本仅校验竖向挠度/屈曲',
    });
  }

  // ---- mat-* 材料接口规则（行家 verified，knowledge/rules/material-interface.yaml） ----
  for (const p of model.panels) {
    if (p.material === 'glass') {
      checks.push({ level: 'warn', ruleId: 'mat-glass',
        message: `玻璃板（${p.size[0]}×${p.size[1]}）必须钢化+边缘倒角，嵌槽加 EPDM 胶条，禁止直接压铝槽——风险最大的板材` });
    }
    if (p.material === 'acrylic' && Math.max(p.size[0], p.size[1]) > 500) {
      checks.push({ level: 'info', ruleId: 'mat-acrylic',
        message: `亚克力板跨度 ${Math.max(p.size[0], p.size[1]).toFixed(0)}mm > 500：已留 1.5mm 热胀间隙（锁死会开裂/鼓包）` });
    }
    if (p.material === 'wood') {
      checks.push({ level: 'info', ruleId: 'mat-wood',
        message: '木板吸湿胀缩：已按浮动安装预留间隙，禁止四边完全锁死' });
    }
  }

  return checks;
}

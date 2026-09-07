import type { FrameModel, FrameSpec, Member } from '../../engine/types';
import type { KnowledgeBase } from '../../knowledge/types';
import { fallbackConnectorId } from '../../engine/select';

/** 所有手动截面入口共用兼容性回退；不可让“应用推荐”生成失配连接件。 */
export function sectionPatch(spec: FrameSpec, sectionId: string, kb: KnowledgeBase): Partial<FrameSpec> {
  const section = kb.sections.find(s => s.section.id === sectionId)?.section;
  if (!section) throw new Error('截面不在当前知识库中');
  const conn = kb.connectors.find(c => c.connector.id === spec.connectorId)?.connector;
  const compatible = conn?.compatible.series.includes(sectionId) && conn.compatible.slotWidths.includes(section.slot.width);
  const connectorId = compatible ? spec.connectorId : fallbackConnectorId(kb, sectionId);
  if (!connectorId) throw new Error('该截面没有兼容的主承重连接件');
  return { sectionId, connectorId, beamSectionId: undefined };
}

/** 只有与一个总体尺寸一一对应的整长件可反向编辑，分区短梁/中柱/斜撑只读。 */
export function memberLengthTarget(model: FrameModel, member: Member, kb: KnowledgeBase): 'width' | 'depth' | 'height' | null {
  const { spec } = model;
  const sec = kb.sections.find(s => s.section.id === spec.sectionId)!.section;
  const conn = kb.connectors.find(c => c.connector.id === spec.connectorId)!.connector;
  const round = sec.shape === 'round';
  const correction = round ? 0 : 2 * sec.size[0] - 2 * conn.lengthOffset;
  const same = (a: number, b: number) => Math.abs(a - b) < 0.01;
  if (member.role === 'beam-x' && same(member.length, spec.width - correction)) return 'width';
  if (member.role === 'beam-z' && same(member.length, spec.depth - correction)) return 'depth';
  const stack = round && spec.mobility === 'caster' ? 130 : 0;
  if (member.role === 'post' && same(member.length, spec.height - stack)) return 'height';
  return null;
}

export function resizeMember(model: FrameModel, member: Member, length: number, kb: KnowledgeBase): Partial<FrameSpec> {
  const target = memberLengthTarget(model, member, kb);
  if (!target) throw new Error('此构件长度由分区/层高派生，请在参数面板调整对应结构。');
  const overall = model.spec[target] + length - member.length;
  if (!Number.isFinite(length) || length <= 0 || overall < 200 || overall > 3000) throw new Error('调整后的总尺寸必须在200~3000mm范围内。');
  return { [target]: overall };
}
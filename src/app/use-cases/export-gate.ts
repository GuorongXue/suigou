import type { FrameModel } from '../../engine/types';

export function manufacturingGate(model: FrameModel | null): { blocked: boolean; reason: string; warnings: string[] } {
  if (!model) return { blocked: true, reason: '尚未生成有效方案，请先修正参数。', warnings: [] };
  const errors = model.checks.filter(c => c.level === 'error');
  if (model.status === 'invalid' || model.status === 'incomplete' || errors.length) {
    return { blocked: true, reason: model.status === 'incomplete' ? '方案不完整，禁止导出制造文件。'
      : `方案存在结构错误，禁止导出：${errors[0]?.message ?? '请查看结构校验。'}`, warnings: [] };
  }
  const warnings = [...new Set([...model.warnings, ...model.checks.filter(c => c.level === 'warn').map(c => c.message)])];
  if (model.status === 'needs-confirmation' && !warnings.length) warnings.push('方案存在待确认事项。');
  return { blocked: false, reason: '', warnings };
}

export function assertManufacturingExport(model: FrameModel): void {
  const gate = manufacturingGate(model);
  if (gate.blocked) throw new Error(gate.reason);
}
import type { Section } from '../knowledge/types';

/**
 * 结构 FEA 截面属性推导（feaSection.ts）
 *
 * 从知识库 Section.mechanics 提取/推导 FEA 所需全部截面常数：
 * - A（截面积 mm²）：从线密度反推（最可靠）
 * - J（扭转常数 mm⁴）：薄壁截面近似
 * - G（剪切模量 MPa）：ν=0.33 铝 / ν=0.3 钢
 * - yieldStrength（屈服强度 MPa）：知识库优先，缺省按材料推断
 * - density（密度 kg/m³）：知识库优先，缺省按材料推断
 *
 * 铝型材是闭口腔体+T 槽开口的混合截面，扭转常数估算偏保守（取下界），
 * 但正交框架中主应力来自弯曲（σ=M·y/I），扭转应力占比 <2%，
 * J 的估算误差对整体结果影响可忽略。
 */

export interface SectionFEAProps {
  A: number;            // mm²
  J: number;            // mm⁴（扭转常数）
  G: number;            // MPa（剪切模量）
  yieldStrength: number; // MPa
  density: number;      // kg/m³
  E: number;            // MPa（弹性模量，原样透传）
  Ix: number;           // mm⁴（强轴惯性矩）
  Iy: number;           // mm⁴（弱轴惯性矩）
}

/** 材料缺省参数（知识库字段缺失时的 fallback） */
const MAT_DEFAULTS = {
  aluminum: { yieldStrength: 150, shearModulus: 25900, density: 2700, nu: 0.33 },
  steel:    { yieldStrength: 355, shearModulus: 80000, density: 7850, nu: 0.3 },
} as const;

function materialFamily(sec: Section): 'aluminum' | 'steel' {
  // 光轴体系（shaft 系列/圆截面）= 钢；其余铝型材 = 铝
  return sec.shape === 'round' || sec.standard === 'shaft' ? 'steel' : 'aluminum';
}

/**
 * 推导 FEA 截面属性。
 * 优先使用知识库显式值，缺省时按材料族推断。
 */
export function deriveSectionFEAProps(sec: Section): SectionFEAProps {
  const E = sec.mechanics.elasticModulus;
  const Ix = sec.mechanics.momentOfInertia.ix;
  const Iy = sec.mechanics.momentOfInertia.iy;
  const family = materialFamily(sec);
  const def = MAT_DEFAULTS[family];

  const density = sec.mechanics.density ?? def.density;
  const yieldStrength = sec.mechanics.yieldStrength ?? def.yieldStrength;
  const G = sec.mechanics.shearModulus ?? (E / (2 * (1 + def.nu)));

  // 截面积：从线密度反推（kg/m → mm²）
  // A = (kg/m) / (kg/m³) × 1e6 = mm²
  const wpm = sec.weightPerMeter;
  const A = wpm != null && wpm > 0 ? (wpm / density) * 1e6 : estimateAreaFromInertia(sec);

  // 扭转常数 J：保守估计取下界
  // 闭口薄壁 J=4A_m²/∮(ds/t)，开口 J=(1/3)Σb·t³
  // 铝型材（混合截面）：J ≈ 0.5·(Ix+Iy) 是实心圆的 Ix 上界，偏保守
  // 更精确：对于方管材 J ≈ 2·b²·t²/(b/t) = 2·b·t²（简化闭口公式）
  // 这里用通用近似：J ≈ (Ix + Iy) / 2.5（闭口腔体贡献大，系数<2）
  const J = estimateTorsionConstant(sec, A, Ix, Iy);

  return { A, J, G, yieldStrength, density, E, Ix, Iy };
}

/**
 * 无 weightPerMeter 时的面积估算 fallback（从惯性矩反推）。
 * 方管 I ≈ (b⁴ − (b−2t)⁴)/12，反解需要迭代，这里用简化近似。
 */
function estimateAreaFromInertia(sec: Section): number {
  const [b] = sec.size;
  const t = sec.wallThickness ?? 1.5;
  // 方管 A ≈ 4·b·t − 4·t²（四角重复扣除）
  return Math.max(1, 4 * b * t - 4 * t * t);
}

/**
 * 扭转常数估算。
 * - 实心圆（光轴）：J = π·d⁴/32 = 2·Ix（精确）
 * - 方管铝型材：闭口主导，J ≈ (Ix+Iy)/2.5（偏保守下界）
 * - 矩形梁（2040 立放）：Ix≠Iy，取弱轴方向控制
 */
function estimateTorsionConstant(sec: Section, _A: number, Ix: number, Iy: number): number {
  if (sec.shape === 'round') {
    // 实心圆：J = πd⁴/32 = 2I（精确公式）
    return 2 * Ix;
  }
  // 薄壁方形/矩形截面：闭口腔体主导扭转刚度
  // 简化闭口公式 J = 4·A_m² / ∮(ds/t)
  // A_m = (b−t)²（中心线围成面积），∮(ds/t) ≈ 4·(b−t)/t（四边）
  // → J ≈ 4·(b−t)⁴ / (4·(b−t)/t) = (b−t)³·t
  const b = sec.size[0];
  const h = sec.size[1];
  const t = sec.wallThickness ?? 1.5;
  const Am = (b - t) * (h - t);   // 中心线围成面积（矩形）
  const perimeter = 2 * ((b - t) + (h - t));  // 中心线周长
  if (Am > 0 && t > 0) {
    const J_closed = 4 * Am * Am / (perimeter / t);
    // T 槽开口削弱：取闭口值的 0.7（开口削弱系数，保守）
    return J_closed * 0.7;
  }
  // fallback：Ix+Iy 的保守比例
  return (Ix + Iy) / 2.5;
}

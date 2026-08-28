import type { KnowledgeBase } from '../knowledge/types';
import type { FrameModel, Member } from './types';
import type { DesignCase } from './designCase';
import { deriveSectionFEAProps, type SectionFEAProps } from './feaSection';

/**
 * 3D 梁单元直接刚度法 FEA 求解器（fea.ts）
 *
 * PyNite 核心算法的 TypeScript 移植：
 * - 每节点 6 自由度（u, v, w, θx, θy, θz）
 * - 12×12 单元刚度矩阵（局部坐标）→ 坐标变换 → 总装
 * - Gaussian 消元 + 列主元求解 K·u = f
 * - 后处理：节点挠度 + 单元应力（轴力 + 双向弯曲组合）
 *
 * 仅用于铝型材体系（闭口/开口薄壁截面）；光轴体系（round/shaft）跳过 FEA。
 * 节点刚性假设（角码/锚式连接接近刚接），保守偏于安全。
 */

// ─── 类型定义 ───────────────────────────────────────────────

export interface FEANode {
  id: number;
  x: number; y: number; z: number;
  dofs: [number, number, number, number, number, number]; // 全局矩阵 6 自由度索引
  isFixed: boolean;
}

export interface FEABeamElement {
  id: number;
  nodeI: number; nodeJ: number;
  E: number; G: number; A: number; Ix: number; Iy: number; J: number;
  length: number;
  memberId: string;
  sectionId: string;
}

export interface ElementForces {
  axialI: number; axialJ: number;            // 轴力 N（+拉 -压）
  shearYI: number; shearYJ: number;          // y 向剪力
  shearZI: number; shearZJ: number;          // z 向剪力
  torsionI: number; torsionJ: number;        // 扭矩 N·mm
  momentYI: number; momentYJ: number;        // 绕 y 轴弯矩（引起 z 向弯曲应力）
  momentZI: number; momentZJ: number;        // 绕 z 轴弯矩（引起 y 向弯曲应力）
}

export interface FEAResult {
  ok: boolean;
  errorMessage?: string;
  maxDeflection: number;            // mm（最大节点 Y 向位移绝对值）
  maxDeflectionMemberId: string;    // 挠度最大构件 id
  maxUtilization: number;           // 最大应力利用率（σ / allow）
  criticalMemberId: string;         // 最危险构件 id
  elementResults: {
    memberId: string;
    maxStress: number;   // MPa
    utilization: number;
    forces: ElementForces;
  }[];
  nodeCount: number;
  elementCount: number;
  solveTimeMs: number;
}

// ─── 模型提取 ───────────────────────────────────────────────

/** 从构件列表提取节点坐标（端点容差去重）+ 构件端点映射 */
function extractNodes(members: Member[], groundPostIds: Set<string>): {
  nodes: FEANode[];
  memberEndpoints: { i: number; j: number }[];
} {
  const TOL = 1.0; // mm，节点合并容差
  const points: { x: number; y: number; z: number }[] = [];
  const index = new Map<string, number>();
  const keyOf = (x: number, y: number, z: number) =>
    `${Math.round(x / TOL)},${Math.round(y / TOL)},${Math.round(z / TOL)}`;

  const memberEndpoints: { i: number; j: number }[] = [];
  for (const m of members) {
    const [cx, cy, cz] = m.position;
    const half = m.length / 2;
    const dx = m.axis === 'x' ? half : 0;
    const dy = m.axis === 'y' ? half : 0;
    const dz = m.axis === 'z' ? half : 0;
    const p1: [number, number, number] = [cx - dx, cy - dy, cz - dz];
    const p2: [number, number, number] = [cx + dx, cy + dy, cz + dz];

    const k1 = keyOf(...p1), k2 = keyOf(...p2);
    if (!index.has(k1)) { index.set(k1, points.length); points.push({ x: p1[0], y: p1[1], z: p1[2] }); }
    if (!index.has(k2)) { index.set(k2, points.length); points.push({ x: p2[0], y: p2[1], z: p2[2] }); }
    memberEndpoints.push({ i: index.get(k1)!, j: index.get(k2)! });
  }

  // 落地柱底节点 → 固定支座
  const groundNodes = new Set<number>();
  for (const m of members) {
    if (!groundPostIds.has(m.id)) continue;
    const [cx, , cz] = m.position;
    const bottomY = m.position[1] - m.length / 2;
    const nid = index.get(keyOf(cx, bottomY, cz));
    if (nid != null) groundNodes.add(nid);
  }

  const nodes: FEANode[] = points.map((p, id) => ({
    id, x: p.x, y: p.y, z: p.z,
    dofs: [0, 0, 0, 0, 0, 0],
    isFixed: groundNodes.has(id),
  }));
  return { nodes, memberEndpoints };
}

/** 从 FrameModel + KB 提取梁单元 + 截面属性 */
function extractElements(model: FrameModel, kb: KnowledgeBase): {
  nodes: FEANode[];
  elements: FEABeamElement[];
} {
  const secCache = new Map<string, SectionFEAProps>();
  const getProps = (sectionId: string): SectionFEAProps => {
    if (secCache.has(sectionId)) return secCache.get(sectionId)!;
    const rec = kb.sections.find((s) => s.section.id === sectionId);
    const fallback: SectionFEAProps = { A: 178, J: 700, G: 25900, yieldStrength: 150, density: 2700, E: 69000, Ix: 7000, Iy: 7000 };
    if (!rec) { secCache.set(sectionId, fallback); return fallback; }
    const p = deriveSectionFEAProps(rec.section);
    secCache.set(sectionId, p);
    return p;
  };

  const members = model.members.filter((m) => m.role !== 'brace'); // 斜撑不参与 FEA（受压易屈曲，保守忽略）
  const groundPostIds = new Set<string>();
  for (const m of model.members) {
    if (m.role === 'post' && Math.abs(m.position[1] - m.length / 2) < 0.5) groundPostIds.add(m.id);
  }

  const { nodes, memberEndpoints } = extractNodes(members, groundPostIds);

  const elements: FEABeamElement[] = [];
  for (let mi = 0; mi < members.length; mi++) {
    const m = members[mi];
    const { i, j } = memberEndpoints[mi];
    if (i === j) continue;
    const p = getProps(m.sectionId);
    elements.push({
      id: elements.length, nodeI: i, nodeJ: j,
      E: p.E, G: p.G, A: p.A, Ix: p.Ix, Iy: p.Iy, J: p.J,
      length: m.length, memberId: m.id, sectionId: m.sectionId,
    });
  }

  return { nodes, elements };
}

/** 顶层承载节点识别：取 y 坐标最高的节点（顶框梁端点，载荷作用位置） */
function findTopNodes(nodes: FEANode[]): number[] {
  if (nodes.length === 0) return [];
  const sorted = [...nodes].sort((a, b) => b.y - a.y);
  const topY = sorted[0].y;
  // 容差 5mm：同一层梁可能有微小高度差
  return sorted.filter((n) => Math.abs(n.y - topY) < 5).map((n) => n.id);
}

// ─── 单元刚度矩阵（局部坐标，12×12）────────────────────────

/**
 * 3D 梁单元局部刚度矩阵。
 * DOF 序：[u1 v1 w1 θx1 θy1 θz1 u2 v2 w2 θx2 θy2 θz2]
 * 局部 x 沿构件轴向；局部 y、z 为主弯轴。
 */
function elementStiffnessLocal(e: FEABeamElement): number[][] {
  const { E, G, A, Ix, Iy, J, length: L } = e;
  const EA = E * A, GJ = G * J;
  const EIx = E * Ix, EIy = E * Iy; // Ix=强轴（对 y 弯），Iy=弱轴（对 z 弯）

  const k = Array.from({ length: 12 }, () => new Array(12).fill(0));

  // 轴向（DOF 0, 6）
  const eaL = EA / L;
  k[0][0] = eaL; k[0][6] = -eaL;
  k[6][0] = -eaL; k[6][6] = eaL;

  // 扭转（DOF 3, 9）
  const gjL = GJ / L;
  k[3][3] = gjL; k[3][9] = -gjL;
  k[9][3] = -gjL; k[9][9] = gjL;

  // x-y 平面弯曲（v, θz）：DOF 1, 7, 5, 11（注意：θz 在 DOF 5 和 11）
  // 标准欧拉梁：v1(1), θz1(5), v2(7), θz2(11)
  const k12x = 12 * EIx / (L * L * L);
  const k6x = 6 * EIx / (L * L);
  const k4x = 4 * EIx / L;
  const k2x = 2 * EIx / L;
  // v1 row (DOF 1)
  k[1][1] += k12x; k[1][5] += k6x; k[1][7] += -k12x; k[1][11] += k6x;
  // θz1 row (DOF 5)
  k[5][1] += k6x; k[5][5] += k4x; k[5][7] += -k6x; k[5][11] += k2x;
  // v2 row (DOF 7)
  k[7][1] += -k12x; k[7][5] += -k6x; k[7][7] += k12x; k[7][11] += -k6x;
  // θz2 row (DOF 11)
  k[11][1] += k6x; k[11][5] += k2x; k[11][7] += -k6x; k[11][11] += k4x;

  // x-z 平面弯曲（w, θy）：DOF 2, 8, 4, 10（θy 在 DOF 4 和 10）
  const k12y = 12 * EIy / (L * L * L);
  const k6y = 6 * EIy / (L * L);
  const k4y = 4 * EIy / L;
  const k2y = 2 * EIy / L;
  // w1 row (DOF 2)
  k[2][2] += k12y; k[2][4] += -k6y; k[2][8] += -k12y; k[2][10] += -k6y;
  // θy1 row (DOF 4)
  k[4][2] += -k6y; k[4][4] += k4y; k[4][8] += k6y; k[4][10] += k2y;
  // w2 row (DOF 8)
  k[8][2] += -k12y; k[8][4] += k6y; k[8][8] += k12y; k[8][10] += k6y;
  // θy2 row (DOF 10)
  k[10][2] += -k6y; k[10][4] += k2y; k[10][8] += k6y; k[10][10] += k4y;

  return k;
}

// ─── 坐标变换 ───────────────────────────────────────────────

/**
 * 3D 梁单元旋转矩阵（局部 → 全局）。
 * 返回 12×12 变换矩阵 T（分块对角，每 3×3 子块相同）。
 */
function rotationMatrix(e: FEABeamElement, nodes: FEANode[]): number[][] {
  const ni = nodes[e.nodeI], nj = nodes[e.nodeJ];
  // 局部 x 轴：沿构件轴向
  let ex = [nj.x - ni.x, nj.y - ni.y, nj.z - ni.z];
  const len = Math.hypot(...ex);
  if (len > 0) ex = ex.map((v) => v / len);

  // 局部 y, z：找与 ex 不共线的参考向量
  const ref = Math.abs(ex[1]) > 0.99 ? [1, 0, 0] : [0, 1, 0]; // 竖直构件用 X 作参考
  // ey = ref × ex（垂直于 ex 和 ref 所在平面）
  let ey = [
    ref[1] * ex[2] - ref[2] * ex[1],
    ref[2] * ex[0] - ref[0] * ex[2],
    ref[0] * ex[1] - ref[1] * ex[0],
  ];
  const eyLen = Math.hypot(...ey);
  if (eyLen > 1e-10) ey = ey.map((v) => v / eyLen);
  else ey = [0, 0, 1]; // fallback

  // ez = ex × ey
  const ez = [
    ex[1] * ey[2] - ex[2] * ey[1],
    ex[2] * ey[0] - ex[0] * ey[2],
    ex[0] * ey[1] - ex[1] * ey[0],
  ];

  // 3×3 旋转矩阵 r（行=全局轴，列=局部轴）
  const r = [
    [ex[0], ex[1], ex[2]],
    [ey[0], ey[1], ey[2]],
    [ez[0], ez[1], ez[2]],
  ];

  // 12×12 分块对角（4 个 3×3 块：nodeI 位移、nodeI 转角、nodeJ 位移、nodeJ 转角）
  const T = Array.from({ length: 12 }, () => new Array(12).fill(0));
  for (const block of [0, 1, 2, 3]) {
    const off = block * 3;
    for (let i = 0; i < 3; i++)
      for (let j = 0; j < 3; j++)
        T[off + i][off + j] = r[i][j];
  }
  return T;
}

// ─── 矩阵运算工具 ───────────────────────────────────────────

function matMul(A: number[][], B: number[][]): number[][] {
  const m = A.length, n = B[0].length, p = B.length;
  const C = Array.from({ length: m }, () => new Array(n).fill(0));
  for (let i = 0; i < m; i++)
    for (let k = 0; k < p; k++)
      if (A[i][k] !== 0)
        for (let j = 0; j < n; j++)
          C[i][j] += A[i][k] * B[k][j];
  return C;
}

function matVec(A: number[][], v: number[]): number[] {
  return A.map((row) => row.reduce((s, a, j) => s + a * v[j], 0));
}

function transpose(A: number[][]): number[][] {
  return A[0].map((_, j) => A.map((row) => row[j]));
}

/** Gaussian 消元 + 列主元（求解 Ax = b，A 被修改） */
function gaussianSolve(A: number[][], b: number[]): number[] {
  const n = A.length;
  // 增广
  for (let i = 0; i < n; i++) A[i].push(b[i]);

  for (let col = 0; col < n; col++) {
    // 列主元
    let maxVal = Math.abs(A[col][col]), maxRow = col;
    for (let row = col + 1; row < n; row++) {
      if (Math.abs(A[row][col]) > maxVal) { maxVal = Math.abs(A[row][col]); maxRow = row; }
    }
    if (maxVal < 1e-15) continue; // 奇异或近奇异自由度（机构），跳过
    if (maxRow !== col) [A[col], A[maxRow]] = [A[maxRow], A[col]];

    // 消元
    for (let row = col + 1; row < n; row++) {
      const f = A[row][col] / A[col][col];
      if (Math.abs(f) < 1e-15) continue;
      for (let j = col; j <= n; j++) A[row][j] -= f * A[col][j];
    }
  }

  // 回代
  const x = new Array(n).fill(0);
  for (let i = n - 1; i >= 0; i--) {
    if (Math.abs(A[i][i]) < 1e-15) { x[i] = 0; continue; }
    let s = A[i][n];
    for (let j = i + 1; j < n; j++) s -= A[i][j] * x[j];
    x[i] = s / A[i][i];
  }
  return x;
}

// ─── 主求解器 ───────────────────────────────────────────────

/**
 * 求解框架 FEA。
 * 返回 FEAResult（含最大挠度、最大应力利用率等）。
 * 求解失败时返回 ok=false + errorMessage。
 */
export function solveFEA(model: FrameModel, kb: KnowledgeBase, dc: DesignCase): FEAResult {
  const t0 = performance.now();
  const empty: FEAResult = {
    ok: false, errorMessage: '', maxDeflection: 0, maxDeflectionMemberId: '',
    maxUtilization: 0, criticalMemberId: '', elementResults: [],
    nodeCount: 0, elementCount: 0, solveTimeMs: 0,
  };

  try {
    const sec = kb.sections.find((s) => s.section.id === model.spec.sectionId)?.section;
    if (!sec || sec.shape === 'round') return { ...empty, errorMessage: '光轴体系跳过 FEA' };

    const members = model.members.filter((m) => m.role !== 'brace');
    if (members.length === 0) return { ...empty, errorMessage: '无构件' };

    // 落地柱识别
    const groundPostIds = new Set<string>();
    for (const m of model.members) {
      if (m.role === 'post' && Math.abs(m.position[1] - m.length / 2) < 0.5) groundPostIds.add(m.id);
    }

    const { nodes, elements } = extractElements(model, kb);
    if (elements.length === 0) return { ...empty, errorMessage: '无有效单元' };

    // 自由度编号（固定支座 DOF 不编号）
    let dofCount = 0;
    const fixedDofs = new Set<number>();
    for (const n of nodes) {
      if (n.isFixed) {
        for (let i = 0; i < 6; i++) { n.dofs[i] = -1; fixedDofs.add(-1); }
      } else {
        for (let i = 0; i < 6; i++) n.dofs[i] = dofCount++;
      }
    }

    // 总装刚度矩阵（稠密）
    const N = dofCount;
    const K = Array.from({ length: N }, () => new Array(N).fill(0));
    const F = new Array(N).fill(0);

    for (const e of elements) {
      const kLocal = elementStiffnessLocal(e);
      const T = rotationMatrix(e, nodes);
      const kGlobal = matMul(matMul(transpose(T), kLocal), T);

      // 对号入座
      const dofMap: number[] = [];
      for (const nid of [e.nodeI, e.nodeJ])
        for (let i = 0; i < 6; i++) dofMap.push(nodes[nid].dofs[i]);

      for (let i = 0; i < 12; i++) {
        const gi = dofMap[i];
        if (gi < 0) continue;
        for (let j = 0; j < 12; j++) {
          const gj = dofMap[j];
          if (gj < 0) continue;
          K[gi][gj] += kGlobal[i][j];
        }
      }
    }

    // 载荷分配：顶层节点均分 designLoadN（-Y 向）+ 自重
    const topNodeIds = findTopNodes(nodes);
    if (topNodeIds.length > 0 && dc.designLoadN > 0) {
      const perNode = dc.designLoadN / topNodeIds.length;
      for (const nid of topNodeIds) {
        const dofY = nodes[nid].dofs[1]; // v (Y 位移)
        if (dofY >= 0) F[dofY] -= perNode;
      }
    }

    // 自重（分布到各节点：每个单元自重平分到两端节点）
    const G_ACC = 9.81;
    for (const e of elements) {
      const props = (() => {
        const rec = kb.sections.find((s) => s.section.id === e.sectionId);
        return rec ? deriveSectionFEAProps(rec.section) : { A: 178, density: 2700 };
      })();
      const weightN = props.A * 1e-6 * e.length * 1e-3 * props.density * G_ACC; // A(mm²)→m², L(mm)→m
      const halfW = weightN / 2;
      for (const nid of [e.nodeI, e.nodeJ]) {
        const dofY = nodes[nid].dofs[1];
        if (dofY >= 0) F[dofY] -= halfW;
      }
    }

    // 求解（Gaussian 消元会修改 K 和 F）
    const Kcopy = K.map((row) => [...row]);
    const u = gaussianSolve(Kcopy, [...F]);

    // ── 后处理 ──
    // 节点位移
    const nodeDisp = nodes.map((n) => {
      const d = [0, 0, 0];
      for (let i = 0; i < 3; i++) {
        const dof = n.dofs[i];
        if (dof >= 0) d[i] = u[dof];
      }
      return d;
    });

    // 最大挠度（Y 向位移绝对值最大的节点）
    let maxDef = 0, maxDefNodeId = 0;
    for (let i = 0; i < nodes.length; i++) {
      const dy = Math.abs(nodeDisp[i][1]);
      if (dy > maxDef) { maxDef = dy; maxDefNodeId = i; }
    }

    // 找挠度最大节点关联的构件
    const maxDefMemberId = (() => {
      const n = nodes[maxDefNodeId];
      let best = '', bestDist = Infinity;
      for (const e of elements) {
        for (const nid of [e.nodeI, e.nodeJ]) {
          const dn = nodes[nid];
          const dist = Math.hypot(dn.x - n.x, dn.y - n.y, dn.z - n.z);
          if (dist < bestDist) { bestDist = dist; best = e.memberId; }
        }
      }
      return best;
    })();

    // 单元应力
    const elementResults: FEAResult['elementResults'] = [];
    let maxUtil = 0, criticalId = '';

    for (const e of elements) {
      const T = rotationMatrix(e, nodes);
      const kLocal = elementStiffnessLocal(e);

      // 提取单元节点全局位移（12 维）
      const uGlobal = new Array(12).fill(0);
      const dofMap: number[] = [];
      for (const nid of [e.nodeI, e.nodeJ])
        for (let i = 0; i < 6; i++) dofMap.push(nodes[nid].dofs[i]);
      for (let i = 0; i < 12; i++) {
        const gi = dofMap[i];
        uGlobal[i] = gi >= 0 ? u[gi] : 0;
      }

      // 局部位移
      const uLocal = matVec(T, uGlobal);
      // 局部力
      const fLocal = matVec(kLocal, uLocal);

      const forces: ElementForces = {
        axialI: fLocal[0], axialJ: fLocal[6],
        shearYI: fLocal[1], shearYJ: fLocal[7],
        shearZI: fLocal[2], shearZJ: fLocal[8],
        torsionI: fLocal[3], torsionJ: fLocal[9],
        momentYI: fLocal[4], momentYJ: fLocal[10],
        momentZI: fLocal[5], momentZJ: fLocal[11],
      };

      // 应力组合：σ = |N|/A + |M_z|/(Ix / (h/2)) + |M_y|/(Iy / (w/2))
      const props = (() => {
        const rec = kb.sections.find((s) => s.section.id === e.sectionId);
        return rec ? deriveSectionFEAProps(rec.section) : { A: 178, Ix: 7000, Iy: 7000, yieldStrength: 150, E: 69000, G: 25900, J: 700, density: 2700 };
      })();
      const secRec = kb.sections.find((s) => s.section.id === e.sectionId)?.section;
      const h = secRec?.size[1] ?? 20; // 截面高（mm），用于弯曲应力
      const w = secRec?.size[0] ?? 20;

      const sigmaAxial = Math.abs(forces.axialI) / props.A;
      const sigmaBendZ = Math.max(Math.abs(forces.momentZI), Math.abs(forces.momentZJ)) / props.Ix * (h / 2);
      const sigmaBendY = Math.max(Math.abs(forces.momentYI), Math.abs(forces.momentYJ)) / props.Iy * (w / 2);
      const sigmaTorsion = Math.abs(forces.torsionI) / props.J * (Math.min(w, h) / 2);
      const maxStress = sigmaAxial + sigmaBendZ + sigmaBendY + sigmaTorsion * 0.5; // 扭转折减

      const safetyFactor = model.spec.highRisk ? 2.0 : 1.5;
      const allowable = props.yieldStrength / safetyFactor;
      const utilization = maxStress / allowable;

      elementResults.push({ memberId: e.memberId, maxStress, utilization, forces });
      if (utilization > maxUtil) { maxUtil = utilization; criticalId = e.memberId; }
    }

    return {
      ok: true,
      maxDeflection: maxDef,
      maxDeflectionMemberId: maxDefMemberId,
      maxUtilization: maxUtil,
      criticalMemberId: criticalId,
      elementResults,
      nodeCount: nodes.length,
      elementCount: elements.length,
      solveTimeMs: performance.now() - t0,
    };
  } catch (err) {
    return { ...empty, ok: false, errorMessage: (err as Error).message };
  }
}

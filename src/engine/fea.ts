// @ts-nocheck
import { deriveSectionFEAProps } from './feaSection';

/* 3D beam FEA direct stiffness solver (fea.ts).
   Aluminum profiles only; round/shaft systems skipped.
   Node model: member ends + joint positions + post centerline nodes at each joint height.
   Posts split into segments at joint heights; rigid offset links (E x 1000, len ~ post half-width)
   connect post-centerline nodes to beam-end face nodes so the frame is a connected mechanism.
   Load is applied at the loaded-beam level (loadBeamY): desktop for workbenches, top frame otherwise. */

export interface FEANode { id: number; x: number; y: number; z: number;
  dofs: [number, number, number, number, number, number]; isFixed: boolean; }
export interface FEABeamElement { id: number; nodeI: number; nodeJ: number;
  E: number; G: number; A: number; Ix: number; Iy: number; J: number;
  length: number; memberId: string; sectionId: string; isOffset?: boolean; }
export interface ElementForces { axialI: number; axialJ: number; shearYI: number; shearYJ: number;
  shearZI: number; shearZJ: number; torsionI: number; torsionJ: number;
  momentYI: number; momentYJ: number; momentZI: number; momentZJ: number; }
export interface FEAResult { ok: boolean; errorMessage?: string; maxDeflection: number;
  maxDeflectionMemberId: string; maxUtilization: number; criticalMemberId: string;
  elementResults: { memberId: string; maxStress: number; utilization: number; forces: ElementForces; }[];
  nodeCount: number; elementCount: number; solveTimeMs: number; }

const MERGE_TOL = 1.0;
const RIGID_BOOST = 1000;

function keyOf(x, y, z) { return x.toFixed(4) + ',' + y.toFixed(4) + ',' + z.toFixed(4); }

/** Parametric position t of a point along member axis (null if off-axis). */
function paramOnMember(m, px, py, pz) {
  const [cx, cy, cz] = m.position, half = m.length / 2;
  let dv, ax, ay, az;
  if (m.tilt != null && m.role === 'brace') {
    dv = [Math.cos(m.tilt), Math.sin(m.tilt), 0];
    ax = cx - half * dv[0]; ay = cy - half * dv[1]; az = cz - half * dv[2];
  } else {
    const dx = m.axis === 'x' ? half : 0, dy = m.axis === 'y' ? half : 0, dz = m.axis === 'z' ? half : 0;
    dv = m.axis === 'x' ? [1, 0, 0] : m.axis === 'y' ? [0, 1, 0] : [0, 0, 1];
    ax = cx - dx; ay = cy - dy; az = cz - dz;
  }
  const t = (px - ax) * dv[0] + (py - ay) * dv[1] + (pz - az) * dv[2];
  if (t < -MERGE_TOL || t > m.length + MERGE_TOL) return null;
  const proj = [ax + t * dv[0], ay + t * dv[1], az + t * dv[2]];
  return Math.hypot(px - proj[0], py - proj[1], pz - proj[2]) < MERGE_TOL ? t : null;
}

/** Extract FE model: nodes + elements with post splitting + rigid offset links. */
function extractFEModel(model, kb) {
  const secCache = new Map();
  const getProps = (sectionId) => {
    if (secCache.has(sectionId)) return secCache.get(sectionId);
    const rec = kb.sections.find((s) => s.section.id === sectionId);
    const fallback = { A: 178, J: 700, G: 25900, yieldStrength: 150, density: 2700, E: 69000, Ix: 7000, Iy: 7000 };
    const p = rec ? deriveSectionFEAProps(rec.section) : fallback;
    secCache.set(sectionId, p);
    return p;
  };
  const members = model.members;
  const joints = model.joints;
  const pts = [];
  const nidx = new Map();
  const addNode = (x, y, z) => {
    const k = keyOf(x, y, z);
    if (!nidx.has(k)) { nidx.set(k, pts.length); pts.push({ x, y, z }); }
    return nidx.get(k);
  };
  // 1) Member endpoints (beam ends at post face, post ends at centerline, brace ends at tilt).
  for (const m of members) {
    const [cx, cy, cz] = m.position, half = m.length / 2;
    let dx, dy, dz;
    if (m.tilt != null && m.role === 'brace') { dx = half * Math.cos(m.tilt); dy = half * Math.sin(m.tilt); dz = 0; }
    else { dx = m.axis === 'x' ? half : 0; dy = m.axis === 'y' ? half : 0; dz = m.axis === 'z' ? half : 0; }
    addNode(cx - dx, cy - dy, cz - dz);
    addNode(cx + dx, cy + dy, cz + dz);
  }
  // 2) Post centerline nodes at each joint height + offset link records.
  const jointsByPost = new Map();
  for (const j of joints) {
    if (!jointsByPost.has(j.postMemberId)) jointsByPost.set(j.postMemberId, []);
    jointsByPost.get(j.postMemberId).push(j);
  }
  const offsetLinks = [];
  for (const m of members) {
    if (m.role !== 'post') continue;
    const px = m.position[0], pz = m.position[2];
    for (const j of jointsByPost.get(m.id) || []) {
      const cy = j.position[1];
      const center = addNode(px, cy, pz);
      const face = addNode(j.position[0], j.position[1], j.position[2]);
      offsetLinks.push({ center, face, postId: m.id });
    }
  }
  // Ground (fixed) nodes = post bottom centerline nodes at y=0.
  const groundNodes = new Set();
  for (const m of members) {
    if (m.role !== 'post') continue;
    if (Math.abs(m.position[1] - m.length / 2) > 0.5) continue;
    const bottomY = m.position[1] - m.length / 2;
    const nid = nidx.get(keyOf(m.position[0], bottomY, m.position[2]));
    if (nid != null) groundNodes.add(nid);
  }
  // Build elements: split each member at all nodes lying on it.
  const elements = [];
  const addElement = (a, b, m, boost, isOffset) => {
    if (a === b) return;
    const p = getProps(m.sectionId);
    const pa = pts[a], pb = pts[b];
    const length = Math.hypot(pb.x - pa.x, pb.y - pa.y, pb.z - pa.z);
    if (length < 1e-6) return;
    elements.push({ id: elements.length, nodeI: a, nodeJ: b,
      E: p.E * boost, G: p.G * boost, A: p.A, Ix: p.Ix, Iy: p.Iy, J: p.J,
      length, memberId: m.id, sectionId: m.sectionId, isOffset });
  };
  for (let mi = 0; mi < members.length; mi++) {
    const m = members[mi];
    const onNodes = [];
    for (let nid = 0; nid < pts.length; nid++) {
      const p = pts[nid];
      const t = paramOnMember(m, p.x, p.y, p.z);
      if (t != null) onNodes.push({ t, id: nid });
    }
    onNodes.sort((a, b) => a.t - b.t);
    for (let k = 0; k < onNodes.length - 1; k++) {
      const len = onNodes[k + 1].t - onNodes[k].t;
      if (len < 1e-3) continue;
      addElement(onNodes[k].id, onNodes[k + 1].id, m, 1, false);
    }
  }
  // Rigid offset links: post centerline node -> beam-end face node.
  for (const link of offsetLinks) {
    const m = members.find((mm) => mm.id === link.postId);
    addElement(link.center, link.face, m, 100, true);
  }
  const nodes = pts.map((p, id) => ({ id, x: p.x, y: p.y, z: p.z, dofs: [0, 0, 0, 0, 0, 0], isFixed: groundNodes.has(id) }));
  return { nodes, elements };
}

/** Loaded-beam level (loadBeamY): desktop for workbenches, else top frame. */
function computeLoadBeamY(model) {
  const spec = model.spec;
  const targetDeskTop = spec.workbenchDeskTopHeightMm ?? Math.min(spec.height, 740);
  const desktop = spec.scene === 'workbench'
    ? model.panels.filter((p) => p.mode === 'shelf-overlap' || p.mode === 'top-inset')
        .sort((a, b) => Math.abs((a.position[1] + a.boxSize[1] / 2) - targetDeskTop) - Math.abs((b.position[1] + b.boxSize[1] / 2) - targetDeskTop))[0]
    : undefined;
  const beamH = 30;
  const loadBeamY = desktop
    ? (desktop.mode === 'top-inset' ? spec.height - beamH / 2 : desktop.position[1] - desktop.boxSize[1] / 2 - beamH / 2)
    : spec.height - beamH / 2;
  return loadBeamY;
}

/** Nodes at the loaded-beam level (loadBeamY), within tolerance. */
function findLoadedNodes(model, nodes) {
  const loadBeamY = computeLoadBeamY(model);
  return nodes.filter((n) => Math.abs(n.y - loadBeamY) < 5).map((n) => n.id);
}

/* 12x12 local beam stiffness. DOF order: u1 v1 w1 rx1 ry1 rz1 u2 v2 w2 rx2 ry2 rz2. */
function elementStiffnessLocal(e) {
  const { E, G, A, Ix, Iy, J, length: L } = e;
  const EA = E * A, GJ = G * J, EIx = E * Ix, EIy = E * Iy;
  const k = Array.from({ length: 12 }, () => new Array(12).fill(0));
  const eaL = EA / L;
  k[0][0] = eaL; k[0][6] = -eaL; k[6][0] = -eaL; k[6][6] = eaL;
  const gjL = GJ / L;
  k[3][3] = gjL; k[3][9] = -gjL; k[9][3] = -gjL; k[9][9] = gjL;
  const k12x = 12 * EIx / (L * L * L), k6x = 6 * EIx / (L * L), k4x = 4 * EIx / L, k2x = 2 * EIx / L;
  k[1][1] += k12x; k[1][5] += k6x; k[1][7] += -k12x; k[1][11] += k6x;
  k[5][1] += k6x; k[5][5] += k4x; k[5][7] += -k6x; k[5][11] += k2x;
  k[7][1] += -k12x; k[7][5] += -k6x; k[7][7] += k12x; k[7][11] += -k6x;
  k[11][1] += k6x; k[11][5] += k2x; k[11][7] += -k6x; k[11][11] += k4x;
  const k12y = 12 * EIy / (L * L * L), k6y = 6 * EIy / (L * L), k4y = 4 * EIy / L, k2y = 2 * EIy / L;
  k[2][2] += k12y; k[2][4] += -k6y; k[2][8] += -k12y; k[2][10] += -k6y;
  k[4][2] += -k6y; k[4][4] += k4y; k[4][8] += k6y; k[4][10] += k2y;
  k[8][2] += -k12y; k[8][4] += k6y; k[8][8] += k12y; k[8][10] += k6y;
  k[10][2] += -k6y; k[10][4] += k2y; k[10][8] += k6y; k[10][10] += k4y;
  return k;
}

/* 12x12 local-to-global rotation (4 identical 3x3 direction-cosine blocks). */
function rotationMatrix(e, nodes) {
  const ni = nodes[e.nodeI], nj = nodes[e.nodeJ];
  let ex = [nj.x - ni.x, nj.y - ni.y, nj.z - ni.z];
  const len = Math.hypot(...ex);
  if (len > 0) ex = ex.map((v) => v / len);
  const ref = Math.abs(ex[1]) > 0.99 ? [1, 0, 0] : [0, 1, 0];
  let ey = [ref[1] * ex[2] - ref[2] * ex[1], ref[2] * ex[0] - ref[0] * ex[2], ref[0] * ex[1] - ref[1] * ex[0]];
  const eyLen = Math.hypot(...ey);
  if (eyLen > 1e-10) ey = ey.map((v) => v / eyLen); else ey = [0, 0, 1];
  const ez = [ex[1] * ey[2] - ex[2] * ey[1], ex[2] * ey[0] - ex[0] * ey[2], ex[0] * ey[1] - ex[1] * ey[0]];
  const r = [[ex[0], ex[1], ex[2]], [ey[0], ey[1], ey[2]], [ez[0], ez[1], ez[2]]];
  const T = Array.from({ length: 12 }, () => new Array(12).fill(0));
  for (const block of [0, 1, 2, 3]) { const off = block * 3; for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) T[off + i][off + j] = r[i][j]; }
  return T;
}

function matMul(A, B) { const m = A.length, n = B[0].length, p = B.length;
  const C = Array.from({ length: m }, () => new Array(n).fill(0));
  for (let i = 0; i < m; i++) for (let k = 0; k < p; k++) if (A[i][k] !== 0) for (let j = 0; j < n; j++) C[i][j] += A[i][k] * B[k][j];
  return C; }
function matVec(A, v) { return A.map((row) => row.reduce((s, a, j) => s + a * v[j], 0)); }
function transpose(A) { return A[0].map((_, j) => A.map((row) => row[j])); }

function gaussianSolve(A, b) {
  const n = A.length;
  for (let i = 0; i < n; i++) A[i].push(b[i]);
  for (let col = 0; col < n; col++) {
    let maxVal = Math.abs(A[col][col]), maxRow = col;
    for (let row = col + 1; row < n; row++) { if (Math.abs(A[row][col]) > maxVal) { maxVal = Math.abs(A[row][col]); maxRow = row; } }
    if (maxVal < 1e-15) continue;
    if (maxRow !== col) { const tmp = A[col]; A[col] = A[maxRow]; A[maxRow] = tmp; }
    for (let row = col + 1; row < n; row++) {
      const f = A[row][col] / A[col][col];
      if (Math.abs(f) < 1e-15) continue;
      for (let j = col; j <= n; j++) A[row][j] -= f * A[col][j];
    }
  }
  const x = new Array(n).fill(0);
  for (let i = n - 1; i >= 0; i--) {
    if (Math.abs(A[i][i]) < 1e-15) { x[i] = 0; continue; }
    let s = A[i][n];
    for (let j = i + 1; j < n; j++) s -= A[i][j] * x[j];
    x[i] = s / A[i][i];
  }
  return x;
}

export function solveFEA(model, kb, dc) {
  const t0 = performance.now();
  const empty = { ok: false, errorMessage: '', maxDeflection: 0, maxDeflectionMemberId: '', maxUtilization: 0, criticalMemberId: '', elementResults: [], nodeCount: 0, elementCount: 0, solveTimeMs: 0 };
  try {
    const sec = kb.sections.find((s) => s.section.id === model.spec.sectionId);
    if (!sec || sec.section.shape === 'round') return { ...empty, errorMessage: 'round' };
    const hasShearSystem = model.spec.brace || (() => { const sp = (m) => m !== 'none' && m !== 'wire-mesh'; return sp(model.spec.backPanel) || sp(model.spec.leftPanel) || sp(model.spec.rightPanel); })();
    if (!hasShearSystem) return { ...empty, ok: false, errorMessage: 'no shear' };
    if (model.members.length === 0) return { ...empty, errorMessage: 'no members' };
    const { nodes, elements } = extractFEModel(model, kb);
    if (elements.length === 0) return { ...empty, errorMessage: 'no elements' };

    let dofCount = 0;
    for (const n of nodes) { if (n.isFixed) { for (let i = 0; i < 6; i++) n.dofs[i] = -1; } else { for (let i = 0; i < 6; i++) n.dofs[i] = dofCount++; } }
    const N = dofCount;
    const K = Array.from({ length: N }, () => new Array(N).fill(0));
    const F = new Array(N).fill(0);

    for (const e of elements) {
      const kLocal = elementStiffnessLocal(e);
      const T = rotationMatrix(e, nodes);
      const kGlobal = matMul(matMul(transpose(T), kLocal), T);
      const dofMap = [];
      for (const nid of [e.nodeI, e.nodeJ]) for (let i = 0; i < 6; i++) dofMap.push(nodes[nid].dofs[i]);
      for (let i = 0; i < 12; i++) { const gi = dofMap[i]; if (gi < 0) continue;
        for (let j = 0; j < 12; j++) { const gj = dofMap[j]; if (gj < 0) continue; K[gi][gj] += kGlobal[i][j]; } }
    }

    // Artificial rotational springs: eliminate mechanism singularities
    let _sumEA = 0; for (const e of elements) _sumEA += e.E * e.A / e.length;
    const avgEA = _sumEA / elements.length;
    for (const n of nodes) { for (let ri = 3; ri < 6; ri++) { const d = n.dofs[ri]; if (d >= 0) K[d][d] += avgEA * 1e-4; } }

    // Load applied at loaded-beam level (loadBeamY): desktop for workbenches, top frame otherwise.
    const loadedNodeIds = findLoadedNodes(model, nodes);
    if (loadedNodeIds.length > 0 && dc.designLoadN > 0) {
      const perNode = dc.designLoadN / loadedNodeIds.length;
      for (const nid of loadedNodeIds) { const dofY = nodes[nid].dofs[1]; if (dofY >= 0) F[dofY] -= perNode; }
    }
    const G_ACC = 9.81;
    for (const e of elements) {
      if (e.isOffset) continue;
      const rec = kb.sections.find((s) => s.section.id === e.sectionId);
      const props = rec ? deriveSectionFEAProps(rec.section) : { A: 178, density: 2700 };
      const weightN = props.A * 1e-6 * e.length * 1e-3 * props.density * G_ACC;
      const halfW = weightN / 2;
      for (const nid of [e.nodeI, e.nodeJ]) { const dofY = nodes[nid].dofs[1]; if (dofY >= 0) F[dofY] -= halfW; }
    }

    const u = gaussianSolve(K.map((row) => row.slice()), F.slice());

    const nodeDisp = nodes.map((n) => { const d = [0, 0, 0]; for (let i = 0; i < 3; i++) { const dof = n.dofs[i]; if (dof >= 0) d[i] = u[dof]; } return d; });
    let maxDef = 0, maxDefNodeId = 0;
    for (let i = 0; i < nodes.length; i++) { const dy = Math.abs(nodeDisp[i][1]); if (dy > maxDef) { maxDef = dy; maxDefNodeId = i; } }

    const maxDefMemberId = (() => {
      const n = nodes[maxDefNodeId]; let best = '', bestDist = Infinity;
      for (const e of elements) { if (e.isOffset) continue;
        for (const nid of [e.nodeI, e.nodeJ]) { const dn = nodes[nid]; const dist = Math.hypot(dn.x - n.x, dn.y - n.y, dn.z - n.z); if (dist < bestDist) { bestDist = dist; best = e.memberId; } } }
      return best;
    })();

    const elementResults = [];
    let maxUtil = 0, criticalId = '';

    for (const e of elements) {
      if (e.isOffset) continue;
      const T = rotationMatrix(e, nodes);
      const kLocal = elementStiffnessLocal(e);
      const uGlobal = new Array(12).fill(0);
      const dofMap = [];
      for (const nid of [e.nodeI, e.nodeJ]) for (let i = 0; i < 6; i++) dofMap.push(nodes[nid].dofs[i]);
      for (let i = 0; i < 12; i++) { const gi = dofMap[i]; uGlobal[i] = gi >= 0 ? u[gi] : 0; }
      const uLocal = matVec(T, uGlobal);
      const fLocal = matVec(kLocal, uLocal);
      const forces = { axialI: fLocal[0], axialJ: fLocal[6], shearYI: fLocal[1], shearYJ: fLocal[7], shearZI: fLocal[2], shearZJ: fLocal[8], torsionI: fLocal[3], torsionJ: fLocal[9], momentYI: fLocal[4], momentYJ: fLocal[10], momentZI: fLocal[5], momentZJ: fLocal[11] };

      const props = (() => { const rec = kb.sections.find((s) => s.section.id === e.sectionId); return rec ? deriveSectionFEAProps(rec.section) : { A: 178, Ix: 7000, Iy: 7000, yieldStrength: 150, E: 69000, G: 25900, J: 700, density: 2700 }; })();
      const secRec = kb.sections.find((s) => s.section.id === e.sectionId);
      const secSize = secRec ? secRec.section.size : [20, 20];
      const h = secSize[1], w = secSize[0];

      const sigmaAxial = Math.abs(forces.axialI) / props.A;
      const sigmaBendZ = Math.max(Math.abs(forces.momentZI), Math.abs(forces.momentZJ)) / props.Ix * (h / 2);
      const sigmaBendY = Math.max(Math.abs(forces.momentYI), Math.abs(forces.momentYJ)) / props.Iy * (w / 2);
      const sigmaTorsion = Math.abs(forces.torsionI) / props.J * (Math.min(w, h) / 2);
      const maxStress = sigmaAxial + sigmaBendZ + sigmaBendY + sigmaTorsion * 0.5;

      const safetyFactor = model.spec.highRisk ? 2.0 : 1.5;
      const allowable = props.yieldStrength / safetyFactor;
      const utilization = maxStress / allowable;
      elementResults.push({ memberId: e.memberId, maxStress, utilization, forces });
      if (utilization > maxUtil) { maxUtil = utilization; criticalId = e.memberId; }
    }

    return { ok: true, maxDeflection: maxDef, maxDeflectionMemberId: maxDefMemberId, maxUtilization: maxUtil, criticalMemberId: criticalId, elementResults, nodeCount: nodes.length, elementCount: elements.length, solveTimeMs: performance.now() - t0 };
  } catch (err) {
    return { ...empty, ok: false, errorMessage: err.message };
  }
}

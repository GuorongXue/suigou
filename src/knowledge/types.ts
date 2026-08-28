export interface Meta {
  id: string;
  source: string;
  confidence: 'verified' | 'public' | 'inferred' | string;
  review: string;
  version: string;
  updated?: string;
}

export interface SlotDef {
  type: string;
  width: number;
}

export interface FaceDef {
  index: number;
  normal: [number, number, number];
  slots: { offset: number; width: number }[];
}

/** 显示几何参数（近似值，仅用于参数化挤出渲染） */
export interface SectionGeometry {
  lipDepth: number;
  cavityWidth: number;
  cavityDepth: number;
}

export interface Section {
  id: string;
  name: string;
  standard: string;
  series: number;
  /** 截面形状：box=方型材（默认）/ round=光轴圆棒（无槽无faces，十字夹持体系） */
  shape?: 'box' | 'round';
  size: [number, number];
  slot: SlotDef;
  wallThickness: number | null;     // A 翅壁厚度（结构计算用）
  slotWallThickness: number | null;  // 槽口壁厚 T（锚式公式 G=19-T+2 用）
  weightPerMeter: number | null;
  coreHole: { diameter: number; tapping: string; tapDepth: number };
  /** 多芯孔位置（截面局部 [x,y]，矩形截面如 2040 有双芯孔）；缺省 = [[0,0]] */
  coreHolePositions?: [number, number][];
  faces: FaceDef[];
  outlineRef: string;
  geometry: SectionGeometry;
  price: { perMeter: number | null; currency?: string; tax?: boolean };
  mechanics: {
    momentOfInertia: { ix: number; iy: number; range?: [number, number] };
    elasticModulus: number;
    /** 材料屈服强度 MPa（6063-T5 典型值 ~150，45# 钢 ~355）；缺省时按材料推断 */
    yieldStrength?: number;
    /** 剪切模量 MPa（缺省时 G=E/(2*(1+ν))，铝 ν=0.33） */
    shearModulus?: number;
    /** 材料密度 kg/m³（缺省时按材料推断：铝 2700，钢 7850） */
    density?: number;
  };
}

export interface SectionRecord {
  meta: Meta;
  section: Section;
}

/** 连接件加工特征（knowledge/connectors/*.yaml machining[]） */
export type ConnectorMachiningOp =
  | { type: 'through-hole'; diameter: number; onMember?: string; offsetFromEnd?: string; note?: string }
  | { type: 'end-tap'; thread: string; depth: number; pitch?: number; onMember?: string; note?: string }
  | { type: 'counterbore'; d: number; D: number; depth: number; onMember?: string; note?: string }
  | { type: 'wrench-hole'; diameter: number; onMember?: string; note?: string };

export interface Connector {
  id: string;
  name: string;
  category: string;
  visibility: string;
  compatible: { slotWidths: number[]; series: string[] };
  strengthClass: number;
  loadRole: string;
  note?: string;
  removable: boolean;
  lengthOffset: number;
  attach: Record<string, unknown>;
  machining: ConnectorMachiningOp[];
  bom: { sku: string; qty: number; priceUntaxed?: number }[];
}

export interface ConnectorRecord {
  meta: Meta;
  connector: Connector;
}

/** 板材规格（knowledge/panels.yaml） */
export interface PanelSpecDef {
  name: string;
  thickness: number;
  kgPerM2: number;
  pricePerM2: number;
  mount: 't-nut-screw' | 'gasket-clamp' | 'shelf-support' | 'corner-flat';
  holeDiameter: number;
  mountNote: string;
}

/** 紧固件单价（knowledge/fasteners.yaml） */
export interface FastenerDef {
  name: string;
  price: number;
}

/** 尺寸档位：真实物件的 min/std/max（knowledge/archetypes.yaml） */
export interface DimBand {
  min?: number;
  std?: number;
  max?: number;
  hutchMin?: number;
  hutchMax?: number;
}

/** 物件形态原型（真实样子的数据化） */
export interface ArchetypeDef {
  name: string;
  deskTopHeightMm?: DimBand;
  depthMm?: DimBand;
  widthMm?: DimBand;
  overallHeightMm?: DimBand;
  upperShelfDepthRatio?: DimBand;
  shelfPitchMm?: DimBand;
  topology?: Record<string, string>;
  note?: string;
  [key: string]: unknown;
}

export interface KnowledgeBase {
  sections: SectionRecord[];
  connectors: ConnectorRecord[];
  rules: Record<string, unknown>;   // selection/connection/validation 等原始规则文档，M3 时再类型化
  tests: Record<string, unknown>;
  materials: Record<string, unknown>;
  panels: Record<string, PanelSpecDef>;
  fasteners: Record<string, FastenerDef>;
  archetypes: Record<string, ArchetypeDef>;
}

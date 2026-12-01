/**
 * Build the reviewed logical architecture, without rewriting the physical topology or Excel.
 * node _build_logical_architecture.mjs [--export] [--publish-vault]
 * Rendering uses the existing offline diagrams.net viewer and locally installed Chrome.
 */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const LOGOS = path.join(HERE, '..', 'logos');
const STEM = '康明斯数据中台-逻辑架构图-优化版';
const WIDTH = 2400;
const HEIGHT = 1660;
const FONT = 'Microsoft YaHei';
const CHROME = process.env.CHROME_PATH ?? 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const VIEWER = path.join(HERE, 'viewer-static.min.js');
const VERSION = 'V1.0 · 2026-09-20';
const args = new Set(process.argv.slice(2));
for (const arg of args) assert(['--export', '--publish-vault'].includes(arg), `Unknown argument: ${arg}`);
assert(!args.has('--publish-vault') || args.has('--export'), 'Publishing requires --export');

const C = {
  ink: '#183248', muted: '#526777', line: '#D5DFE6', white: '#FFFFFF',
  source: '#F3F6F8', blue: '#2B6C9C', blueLight: '#ECF4FA',
  teal: '#19766C', tealLight: '#E9F5F2', amber: '#A56C19', amberLight: '#FFF6E5',
  purple: '#77639B', purpleLight: '#F3F0F9', gray: '#788997',
};

const xmlEscape = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;')
  .replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&apos;');
const sha = filename => createHash('sha256').update(fs.readFileSync(filename)).digest('hex');
const preserved = ['康明斯数据中台-物理软件拓扑图.drawio', '康明斯数据中台-配置清单.xlsx']
  .map(name => ({ name, hash: sha(path.join(HERE, name)) }));
const logoCache = new Map();

function logoUri(name) {
  if (!logoCache.has(name)) {
    const filename = ['svg', 'png'].map(ext => path.join(LOGOS, `${name}.${ext}`)).find(fs.existsSync);
    assert(filename, `Missing logo: ${name}`);
    const mime = filename.endsWith('.svg') ? 'image/svg+xml' : 'image/png';
    logoCache.set(name, `data:${mime};base64,${fs.readFileSync(filename).toString('base64')}`);
  }
  return logoCache.get(name);
}

class Diagram {
  constructor(id, name) {
    this.id = id;
    this.name = name;
    this.cells = [];
    this.backdrops = [];
    this.edgeCells = [];
    this.nodes = new Map();
    this.texts = [];
    this.edges = [];
    this.rect('canvas', 0, 0, WIDTH, HEIGHT, { fill: C.white, stroke: 'none', underlay: true });
  }

  vertex(id, x, y, width, height, style, value = '', parent = '1') {
    assert(!this.nodes.has(id), `Duplicate node: ${id}`);
    const parentNode = parent === '1' ? { absoluteX: 0, absoluteY: 0 } : this.nodes.get(parent);
    assert(parentNode, `Unknown parent: ${parent}`);
    const node = { id, x, y, width, height, parent,
      absoluteX: parentNode.absoluteX + x, absoluteY: parentNode.absoluteY + y };
    this.nodes.set(id, node);
    this.cells.push(`<mxCell id="${id}" value="${xmlEscape(value)}" style="${xmlEscape(style)}" vertex="1" parent="${parent}"><mxGeometry x="${x}" y="${y}" width="${width}" height="${height}" as="geometry"/></mxCell>`);
    return node;
  }

  rect(id, x, y, width, height, options = {}) {
    const { fill = C.white, stroke = C.line, dashed = false, radius = 10, parent = '1', underlay = false } = options;
    const node = this.vertex(id, x, y, width, height,
      `rounded=${radius ? 1 : 0};absoluteArcSize=1;arcSize=${radius};whiteSpace=wrap;html=1;fillColor=${fill};strokeColor=${stroke};strokeWidth=1.4;${dashed ? 'dashed=1;dashPattern=6 4;' : ''}`, '', parent);
    if (underlay) this.backdrops.push(this.cells.pop());
    return node;
  }

  text(id, x, y, width, height, lines, options = {}) {
    const { size = 22, color = C.ink, bold = false, align = 'left', parent = '1', lineHeight = size * 1.35, fill = 'none' } = options;
    lines = Array.isArray(lines) ? lines : [lines];
    const value = `<div style="font-family:'${FONT}',sans-serif;font-size:${size}px;line-height:${lineHeight}px;font-weight:${bold ? 700 : 400};white-space:nowrap;margin:0;text-align:${align};color:${color}">${lines.map(xmlEscape).join('<br>')}</div>`;
    const node = this.vertex(id, x, y, width, height,
      `text;html=1;whiteSpace=wrap;overflow=visible;fillColor=${fill};strokeColor=none;align=${align};verticalAlign=middle;spacing=0;fontFamily=${FONT};fontSize=${size};fontColor=${color};fontStyle=${bold ? 1 : 0};`, value, parent);
    this.texts.push({ ...node, lines, size, lineHeight, bold });
  }

  card(id, x, y, width, height, title, lines, options = {}) {
    const { fill = C.white, stroke = C.line, accent = stroke, dashed = false,
      logo, titleSize = 25, bodySize = 20, titleColor = C.ink, bodyColor = C.muted } = options;
    this.rect(id, x, y, width, height, { fill, stroke, dashed });
    this.rect(`${id}-accent`, 0, 10, 4, height - 20, { fill: accent, stroke: 'none', radius: 0, parent: id });
    if (logo) this.vertex(`${id}-logo`, 18, 17, 32, 32,
      `shape=image;imageAspect=1;aspect=fixed;image=${logoUri(logo)};`, '', id);
    this.text(`${id}-title`, logo ? 62 : 20, 14, width - (logo ? 80 : 40), 36, title,
      { size: titleSize, bold: true, color: titleColor, parent: id });
    this.text(`${id}-body`, 20, 54, width - 40, height - 62, lines,
      { size: bodySize, color: bodyColor, parent: id });
  }

  edge(id, source, target, options = {}) {
    const { color = C.teal, from = [1, 0.5], to = [0, 0.5], points = [], dashed = false, both = false } = options;
    assert(this.nodes.has(source) && this.nodes.has(target), `Unknown edge endpoint: ${id}`);
    assert(!this.edges.some(edge => edge.id === id), `Duplicate edge: ${id}`);
    this.edges.push({ id, source, target, color, dashed });
    const waypoints = points.length ? `<Array as="points">${points.map(([x, y]) => `<mxPoint x="${x}" y="${y}"/>`).join('')}</Array>` : '';
    const style = `edgeStyle=orthogonalEdgeStyle;rounded=0;orthogonalLoop=1;jettySize=auto;html=1;strokeWidth=2.6;strokeColor=${color};endArrow=block;endFill=1;startArrow=${both ? 'block' : 'none'};startFill=1;exitX=${from[0]};exitY=${from[1]};exitDx=0;exitDy=0;entryX=${to[0]};entryY=${to[1]};entryDx=0;entryDy=0;jumpStyle=arc;jumpSize=8;${dashed ? 'dashed=1;dashPattern=6 4;' : ''}`;
    // Paint connectors above section backgrounds but below cards and their labels.
    this.edgeCells.push(`<mxCell id="${id}" value="" style="${style}" edge="1" parent="1" source="${source}" target="${target}"><mxGeometry relative="1" as="geometry">${waypoints}</mxGeometry></mxCell>`);
  }

  section(id, x, y, width, height, title, color, fill) {
    this.rect(id, x, y, width, height, { fill, stroke: C.line, radius: 16, underlay: true });
    this.rect(`${id}-rule`, x + 18, y + 22, 5, 30, { fill: color, stroke: 'none', radius: 0 });
    this.text(`${id}-heading`, x + 36, y + 19, width - 54, 40, title, { size: 26, color, bold: true });
  }

  model() {
    return `<mxGraphModel dx="${WIDTH}" dy="${HEIGHT}" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="${WIDTH}" pageHeight="${HEIGHT}" math="0" shadow="0"><root><mxCell id="0"/><mxCell id="1" parent="0"/>${[...this.backdrops, ...this.edgeCells, ...this.cells].join('\n')}</root></mxGraphModel>`;
  }
}

function header(p, title, subtitle, pageNumber) {
  p.text('document-title', 48, 30, 1900, 62, '重庆康明斯 · 本地化湖仓一体数据平台', { size: 44, bold: true });
  p.rect('page-label', 2000, 40, 352, 42, { fill: C.tealLight, stroke: 'none', radius: 6 });
  p.text('page-label-text', 2012, 43, 328, 34, title, { size: 22, bold: true, color: C.teal, align: 'center' });
  p.text('document-subtitle', 48, 105, 1200, 36, subtitle, { size: 23, color: C.muted });
  p.rect('header-rule', 48, 154, 2304, 3, { fill: C.ink, stroke: 'none', radius: 0 });
  p.text('revision', 48, 1604, 2110, 28, `${VERSION}    ｜    逻辑视图；主机、端口及精确物料以最终审批清单为准`, { size: 18, color: C.muted });
  p.text('page-number', 2212, 1599, 140, 34, `${String(pageNumber).padStart(2, '0')} / 02`, { size: 23, color: C.teal, bold: true, align: 'right' });
}

function legend(p) {
  const entries = [
    ['write', 1310, C.teal, '数据写入 / 加工', false],
    ['query', 1592, C.blue, '查询请求', false],
    ['meta', 1812, C.purple, '元数据访问', true],
  ];
  for (const [id, x, color, label, dashed] of entries) {
    p.rect(`legend-${id}`, x, 122, 48, 3, { fill: color, stroke: 'none', radius: 0 });
    if (dashed) for (let i = 0; i < 3; i++) p.rect(`legend-gap-${i}`, x + 8 + 14 * i, 121, 5, 5, { fill: C.white, stroke: 'none', radius: 0 });
    p.text(`legend-${id}-text`, x + 60, 106, 210, 34, label, { size: 19, color: C.muted });
  }
  p.rect('legend-optional', 2070, 111, 36, 26, { fill: C.amberLight, stroke: C.amber, dashed: true, radius: 3 });
  p.text('legend-optional-text', 2118, 106, 234, 34, '虚框：可选 / 待确认', { size: 19, color: C.muted });
}

function overview() {
  const p = new Diagram('logical-overview', '01-逻辑架构总览');
  header(p, '逻辑架构总览', '统一湖表作为数据底座 · 按职责分工 · 主路径与可选能力分开', 1);
  legend(p);

  p.card('dolphin', 48, 180, 552, 116, 'DolphinScheduler', ['工作流编排 / 依赖 / 补数 / 失败重试'], { logo: 'dolphinscheduler', accent: C.blue, bodySize: 20 });
  p.card('yarn', 624, 180, 552, 116, 'YARN · 资源调度', ['Spark / Flink / Tez 的资源队列与配额'], { logo: 'hadoop', accent: C.blue, bodySize: 20 });
  p.card('ambari', 1200, 180, 552, 116, 'Ambari · 栈内服务管理', ['HDP栈内服务安装、配置与生命周期'], { accent: C.blue, bodySize: 20 });
  p.card('monitor', 1776, 180, 576, 116, '监控与告警', ['Prometheus / Grafana / Alertmanager'], { logo: 'prometheus', accent: C.blue, bodySize: 20 });

  p.section('sources', 48, 336, 320, 904, '数据源', C.gray, C.source);
  p.section('ingest', 416, 336, 432, 904, '采集与集成', C.blue, C.blueLight);
  p.section('lake-zone', 896, 336, 648, 904, '计算与共享数据湖', C.teal, '#F3FAF8');
  p.section('query-zone', 1592, 336, 360, 904, '查询与目录服务', C.amber, '#FFFAF0');
  p.section('apps-zone', 2000, 336, 352, 904, '应用与数据交换', C.gray, C.source);

  p.card('source-db', 72, 446, 272, 126, '业务系统 / 数据库', ['ERP / MES / EBS', 'Oracle / MySQL / SQL Server'], { titleSize: 23, bodySize: 18 });
  p.card('source-file', 72, 614, 272, 116, '文件 / 外部接口', ['CSV / TXT / Excel', '经批准的数据API'], { titleSize: 24, bodySize: 20 });
  p.card('source-plc', 72, 796, 272, 106, '工业设备', ['OPC UA / Modbus'], { bodySize: 20 });
  p.card('source-media', 72, 1052, 272, 114, '图片 / 视频', ['相机 / NVR / 质检系统'], { bodySize: 19 });
  p.text('source-note', 72, 1184, 272, 28, '按源系统逐项授权与验收', { size: 18, color: C.muted });

  p.card('seatunnel', 440, 446, 384, 130, 'SeaTunnel', ['批量 / JDBC / 文件数据集成', 'Zeta执行；不经YARN调度'], { logo: 'seatunnel', accent: C.blue, stroke: C.blue, bodySize: 20 });
  p.card('cdc', 440, 640, 180, 106, 'Flink CDC', ['数据库增量作业'], { titleSize: 23, bodySize: 18, accent: C.blue, stroke: C.blue });
  p.card('plc4x', 644, 784, 180, 106, 'PLC4X程序', ['点位读取 / 转换'], { titleSize: 23, bodySize: 18, accent: C.blue, stroke: C.blue });
  p.card('kafka', 440, 936, 384, 112, 'Kafka · KRaft', ['事件缓冲 / 回放 / 消费解耦'], { logo: 'kafka', accent: C.blue, stroke: C.blue, bodySize: 20 });
  p.card('media-uploader', 440, 1100, 384, 104, '媒体上传程序', ['完整文件 / 校验 / 去重'], { titleSize: 24, bodySize: 20, accent: C.blue });

  p.card('spark', 1256, 446, 264, 130, 'Spark', ['批加工 / 建模 / 维护', 'YARN执行'], { logo: 'spark', accent: C.teal, stroke: C.teal, bodySize: 19 });
  p.card('flink', 920, 646, 276, 126, 'Flink', ['流式ETL / CDC事件处理', 'YARN执行'], { logo: 'flink', accent: C.teal, stroke: C.teal, bodySize: 18 });
  p.text('batch-caption', 930, 584, 276, 28, 'SeaTunnel直接入湖', { size: 19, color: C.teal, fill: '#F3FAF8' });
  p.text('spark-caption', 1256, 620, 264, 56, ['读写分层湖表', '不是再建一套存储'], { size: 19, color: C.teal });

  p.rect('shared-lake', 920, 836, 600, 366, { fill: C.tealLight, stroke: C.teal, radius: 16, underlay: true });
  p.text('shared-lake-title', 946, 850, 548, 43, '共享数据湖 · 业务湖表权威落点', { size: 28, bold: true, color: C.teal });
  p.text('shared-lake-subtitle', 946, 898, 548, 28, '同一HMS Catalog · 表格式V2 · 统一表目录', { size: 20, color: C.teal });
  p.rect('iceberg', 944, 942, 552, 136, { fill: C.white, stroke: '#A5C9C0', radius: 8, underlay: true });
  p.text('iceberg-title', 960, 952, 520, 34, 'Iceberg · 表格式与快照管理', { size: 24, bold: true, color: C.teal });
  for (const [i, label] of ['ODS', 'DWD', 'DWS', 'ADS'].entries()) {
    p.rect(`tier-${label}`, 960 + i * 132, 999, 116, 40, { fill: C.tealLight, stroke: 'none', radius: 5 });
    p.text(`tier-${label}-label`, 960 + i * 132, 1001, 116, 34, label, { size: 22, bold: true, color: C.teal, align: 'center' });
  }
  p.text('tiers-note', 960, 1046, 520, 25, '逻辑建模分层；维度模型按业务设计', { size: 18, color: C.muted });
  p.card('hdfs', 944, 1092, 552, 88, 'HDFS · 文件存储', ['湖表数据、元数据文件 / 原始与媒体文件'], { logo: 'hadoop', titleSize: 23, bodySize: 19, accent: C.teal, stroke: '#A5C9C0' });

  p.card('doris', 1616, 448, 312, 182, 'Doris · MPP分析', ['外部Iceberg Catalog', 'FE接SQL / BE执行', '湖表直查 / 按配置使用缓存'], { logo: 'doris', titleSize: 22, bodySize: 19, accent: C.amber, stroke: C.amber });
  p.card('lake-sql', 1616, 732, 312, 150, '湖上SQL入口', ['Kyuubi → Spark SQL', 'HiveServer2 → Tez', '引擎运行于YARN'], { titleSize: 25, bodySize: 20, accent: C.amber, stroke: C.amber });
  p.text('query-note', 1616, 936, 312, 66, ['数据访问与元数据访问分开', '业务文件不经HMS中转'], { size: 19, color: C.purple });
  p.card('hms', 1616, 1032, 312, 152, 'Hive Metastore', ['HMS / 共享Catalog', '库表登记与元数据位置', '供各湖表访问引擎使用'], { logo: 'hive', titleSize: 23, bodySize: 19, accent: C.purple, stroke: C.purple, fill: C.purpleLight });

  p.card('bi', 2024, 448, 304, 160, 'BI分析 / 报表', ['Power BI / WinBI', '接入、许可与部署待定'], { titleSize: 25, bodySize: 20, accent: C.amber, stroke: C.amber, dashed: true });
  p.card('web', 2024, 742, 304, 160, 'Web / 数据应用', ['APISIX → 数据API后端', '再调用Doris或湖上SQL', '鉴权 / 限流 / 数据授权'], { titleSize: 24, bodySize: 19, accent: C.blue });
  p.card('headquarters', 2024, 1050, 304, 138, '总部 Databricks', ['受控批次交换 / Spark执行', '网络、身份与合规审批'], { titleSize: 23, bodySize: 19, accent: C.amber, stroke: C.amber, dashed: true });

  p.edge('db-batch', 'source-db', 'seatunnel', { from: [1, 0.3], to: [0, 0.3] });
  p.edge('db-cdc', 'source-db', 'cdc', { from: [1, 0.74], points: [[388, 539], [388, 693]] });
  p.edge('file-batch', 'source-file', 'seatunnel', { points: [[404, 672], [404, 548]], to: [0, 0.78] });
  p.edge('plc-read', 'source-plc', 'plc4x', { from: [1, 0.5], to: [0, 0.5] });
  p.edge('cdc-kafka', 'cdc', 'kafka', { from: [0.5, 1], to: [0.24, 0], points: [[530, 918], [532, 918]] });
  p.edge('plc-kafka', 'plc4x', 'kafka', { from: [0.5, 1], to: [0.76, 0] });
  p.edge('kafka-flink', 'kafka', 'flink', { from: [1, 0.45], points: [[876, 986], [876, 709]], to: [0, 0.5] });
  p.edge('batch-lake', 'seatunnel', 'shared-lake', { from: [1, 0.53], to: [0.51, 0], points: [[870, 515], [870, 606], [1226, 606], [1226, 816]] });
  p.edge('flink-lake', 'flink', 'shared-lake', { from: [0.5, 1], to: [0.23, 0] });
  p.edge('spark-lake', 'spark', 'shared-lake', { from: [0.5, 1], to: [0.78, 0], both: true });
  p.edge('media-upload', 'source-media', 'media-uploader', { points: [[390, 1109], [390, 1152]] });
  p.edge('media-hdfs', 'media-uploader', 'hdfs', { from: [1, 0.68], to: [0, 0.82], points: [[880, 1171], [880, 1164]] });
  p.edge('media-event', 'media-uploader', 'kafka', { from: [0.48, 0], to: [0.48, 1] });
  p.text('media-event-note', 642, 1057, 196, 30, '文件完成后发事件', { size: 18, color: C.teal, fill: C.blueLight });
  p.edge('doris-read', 'doris', 'iceberg', { color: C.blue, from: [0, 0.45], to: [1, 0.3], points: [[1568, 530], [1568, 983]] });
  p.edge('sql-read', 'lake-sql', 'iceberg', { color: C.blue, from: [0, 0.53], to: [1, 0.83], points: [[1588, 812], [1588, 1055]] });
  p.edge('doris-hms', 'doris', 'hms', { color: C.purple, dashed: true, from: [1, 0.8], to: [1, 0.5], points: [[1970, 594], [1970, 1108]] });
  p.edge('bi-sql', 'bi', 'doris', { color: C.blue, from: [0, 0.4], to: [1, 0.35] });
  p.edge('api-doris', 'web', 'doris', { color: C.blue, from: [0, 0.3], to: [1, 0.6], points: [[1990, 790], [1990, 557]] });
  p.edge('api-lake-sql', 'web', 'lake-sql', { color: C.blue, from: [0, 0.78], to: [1, 0.53], points: [[2008, 867], [2008, 812]] });

  p.section('governance', 48, 1264, 2304, 190, '横向治理与运行保障 · 非业务数据传输路径', C.purple, '#F6F7FA');
  p.card('om-overview', 70, 1330, 722, 102, 'OpenMetadata · 资产 / 血缘 / 质量', ['执行端＋PG＋搜索后端；覆盖范围按连接器确认'], { logo: 'openmetadata', titleSize: 24, bodySize: 20, accent: C.purple });
  p.card('security-overview', 812, 1330, 744, 102, 'Ranger / 各服务授权 / 认证与加密', ['Kafka原生ACL；Doris授权待定；限制文件直读绕过'], { titleSize: 24, bodySize: 20, accent: C.purple });
  p.card('operations-overview', 1576, 1330, 754, 102, '监控告警 / 备份恢复 / 湖表维护', ['质量对账 · 小文件合并 · 快照保留 · 恢复演练'], { titleSize: 24, bodySize: 20, accent: C.purple });
  p.text('overview-boundaries', 48, 1476, 2304, 110, [
    '架构基线：Doris查湖＋独立BE主机，不是Doris原生存算分离；内部表 / 异步物化视图仅作可选加速。',
    '生产17台物理机；开发8台VM（7 Linux＋1 Windows），单Hyper-V宿主、无HA。依赖与环境边界见第2页。',
    '查询箭头表示请求方向，结果原路返回；Spark / Flink / SeaTunnel的HMS访问在第2页展开。时效与权限以验收为准。',
  ], { size: 20, color: C.muted, lineHeight: 31 });
  return p;
}

function dependencies() {
  const p = new Diagram('logical-dependencies', '02-依赖与部署边界');
  header(p, '依赖与部署边界', '区分业务数据、运行元库与治理采集；虚框不代表当前已启用', 2);
  p.text('detail-key', 1320, 105, 1032, 36, '紫色虚线：元数据访问    灰色线：服务依赖    虚框：待确认', { size: 20, color: C.muted, align: 'right' });
  p.section('access-zone', 48, 220, 728, 980, '湖表访问 · 两条独立通道', C.teal, '#F3FAF8');
  p.section('services-zone', 808, 220, 752, 980, '平台服务依赖', C.purple, '#F7F5FA');
  p.section('boundaries-zone', 1592, 220, 760, 980, '可选能力与部署边界', C.amber, '#FFFBF3');

  p.card('lake-clients', 80, 326, 290, 172, '湖表访问引擎', ['SeaTunnel / Spark / Flink', 'Doris（业务湖表只读）', '使用相同HMS Catalog'], { titleSize: 25, bodySize: 19, stroke: C.teal, accent: C.teal });
  p.card('catalog', 490, 308, 254, 138, 'Hive Metastore', ['库表登记', 'Iceberg元数据位置'], { titleSize: 23, bodySize: 19, stroke: C.purple, accent: C.purple });
  p.card('catalog-pg', 490, 516, 254, 100, 'PostgreSQL', ['HMS服务元库'], { titleSize: 24, bodySize: 20, stroke: C.purple, accent: C.purple });
  p.card('lake-files', 490, 748, 254, 194, 'HDFS＋Iceberg', ['湖表数据文件', '删除 / 元数据文件', '媒体文件按目录隔离'], { titleSize: 23, bodySize: 19, stroke: C.teal, accent: C.teal, fill: C.tealLight });
  p.card('access-explanation', 80, 558, 290, 150, '不是“数据经元库中转”', ['Catalog确定表及元数据位置', '引擎直接读写HDFS文件', '业务文件不存入PG'], { titleSize: 20, bodySize: 18, accent: C.teal });
  p.card('write-roles', 80, 788, 290, 154, '写入与查询分权', ['ST / Spark / Flink按作业授权', 'Doris对业务湖表只读', 'SQL与HDFS权限分别约束'], { titleSize: 24, bodySize: 18, accent: C.teal });
  p.edge('catalog-api', 'lake-clients', 'catalog', { color: C.purple, dashed: true, from: [1, 0.3], to: [0, 0.5] });
  p.edge('catalog-persistence', 'catalog', 'catalog-pg', { color: C.gray, from: [0.5, 1], to: [0.5, 0] });
  p.edge('file-io', 'lake-clients', 'lake-files', { from: [1, 0.78], to: [0, 0.5], points: [[422, 460], [422, 845]] });
  p.text('catalog-api-label', 374, 336, 110, 28, '元数据API', { size: 18, color: C.purple, fill: '#F3FAF8', align: 'center' });
  p.text('catalog-persistence-label', 638, 466, 106, 28, '服务持久化', { size: 18, color: C.gray });
  p.text('file-io-label', 374, 708, 182, 28, '直接文件I/O', { size: 18, color: C.teal, fill: '#F3FAF8' });
  p.card('lake-contract', 80, 980, 664, 188, '湖表契约与维护', [
    'format-v2；Schema / 时区 / 精度统一约定',
    'CDC更新、删除、重放与幂等验证',
    '小文件合并、快照过期、孤儿文件清理',
    '同一表明确写入责任与并发提交策略',
  ], { titleSize: 24, bodySize: 20, accent: C.teal });

  p.rect('platform-pg', 836, 304, 696, 374, { fill: C.white, stroke: C.purple, radius: 10, underlay: true });
  p.text('platform-pg-title', 858, 320, 652, 38, 'PostgreSQL 16.15 · 平台元库 / 分库分账号', { size: 25, bold: true, color: C.purple });
  const consumers = [
    ['ambari', 'Ambari'], ['hms', 'Hive Metastore'], ['ranger', 'Ranger'],
    ['rangerkms', 'Ranger KMS'], ['dolphinscheduler', 'DolphinScheduler'],
    ['openmetadata', 'OpenMetadata'], ['seatunnel-web', 'SeaTunnel Web'],
  ];
  for (const [i, [id, title]] of consumers.entries()) {
    const x = 860 + (i % 2) * 332;
    const y = 376 + Math.floor(i / 2) * 59;
    p.rect(`pg-consumer-${id}`, x, y, 308, 47, { fill: C.purpleLight, stroke: 'none', radius: 5 });
    p.text(`pg-consumer-${id}-text`, x + 14, y + 4, 280, 36, title, { size: 21, color: C.purple });
  }
  p.text('pg-library-count', 1206, 556, 280, 40, '7库 · 独立权限与备份', { size: 20, bold: true, color: C.purple });
  p.text('pg-exclusions', 858, 624, 652, 34, 'Kafka不使用PG；SeaTunnel仅Web依赖此元库。', { size: 20, color: C.muted });

  p.rect('om-dependencies', 836, 720, 696, 448, { fill: C.white, stroke: C.purple, radius: 10, underlay: true });
  p.text('om-dependencies-title', 858, 734, 652, 36, 'OpenMetadata · 服务与采集执行分开', { size: 25, bold: true, color: C.purple });
  p.card('om-server', 860, 786, 238, 120, 'OM Server 2.0.1', ['元库：上方PG', 'API / 治理资产'], { titleSize: 21, bodySize: 19, stroke: C.purple, accent: C.purple });
  p.card('om-search', 1202, 786, 306, 120, '治理搜索（二选一）', ['Elasticsearch 9.3.0', '或OpenSearch 3.3.2'], { titleSize: 22, bodySize: 19, stroke: C.purple, accent: C.purple });
  p.card('om-cli', 860, 976, 648, 148, 'Ingestion CLI 2.0.1.0 · 当前基线', [
    'timer / 获批DolphinScheduler任务调用',
    '采集结果与状态回传OM；按授权访问数据源',
    '独立Python依赖环境；无须Airflow或Docker',
  ], { titleSize: 23, bodySize: 20, stroke: C.purple, accent: C.purple, fill: C.purpleLight });
  p.edge('om-search-dependency', 'om-server', 'om-search', { color: C.gray });
  p.edge('om-ingestion-report', 'om-cli', 'om-server', { color: C.purple, dashed: true, from: [0.184, 0], to: [0.5, 1] });
  p.text('om-search-label', 1102, 810, 96, 28, '检索', { size: 18, color: C.gray, align: 'center' });
  p.text('om-ingestion-label', 1000, 928, 180, 30, '采集 / 状态回传', { size: 18, color: C.purple });
  p.text('om-ui-note', 858, 1132, 652, 28, '页面内创建 / 调度能力由右侧可选路线补齐。', { size: 18, color: C.muted });

  p.card('optional-airflow', 1620, 304, 704, 210, '可选 A · OM页面内编排', [
    '官方Ingestion服务（含配套Airflow / LocalExecutor）',
    '新增Airflow独立PG库；不与OM共用schema',
    '运行时经IT批准；DAG、日志、密钥持久化',
    '不替代业务DolphinScheduler；同一采集任务只用一种调度',
  ], { titleSize: 25, bodySize: 20, dashed: true, stroke: C.amber, accent: C.amber, fill: C.amberLight });
  p.card('optional-doris', 1620, 540, 704, 180, '可选 B · Doris内部表 / 异步物化视图', [
    '仅选定的低延迟数据集市或物化结果',
    '单列持久数据、容量、副本、刷新与恢复',
    '不等同Data Cache；不是默认将全湖复制到Doris',
  ], { titleSize: 25, bodySize: 20, dashed: true, stroke: C.amber, accent: C.amber, fill: C.amberLight });
  p.card('optional-apps', 1620, 744, 704, 196, '接入待定 · BI与总部数据交换', [
    'Power BI / WinBI：版本、许可、连接器与资源',
    '完全内网需选适合的本地报表路线',
    '总部Databricks：Spark受控批次交换',
    '出站网络、身份和合规审批单列',
  ], { titleSize: 25, bodySize: 20, dashed: true, stroke: C.amber, accent: C.amber });
  p.card('environment-boundary', 1620, 960, 704, 208, '环境基线 · 逻辑同构，不等于同等可用性', [
    '生产17台：Master3 / Utility2 / Gateway2',
    'Worker4（HDFS/YARN）/ Doris BE3 / Kafka3',
    'FE3位于Master；BE独立主机',
    '开发8VM：7 Linux＋1 Windows；单Hyper-V宿主',
    'Doris 1FE＋3BE混部；Kafka单实例RF=1；无HA',
  ], { titleSize: 24, bodySize: 19, stroke: C.gray, accent: C.gray });

  p.card('security-contract', 48, 1240, 552, 264, '认证、授权与安全边界', [
    'Ranger按匹配插件覆盖，不是全平台自动授权',
    'Kafka：SASL / TLS＋原生ACL',
    'Doris：原生RBAC或配套Ranger待定',
    '身份映射、续票、加密与拒权专项验证',
    'APISIX standalone；数据授权仍在后端',
  ], { titleSize: 25, bodySize: 20, accent: C.purple });
  p.card('recovery-contract', 632, 1240, 552, 264, '服务管理与恢复', [
    'Ambari管理栈内；独立服务按受控方式管理',
    'PG / FE元数据 / 配置 / 密钥分别备份',
    '保留期、异机副本与恢复演练',
    '生产PG及部分控制服务仍为单实例',
    '监控失联需独立探测；副本不替代备份',
  ], { titleSize: 25, bodySize: 20, accent: C.gray });
  p.card('offline-contract', 1216, 1240, 552, 264, '离线物料与组合适配', [
    'Oracle Linux9.6 / JDK21 / HDP3.4.2',
    '锁定RPM、驱动、连接器与镜像摘要',
    'Oracle内核与发行版适配需试点',
    'Flink CDC与各数据库驱动单独锁版',
    '不把K8s、Redis、etcd列为默认依赖',
  ], { titleSize: 25, bodySize: 20, accent: C.blue });
  p.card('acceptance-contract', 1800, 1240, 552, 264, '功能与时效验收', [
    '批量对账 / CDC删改 / 重放恢复',
    '跨引擎类型、大小写列与结果一致',
    '数据可见延迟 ≠ SQL执行延迟',
    '核查Doris4.0.4列名大小写相关补丁',
    '按规划水平扩容；不承诺自动弹性伸缩',
  ], { titleSize: 25, bodySize: 20, accent: C.teal });
  p.text('native-mode-boundary', 48, 1520, 2304, 60, [
    '当前未规划Doris原生存算分离所需的Meta Service / FoundationDB / Storage Vault体系；不要因BE独立主机而引入该模式。',
    '本图为方案基线，不是现场部署完成证明；可选项须完成审批、预算、依赖与验收后才能启用。',
  ], { size: 20, color: C.muted, lineHeight: 29 });
  return p;
}

const pages = [overview(), dependencies()];
function validateModels() {
  for (const p of pages) {
    assert(new Set([...p.nodes.keys(), ...p.edges.map(e => e.id)]).size === p.nodes.size + p.edges.length);
    for (const node of p.nodes.values()) {
      assert(node.absoluteX >= 0 && node.absoluteY >= 0 && node.absoluteX + node.width <= WIDTH && node.absoluteY + node.height <= HEIGHT,
        `${p.name}/${node.id} outside canvas`);
      if (node.parent !== '1') {
        const parent = p.nodes.get(node.parent);
        assert(node.x >= 0 && node.y >= 0 && node.x + node.width <= parent.width && node.y + node.height <= parent.height,
          `${p.name}/${node.id} outside parent`);
      }
    }
    for (const text of p.texts) {
      assert(text.lines.length * text.lineHeight <= text.height + 0.5, `${p.name}/${text.id}: text height exceeds geometry`);
    }
  }
  const required = ['db-batch', 'db-cdc', 'file-batch', 'plc-read', 'cdc-kafka', 'plc-kafka', 'kafka-flink',
    'batch-lake', 'flink-lake', 'spark-lake', 'media-upload', 'media-hdfs', 'media-event', 'doris-read', 'sql-read', 'doris-hms'];
  for (const id of required) assert(pages[0].edges.some(edge => edge.id === id), `Missing main path: ${id}`);
  assert(!pages[0].edges.some(edge => ['kafka', 'flink'].includes(edge.source) && edge.target === 'doris'), 'Do not turn optional internal-table ingestion into the default path');
  const consumers = [...pages[1].nodes.keys()].filter(id => /^pg-consumer-[a-z-]+$/.test(id) && !id.endsWith('-text'));
  assert.equal(consumers.length, 7);
  assert(!consumers.some(id => /kafka|doris|airflow|winbi/.test(id)));
  for (const id of ['optional-airflow', 'optional-doris', 'optional-apps']) assert(pages[1].nodes.has(id));
  const visibleText = pages.flatMap(p => p.texts.flatMap(t => t.lines)).join('\n');
  for (const term of ['生产17台', '开发8VM', '无HA', 'Oracle Linux9.6', '元数据文件', 'SeaTunnel Web', 'FoundationDB']) assert(visibleText.includes(term), `Missing boundary: ${term}`);
  for (const stale of ['Rocky', 'BE×4', '生产14台', 'Flink 2.', 'Spark 3.']) assert(!visibleText.includes(stale), `Stale baseline: ${stale}`);
  console.log(`PASS model structure: ${pages.length} pages, ${pages.reduce((n, p) => n + p.nodes.size, 0)} editable vertices, ${pages.reduce((n, p) => n + p.edges.length, 0)} semantic edges`);
}

function documentXml() {
  return `<?xml version="1.0" encoding="UTF-8"?>\n<mxfile host="app.diagrams.net" agent="Suigou logical architecture builder" type="device" compressed="false">\n${pages.map(p => `<diagram id="${p.id}" name="${p.name}">${p.model()}</diagram>`).join('\n')}\n</mxfile>\n`;
}

function renderHtml(xml, selectedPages, print = false) {
  const scale = 400 * 96 / 25.4 / WIDTH;
  const figures = selectedPages.map(index => {
    const config = { xml, page: index, border: 0, nav: false, toolbar: null, resize: false, zoom: 1, lightbox: false };
    return `<section class="sheet"><div class="diagram mxgraph" data-page="${index}" data-mxgraph="${xmlEscape(JSON.stringify(config))}"></div></section>`;
  }).join('\n');
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>${STEM}</title>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' file:; style-src 'unsafe-inline'; img-src data: file:; font-src data: file:; connect-src 'none'">
<style>@page{size:A3 landscape;margin:10mm}*{box-sizing:border-box}html,body{margin:0;background:white;font-family:'${FONT}',sans-serif}.sheet{width:${print ? '400mm' : `${WIDTH}px`};height:${print ? `${HEIGHT * scale}px` : `${HEIGHT}px`};position:relative;break-after:page;overflow:hidden}.sheet:last-of-type{break-after:auto}.diagram{width:${WIDTH}px;height:${HEIGHT}px;position:absolute;left:0;top:0;${print ? `transform:scale(${scale});transform-origin:0 0;` : ''}}#qa{display:none}</style>
</head><body>${figures}<pre id="qa">PENDING</pre>
<script>window.addEventListener('error',function(e){window.renderErrors=(window.renderErrors||[]).concat(e.message);});</script>
<script src="${pathToFileURL(VIEWER).href}"></script>
<script>
const definitions=${JSON.stringify(selectedPages.map(index => ({ index, texts: pages[index].texts })))};
async function inspect(){
 await document.fonts.ready;
 const issues=[];
 const canvas=document.createElement('canvas');const ctx=canvas.getContext('2d');
 const parser=new DOMParser();const doc=parser.parseFromString(${JSON.stringify(xml)},'application/xml');
 if(doc.querySelector('parsererror'))issues.push('XML parser error');
 for(const page of definitions){
  const element=document.querySelector('[data-page="'+page.index+'"]');
  if(!element.querySelector('svg'))issues.push('No rendered graph on page '+page.index);
  const labelCount=element.querySelectorAll('foreignObject').length;
  if(labelCount<page.texts.length)issues.push('Missing editable labels on page '+page.index+': '+labelCount+'/'+page.texts.length);
  for(const text of page.texts){
   ctx.font=(text.bold?'700 ':'400 ')+text.size+'px "${FONT}"';
   for(const line of text.lines){const width=ctx.measureText(line).width;if(width>text.width-1)issues.push({id:text.id,line,width:Math.round(width),available:text.width});}
  }
 }
 for(const image of document.querySelectorAll('img'))if(!image.complete||image.naturalWidth===0)issues.push('Image not decoded');
 issues.push(...(window.renderErrors||[]));
 const result={ok:issues.length===0,pages:definitions.length,issues,foreignObjects:document.querySelectorAll('foreignObject').length};
 document.getElementById('qa').textContent=JSON.stringify(result);document.body.dataset.qa=result.ok?'pass':'fail';
}
setTimeout(inspect,2000);setTimeout(inspect,6000);
</script></body></html>`;
}

function runChrome(htmlFile, profile, extra = []) {
  return execFileSync(CHROME, [
    '--headless=new', `--user-data-dir=${profile}`, '--no-first-run', '--disable-gpu', '--hide-scrollbars',
    '--disable-background-networking', '--host-resolver-rules=MAP * ~NOTFOUND',
    '--virtual-time-budget=10000', `--window-size=${WIDTH},${HEIGHT}`, ...extra, pathToFileURL(htmlFile).href,
  ], { encoding: 'utf8', timeout: 120000, maxBuffer: 48 * 1024 * 1024 });
}

function validatePng(filename) {
  const data = fs.readFileSync(filename);
  assert(data.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10])));
  assert.equal(data.readUInt32BE(16), WIDTH * 2, 'PNG width');
  assert.equal(data.readUInt32BE(20), HEIGHT * 2, 'PNG height');
  assert(data.length > 100000, 'Unexpectedly small / blank PNG');
}

function exportArtifacts(xml) {
  assert(fs.existsSync(CHROME), 'Set CHROME_PATH to an installed Chrome executable');
  assert(fs.existsSync(VIEWER), 'Existing offline viewer-static.min.js is required');
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'datalake-logical-'));
  const artifacts = [];
  const reports = [];
  for (const [index, p] of pages.entries()) {
    const htmlFile = path.join(work, `${p.id}.html`);
    fs.writeFileSync(htmlFile, renderHtml(xml, [index]), 'utf8');
    const png = path.join(HERE, `${STEM}-${p.name}.png`);
    const dom = runChrome(htmlFile, path.join(work, `chrome-${index}`), ['--force-device-scale-factor=2', `--screenshot=${png}`, '--dump-dom']);
    const match = dom.match(/<pre id="qa">([\s\S]*?)<\/pre>/);
    assert(match && match[1] !== 'PENDING', `No completed rendering QA for ${p.name}; inspect ${htmlFile}`);
    const report = JSON.parse(match[1].replaceAll('&quot;', '"').replaceAll('&amp;', '&').replaceAll('&lt;', '<').replaceAll('&gt;', '>'));
    reports.push({ page: p.name, ...report });
    fs.writeFileSync(path.join(work, 'render-report.json'), JSON.stringify(reports, null, 2));
    assert(report.ok, `${p.name} rendering QA failed:\n${JSON.stringify(report.issues, null, 2)}`);
    validatePng(png);
    artifacts.push(png);
    console.log(`PASS rendered ${p.name}: ${WIDTH * 2}×${HEIGHT * 2}, ${report.foreignObjects} labels; ${path.basename(png)}`);
  }
  const printHtml = path.join(work, 'print.html');
  fs.writeFileSync(printHtml, renderHtml(xml, [0, 1], true), 'utf8');
  const pdf = path.join(HERE, `${STEM}.pdf`);
  runChrome(printHtml, path.join(work, 'chrome-print'), [`--print-to-pdf=${pdf}`, '--no-pdf-header-footer']);
  const pdfBytes = fs.readFileSync(pdf);
  assert(pdfBytes.subarray(0, 5).equals(Buffer.from('%PDF-')));
  const pageCount = [...pdfBytes.toString('latin1').matchAll(/\/Type\s*\/Page\b/g)].length;
  assert.equal(pageCount, 2, 'Expected two PDF pages');
  artifacts.push(pdf);
  console.log(`PASS PDF: ${pageCount} pages; ${path.basename(pdf)}`);
  console.log(`Preview HTML and QA report: ${work}`);
  if (args.has('--publish-vault')) {
    const destination = path.join(os.homedir(), 'Documents', 'Obsidian Vault', '大数据运维', '附件', '康明斯逻辑架构-20260920');
    assert(fs.existsSync(path.join(os.homedir(), 'Documents', 'Obsidian Vault', '.obsidian')), 'Expected local Obsidian vault not found');
    fs.mkdirSync(destination, { recursive: true });
    for (const source of [...artifacts, path.join(HERE, `${STEM}.drawio`)]) {
      const target = path.join(destination, path.basename(source));
      fs.copyFileSync(source, target);
      assert.equal(sha(target), sha(source));
    }
    console.log(`PASS published delivery snapshot (byte-identical): ${destination}`);
  }
}

validateModels();
const xml = documentXml();
const destination = path.join(HERE, `${STEM}.drawio`);
fs.writeFileSync(destination, xml, 'utf8');
console.log(`Draw.io: ${destination}`);
if (args.has('--export')) exportArtifacts(xml);
for (const item of preserved) assert.equal(sha(path.join(HERE, item.name)), item.hash, `Original file changed: ${item.name}`);
console.log('PASS original physical topology and manually updated Excel remain byte-identical');
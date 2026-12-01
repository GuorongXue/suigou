-- =====================================================================
-- 艺康发票池 建表 DDL 草案 v0（Databricks SQL / Delta）
-- 生成器：04-脚本/_build_ddl.py（列清单与字段映射总账同源，勿手改本文件）
-- 落位：Q5 暂定 cdp_dev.stg；表名前缀 iih_ 为建议值，按开发规范最终确认
-- 纪律：敏感字段（身份证号等）不建列；特定业务扩展 JSON 为过滤后内容
-- =====================================================================
USE CATALOG cdp_dev;
USE SCHEMA stg;

-- ---------------------------------------------------------------------
-- 1. 发票头表（统一模型：乐企附件一主信息 37 字段全平铺 + 状态组 + 管理组）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS iih_invoice_header (
  inv_key                STRING         COMMENT '统一发票键=发票号码+购方税号（纸质含代码），池内唯一',
  fphm                   STRING         COMMENT '发票号码（乐企附件一，必填）',
  zzfpDm                 STRING         COMMENT '纸质发票代码（乐企附件一，可空）',
  zzfphm                 STRING         COMMENT '纸质发票号码（乐企附件一，可空）',
  kprq                   TIMESTAMP      COMMENT '开票日期（乐企附件一，必填）',
  fppzDm                 STRING         COMMENT '发票票种代码（乐企附件一，必填）',
  tdyslxDm               STRING         COMMENT '特定要素类型代码（乐企附件一，可空）',
  sflzfp                 STRING         COMMENT '是否蓝字发票（乐企附件一，必填）',
  kjhzfpdydlzfphm        STRING         COMMENT '开具红字发票对应的蓝字发票号码（乐企附件一，可空）',
  kjhzfpdydzzfpDm        STRING         COMMENT '开具红字发票对应的纸质发票代码（乐企附件一，可空）',
  kjhzfpdydzzfphm        STRING         COMMENT '开具红字发票对应的纸质发票号码（乐企附件一，可空）',
  xsfnsrsbh              STRING         COMMENT '销售方识别号（乐企附件一，可空）',
  xsfmc                  STRING         COMMENT '销售方名称（乐企附件一，必填）',
  xhfdz                  STRING         COMMENT '销货方地址（乐企附件一，可空）',
  gmfnsrsbh              STRING         COMMENT '购买方识别号（乐企附件一，可空）',
  gmfmc                  STRING         COMMENT '购买方名称（乐企附件一，必填）',
  gmfdz                  STRING         COMMENT '购买方地址（乐企附件一，可空）',
  hjje                   DECIMAL(18,2)  COMMENT '合计金额（乐企附件一，必填）',
  hjse                   DECIMAL(18,2)  COMMENT '合计税额（乐企附件一，必填）',
  jshj                   DECIMAL(18,2)  COMMENT '价税合计（乐企附件一，必填）',
  jshjdx                 STRING         COMMENT '价税合计(大写)（乐企附件一，必填）',
  kce                    DECIMAL(18,2)  COMMENT '扣除额（乐企附件一，可空）',
  jsfsDm                 STRING         COMMENT '结算方式（乐企附件一，可空）',
  kpr                    STRING         COMMENT '开票人（乐企附件一，可空）',
  bz                     STRING         COMMENT '备注（乐企附件一，可空）',
  xmmxhs                 BIGINT         COMMENT '明细条数（乐企附件一，可空）',
  zzsjzjtDm              STRING         COMMENT '增值税即征即退代码（乐企附件一，可空）',
  cktslDm                STRING         COMMENT '出口退税类代码（乐企附件一，可空）',
  fhrxm                  STRING         COMMENT '复核人姓名（乐企附件一，可空）',
  skrxm                  STRING         COMMENT '收款人姓名（乐企附件一，可空）',
  xsfdh                  STRING         COMMENT '销售方电话（乐企附件一，可空）',
  xsfkhh                 STRING         COMMENT '销售方开户行（乐企附件一，可空）',
  xsfzh                  STRING         COMMENT '销售方账号（乐企附件一，可空）',
  gmfdh                  STRING         COMMENT '购买方电话（乐企附件一，可空）',
  gmfkhh                 STRING         COMMENT '购买方开户行（乐企附件一，可空）',
  gmfzh                  STRING         COMMENT '购买方账号（乐企附件一，可空）',
  xfnsrlxdm              STRING         COMMENT '销方纳税人类型代码（乐企附件一，可空）',
  cpyycbs                STRING         COMMENT '成品油异常标识（乐企附件一，可空）',
  -- 乐企状态组（状态查询接口/归集数据带回）
  fpzt                   STRING         COMMENT '发票状态：0正常/2作废/3已红冲/7部分红冲/8全额冲红',
  fpyt                   STRING         COMMENT '发票用途（抵扣/退税等）',
  rzzt                   STRING         COMMENT '入账状态（乐企口径）：01未入账/02已入账/03已入账撤销',
  ycpzzt                 STRING         COMMENT '异常凭证状态：01正常/02异常/03疑似异常',
  hzsdbs                 STRING         COMMENT '红字锁定标识 Y/N',
  -- 标签与附加要素（JSON 原文保留，样例实证字段）
  fpbq_map               STRING         COMMENT '发票标签集合 fpbqMap（JSON 原文）',
  fjysxx                 STRING         COMMENT '附加要素信息（JSON 原文）',
  completeness           TINYINT        COMMENT '记录完整度：0仅状态/1完整（两阶段记录）',
  -- 管理组（平台技术字段）
  source_system_code     STRING         COMMENT '来源系统：乐企/Manual_Inv_STA_Historical/Concur',
  source_record_id       STRING         COMMENT '来源记录主键（T&E invoice_id / 包内序号等）',
  source_file_path       STRING         COMMENT 'landing 文件路径（接口/Excel 来源）',
  etl_batch_id           STRING         COMMENT '加载批次号',
  load_time              TIMESTAMP      COMMENT '入池时间',
  record_hash            STRING         COMMENT '变更检测指纹',
  is_deleted             BOOLEAN        COMMENT '逻辑删除标记'
) USING DELTA
COMMENT '发票池·发票头表（三源 MERGE 整合，字段清单=字段映射总账附件一主信息）';

-- ---------------------------------------------------------------------
-- 2. 发票明细表（hwxx 货物信息 16 字段全平铺）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS iih_invoice_item (
  inv_key                STRING         COMMENT '统一发票键',
  xh                     INT            COMMENT '序号（乐企附件一，必填）',
  xmmc                   STRING         COMMENT '项目名称（乐企附件一，可空）',
  spfwjc                 STRING         COMMENT '商品服务简称（乐企附件一，可空）',
  hwhyslwfwmc            STRING         COMMENT '货物或应税劳务、服务名称（乐企附件一，可空）',
  sphfwssflhbbm          STRING         COMMENT '商品和服务税收分类合并编码（乐企附件一，可空）',
  ggxh                   STRING         COMMENT '规格型号（乐企附件一，可空）',
  dw                     STRING         COMMENT '单位（乐企附件一，可空）',
  fpjysl                 STRING         COMMENT '发票交易数量（乐企附件一，可空）',
  fpjydj                 STRING         COMMENT '发票交易单价（乐企附件一，可空）',
  slv                    DECIMAL(16,6)  COMMENT '税率（乐企附件一，必填）',
  se                     DECIMAL(18,6)  COMMENT '税额（乐企附件一，必填）',
  je                     DECIMAL(18,2)  COMMENT '金额（乐企附件一，必填）',
  kce                    DECIMAL(18,2)  COMMENT '扣除额（乐企附件一，可空）',
  sptm                   STRING         COMMENT '商品条码（乐企附件一，可空）',
  tdzzsxmbh              STRING         COMMENT '土地增值税项目编号（乐企附件一，可空）',
  kdsbz                  STRING         COMMENT '跨地（市）标志（乐企附件一，可空）',
  slv_num                DECIMAL(16,6)  COMMENT '税率数值化派生列（Excel 文本形态"3%/免税"解析；不可解析为 NULL）',
  slv_raw                STRING         COMMENT '税率原文（保留"免税/不征税"等文本形态）',
  source_system_code     STRING         COMMENT '来源系统：乐企/Manual_Inv_STA_Historical/Concur',
  source_record_id       STRING         COMMENT '来源记录主键（T&E invoice_id / 包内序号等）',
  source_file_path       STRING         COMMENT 'landing 文件路径（接口/Excel 来源）',
  etl_batch_id           STRING         COMMENT '加载批次号',
  load_time              TIMESTAMP      COMMENT '入池时间',
  record_hash            STRING         COMMENT '变更检测指纹',
  is_deleted             BOOLEAN        COMMENT '逻辑删除标记'
) USING DELTA
COMMENT '发票池·发票明细表（税检规则 1/3/4/5/12/14 判定主表）';

-- ---------------------------------------------------------------------
-- 3. 特定业务扩展表（约 10 类：建筑/货运/不动产/旅客/医疗/通行费等）
--    JSON 全量保留（敏感字段已在采集端过滤）+ 税检判定字段提升列
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS iih_invoice_ext (
  inv_key                STRING         COMMENT '统一发票键',
  tdyslx_dm              STRING         COMMENT '特定要素类型代码',
  xh                     INT            COMMENT '组内序号',
  ext_json               STRING         COMMENT '该类型专属字段全量 JSON（采集端已过滤身份证号等敏感键）',
  -- 税检判定提升列（规则 7/8/9/10 证据，非敏感）
  jzfwfsd                STRING         COMMENT '建筑服务发生地（规则7）',
  jzxmmc                 STRING         COMMENT '建筑项目名称（规则7）',
  qyd                    STRING         COMMENT '起运地（规则8）',
  ddd                    STRING         COMMENT '到达地（规则8）',
  ysgjzl                 STRING         COMMENT '运输工具种类（规则8）',
  ysgjph                 STRING         COMMENT '运输工具牌号（规则8）',
  yshwmc                 STRING         COMMENT '运输货物名称（规则8）',
  bdczldz                STRING         COMMENT '不动产坐落地址（规则9/10）',
  cphm                   STRING         COMMENT '车牌号码（通行费）',
  txrqq                  STRING         COMMENT '通行日期起',
  txrqz                  STRING         COMMENT '通行日期止',
  source_system_code     STRING         COMMENT '来源系统：乐企/Manual_Inv_STA_Historical/Concur',
  source_record_id       STRING         COMMENT '来源记录主键（T&E invoice_id / 包内序号等）',
  source_file_path       STRING         COMMENT 'landing 文件路径（接口/Excel 来源）',
  etl_batch_id           STRING         COMMENT '加载批次号',
  load_time              TIMESTAMP      COMMENT '入池时间',
  record_hash            STRING         COMMENT '变更检测指纹',
  is_deleted             BOOLEAN        COMMENT '逻辑删除标记'
) USING DELTA
COMMENT '发票池·特定业务扩展（JSON 全保留+判定列提升；敏感键采集端过滤）';

-- ---------------------------------------------------------------------
-- 4. 发票状态拉链（官方状态变更历史，PEMDM 拉链范式）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS iih_invoice_status_chain (
  inv_key                STRING         COMMENT '统一发票键',
  fpzt                   STRING         COMMENT '发票状态',
  fpyt                   STRING         COMMENT '发票用途',
  rzzt                   STRING         COMMENT '入账状态（乐企口径）',
  ycpzzt                 STRING         COMMENT '异常凭证状态',
  attr_hash              STRING         COMMENT '状态组指纹（变更检测）',
  start_date             TIMESTAMP      COMMENT '生效开始',
  end_date               TIMESTAMP      COMMENT '生效结束（9999-12-31=当前）',
  is_current             STRING         COMMENT '是否当前版本 Y/N',
  update_time            TIMESTAMP      COMMENT '技术更新时间'
) USING DELTA
COMMENT '发票池·状态拉链表（历史在链，头表存当前态投影）';

-- ---------------------------------------------------------------------
-- 5. 占用判定：请求临时表 + 结果表（K1 定案：Jobs API 传参/大批写本表触发）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS iih_occupy_request (
  request_batch_id       STRING         COMMENT '请求批次标识（下游生成，随 Jobs API 参数传入）',
  source_system          STRING         COMMENT '请求方：直采/间采/T&E',
  business_doc_id        STRING         COMMENT '业务单据号（申请单/报销单）',
  invoice_number         STRING         COMMENT '发票号码',
  invoice_code           STRING         COMMENT '发票代码（纸质票）',
  buyer_tax_id           STRING         COMMENT '购方税号',
  requested_at           TIMESTAMP      COMMENT '请求写入时间'
) USING DELTA
COMMENT '发票池·占用判定请求表（大批量通道：下游写入→调 Jobs API→程序按 batch_id 读取；处理后按保留策略清理）';

CREATE TABLE IF NOT EXISTS iih_occupy_result (
  request_batch_id       STRING         COMMENT '对应请求批次（全量兜底轮为系统批次号）',
  inv_key                STRING         COMMENT '统一发票键',
  is_occupied            BOOLEAN        COMMENT '批次口径占用状态（证据不完整/冲突时为 NULL，看 evidence_status）',
  occupy_source          STRING         COMMENT '占用来源（唯一有效占用时）',
  occupy_doc_id          STRING         COMMENT '占用单据号',
  source_status_time     TIMESTAMP      COMMENT '占用源状态最后更新时间',
  decided_at             TIMESTAMP      COMMENT '判定时点',
  evidence_status        STRING         COMMENT '证据状态：complete/incomplete/conflict/pending',
  conflict_detail        STRING         COMMENT '多重占用明细 JSON（冲突时）'
) USING DELTA
COMMENT '发票池·占用判定结果（只增不改，方案二主路径与方案一兜底共用）';

-- ---------------------------------------------------------------------
-- 6. 税检命中明细 + 查验流水（只增不改）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS iih_tax_check_hit (
  inv_key                STRING         COMMENT '统一发票键',
  rule_no                INT            COMMENT '规则号 1-14',
  track                  STRING         COMMENT '轨道：purchase/te',
  flag                   TINYINT        COMMENT '0无命中/1提示/2禁止',
  evidence               STRING         COMMENT '命中证据（字段名=值）',
  etl_batch_id           STRING         COMMENT '打标批次',
  checked_at             TIMESTAMP      COMMENT '打标时间'
) USING DELTA
COMMENT '发票池·税检命中明细（只增不改；头表聚合标识由此派生）';

CREATE TABLE IF NOT EXISTS iih_check_log (
  inv_key                STRING         COMMENT '统一发票键',
  check_type             STRING         COMMENT '查重/验真/税检',
  result_code            STRING         COMMENT '统一结果码 0/-1/1/2/3/4',
  result_detail          STRING         COMMENT '明细（01-04 细分/占用来源/规则项）',
  check_source           STRING         COMMENT '乐企/池内/规则引擎',
  request_batch_id       STRING         COMMENT '关联请求批次（可空）',
  checked_at             TIMESTAMP      COMMENT '查验时间'
) USING DELTA
COMMENT '发票池·查验结果流水（全部码值落库，只增不改，可审计）';

-- ---------------------------------------------------------------------
-- 7. 参考数据（ref）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS iih_ref_org (
  nsrsbh                 STRING         COMMENT '纳税人识别号',
  company_code           STRING         COMMENT 'Company Code / Entity（CN 系列，公司信息.xlsx）',
  org_name               STRING         COMMENT '机构名称',
  sydwptbh               STRING         COMMENT '使用单位平台编号（乐企调用凭据）',
  active_flag            STRING         COMMENT '是否有效 Y/N'
) USING DELTA COMMENT '机构参考：14 税号↔Company Code↔平台编号 三列合一';

CREATE TABLE IF NOT EXISTS iih_ref_fplx (
  fplx                   STRING         COMMENT '请求票种代码（19 种）',
  fplx_name              STRING         COMMENT '票种名称',
  fppz_dm                STRING         COMMENT '对应票面票种代码（两套码表映射）',
  te_invoice_type        STRING         COMMENT '对应 T&E invoice_type（第三套码表映射，待补全）'
) USING DELTA COMMENT '票种码表：乐企请求码/票面码/T&E 票种三方对照';

CREATE TABLE IF NOT EXISTS iih_ref_tax_rule (
  rule_no                INT            COMMENT '规则号 1-14',
  rule_desc              STRING         COMMENT '规则描述（附表A 原文）',
  check_object           STRING         COMMENT '校验对象：header/item/ext',
  purchase_type          STRING         COMMENT '采购侧类型：禁止型/提示型/不启用',
  purchase_action        STRING         COMMENT '采购侧处置',
  te_type                STRING         COMMENT 'T&E 侧类型',
  te_action              STRING         COMMENT 'T&E 侧处置',
  enabled                BOOLEAN        COMMENT '是否启用（规则1待税率表到位）'
) USING DELTA COMMENT '税检规则表（种子=艺康发票池-税检规则与结果码.xlsx）';

CREATE TABLE IF NOT EXISTS iih_ref_result_code (
  result_code            STRING         COMMENT '编码 0/-1/1/2/3/4',
  status_name            STRING         COMMENT '数据状态',
  meaning                STRING         COMMENT '含义',
  nature                 STRING         COMMENT '性质',
  purchase_action        STRING         COMMENT '采购端操作',
  te_action              STRING         COMMENT 'T&E 操作'
) USING DELTA COMMENT '统一结果码表（附表B；含 returncode 04=查无数据的空码语义）';

CREATE TABLE IF NOT EXISTS iih_ref_tax_rate (
  sphfwssflhbbm          STRING         COMMENT '商品和服务税收分类合并编码（19位，=明细表 sphfwssflhbbm join 键，精确匹配）',
  parent_code            STRING         COMMENT '父级编码',
  tdys_label             STRING         COMMENT '特定要素标签归类（样例见 04=货运/11/17，含义待客户确认）',
  goods_name             STRING         COMMENT '商品和服务名称',
  hs_codes               STRING         COMMENT '海关进出口商品品目（多值文本原样保留）',
  short_name             STRING         COMMENT '商品和服务分类简称',
  enabled_date           DATE           COMMENT '启用日期',
  disabled_date          DATE           COMMENT '停用日期（空=在用）',
  diff_levy              STRING         COMMENT '差额征税 Y/N',
  keywords               STRING         COMMENT '关键字',
  is_summary             STRING         COMMENT '是否汇总项 Y/N（Y=非叶子且样例无税率，是否参与校验待确认）',
  non_taxable            STRING         COMMENT '不征税 Y/N（对应票面不征税形态豁免）',
  company_code           STRING         COMMENT '机构代码（CN 系列——税率表按机构维护，校验带机构维度）',
  org_name               STRING         COMMENT '机构名称',
  nsrsbh                 STRING         COMMENT '纳税人识别号',
  vat_rates_raw          STRING         COMMENT '增值税税率原文（混合形态：0.13 数值 / "13%、9%" 顿号多值文本）',
  levy_rates_raw         STRING         COMMENT '征收率原文',
  allowed_rates          STRING         COMMENT '派生：解析后的允许税率集合（增值税∪征收率，如 0.13,0.09,0.03）'
) USING DELTA COMMENT '税率对照表（表头=客户真实导出 17 列全保留+派生列；税检规则1依赖；样例已到 2026-10-21，全量待提供）';

-- ---------------------------------------------------------------------
-- 8. 运行台账（ops）
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS iih_ops_ingest_batch (
  nsrsbh                 STRING         COMMENT '税号',
  fplx                   STRING         COMMENT '票种',
  gjrq                   STRING         COMMENT '归集日期 YYYYMMDD',
  packageno              INT            COMMENT '包号',
  status                 STRING         COMMENT 'pending/success/empty(04)/failed',
  invoice_count          INT            COMMENT '本包发票数',
  retry_count            INT            COMMENT '重试次数',
  last_attempt_at        TIMESTAMP      COMMENT '最近尝试时间',
  error_detail           STRING         COMMENT '失败详情'
) USING DELTA
COMMENT '采集批次台账：断点续跑与 7 天窗口缺口补偿依据（returncode 04 记 empty 不重试）';

CREATE TABLE IF NOT EXISTS iih_ops_file_registry (
  file_name              STRING         COMMENT '文件名',
  file_sha256            STRING         COMMENT '文件摘要（重复投放识别）',
  company_code           STRING         COMMENT '所属 Entity',
  parse_status           STRING         COMMENT 'pending/parsed/failed/mismatch',
  sheet_groups           INT            COMMENT '识别的 sheet 组数',
  row_count              INT            COMMENT '解析行数',
  reconcile_note         STRING         COMMENT '对账结果（行数/金额合计核对）',
  registered_at          TIMESTAMP      COMMENT '登记时间'
) USING DELTA
COMMENT '历史 Excel 文件登记台账（manual/invoice_intelligence_hub/initial_data 投放对账）';

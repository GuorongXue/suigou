# -*- coding: utf-8 -*-
"""表名常量池：全项目唯一事实源。

物理 schema 暂全落 stg（Q5 客户暂定）；将来分层获批迁移时只改本文件。
仅登记已获批 DDL 或已动工 Job 用到的表；带【暂定】标记的名称建表前须与获批 DDL 核对。
"""

_CATALOGS = {"dev": "cdp_dev", "prod": "cdp_prod"}


class TablePool:
    def __init__(self, env: str = "dev"):
        db = f"{_CATALOGS[env]}.stg"
        # WF-A 乐企增量采集
        self.stg_leqi_record = f"{db}.iih_stg_leqi_record"
        self.ops_ingest_batch = f"{db}.iih_ops_ingest_batch"
        self.ref_org = f"{db}.iih_ref_org"
        self.ref_fplx = f"{db}.iih_ref_fplx"
        # 历史 Excel 导入【暂定】
        self.stg_excel_record = f"{db}.iih_stg_excel_record"
        # 核心输出（D-13 一票一行）
        self.invoice_summary = f"{db}.iih_invoice_summary"
        # 占用日志（P-18 复用原表）
        self.occupy_result = f"{db}.iih_occupy_result"

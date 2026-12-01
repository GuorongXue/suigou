# Databricks notebook source
# MAGIC %md
# MAGIC # 乐企增量接口性能测试（K8）
# MAGIC
# MAGIC **用途**：为采集承载选型（Databricks Job / Azure Function / ADF）提供实测数据：响应耗时、分包行为、并发能力、限流表现。
# MAGIC
# MAGIC **运行**：从上到下逐 cell 执行；P0 不通过时后续自动不跑。
# MAGIC
# MAGIC **安全纪律（生产 URL）**：
# MAGIC 1. 全局调用预算 120 次，超限自动熔断；
# MAGIC 2. 串行调用间隔 1 秒；连续 3 次业务异常中止当前阶段；
# MAGIC 3. **票面数据不落地**：sjl 解码后只统计条数/字节数即丢弃，不打印、不存储票面内容；
# MAGIC 4. 并发最高 8，不做压测式打满；疑似限流（持续异常）记录现象即止。

# COMMAND ----------

# ========================= CONFIG =========================
import base64, gzip, json, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta

import requests

URL = "https://ECL-ITS-CDP-APPSERVICE-LEQI-P.chinacloudsites.cn/leqchannel/redirect"

# 机构（税号 -> 使用单位平台编号）。首轮只测艺康中国，避免调用量过大；
# 扩面测试时从 公司信息.xlsx + 机构数据.txt 补充其余 13 家。
ORGS = {
    "913100006958274416": "41a5ad2e1beb15b24bd5",   # 艺康（中国）投资有限公司 CN10
}

# 归集日期：默认昨天。若 P2 全为空包，改成已知有数据的 "20261016"（样例日 68 张）重跑。
GJRQ = (date.today() - timedelta(days=1)).strftime("%Y%m%d")
# GJRQ = "20261016"

ALL_FPLX = ["01", "02", "03", "04", "08", "10", "11", "14", "15",
            "81", "82", "85", "86", "51", "61", "83", "84", "87", "88"]

TOTAL_CALL_BUDGET = 120     # 全局调用上限（熔断）
CALL_INTERVAL_SEC = 1.0     # 串行调用间隔
MAX_PACKAGES = 20           # P3 分包最多拉包数
CONCURRENCY_LEVELS = (2, 4, 8)
CALLS_PER_LEVEL = 8         # P4 每档并发的调用次数
TIMEOUT_SEC = 60

calls_used = 0
results = []                # 每次调用一条元数据记录（无票面内容）

# COMMAND ----------

# ========================= 公共函数 =========================
def call_incre(nsrsbh: str, sydwptbh: str, fplx: str, gjrq: str,
               packageno: int = 1, phase: str = "") -> dict:
    """调一次增量下载接口，返回元数据记录；票面数据解码后立即丢弃。"""
    global calls_used
    if calls_used >= TOTAL_CALL_BUDGET:
        raise RuntimeError(f"调用预算 {TOTAL_CALL_BUDGET} 已用尽，测试停止")
    calls_used += 1

    payload = {"to": "/customize/getIncreInvDownApply", "sydwptbh": sydwptbh,
               "nsrsbh": nsrsbh, "gjrq": gjrq, "sjlx": 1, "fplx": fplx,
               "packageno": str(packageno)}
    rec = {"phase": phase, "nsrsbh": nsrsbh[-6:], "fplx": fplx, "gjrq": gjrq,
           "packageno": packageno, "ts": time.strftime("%H:%M:%S")}
    t0 = time.perf_counter()
    try:
        resp = requests.post(URL, json=payload, timeout=TIMEOUT_SEC)
        rec["elapsed_ms"] = round((time.perf_counter() - t0) * 1000)
        rec["http_status"] = resp.status_code
        if resp.status_code != 200:
            rec["forbidden_ip"] = resp.headers.get("x-ms-forbidden-ip", "")
            rec["body_head"] = resp.text[:120]
            return rec
        body = resp.json()
        result = body.get("result") or {}
        rec["errorCode"] = body.get("errorCode")
        rec["message"] = (body.get("message") or "")[:50]
        rec["returncode"] = result.get("returncode")
        rec["packagecount"] = result.get("packagecount")
        sjl = result.get("sjl")
        if sjl:
            rec["sjl_b64_kb"] = round(len(sjl) / 1024, 1)
            try:
                raw = gzip.decompress(base64.b64decode(sjl))
                rec["json_kb"] = round(len(raw) / 1024, 1)
                rec["invoice_count"] = len(json.loads(raw))
                del raw                                  # 票面数据立即丢弃
            except Exception as e:
                rec["decode_error"] = str(e)[:100]
        else:
            rec["invoice_count"] = 0
    except Exception as e:
        rec["elapsed_ms"] = round((time.perf_counter() - t0) * 1000)
        rec["exception"] = str(e)[:150]
    return rec


def run_serial(calls: list, phase: str, stop_on_streak: int = 3):
    """串行执行 [(nsrsbh, sydwptbh, fplx, gjrq, packageno), ...]，连续异常即中止。"""
    streak = 0
    for nsrsbh, sydwptbh, fplx, gjrq, pno in calls:
        rec = call_incre(nsrsbh, sydwptbh, fplx, gjrq, pno, phase)
        results.append(rec)
        ok = rec.get("errorCode") == "200"
        streak = 0 if ok else streak + 1
        if streak >= stop_on_streak:
            print(f"[{phase}] 连续 {stop_on_streak} 次异常，中止本阶段（疑似限流/服务异常）")
            break
        time.sleep(CALL_INTERVAL_SEC)


def summarize(phase_prefix: str):
    rows = [r for r in results if r["phase"].startswith(phase_prefix) and "elapsed_ms" in r]
    if not rows:
        print(f"[{phase_prefix}] 无记录")
        return
    ok = [r for r in rows if r.get("errorCode") == "200"]
    lat = sorted(r["elapsed_ms"] for r in rows)
    p50 = lat[len(lat) // 2]
    p95 = lat[max(int(len(lat) * 0.95) - 1, 0)]
    total_inv = sum(r.get("invoice_count") or 0 for r in rows)
    print(f"[{phase_prefix}] 调用 {len(rows)} | 成功 {len(ok)} | "
          f"p50={p50}ms p95={p95}ms max={lat[-1]}ms | 票量合计={total_inv}")
    print(f"  码值分布: {dict(Counter((r.get('errorCode'), r.get('returncode')) for r in rows))}")


NSRSBH, SYDWPTBH = next(iter(ORGS.items()))

# COMMAND ----------

# MAGIC %md ## P0 连通冒烟（1 次，不通过则后续不跑）

# COMMAND ----------

rec = call_incre(NSRSBH, SYDWPTBH, "81", GJRQ, phase="P0")
results.append(rec)
print(rec)
if rec.get("http_status") != 200:
    print("HTTP 层被拒。若 forbidden_ip 有值 = App Service 白名单未覆盖该出口 IP，发给客户补白：",
          rec.get("forbidden_ip"))
assert rec.get("http_status") == 200 and rec.get("errorCode") == "200", \
    f"P0 未通过（http={rec.get('http_status')} errorCode={rec.get('errorCode')} msg={rec.get('message')}），勿继续轰击"
print("P0 通过 ✓")

# COMMAND ----------

# MAGIC %md ## P1 串行基线：同一请求 ×10（响应稳定性）

# COMMAND ----------

run_serial([(NSRSBH, SYDWPTBH, "81", GJRQ, 1)] * 10, "P1")
summarize("P1")

# COMMAND ----------

# MAGIC %md ## P2 票种覆盖：19 票种各 1 次（可用性与数据分布）

# COMMAND ----------

run_serial([(NSRSBH, SYDWPTBH, fplx, GJRQ, 1) for fplx in ALL_FPLX], "P2")
summarize("P2")
has_data = [(r["fplx"], r.get("invoice_count"), r.get("packagecount"))
            for r in results if r["phase"] == "P2" and (r.get("invoice_count") or 0) > 0]
print("有数据的票种:", has_data or "无——建议把 CONFIG 里 GJRQ 改为 20261016 重跑 P2/P3")

# COMMAND ----------

# MAGIC %md ## P3 分包链路：取 P2 中包数最大的组合拉完整分包

# COMMAND ----------

candidates = [r for r in results if r["phase"] == "P2" and r.get("packagecount")]
if candidates:
    big = max(candidates, key=lambda r: int(r["packagecount"] or 1))
    fplx, pc = big["fplx"], int(big["packagecount"])
    print(f"选中 fplx={fplx}，声明总包数={pc}")
    pno = 1
    while pno <= min(pc, MAX_PACKAGES):
        rec = call_incre(NSRSBH, SYDWPTBH, fplx, GJRQ, pno, "P3")
        results.append(rec)
        pc = int(rec.get("packagecount") or pc)       # 总包数可能动态更新
        pno += 1
        time.sleep(CALL_INTERVAL_SEC)
    summarize("P3")
else:
    print("P2 无含数据组合，跳过 P3（改 GJRQ 为有数据日期后重跑 P2 再来）")

# COMMAND ----------

# MAGIC %md ## P4 并发梯度：2 → 4 → 8，每档 8 次（限流观察）

# COMMAND ----------

for workers in CONCURRENCY_LEVELS:
    phase = f"P4-c{workers}"
    batch = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = [ex.submit(call_incre, NSRSBH, SYDWPTBH, "81", GJRQ, 1, phase)
                   for _ in range(CALLS_PER_LEVEL)]
        for f in as_completed(futures):
            batch.append(f.result())
    results.extend(batch)
    errs = [r for r in batch if r.get("errorCode") != "200"]
    print(f"并发 {workers}: {len(batch)} 次，异常 {len(errs)}")
    if len(errs) > len(batch) / 2:
        print("过半异常，疑似限流——停止更高并发档位")
        break
    time.sleep(3)
for workers in CONCURRENCY_LEVELS:
    summarize(f"P4-c{workers}")

# COMMAND ----------

# MAGIC %md ## 结果汇总（仅元数据；截图/导出附进选型材料）

# COMMAND ----------

import pandas as pd
df = pd.DataFrame(results)
print(f"总调用 {calls_used}/{TOTAL_CALL_BUDGET}")
for prefix in ("P1", "P2", "P3", "P4-c2", "P4-c4", "P4-c8"):
    summarize(prefix)
try:
    display(spark.createDataFrame(df.astype(str)))
except NameError:
    print(df.to_string(max_rows=200))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 选型判据（跑完对照填写）
# MAGIC
# MAGIC | 观测 | 结果 | 指向 |
# MAGIC |---|---|---|
# MAGIC | P1 p95 响应耗时 | ___ ms | < 3s 且稳定 → Databricks Job 直调可接受（等待成本低） |
# MAGIC | P3 单包耗时 × 典型包数 | ___ s | 单轮采集总时长 > 集群空转容忍 → 倾向 Function/ADF 解耦 |
# MAGIC | P4 并发 8 错误率 | ___ % | 高并发被限流 → 只能串行，承载差异缩小，选运维最简方案 |
# MAGIC | 全量一轮估算 | 14 税号 × 19 票种 × (1+均包数) × p50 ≈ ___ 分钟 | < 30 分钟串行可完成 → 单 Job 串行最简 |

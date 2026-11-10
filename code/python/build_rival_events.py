#!/usr/bin/env python3
"""构建"竞争对手被并购 / 破产退出"事件数据集。

思路：对每家 focal 公司（gvkey）和每一年，用 Hoberg-Phillips 的 TNIC 相似度找出它的
产品市场竞争对手；如果某个对手被收购、申请破产或退市，focal 公司就受到一次竞争冲击。
先建"focal 公司 × 事件"的底层长表（exposures），任何 Top-K、任何口径都是对它的筛选和汇总。

用法（在项目根目录下运行，先跑完 build_parquet.py）:
    python code/python/build_rival_events.py                # 依次运行全部阶段
    python code/python/build_rival_events.py --stage events # 只运行某个阶段
阶段:
    events     事件表：并购（完成 / 取消 / 待定）、破产申请、退市（Compustat + CRSP）
    neighbors  每个公司-年份的 Top-100 对手和全部 TNIC-3 同行（含排名、相似度）
    exposures  focal 公司 × 事件的暴露长表
    panel      公司-年份面板（各口径 × 各范围的事件数、首次事件年份）和强度指标长表
    export     导出 Stata (.dta) 和汇总统计

输入（均在 data_parquet/ 下，由 build_parquet.py 生成）:
    ciq_transactions, ciq_gvkey, tnic_all/, tnic3, tnic3_hhi, fluidity,
    comp_funda, ccm_link, ccm_link_all, crsp_stocknames
输出:
    data_parquet/ 下（并登记到 catalog.csv）:
        rival_events, rival_acquirers, tnic_neighbors/, rival_market,
        rival_exposures, rival_panel_<timing>_<align>, rival_measures_<timing>_<align>
        其中 timing = ev（完成/生效日）或 ann（公告日），align = fis（财年）或 cal（日历年）
    rival_stata/ 下: 以上各表的 Stata 版本和现成的 stacked DID 样本
"""

import importlib
import subprocess
import sys

REQUIRED = {"pandas": "pandas", "pyarrow": "pyarrow", "duckdb": "duckdb"}


def ensure_packages(packages):
    for module, pip_name in packages.items():
        try:
            importlib.import_module(module)
        except ImportError:
            print(f"[依赖] 未检测到 {module}，正在安装 {pip_name} ...")
            subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", pip_name])


ensure_packages(REQUIRED)

import argparse  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

import duckdb  # noqa: E402
import pandas as pd  # noqa: E402

# ---------------------------------------------------------------------------
# 参数
# ---------------------------------------------------------------------------
KS = [1, 3, 5, 10, 20, 50, 100]   # Top-K 的 K
MAX_RANK = max(KS)                # 近邻表保留的最大排名（另保留全部 TNIC-3 同行）
RANK_LAG_MAX = 3                  # 排名年份 = 事件公告前最近的 TNIC 年份，最多往前找 3 年
NEAR_DUP_DAYS = 365               # 同一目标公司在此天数内的多笔控制权交易只算一次
POST_EXIT_DAYS = 180              # 交易完成日晚于目标公司退市日超过此天数：标记为退市后的再次转手（只标记，不剔除）
CANCEL_ACQ_DAYS = 730             # 取消的交易若目标在此天数内被收购，不作为安慰剂
EXIT_CONFIRM_DAYS = 365           # 交易完成日与 Compustat/CRSP 并购退市日相差在此以内：确认退出
TNIC_YEARS = range(1988, 2024)

# CRSP 因故摘牌 (DelActionType = GDR) 中视为"困境退出"的原因代码；
# 自愿摘牌 (CORQ, DERE) 和转板 (MV*) 不算。原始代码都保留在事件表里，可自行调整。
CRSP_DISTRESS_REASONS = ("BKPY", "DELQ", "EQRQ", "FARG", "FDCV", "FING", "INSC", "INSF",
                         "LP", "MTMK", "PUBI", "SERQ", "SHLD", "VIO", "UNAV")
OPERATING_TYPES = ("Public Company", "Private Company", "Corporate Investment Arm")
FINANCIAL_TYPES = ("Private Investment Firm", "Public Investment Firm", "Private Fund", "Public Fund",
                   "Financial Service Investment Arm")

# 范围：k10 = 排名前 10；k10t = 排名前 10 且属于 TNIC-3 同行；tnic3 = 全部 TNIC-3 同行
SCOPES = [(f"k{k}", k, False) for k in KS] + [(f"k{k}t", k, True) for k in KS] + [("tnic3", 999999, True)]
# 事件口径: 名称 -> (对暴露表的筛选条件, 对买方的要求, 数据从哪年开始覆盖)
# 对买方的要求: None = 不要求; ACQ_SCOPE = 买方须和目标在同一范围内; 其余为固定条件（与范围无关）
_MA = "etype = 'ma' AND valid AND NOT focal_is_acq"
_MC = "etype = 'ma_cancelled' AND valid AND NOT focal_is_acq"
ACQ_SCOPE = "scope"                 # 买方也在该范围内（严格口径）
ACQ_TOP50 = "x.acq_rank <= 50"      # 买方在 focal 的前 50 名对手里
ACQ_TNIC3 = "x.acq_tnic3"           # 买方是 focal 的任一 TNIC-3 同行
FAMILIES = {
    "ma_any":   (_MA, None, 2002),                                              # 对手被任何买方收购
    "ma_strat": (_MA + " AND buyer_class IN ('strategic', 'mixed')", None, 2002),   # 买方是经营性公司
    "ma_fin":   (_MA + " AND buyer_class = 'financial'", None, 2002),           # 对照：买方是纯财务投资者
    "ma_sic":   (_MA + " AND same_sic3", None, 2002),                           # 买方与目标同属 SIC 三位行业
    "ma_hor":   (_MA + " AND horizontal_tnic3", None, 2002),                    # 买方与目标互为 TNIC-3 同行
    "ma_rivt":  (_MA, ACQ_TNIC3, 2002),                                         # 买方是 focal 的任一 TNIC-3 同行
    "ma_riv50": (_MA, ACQ_TOP50, 2002),                                         # 买方在 focal 的前 50 名对手里
    "ma_riv":   (_MA, ACQ_SCOPE, 2002),                                         # 买方和目标在同一范围内（严格口径）
    "mc_any":   (_MC, None, 2002),                                              # 安慰剂：收购被取消
    "mc_rivt":  (_MC, ACQ_TNIC3, 2002),                                         # 安慰剂：对应 ma_rivt
    "mc_riv50": (_MC, ACQ_TOP50, 2002),                                         # 安慰剂：对应 ma_riv50
    "mc_riv":   (_MC, ACQ_SCOPE, 2002),                                         # 安慰剂：对应 ma_riv
    "bk":       ("etype = 'bankruptcy' AND valid", None, 2002),                 # 对手申请破产 (Capital IQ)
    "mx":       ("etype = 'reg_ma' AND NOT focal_is_acq", None, 1989),          # 对手因并购退市 (CRSP/Compustat)
    "dx":       ("etype = 'reg_distress'", None, 1989),                         # 对手因困境退市 (CRSP/Compustat)
}
VARIANTS = [(t, a) for t in ("ev", "ann") for a in ("fis", "cal")]   # 事件年份：完成日/公告日 × 财年/日历年

SRC_TABLES = ["ciq_transactions", "ciq_gvkey", "tnic3", "tnic3_hhi", "fluidity", "comp_funda",
              "ccm_link", "ccm_link_all", "crsp_stocknames"]


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def sql_list(values):
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


def connect(out: Path):
    con = duckdb.connect()
    con.sql("SET enable_progress_bar=false")
    con.sql("SET preserve_insertion_order=false")
    tmp = out / "_tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    con.sql(f"SET temp_directory='{tmp.as_posix()}'")
    for t in SRC_TABLES:
        con.sql(f"CREATE VIEW {t} AS SELECT * FROM read_parquet('{(out / (t + '.parquet')).as_posix()}')")
    return con


def save(con, query_or_table: str, path: Path):
    """把一张表或一个查询写成 parquet。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    src = query_or_table if query_or_table.lstrip().upper().startswith(("SELECT", "WITH")) \
        else f"SELECT * FROM {query_or_table}"
    con.sql(f"COPY ({src}) TO '{path.as_posix()}' (FORMAT parquet, COMPRESSION zstd)")


def n_rows(con, table: str) -> int:
    return con.sql(f"SELECT count(*) FROM {table}").fetchall()[0][0]


def show(con, query: str, title: str = None):
    if title:
        print(f"\n  -- {title}")
    df = con.sql(query).df()
    print("  " + df.to_string(index=False).replace("\n", "\n  "))
    return df


def register(out: Path, name: str, path: Path, key: str, desc: str):
    """登记到 data_parquet/catalog.csv，使 data_catalog.load(name) 可用。"""
    import pyarrow.parquet as pq
    files = sorted(path.glob("*.parquet")) if path.is_dir() else [path]
    meta = [pq.ParquetFile(f).metadata for f in files]
    cat_path = out / "catalog.csv"
    cat = pd.read_csv(cat_path).set_index("table") if cat_path.exists() else pd.DataFrame()
    cat.loc[name, ["path", "rows", "columns", "size_mb", "key", "source", "description"]] = [
        path.relative_to(out).as_posix(), sum(m.num_rows for m in meta), meta[0].num_columns,
        round(sum(f.stat().st_size for f in files) / 1e6, 1), key, "derived (build_rival_events.py)", desc]
    cat[["rows", "columns"]] = cat[["rows", "columns"]].astype("int64")
    cat.rename_axis("table").to_csv(cat_path)


# ---------------------------------------------------------------------------
# 阶段 1：事件表
# ---------------------------------------------------------------------------
def base_tables(con):
    """各阶段共用的基础表：companyid-gvkey 对照、TNIC 公司-年份、Compustat 年度数据。"""
    # 只用常规 gvkey（去掉预估报表、ETF、剥离前后等特殊 gvkey）
    con.sql("""CREATE OR REPLACE TABLE lk AS
        SELECT DISTINCT companyid, gvkey FROM ciq_gvkey
        WHERE gvkey IS NOT NULL AND symboltypename IN ('S&P GVKey', 'GvKey - Public/Private/Public')""")
    con.sql("""CREATE OR REPLACE TABLE tny AS SELECT DISTINCT gvkey, "year" AS y FROM tnic3_hhi""")
    con.sql("CREATE OR REPLACE TABLE tnf AS SELECT gvkey, min(y) AS first_tnic, max(y) AS last_tnic FROM tny GROUP BY 1")
    # Compustat：按 datadate 所在日历年对齐（与 TNIC 的年份口径一致）
    con.sql("""CREATE OR REPLACE TABLE fy AS
        SELECT gvkey, year(datadate) AS y, arg_max(sale, datadate) AS sale, arg_max("at", datadate) AS at_,
               arg_max(try_cast(fyr AS INTEGER), datadate) AS fyr,
               arg_max(try_cast(sich AS INTEGER), datadate) AS sich
        FROM comp_funda GROUP BY 1, 2""")
    # 每家公司最常用的财年结束月份（并列时取最近使用的，保证结果可重复）
    con.sql("""CREATE OR REPLACE TABLE fyr_mode AS
        SELECT gvkey, fyr FROM (
            SELECT gvkey, fyr, row_number() OVER (PARTITION BY gvkey ORDER BY count(*) DESC, max(y) DESC, fyr) AS rn
            FROM fy WHERE fyr IS NOT NULL GROUP BY 1, 2)
        WHERE rn = 1""")
    con.sql("""CREATE OR REPLACE TABLE comp_hdr AS
        SELECT gvkey, any_value(conm) AS conm, any_value(dlrsn) AS dlrsn, any_value(dldte)::DATE AS dldte,
               any_value(try_cast(sic AS INTEGER)) AS sic_hdr
        FROM ccm_link_all GROUP BY 1""")


def stage_events(con, out: Path):
    t0 = time.time()
    base_tables(con)

    # ---- 1. 退市记录（Compustat 退市原因 + CRSP 摘牌代码），每个 gvkey 一条 ----
    con.sql("""CREATE OR REPLACE TABLE crsp_hdr AS
        SELECT permno, max(securityenddt)::DATE AS crsp_enddt,
               arg_max(delactiontype, secinfoenddt) AS delaction, arg_max(delstatustype, secinfoenddt) AS delstatus,
               arg_max(delreasontype, secinfoenddt) AS delreason, arg_max(delpaymenttype, secinfoenddt) AS delpayment
        FROM crsp_stocknames GROUP BY 1""")
    # 只在链接一直有效到证券终止日时，才把这次摘牌记在该 gvkey 名下
    con.sql("""CREATE OR REPLACE TABLE crsp_g AS
        SELECT gvkey, permno, crsp_enddt, delaction, delstatus, delreason, delpayment FROM (
            SELECT l.gvkey, h.*, row_number() OVER (PARTITION BY l.gvkey
                       ORDER BY (l.linkprim IN ('P', 'C')) DESC, h.crsp_enddt DESC, h.permno) AS rn
            FROM ccm_link l JOIN crsp_hdr h ON h.permno = l.lpermno
            WHERE l.linkenddt IS NULL OR l.linkenddt >= h.crsp_enddt - INTERVAL 31 DAY)
        WHERE rn = 1""")
    con.sql(f"""CREATE OR REPLACE TABLE reg AS
        WITH r AS (
            SELECT c.gvkey, c.conm, c.dlrsn, c.dldte, c.sic_hdr, g.permno,
                   CASE WHEN g.delaction IS NOT NULL AND g.delaction <> 'N/A' THEN g.crsp_enddt END AS crsp_exit_dt,
                   g.delaction, g.delstatus, g.delreason, g.delpayment,
                   CASE WHEN g.delaction = 'MER' THEN 'ma'
                        WHEN g.delaction = 'GLI' THEN 'distress'
                        WHEN g.delaction = 'GDR' AND g.delreason IN {sql_list(CRSP_DISTRESS_REASONS)} THEN 'distress'
                        WHEN g.delaction IS NULL OR g.delaction = 'N/A' THEN NULL ELSE 'other' END AS crsp_type,
                   CASE WHEN c.dlrsn IN ('01', '06') THEN 'ma' WHEN c.dlrsn IN ('02', '03') THEN 'distress'
                        WHEN c.dlrsn IS NULL THEN NULL ELSE 'other' END AS comp_type
            FROM comp_hdr c LEFT JOIN crsp_g g USING (gvkey))
        SELECT *,
               CASE WHEN crsp_type IN ('ma', 'distress') THEN crsp_type
                    WHEN comp_type IN ('ma', 'distress') THEN comp_type
                    ELSE coalesce(crsp_type, comp_type) END AS reg_type,
               CASE WHEN crsp_type IN ('ma', 'distress') THEN crsp_exit_dt
                    WHEN comp_type IN ('ma', 'distress') THEN dldte
                    ELSE coalesce(dldte, crsp_exit_dt) END AS reg_date,
               CASE WHEN crsp_type IN ('ma', 'distress') THEN 'crsp'
                    WHEN comp_type IN ('ma', 'distress') THEN 'compustat' END AS reg_source,
               greatest(coalesce(dldte, DATE '1900-01-01'), coalesce(crsp_exit_dt, DATE '1900-01-01')) AS last_reg_raw
        FROM r""")

    # ---- 2. Capital IQ 并购交易：每笔交易一行 ----
    con.sql("""CREATE OR REPLACE TABLE ma_deal AS
        SELECT transactionid,
               any_value(tgtcompanyid) AS tgt_companyid, any_value(tgtcompanyname) AS tgt_name,
               any_value(tgtcompanytype) AS tgt_type_now, any_value(tgtcompanystatus) AS tgt_status_now,
               any_value(announceddate)::DATE AS ann_date, any_value(closingdate)::DATE AS close_date,
               any_value(effectivedate)::DATE AS eff_date, any_value(canceleddate)::DATE AS cancel_date,
               any_value(lateststatus) AS status, any_value(transchangeincontrol) AS cic,
               any_value(transstake) AS stake, max(percentacquired) AS pct_acquired,
               any_value(transactionsize) AS deal_value, any_value(localcurrency) AS currency,
               any_value(dealattitude) AS attitude, any_value(dealapproach) AS approach,
               any_value(accountingmethod) AS acct_method, any_value(transannheadline) AS headline
        FROM ciq_transactions WHERE transactiontype = 'Merger/Acquisition' GROUP BY 1""")

    def map_target(src: str, dst: str):
        """目标公司 companyid -> gvkey，并确定排名年份：公告前 1~3 年内目标公司最近的 TNIC 年份。"""
        con.sql(f"""CREATE OR REPLACE TABLE {dst} AS
            WITH cand AS (
                SELECT d.transactionid, l.gvkey, max(t.y) AS rank_year
                FROM {src} d JOIN lk l ON l.companyid = d.tgt_companyid
                LEFT JOIN tny t ON t.gvkey = l.gvkey
                     AND t.y BETWEEN year(d.ann_date) - {RANK_LAG_MAX} AND year(d.ann_date) - 1
                GROUP BY 1, 2),
            pick AS (
                SELECT *, row_number() OVER (PARTITION BY transactionid ORDER BY rank_year DESC NULLS LAST, gvkey) AS rn
                FROM cand)
            SELECT d.*, p.gvkey AS tgt_gvkey, p.rank_year
            FROM {src} d JOIN pick p ON p.transactionid = d.transactionid AND p.rn = 1
            WHERE p.rank_year IS NOT NULL""")

    map_target("ma_deal", "ma_t")
    con.sql("""CREATE OR REPLACE TABLE ma_e0 AS
        SELECT * FROM (
            SELECT t.*, CASE WHEN t.status IN ('Closed', 'Effective') AND t.cic = 1 THEN 'ma'
                             WHEN t.status = 'Cancelled' AND t.cic = 1 THEN 'ma_cancelled'
                             WHEN t.status = 'Announced' AND t.cic = 1 THEN 'ma_pending' END AS etype,
                   r.reg_type, r.reg_date, r.dlrsn, r.dldte, r.delaction, r.delreason, r.delpayment, r.crsp_exit_dt,
                   nullif(r.last_reg_raw, DATE '1900-01-01') AS last_reg_date
            FROM ma_t t LEFT JOIN reg r ON r.gvkey = t.tgt_gvkey)
        WHERE etype IS NOT NULL""")

    # 已完成的控制权收购：去重、同一目标一年内只留一笔、标记退市后的再转手
    con.sql(f"""CREATE OR REPLACE TABLE ma_c AS
        WITH c0 AS (
            SELECT *, coalesce(close_date, eff_date, ann_date) AS ev_date FROM ma_e0 WHERE etype = 'ma'),
        c1 AS (
            SELECT *, row_number() OVER w AS dup_rank, first_value(transactionid) OVER w AS primary_tx
            FROM c0 WINDOW w AS (PARTITION BY tgt_gvkey, ev_date ORDER BY deal_value DESC NULLS LAST, transactionid)),
        c2 AS (
            SELECT *, lag(ev_date) OVER (PARTITION BY tgt_gvkey ORDER BY ev_date, transactionid) AS prev_ev
            FROM c1 WHERE dup_rank = 1),
        c3 AS (
            SELECT *, sum(CASE WHEN prev_ev IS NULL OR date_diff('day', prev_ev, ev_date) > {NEAR_DUP_DAYS} THEN 1 ELSE 0 END)
                          OVER (PARTITION BY tgt_gvkey ORDER BY ev_date, transactionid) AS cluster,
                   nullif(least(coalesce(abs(date_diff('day', ev_date, dldte)), 999999),
                                coalesce(abs(date_diff('day', ev_date, crsp_exit_dt)), 999999)), 999999) AS exit_gap_days
            FROM c2)
        SELECT *, row_number() OVER (PARTITION BY tgt_gvkey, cluster
                      ORDER BY exit_gap_days ASC NULLS LAST, deal_value DESC NULLS LAST, ev_date DESC, transactionid) AS pick,
               count(*) OVER (PARTITION BY tgt_gvkey) AS tgt_n_deals,
               (last_reg_date IS NOT NULL AND ev_date > last_reg_date + INTERVAL {POST_EXIT_DAYS} DAY) AS post_exit
        FROM c3""")
    con.sql("""CREATE OR REPLACE TABLE ma_dups AS
        SELECT transactionid, primary_tx FROM (
            SELECT transactionid, first_value(transactionid) OVER w AS primary_tx
            FROM (SELECT *, coalesce(close_date, eff_date, ann_date) AS ev_date FROM ma_e0 WHERE etype = 'ma')
            WINDOW w AS (PARTITION BY tgt_gvkey, ev_date ORDER BY deal_value DESC NULLS LAST, transactionid))""")

    # 已取消的控制权收购（安慰剂）：同一目标一年内只留一笔；目标随后被收购的不算
    con.sql(f"""CREATE OR REPLACE TABLE ma_k AS
        WITH k0 AS (
            SELECT *, ann_date AS ev_date, row_number() OVER w AS dup_rank, first_value(transactionid) OVER w AS primary_tx
            FROM ma_e0 WHERE etype = 'ma_cancelled'
            WINDOW w AS (PARTITION BY tgt_gvkey, ann_date ORDER BY deal_value DESC NULLS LAST, transactionid)),
        k1 AS (
            SELECT *, lag(ev_date) OVER (PARTITION BY tgt_gvkey ORDER BY ev_date, transactionid) AS prev_ev
            FROM k0 WHERE dup_rank = 1),
        k2 AS (
            SELECT *, sum(CASE WHEN prev_ev IS NULL OR date_diff('day', prev_ev, ev_date) > {NEAR_DUP_DAYS} THEN 1 ELSE 0 END)
                          OVER (PARTITION BY tgt_gvkey ORDER BY ev_date, transactionid) AS cluster
            FROM k1)
        SELECT k.*, row_number() OVER (PARTITION BY tgt_gvkey, cluster
                        ORDER BY deal_value DESC NULLS LAST, ev_date DESC, transactionid) AS pick,
               count(*) OVER (PARTITION BY tgt_gvkey) AS tgt_n_deals,
               (last_reg_date IS NOT NULL AND ev_date > last_reg_date + INTERVAL {POST_EXIT_DAYS} DAY) AS post_exit,
               (EXISTS (SELECT 1 FROM ma_c c WHERE c.tgt_gvkey = k.tgt_gvkey
                          AND c.ev_date BETWEEN k.ann_date AND k.ann_date + INTERVAL {CANCEL_ACQ_DAYS} DAY)
                OR coalesce(k.reg_type = 'ma' AND k.reg_date BETWEEN k.ann_date
                                                  AND k.ann_date + INTERVAL {CANCEL_ACQ_DAYS} DAY, FALSE)
               ) AS tgt_acq_after
        FROM k2 k""")

    # ---- 3. Capital IQ 破产申请 ----
    con.sql("""CREATE OR REPLACE TABLE bk_deal AS
        SELECT transactionid, any_value(tgtcompanyid) AS tgt_companyid, any_value(tgtcompanyname) AS tgt_name,
               any_value(tgtcompanytype) AS tgt_type_now, any_value(tgtcompanystatus) AS tgt_status_now,
               any_value(announceddate)::DATE AS ann_date, any_value(statusid) AS ciq_statusid
        FROM ciq_transactions WHERE transactiontype = 'Bankruptcy' GROUP BY 1""")
    map_target("bk_deal", "bk_t")
    con.sql(f"""CREATE OR REPLACE TABLE bk_e AS
        WITH b0 AS (
            SELECT *, ann_date AS ev_date,
                   row_number() OVER (PARTITION BY tgt_gvkey, ann_date ORDER BY transactionid) AS dup_rank FROM bk_t),
        b1 AS (
            SELECT *, lag(ev_date) OVER (PARTITION BY tgt_gvkey ORDER BY ev_date, transactionid) AS prev_ev
            FROM b0 WHERE dup_rank = 1)
        SELECT *, (prev_ev IS NULL OR date_diff('day', prev_ev, ev_date) > {NEAR_DUP_DAYS}) AS first_in_cluster,
               count(*) OVER (PARTITION BY tgt_gvkey) AS tgt_n_deals
        FROM b1""")

    # ---- 4. 仅由退市记录定义的事件（可回溯到 1989 年；没有收购方信息）----
    con.sql(f"""CREATE OR REPLACE TABLE reg_e AS
        SELECT r.*, (SELECT max(t.y) FROM tny t WHERE t.gvkey = r.gvkey
                       AND t.y BETWEEN year(r.reg_date) - {RANK_LAG_MAX} AND year(r.reg_date) - 1) AS rank_year
        FROM reg r WHERE r.reg_type IN ('ma', 'distress') AND r.reg_date IS NOT NULL""")
    con.sql("DELETE FROM reg_e WHERE rank_year IS NULL")

    # ---- 5. 合并成统一的事件表 ----
    con.sql(f"""CREATE OR REPLACE TABLE ev_base AS
        SELECT 'M' || transactionid AS event_id, 'ma' AS etype, 'ciq' AS source, transactionid,
               tgt_gvkey, tgt_companyid, tgt_name, ann_date, ev_date, close_date, cancel_date, rank_year,
               (pick = 1) AS valid, (pick > 1) AS near_dup, post_exit, NULL::BOOLEAN AS tgt_acq_after,
               tgt_n_deals, status, pct_acquired, deal_value, currency, attitude, approach, acct_method, headline,
               tgt_type_now, tgt_status_now, NULL::BIGINT AS ciq_statusid
        FROM ma_c
        UNION ALL
        SELECT 'M' || transactionid, 'ma_cancelled', 'ciq', transactionid,
               tgt_gvkey, tgt_companyid, tgt_name, ann_date, ev_date, close_date, cancel_date, rank_year,
               (pick = 1 AND NOT post_exit AND NOT tgt_acq_after), (pick > 1), post_exit, tgt_acq_after,
               tgt_n_deals, status, pct_acquired, deal_value, currency, attitude, approach, acct_method, headline,
               tgt_type_now, tgt_status_now, NULL
        FROM ma_k
        UNION ALL
        SELECT 'M' || transactionid, 'ma_pending', 'ciq', transactionid,
               tgt_gvkey, tgt_companyid, tgt_name, ann_date, ann_date, close_date, cancel_date, rank_year,
               FALSE, FALSE, FALSE, NULL, 1, status, pct_acquired, deal_value, currency, attitude, approach,
               acct_method, headline, tgt_type_now, tgt_status_now, NULL
        FROM ma_e0 WHERE etype = 'ma_pending'
        UNION ALL
        SELECT 'B' || transactionid, 'bankruptcy', 'ciq', transactionid,
               tgt_gvkey, tgt_companyid, tgt_name, ann_date, ev_date, NULL, NULL, rank_year,
               first_in_cluster, NOT first_in_cluster, FALSE, NULL, tgt_n_deals, NULL, NULL, NULL, NULL, NULL, NULL,
               NULL, NULL, tgt_type_now, tgt_status_now, ciq_statusid
        FROM bk_e
        UNION ALL
        SELECT CASE reg_type WHEN 'ma' THEN 'XM' ELSE 'XD' END || gvkey, 'reg_' || reg_type, reg_source, NULL,
               gvkey, NULL, conm, reg_date, reg_date, NULL, NULL, rank_year,
               TRUE, FALSE, FALSE, NULL, 1, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL
        FROM reg_e""")

    # 目标公司的核对信息：退市记录、TNIC 首末年份、行业、规模
    con.sql(f"""CREATE OR REPLACE TABLE ev1 AS
        SELECT e.*, year(e.ann_date) - e.rank_year AS rank_lag,
               f.first_tnic AS tgt_first_tnic, f.last_tnic AS tgt_last_tnic,
               (f.last_tnic <= year(e.ev_date)) AS tgt_exits_tnic,
               (f.last_tnic <= year(e.ev_date) + 1) AS tgt_exits_tnic1,
               r.conm AS tgt_conm, r.dlrsn AS tgt_dlrsn, r.dldte AS tgt_dldte,
               r.delaction AS tgt_crsp_delaction, r.delreason AS tgt_crsp_delreason,
               r.delpayment AS tgt_crsp_delpayment, r.crsp_exit_dt AS tgt_crsp_exit_dt,
               r.reg_type AS tgt_reg_type, r.reg_date AS tgt_reg_date,
               coalesce(r.reg_type = 'ma' AND abs(date_diff('day', e.ev_date, r.reg_date)) <= {EXIT_CONFIRM_DAYS},
                        FALSE) AS tgt_exit_confirmed,
               coalesce(s.sich, r.sic_hdr) AS tgt_sic, s.sale AS tgt_sale, s.at_ AS tgt_at
        FROM ev_base e
        LEFT JOIN tnf f ON f.gvkey = e.tgt_gvkey
        LEFT JOIN reg r ON r.gvkey = e.tgt_gvkey
        LEFT JOIN fy s ON s.gvkey = e.tgt_gvkey AND s.y = e.rank_year""")
    # 退市记录中的并购退出：找出对应的 Capital IQ 已完成交易（同一目标、日期相差一年以内）
    con.sql(f"""CREATE OR REPLACE TABLE reg_ciq AS
        SELECT r.event_id,
               first(m.event_id ORDER BY m.valid DESC, abs(date_diff('day', m.ev_date, r.ev_date)), m.event_id) AS ciq_event_id,
               first(m.transactionid ORDER BY m.valid DESC, abs(date_diff('day', m.ev_date, r.ev_date)), m.event_id) AS ciq_tx
        FROM ev_base r JOIN ev_base m ON m.etype = 'ma' AND m.tgt_gvkey = r.tgt_gvkey
             AND abs(date_diff('day', m.ev_date, r.ev_date)) <= {EXIT_CONFIRM_DAYS}
        WHERE r.etype = 'reg_ma' GROUP BY 1""")
    con.sql("""CREATE OR REPLACE TABLE ev2 AS
        SELECT e.*, c.ciq_event_id,
               CASE WHEN e.etype = 'reg_ma' THEN (c.ciq_event_id IS NOT NULL) END AS has_ciq_deal
        FROM ev1 e LEFT JOIN reg_ciq c USING (event_id)""")

    # ---- 6. 收购方（每个事件 × 买方一行）----
    con.sql("""CREATE OR REPLACE TABLE buyers0 AS
        SELECT transactionid, relcompanyid AS acq_companyid, any_value(relcompanyname) AS acq_name,
               any_value(relcompanytype) AS acq_type_now, max(leadinvestorflag) AS lead_flag
        FROM ciq_transactions
        WHERE transactiontype = 'Merger/Acquisition' AND compreltotrans = 'Investor / Buyer' AND relcompanyid IS NOT NULL
        GROUP BY 1, 2""")
    # 完全重复的交易记录（同一目标、同一完成日）的买方并到主记录上
    # 退市记录中的并购退出沿用对应 Capital IQ 交易的买方（用于识别 focal 公司自己是收购方的情况）
    con.sql("""CREATE OR REPLACE TABLE ev_tx AS
        SELECT e.event_id, e.tgt_gvkey, e.rank_year, coalesce(d.transactionid, e.transactionid) AS transactionid
        FROM ev_base e LEFT JOIN ma_dups d ON d.primary_tx = e.transactionid AND e.etype = 'ma'
        WHERE e.etype LIKE 'ma%'
        UNION ALL
        SELECT r.event_id, r.tgt_gvkey, r.rank_year, coalesce(d.transactionid, c.ciq_tx)
        FROM ev_base r JOIN reg_ciq c USING (event_id) LEFT JOIN ma_dups d ON d.primary_tx = c.ciq_tx""")
    con.sql(f"""CREATE OR REPLACE TABLE acq_base AS
        WITH b AS (
            SELECT x.event_id, x.tgt_gvkey, x.rank_year, b.acq_companyid, any_value(b.acq_name) AS acq_name,
                   any_value(b.acq_type_now) AS acq_type_now, max(b.lead_flag) AS lead_flag
            FROM ev_tx x JOIN buyers0 b USING (transactionid) GROUP BY 1, 2, 3, 4),
        m AS (
            SELECT b.*, l.gvkey AS acq_gvkey, (t.gvkey IS NOT NULL) AS acq_in_tnic,
                   row_number() OVER (PARTITION BY b.event_id, b.acq_companyid
                                      ORDER BY (t.gvkey IS NOT NULL) DESC, l.gvkey) AS rn
            FROM b LEFT JOIN lk l ON l.companyid = b.acq_companyid AND l.gvkey <> b.tgt_gvkey
            LEFT JOIN tny t ON t.gvkey = l.gvkey AND t.y = b.rank_year)
        SELECT event_id, tgt_gvkey, rank_year, acq_companyid, acq_name, acq_type_now, lead_flag,
               CASE WHEN acq_type_now IN {sql_list(OPERATING_TYPES)} THEN 'operating'
                    WHEN acq_type_now IN {sql_list(FINANCIAL_TYPES)} THEN 'financial'
                    WHEN acq_type_now IS NULL THEN 'unknown' ELSE 'other' END AS acq_class,
               acq_gvkey, (acq_gvkey IS NOT NULL AND acq_in_tnic) AS acq_in_tnic
        FROM m WHERE rn = 1""")

    # ---- 7. 每家公司自己的并购活动（作控制变量或剔除样本用）----
    con.sql("""CREATE OR REPLACE TABLE own_ev AS
        WITH sellers AS (
            SELECT DISTINCT transactionid, relcompanyid AS companyid FROM ciq_transactions
            WHERE transactiontype = 'Merger/Acquisition' AND compreltotrans = 'Seller / Distributing Company'
              AND compreltype IN ('Prior Subsidiary/Operating Unit', 'Current Subsidiary/Operating Unit')
              AND relcompanyid IS NOT NULL),
        u AS (
            SELECT l.gvkey, 'acq' AS role, d.transactionid, d.ann_date,
                   coalesce(d.close_date, d.eff_date, d.ann_date) AS ev_date, d.deal_value
            FROM ma_deal d JOIN buyers0 b USING (transactionid) JOIN lk l ON l.companyid = b.acq_companyid
            WHERE d.status IN ('Closed', 'Effective') AND d.cic = 1
            UNION ALL
            SELECT l.gvkey, 'tgt', d.transactionid, d.ann_date, d.ann_date, d.deal_value
            FROM ma_deal d JOIN lk l ON l.companyid = d.tgt_companyid WHERE d.cic = 1
            UNION ALL
            SELECT l.gvkey, 'div', d.transactionid, d.ann_date,
                   coalesce(d.close_date, d.eff_date, d.ann_date), d.deal_value
            FROM ma_deal d JOIN sellers s USING (transactionid) JOIN lk l ON l.companyid = s.companyid
            WHERE d.status IN ('Closed', 'Effective') AND d.cic = 1)
        SELECT DISTINCT u.* FROM u JOIN tnf USING (gvkey)""")

    stage = out / "_stage"
    save(con, "ev2", stage / "events_base.parquet")
    save(con, "acq_base", stage / "acquirers_base.parquet")
    save(con, "own_ev", stage / "own_events.parquet")

    print(f"[events] 完成，用时 {time.time() - t0:.0f} 秒")
    show(con, """SELECT etype, source, count(*) AS events, count(*) FILTER (WHERE valid) AS valid,
                        count(DISTINCT tgt_gvkey) AS targets, min(year(ev_date)) AS y0, max(year(ev_date)) AS y1
                 FROM ev2 GROUP BY ALL ORDER BY 1, 2""", "事件数")
    show(con, """SELECT count(*) AS completed, count(*) FILTER (WHERE valid) AS valid,
                        count(*) FILTER (WHERE near_dup) AS near_dup, count(*) FILTER (WHERE post_exit) AS post_exit,
                        count(*) FILTER (WHERE valid AND tgt_exit_confirmed) AS exit_confirmed,
                        count(*) FILTER (WHERE valid AND tgt_exits_tnic) AS exits_tnic
                 FROM ev2 WHERE etype = 'ma'""", "已完成的控制权收购")
    show(con, """SELECT count(*) AS cancelled, count(*) FILTER (WHERE valid) AS valid,
                        count(*) FILTER (WHERE tgt_acq_after) AS tgt_acquired_within_2y,
                        count(*) FILTER (WHERE near_dup) AS near_dup
                 FROM ev2 WHERE etype = 'ma_cancelled'""", "已取消的控制权收购")
    show(con, """SELECT has_ciq_deal, count(*) AS n FROM ev2 WHERE etype = 'reg_ma' AND year(ev_date) BETWEEN 2003 AND 2023
                 GROUP BY 1""", "退市记录中的并购退出 (2003-2023) 是否有对应的 Capital IQ 交易")
    show(con, """SELECT acq_class, count(*) AS buyers, count(acq_gvkey) AS with_gvkey,
                        count(*) FILTER (WHERE acq_in_tnic) AS in_tnic
                 FROM acq_base GROUP BY 1 ORDER BY 2 DESC""", "买方")


# ---------------------------------------------------------------------------
# 阶段 2：TNIC 近邻表（每个公司-年份的 Top-100 对手 + 全部 TNIC-3 同行）
# ---------------------------------------------------------------------------
def stage_neighbors(con, out: Path):
    t0 = time.time()
    base_tables(con)
    nb_dir = out / "tnic_neighbors"
    nb_dir.mkdir(exist_ok=True)
    # 每个 focal 公司所在"市场"的汇总：Top-K 对手（及其中属于 TNIC-3 的）的相似度之和、销售额之和
    agg = ", ".join(f"""
        sum(n.score) FILTER (WHERE n.rival_rank <= {k}) AS sim_k{k},
        sum(s.sale) FILTER (WHERE n.rival_rank <= {k}) AS sale_k{k},
        count(*) FILTER (WHERE n.rival_rank <= {k} AND n.in_tnic3) AS n_k{k}t,
        sum(n.score) FILTER (WHERE n.rival_rank <= {k} AND n.in_tnic3) AS sim_k{k}t,
        sum(s.sale) FILTER (WHERE n.rival_rank <= {k} AND n.in_tnic3) AS sale_k{k}t""" for k in KS)
    con.sql("DROP TABLE IF EXISTS market")
    for i, y in enumerate(TNIC_YEARS):
        src = (out / "tnic_all" / f"tnicall_{y}.parquet").as_posix()
        # 按相似度从高到低排名（只排相似度为正的配对；并列时按 gvkey 排，保证结果可重复）
        con.sql(f"""CREATE OR REPLACE TEMP TABLE nb AS
            WITH r AS (
                SELECT gvkey1 AS gvkey, gvkey2 AS rival, score,
                       row_number() OVER (PARTITION BY gvkey1 ORDER BY score DESC, gvkey2) AS rival_rank
                FROM read_parquet('{src}') WHERE gvkey1 <> gvkey2 AND score > 0)
            SELECT {y}::SMALLINT AS "year", r.gvkey, r.rival, r.rival_rank::INTEGER AS rival_rank, r.score,
                   (t.gvkey1 IS NOT NULL) AS in_tnic3
            FROM r LEFT JOIN (SELECT gvkey1, gvkey2 FROM tnic3 WHERE "year" = {y} AND gvkey1 <> gvkey2) t
                 ON t.gvkey1 = r.gvkey AND t.gvkey2 = r.rival
            WHERE r.rival_rank <= {MAX_RANK} OR t.gvkey1 IS NOT NULL""")
        save(con, "SELECT * FROM nb ORDER BY gvkey, rival_rank", nb_dir / f"nb_{y}.parquet")
        q = f"""SELECT n."year", n.gvkey, count(*) FILTER (WHERE n.in_tnic3) AS n_tnic3,
                       sum(n.score) FILTER (WHERE n.in_tnic3) AS sim_tnic3,
                       sum(s.sale) FILTER (WHERE n.in_tnic3) AS sale_tnic3, {agg}
                FROM nb n LEFT JOIN fy s ON s.gvkey = n.rival AND s.y = n."year" GROUP BY 1, 2"""
        con.sql(("CREATE TABLE market AS " if i == 0 else "INSERT INTO market ") + q)
        # 核对：TNIC-3 的配对应全部出现，且恰好是相似度最高的前 n 个
        chk = con.sql(f"""
            SELECT (SELECT count(*) FROM tnic3 WHERE "year" = {y} AND gvkey1 <> gvkey2) AS t3_pairs,
                   (SELECT count(*) FROM nb WHERE in_tnic3) AS matched, (SELECT count(*) FROM nb) AS n_rows,
                   (SELECT count(DISTINCT gvkey) FROM nb) AS firms,
                   (SELECT count(*) FROM (SELECT gvkey, max(rival_rank) FILTER (WHERE in_tnic3) AS mx,
                                                 count(*) FILTER (WHERE in_tnic3) AS n FROM nb GROUP BY 1)
                    WHERE mx <> n) AS not_contiguous""").fetchall()[0]
        print(f"  {y}: {chk[3]:,} 家公司, {chk[2]:,} 行; TNIC-3 配对 {chk[0]:,} (匹配 {chk[1]:,}, "
              f"排名不连续的公司 {chk[4]}); 累计 {time.time() - t0:.0f} 秒", flush=True)
    save(con, 'SELECT * FROM market ORDER BY gvkey, "year"', out / "rival_market.parquet")
    register(out, "tnic_neighbors", nb_dir, "year, gvkey, rival",
             "每个公司-年份的 Top-100 对手和全部 TNIC-3 同行：排名、相似度、是否 TNIC-3（每年一个文件）")
    register(out, "rival_market", out / "rival_market.parquet", "gvkey, year",
             "公司-年份的对手汇总：TNIC-3 同行数，Top-K 对手的相似度之和、销售额之和")
    print(f"[neighbors] 完成，用时 {time.time() - t0:.0f} 秒")


# ---------------------------------------------------------------------------
# 阶段 3：暴露长表（focal 公司 × 事件）
# ---------------------------------------------------------------------------
def stage_exposures(con, out: Path):
    t0 = time.time()
    base_tables(con)
    stage = (out / "_stage").as_posix()
    con.sql(f"CREATE OR REPLACE TABLE ev AS SELECT * FROM read_parquet('{stage}/events_base.parquet')")
    con.sql(f"CREATE OR REPLACE TABLE acq AS SELECT * FROM read_parquet('{stage}/acquirers_base.parquet')")
    con.sql("DROP TABLE IF EXISTS expo")
    con.sql("DROP TABLE IF EXISTS acq_pair")
    years = [r[0] for r in con.sql("SELECT DISTINCT rank_year FROM ev ORDER BY 1").fetchall()]
    for i, y in enumerate(years):
        nbp = (out / "tnic_neighbors" / f"nb_{y}.parquet").as_posix()
        allp = (out / "tnic_all" / f"tnicall_{y}.parquet").as_posix()
        con.sql(f"CREATE OR REPLACE TEMP TABLE nb AS SELECT * FROM read_parquet('{nbp}')")
        con.sql(f"CREATE OR REPLACE TEMP TABLE evy AS SELECT event_id, tgt_gvkey FROM ev WHERE rank_year = {y}")
        con.sql("""CREATE OR REPLACE TEMP TABLE acqy AS
            SELECT a.event_id, a.acq_companyid, a.acq_gvkey, e.tgt_gvkey
            FROM acq a JOIN evy e USING (event_id) WHERE a.acq_gvkey IS NOT NULL""")
        # focal 公司 = 把目标公司排进 Top-100 或 TNIC-3 同行的所有公司
        q = """
            WITH aq AS (
                SELECT a.event_id, n.gvkey, min(n.rival_rank) AS acq_rank, max(n.score) AS acq_score,
                       min(n.rival_rank) FILTER (WHERE n.in_tnic3) AS acq_rank_t,
                       arg_min(a.acq_gvkey, n.rival_rank) AS acq_gvkey_best
                FROM acqy a JOIN nb n ON n.rival = a.acq_gvkey GROUP BY 1, 2),
            fa AS (SELECT DISTINCT event_id, acq_gvkey AS gvkey FROM acqy)
            SELECT e.event_id, n.gvkey, e.tgt_gvkey, n."year" AS rank_year, n.rival_rank AS tgt_rank,
                   n.score AS tgt_score, n.in_tnic3 AS tgt_tnic3, n2.rival_rank AS focal_rank_in_tgt,
                   aq.acq_gvkey_best, aq.acq_rank, aq.acq_score, aq.acq_rank_t,
                   (aq.acq_rank_t IS NOT NULL) AS acq_tnic3,
                   (fa.gvkey IS NOT NULL) AS focal_is_acq
            FROM evy e JOIN nb n ON n.rival = e.tgt_gvkey
            LEFT JOIN nb n2 ON n2.gvkey = e.tgt_gvkey AND n2.rival = n.gvkey
            LEFT JOIN aq ON aq.event_id = e.event_id AND aq.gvkey = n.gvkey
            LEFT JOIN fa ON fa.event_id = e.event_id AND fa.gvkey = n.gvkey"""
        con.sql(("CREATE TABLE expo AS " if i == 0 else "INSERT INTO expo ") + q)
        # 收购方与目标公司之间的相似度和相互排名
        con.sql(f"""CREATE OR REPLACE TEMP TABLE pp AS
            SELECT p.gvkey1, p.gvkey2, p.score FROM read_parquet('{allp}') p
            JOIN (SELECT DISTINCT tgt_gvkey, acq_gvkey FROM acqy) a ON p.gvkey1 = a.tgt_gvkey AND p.gvkey2 = a.acq_gvkey""")
        q = """
            SELECT a.event_id, a.acq_companyid, pp.score AS acq_tgt_score, n1.rival_rank AS acq_rank_in_tgt,
                   n3.rival_rank AS tgt_rank_in_acq, coalesce(n1.in_tnic3, FALSE) AS pair_tnic3
            FROM acqy a
            LEFT JOIN pp ON pp.gvkey1 = a.tgt_gvkey AND pp.gvkey2 = a.acq_gvkey
            LEFT JOIN nb n1 ON n1.gvkey = a.tgt_gvkey AND n1.rival = a.acq_gvkey
            LEFT JOIN nb n3 ON n3.gvkey = a.acq_gvkey AND n3.rival = a.tgt_gvkey"""
        con.sql(("CREATE TABLE acq_pair AS " if i == 0 else "INSERT INTO acq_pair ") + q)
    print(f"  暴露表初步生成: {n_rows(con, 'expo'):,} 行, {time.time() - t0:.0f} 秒", flush=True)

    # ---- 收购方表（补上与目标公司的相似度、行业、规模）----
    con.sql("""CREATE OR REPLACE TABLE acq_final AS
        SELECT a.event_id, a.acq_companyid, a.acq_name, a.acq_type_now, a.acq_class, a.lead_flag,
               a.acq_gvkey, a.acq_in_tnic, p.acq_tgt_score, p.acq_rank_in_tgt, p.tgt_rank_in_acq,
               CASE WHEN a.acq_in_tnic THEN coalesce(p.pair_tnic3, FALSE) END AS acq_tgt_tnic3,
               coalesce(s.sich, h.sic_hdr) AS acq_sic, s.sale AS acq_sale, s.at_ AS acq_at
        FROM acq a LEFT JOIN acq_pair p ON p.event_id = a.event_id AND p.acq_companyid = a.acq_companyid
        LEFT JOIN fy s ON s.gvkey = a.acq_gvkey AND s.y = a.rank_year
        LEFT JOIN comp_hdr h ON h.gvkey = a.acq_gvkey""")

    # ---- 事件表（补上交易层面的买方汇总和横向标记）----
    con.sql("""CREATE OR REPLACE TABLE ev_final AS
        WITH s AS (
            SELECT event_id, count(*) AS n_buyers,
                   count(*) FILTER (WHERE acq_class = 'operating') AS n_oper,
                   count(*) FILTER (WHERE acq_class = 'financial') AS n_fin,
                   count(acq_gvkey) AS n_acq_gvkey, count(*) FILTER (WHERE acq_in_tnic) AS n_acq_tnic,
                   string_agg(acq_name, '; ' ORDER BY acq_gvkey NULLS LAST, acq_name) AS acq_names,
                   first(acq_gvkey ORDER BY acq_tgt_score DESC NULLS LAST, acq_gvkey)
                       FILTER (WHERE acq_gvkey IS NOT NULL) AS acq_gvkey,
                   max(acq_tgt_score) AS acq_tgt_score, coalesce(bool_or(acq_tgt_tnic3), FALSE) AS horizontal_tnic3,
                   min(acq_rank_in_tgt) AS acq_rank_in_tgt, min(tgt_rank_in_acq) AS tgt_rank_in_acq
            FROM acq_final GROUP BY 1),
        m AS (
            SELECT event_id, acq_gvkey, any_value(acq_sic) AS acq_sic, any_value(acq_sale) AS acq_sale
            FROM acq_final WHERE acq_gvkey IS NOT NULL GROUP BY 1, 2)
        SELECT e.event_id, e.etype, e.source, e.valid, e.tgt_gvkey, e.tgt_name, e.tgt_conm, e.ann_date, e.ev_date,
               e.close_date, e.cancel_date, e.rank_year, e.rank_lag,
               e.near_dup, e.post_exit, e.tgt_acq_after, e.tgt_n_deals,
               e.status, e.pct_acquired, e.deal_value, e.currency, e.attitude, e.approach, e.acct_method,
               coalesce(s.n_buyers, 0) AS n_buyers, coalesce(s.n_acq_gvkey, 0) AS n_acq_gvkey,
               coalesce(s.n_acq_tnic, 0) AS n_acq_tnic,
               CASE WHEN e.etype NOT LIKE 'ma%' THEN NULL
                    WHEN coalesce(s.n_oper, 0) > 0 AND coalesce(s.n_fin, 0) = 0 THEN 'strategic'
                    WHEN coalesce(s.n_oper, 0) = 0 AND coalesce(s.n_fin, 0) > 0 THEN 'financial'
                    WHEN coalesce(s.n_oper, 0) > 0 AND coalesce(s.n_fin, 0) > 0 THEN 'mixed'
                    ELSE 'unknown' END AS buyer_class,
               s.acq_names, s.acq_gvkey, s.acq_tgt_score,
               CASE WHEN e.etype LIKE 'ma%' THEN coalesce(s.horizontal_tnic3, FALSE) END AS horizontal_tnic3,
               s.acq_rank_in_tgt, s.tgt_rank_in_acq, e.tgt_sic, m.acq_sic,
               (e.tgt_sic // 100 = m.acq_sic // 100) AS same_sic2, (e.tgt_sic // 10 = m.acq_sic // 10) AS same_sic3,
               e.tgt_sale, e.tgt_at, m.acq_sale,
               e.tgt_first_tnic, e.tgt_last_tnic, e.tgt_exits_tnic, e.tgt_exits_tnic1, e.tgt_exit_confirmed,
               e.has_ciq_deal, e.ciq_event_id, e.tgt_reg_type, e.tgt_reg_date, e.tgt_dlrsn, e.tgt_dldte, e.tgt_crsp_delaction,
               e.tgt_crsp_delreason, e.tgt_crsp_delpayment, e.tgt_crsp_exit_dt,
               e.tgt_type_now, e.tgt_status_now, e.ciq_statusid, e.transactionid, e.tgt_companyid, e.headline
        FROM ev e LEFT JOIN s ON s.event_id = e.event_id
        LEFT JOIN m ON m.event_id = e.event_id AND m.acq_gvkey = s.acq_gvkey""")

    # ---- 暴露表（补上规模、日期和年份对齐）----
    # 财年对齐：事件日所在的财年，按 TNIC 的年份口径（财年结束日所在的日历年）
    con.sql("""CREATE OR REPLACE TABLE expo_final AS
        WITH x AS (
            SELECT x.*, e.etype, e.source, e.valid, e.post_exit, e.rank_lag, e.buyer_class, e.horizontal_tnic3,
                   e.same_sic3, e.deal_value, e.pct_acquired, e.tgt_exits_tnic1, e.tgt_exit_confirmed, e.tgt_sale,
                   least(e.ann_date, e.ev_date) AS ann_date, e.ev_date,
                   coalesce(ff.fyr, fm.fyr, 12) AS focal_fyr, fs.sale AS focal_sale, sa.sale AS acq_sale
            FROM expo x JOIN ev_final e USING (event_id)
            LEFT JOIN fy fs ON fs.gvkey = x.gvkey AND fs.y = x.rank_year
            LEFT JOIN fy sa ON sa.gvkey = x.acq_gvkey_best AND sa.y = x.rank_year
            LEFT JOIN fy ff ON ff.gvkey = x.gvkey AND ff.y = year(e.ev_date)
            LEFT JOIN fyr_mode fm ON fm.gvkey = x.gvkey)
        SELECT event_id, etype, source, valid, gvkey, tgt_gvkey, rank_year, rank_lag,
               tgt_rank, tgt_score, tgt_tnic3, focal_rank_in_tgt,
               acq_gvkey_best, acq_rank, acq_score, acq_rank_t, acq_tnic3, focal_is_acq,
               buyer_class, horizontal_tnic3, same_sic3, post_exit, deal_value, pct_acquired, tgt_exits_tnic1,
               tgt_exit_confirmed, focal_sale, tgt_sale, acq_sale, focal_fyr, ann_date, ev_date,
               year(ann_date) AS yr_ann_cal, year(ann_date) + (month(ann_date) > focal_fyr)::INTEGER AS yr_ann_fis,
               year(ev_date) AS yr_ev_cal, year(ev_date) + (month(ev_date) > focal_fyr)::INTEGER AS yr_ev_fis
        FROM x""")

    save(con, "SELECT * FROM ev_final ORDER BY etype, ev_date, event_id", out / "rival_events.parquet")
    save(con, "SELECT * FROM acq_final ORDER BY event_id, acq_companyid", out / "rival_acquirers.parquet")
    save(con, "SELECT * FROM expo_final ORDER BY gvkey, ev_date, event_id", out / "rival_exposures.parquet")
    register(out, "rival_events", out / "rival_events.parquet", "event_id",
             "事件表：并购（完成/取消/待定）、破产申请、Compustat/CRSP 退市；目标公司、日期、买方汇总、横向标记")
    register(out, "rival_acquirers", out / "rival_acquirers.parquet", "event_id, acq_companyid",
             "并购事件的买方：类型、gvkey、与目标公司的 TNIC 相似度和相互排名")
    register(out, "rival_exposures", out / "rival_exposures.parquet", "gvkey, event_id",
             "暴露长表：focal 公司 × 事件；目标公司和收购方在 focal 对手中的排名、相似度、规模、事件年份")

    print(f"[exposures] 完成，用时 {time.time() - t0:.0f} 秒")
    show(con, """SELECT etype, count(*) AS rows_, count(DISTINCT event_id) AS events, count(DISTINCT gvkey) AS focal_firms,
                        count(*) FILTER (WHERE tgt_rank <= 10) AS top10, count(*) FILTER (WHERE tgt_tnic3) AS in_tnic3,
                        count(*) FILTER (WHERE focal_is_acq) AS focal_is_acq
                 FROM expo_final GROUP BY 1 ORDER BY 1""", "暴露表")
    show(con, """SELECT buyer_class, count(*) AS events, count(*) FILTER (WHERE n_acq_gvkey > 0) AS acq_gvkey,
                        count(*) FILTER (WHERE n_acq_tnic > 0) AS acq_in_tnic,
                        count(*) FILTER (WHERE horizontal_tnic3) AS horizontal_tnic3,
                        count(*) FILTER (WHERE same_sic3) AS same_sic3
                 FROM ev_final WHERE etype = 'ma' AND valid GROUP BY 1 ORDER BY 2 DESC""", "已完成的有效并购：买方类型与横向标记")


# ---------------------------------------------------------------------------
# 阶段 4：公司-年份面板 和 强度指标长表
# ---------------------------------------------------------------------------
def combos():
    """所有 口径 × 范围 的组合（收购方也须在范围内的口径没有 Top-1）。"""
    return [(f, sc) for f, (_, acq, _) in FAMILIES.items() for sc, k, _ in SCOPES
            if not (acq == ACQ_SCOPE and k == 1)]


def stage_panel(con, out: Path):
    t0 = time.time()
    base_tables(con)
    stage = (out / "_stage").as_posix()
    con.sql(f"CREATE OR REPLACE TABLE expo AS SELECT * FROM read_parquet('{(out / 'rival_exposures.parquet').as_posix()}')")
    con.sql(f"CREATE OR REPLACE TABLE market AS SELECT * FROM read_parquet('{(out / 'rival_market.parquet').as_posix()}')")
    con.sql(f"CREATE OR REPLACE TABLE own_ev AS SELECT * FROM read_parquet('{stage}/own_events.parquet')")
    con.sql("CREATE OR REPLACE TABLE scopes (scope VARCHAR, k INTEGER, t BOOLEAN)")
    con.sql("INSERT INTO scopes VALUES " + ", ".join(f"('{n}', {k}, {str(t).upper()})" for n, k, t in SCOPES))
    # 每个范围对应的"市场"：范围内对手的相似度之和、销售额之和
    con.sql("CREATE OR REPLACE TABLE market_long AS " + " UNION ALL ".join(
        f"""SELECT gvkey, "year" AS yr, '{n}' AS scope, sim_{n} AS sim, sale_{n} AS sale FROM market"""
        for n, _, _ in SCOPES))

    # ---- 面板的基础部分：TNIC 公司-年份 + fluidity + HHI + Compustat ----
    con.sql("""CREATE OR REPLACE TABLE funda1 AS
        SELECT * EXCLUDE (rn) FROM (
            SELECT *, row_number() OVER (PARTITION BY gvkey, year(datadate) ORDER BY datadate DESC) AS rn
            FROM comp_funda) WHERE rn = 1""")
    con.sql("""CREATE OR REPLACE TABLE base AS
        WITH b AS (
            SELECT t.gvkey, t."year", h.conm, f.prodmktfluid, t.tnic3hhi, t.tnic3tsimm,
                   coalesce(m.n_tnic3, 0) AS n_tnic3, m.sim_tnic3, m.sale_tnic3,
                   coalesce(try_cast(c.sich AS INTEGER), h.sic_hdr) AS sic,
                   c.datadate::DATE AS datadate, c.fyear, try_cast(c.fyr AS INTEGER) AS fyr,
                   c."at", c.sale, c.ceq, c.seq, c.che, c.lt, c.re, c.ib, c.xrd, c.xint, c.txditc, c.txdi,
                   c.pstk, c.pstkl, c.pstkrv, c.prstkc, c.csho, c.prcc_f, c.dvpsx_f, c.curcd, c.exchg, c.cik
            FROM tnic3_hhi t
            LEFT JOIN fluidity f ON f.gvkey = t.gvkey AND f."year" = t."year"
            LEFT JOIN market m ON m.gvkey = t.gvkey AND m."year" = t."year"
            LEFT JOIN funda1 c ON c.gvkey = t.gvkey AND year(c.datadate) = t."year"
            LEFT JOIN comp_hdr h ON h.gvkey = t.gvkey)
        SELECT gvkey, "year", conm, prodmktfluid, tnic3hhi, tnic3tsimm, n_tnic3, sim_tnic3, sale_tnic3,
               sic, sic // 10 AS sic3, sic // 100 AS sic2, (sic BETWEEN 2000 AND 3999) AS manuf,
               * EXCLUDE (gvkey, "year", conm, prodmktfluid, tnic3hhi, tnic3tsimm, n_tnic3, sim_tnic3, sale_tnic3, sic)
        FROM b""")

    cmb = combos()
    for timing, align in VARIANTS:
        tv = time.time()
        tag = f"{timing}_{align}"
        con.sql(f"CREATE OR REPLACE TEMP TABLE x AS SELECT *, yr_{timing}_{align} AS yr FROM expo")
        # ---- 强度指标长表：focal × 年 × 口径 × 范围 ----
        con.sql("DROP TABLE IF EXISTS meas")
        acq_in = "(CASE WHEN s.t THEN x.acq_rank_t <= s.k ELSE x.acq_rank <= s.k END)"
        mkt = "nullif(x.focal_sale + coalesce(m.sale, 0), 0)"
        for i, (fam, (pred, acq, cov)) in enumerate(FAMILIES.items()):
            acq_cond = acq_in if acq == ACQ_SCOPE else acq     # 对买方的要求（None 表示不要求）
            q = f"""
                SELECT x.gvkey, x.yr AS "year", '{fam}' AS family, s.scope,
                       count(*) AS n, count(DISTINCT x.tgt_gvkey) AS n_tgt, min(x.tgt_rank) AS min_rank,
                       sum(x.tgt_score) AS sim, sum(x.tgt_score / m.sim) AS sim_sh,
                       sum(x.tgt_sale / {mkt}) AS sale_sh,
                       sum(CASE WHEN {acq_in} THEN 2 * (x.tgt_sale / {mkt}) * (x.acq_sale / {mkt}) END) AS dhhi,
                       max(x.tgt_sale / nullif(x.focal_sale, 0)) AS relsize_max, sum(x.deal_value) AS deal_value
                FROM x JOIN scopes s ON x.tgt_rank <= s.k AND (NOT s.t OR x.tgt_tnic3)
                LEFT JOIN market_long m ON m.gvkey = x.gvkey AND m.yr = x.rank_year AND m.scope = s.scope
                WHERE {pred} {'AND ' + acq_cond if acq_cond else ''} AND x.yr >= {cov}
                GROUP BY 1, 2, 4"""
            con.sql(("CREATE TABLE meas AS " if i == 0 else "INSERT INTO meas ") + q)
        save(con, 'SELECT * FROM meas ORDER BY family, scope, gvkey, "year"', out / f"rival_measures_{tag}.parquet")

        # ---- 宽表：事件数 和 首次事件年份 ----
        con.sql("CREATE OR REPLACE TEMP TABLE cnt AS SELECT gvkey, \"year\", " + ", ".join(
            f"max(n) FILTER (WHERE family = '{f}' AND scope = '{sc}') AS {f}_{sc}" for f, sc in cmb)
            + " FROM meas GROUP BY 1, 2")
        con.sql("CREATE OR REPLACE TEMP TABLE gg AS SELECT gvkey, " + ", ".join(
            f"min(\"year\") FILTER (WHERE family = '{f}' AND scope = '{sc}') AS {f}_{sc}_g" for f, sc in cmb)
            + " FROM meas GROUP BY 1")
        # ---- 公司自己的并购活动，按同样的口径对齐年份 ----
        own_date = "o.ev_date" if timing == "ev" else "o.ann_date"
        own_yr = f"year({own_date})" if align == "cal" else \
            f"year({own_date}) + (month({own_date}) > coalesce(ff.fyr, fm.fyr, 12))::INTEGER"
        con.sql(f"""CREATE OR REPLACE TEMP TABLE own AS
            SELECT o.gvkey, {own_yr} AS yr,
                   count(*) FILTER (WHERE o.role = 'acq') AS own_acq_n,
                   sum(o.deal_value) FILTER (WHERE o.role = 'acq') AS own_acq_val,
                   count(*) FILTER (WHERE o.role = 'div') AS own_div_n,
                   count(*) FILTER (WHERE o.role = 'tgt') AS own_tgt_n
            FROM own_ev o LEFT JOIN fy ff ON ff.gvkey = o.gvkey AND ff.y = year({own_date})
            LEFT JOIN fyr_mode fm ON fm.gvkey = o.gvkey GROUP BY 1, 2""")
        # 数据未覆盖的年份记为缺失（Capital IQ 从 2002 年开始），覆盖期内没有事件记 0
        cnt_cols = ", ".join(
            f"CASE WHEN b.\"year\" >= {FAMILIES[f][2]} THEN coalesce(c.{f}_{sc}, 0)::SMALLINT END AS {f}_{sc}"
            for f, sc in cmb)
        g_cols = ", ".join(f"g.{f}_{sc}_g::SMALLINT AS {f}_{sc}_g" for f, sc in cmb)
        con.sql(f"""CREATE OR REPLACE TABLE panel AS
            SELECT b.*,
                   CASE WHEN b."year" >= 2002 THEN coalesce(o.own_acq_n, 0)::SMALLINT END AS own_acq_n,
                   CASE WHEN b."year" >= 2002 THEN coalesce(o.own_acq_val, 0) END AS own_acq_val,
                   CASE WHEN b."year" >= 2002 THEN coalesce(o.own_div_n, 0)::SMALLINT END AS own_div_n,
                   CASE WHEN b."year" >= 2002 THEN coalesce(o.own_tgt_n, 0)::SMALLINT END AS own_tgt_n,
                   {cnt_cols}, {g_cols}
            FROM base b LEFT JOIN cnt c ON c.gvkey = b.gvkey AND c."year" = b."year"
            LEFT JOIN gg g ON g.gvkey = b.gvkey
            LEFT JOIN own o ON o.gvkey = b.gvkey AND o.yr = b."year\"""")
        save(con, 'SELECT * FROM panel ORDER BY gvkey, "year"', out / f"rival_panel_{tag}.parquet")
        timing_cn = "完成/生效日" if timing == "ev" else "公告日"
        align_cn = "财年" if align == "fis" else "日历年"
        register(out, f"rival_panel_{tag}", out / f"rival_panel_{tag}.parquet", "gvkey, year",
                 f"公司-年份面板（事件年份按{timing_cn}、{align_cn}对齐）：各口径×范围的事件数与首次事件年份")
        register(out, f"rival_measures_{tag}", out / f"rival_measures_{tag}.parquet", "gvkey, year, family, scope",
                 f"强度指标长表（{timing_cn}、{align_cn}）：事件数、相似度份额、销售份额、模拟 ΔHHI 等")
        print(f"  {tag}: 面板 {n_rows(con, 'panel'):,} 行 × {len(con.sql('DESCRIBE panel').fetchall())} 列; "
              f"强度指标 {n_rows(con, 'meas'):,} 行; {time.time() - tv:.0f} 秒", flush=True)
    print(f"[panel] 完成，用时 {time.time() - t0:.0f} 秒")


# ---------------------------------------------------------------------------
# 阶段 5：导出 Stata 和汇总统计
# ---------------------------------------------------------------------------
FAMILY_LABELS = {
    "ma_any": "rival acquired (completed control deal), any buyer",
    "ma_strat": "rival acquired by an operating company",
    "ma_fin": "rival acquired by a financial buyer",
    "ma_sic": "rival acquired by a buyer in the same SIC3",
    "ma_hor": "rival acquired by its TNIC-3 peer",
    "ma_rivt": "rival acquired by a TNIC-3 peer of focal",
    "ma_riv50": "rival acquired by a top-50 rival of focal",
    "ma_riv": "rival acquired by another rival of focal",
    "mc_any": "placebo: cancelled control bid for rival",
    "mc_rivt": "placebo: cancelled bid by TNIC-3 peer of focal",
    "mc_riv50": "placebo: cancelled bid by top-50 rival",
    "mc_riv": "placebo: cancelled bid by another rival",
    "bk": "rival bankruptcy filing (Capital IQ)",
    "mx": "rival delisted via M&A (CRSP/Compustat)",
    "dx": "rival distress delisting (CRSP/Compustat)",
}
BASE_LABELS = {
    "gvkey": "Compustat gvkey (focal firm)", "year": "TNIC year = calendar year of fiscal year end",
    "conm": "company name (Compustat)", "prodmktfluid": "product market fluidity (Hoberg-Phillips-Prabhala)",
    "tnic3hhi": "TNIC-3 HHI", "tnic3tsimm": "TNIC-3 total similarity", "n_tnic3": "number of TNIC-3 peers",
    "sim_tnic3": "sum of raw similarity scores over TNIC-3 peers", "sale_tnic3": "sum of sales of TNIC-3 peers",
    "sic": "SIC code (historical if available, else header)", "sic3": "3-digit SIC", "sic2": "2-digit SIC",
    "manuf": "manufacturing (SIC 2000-3999)",
    "own_acq_n": "# completed control acquisitions by focal (any target)",
    "own_acq_val": "total value of focal's completed control acquisitions ($m)",
    "own_div_n": "# completed divestitures of units by focal", "own_tgt_n": "# control bids for focal announced",
}
STACK_DEFAULTS = [("ma_riv", "k10"), ("ma_riv", "k10t"), ("ma_riv", "k20"), ("ma_riv", "k20t"),
                  ("ma_riv50", "k10t"), ("ma_rivt", "k10t"), ("ma_hor", "k5t"), ("ma_sic", "k5t"),
                  ("ma_any", "k1"), ("ma_fin", "k10t"), ("mc_any", "k10t"), ("bk", "k10t"), ("dx", "k10t")]


def scope_label(sc: str) -> str:
    if sc == "tnic3":
        return "all TNIC-3 peers"
    return f"top-{sc[1:-1]} & TNIC-3 peers" if sc.endswith("t") else f"top-{sc[1:]} rivals"


def panel_labels() -> dict:
    labels = dict(BASE_LABELS)
    for f, sc in combos():
        labels[f"{f}_{sc}"] = f"# {FAMILY_LABELS[f]}; {scope_label(sc)}"
        labels[f"{f}_{sc}_g"] = f"first year: {FAMILY_LABELS[f]}; {scope_label(sc)}"
    return labels


def stage_export(con, out: Path):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from rival_tools import stacked, to_dta
    t0 = time.time()
    st = out.parent / "rival_stata"
    st.mkdir(exist_ok=True)

    def rd(name: str, where: str = "") -> pd.DataFrame:
        return con.sql(f"SELECT * FROM read_parquet('{(out / (name + '.parquet')).as_posix()}') {where}").df()

    def dta(df: pd.DataFrame, name: str, **kw):
        to_dta(df, st / f"{name}.dta", **kw)
        print(f"  {name}.dta: {len(df):,} 行 × {df.shape[1]} 列, "
              f"{(st / (name + '.dta')).stat().st_size / 1e6:,.0f} MB", flush=True)

    # ---- 汇总统计 ----
    ev_by_year = con.sql(f"""
        SELECT year(ev_date) AS "year",
               count(*) FILTER (WHERE etype = 'ma' AND valid) AS ma,
               count(*) FILTER (WHERE etype = 'ma' AND valid AND buyer_class IN ('strategic', 'mixed')) AS ma_strategic,
               count(*) FILTER (WHERE etype = 'ma' AND valid AND n_acq_tnic > 0) AS ma_acq_in_tnic,
               count(*) FILTER (WHERE etype = 'ma' AND valid AND same_sic3) AS ma_same_sic3,
               count(*) FILTER (WHERE etype = 'ma' AND valid AND horizontal_tnic3) AS ma_horizontal_tnic3,
               count(*) FILTER (WHERE etype = 'ma_cancelled' AND valid) AS ma_cancelled,
               count(*) FILTER (WHERE etype = 'bankruptcy' AND valid) AS bankruptcy,
               count(*) FILTER (WHERE etype = 'reg_ma') AS reg_ma,
               count(*) FILTER (WHERE etype = 'reg_distress') AS reg_distress
        FROM read_parquet('{(out / 'rival_events.parquet').as_posix()}') GROUP BY 1 ORDER BY 1""").df()
    ev_by_year.to_csv(out / "rival_summary_events_by_year.csv", index=False)

    con.sql(f"""CREATE OR REPLACE TABLE p AS SELECT * FROM read_parquet('{(out / 'rival_panel_ev_fis.parquet').as_posix()}')""")
    con.sql(f"""CREATE OR REPLACE TABLE clean AS
        WITH e AS (
            SELECT family, scope, gvkey, "year", lag("year") OVER w AS prev_y, lead("year") OVER w AS next_y
            FROM read_parquet('{(out / 'rival_measures_ev_fis.parquet').as_posix()}')
            WINDOW w AS (PARTITION BY family, scope, gvkey ORDER BY "year"))
        SELECT e.family, e.scope,
               count(*) FILTER (WHERE (prev_y IS NULL OR e."year" - prev_y > 3) AND (next_y IS NULL OR next_y - e."year" > 3)) AS clean_events
        FROM e JOIN p ON p.gvkey = e.gvkey AND p."year" = e."year" WHERE e."year" <= 2023 GROUP BY 1, 2""")
    rows = []
    for f, sc in combos():
        c, cov = f"{f}_{sc}", FAMILIES[f][2]
        r = con.sql(f"""SELECT count(*), sum(({c} > 0)::INT), count(DISTINCT gvkey) FILTER (WHERE {c} > 0),
                               count(DISTINCT gvkey) FILTER (WHERE {c} > 0 AND manuf), sum(({c} > 1)::INT)
                        FROM p WHERE "year" >= {cov}""").fetchall()[0]
        rows.append({"family": f, "scope": sc, "from_year": cov, "firm_years": r[0], "treated_firm_years": r[1],
                     "share_treated": round(r[1] / r[0], 4), "ever_treated_firms": r[2],
                     "ever_treated_manuf_firms": r[3], "firm_years_2plus_events": r[4]})
    summ = pd.DataFrame(rows).merge(con.sql("SELECT * FROM clean").df(), on=["family", "scope"], how="left")
    summ["clean_events"] = summ["clean_events"].fillna(0).astype(int)
    summ.to_csv(out / "rival_summary_treatment.csv", index=False)
    print("  汇总统计: rival_summary_events_by_year.csv, rival_summary_treatment.csv")

    # ---- Stata ----
    labels = panel_labels()
    for timing, align in VARIANTS:
        dta(rd(f"rival_panel_{timing}_{align}"), f"rival_panel_{timing}_{align}", labels=labels)
    dta(rd("rival_events"), "rival_events")
    dta(rd("rival_acquirers"), "rival_acquirers")
    dta(rd("rival_exposures", "WHERE etype LIKE 'ma%'"), "rival_exposures_ma")
    dta(rd("rival_exposures", "WHERE etype = 'bankruptcy'"), "rival_exposures_bk")
    dta(rd("rival_exposures", "WHERE etype LIKE 'reg%'"), "rival_exposures_reg")
    dta(rd("rival_measures_ev_fis"), "rival_measures_ev_fis", float32=True)
    for f, sc in STACK_DEFAULTS:
        dta(stacked(f, sc, window=3, data=str(out)), f"stacked_{f}_{sc}_w3")
    print(f"[export] 完成，用时 {time.time() - t0:.0f} 秒；Stata 文件在 {st}/")


# ---------------------------------------------------------------------------
STAGES = {"events": stage_events, "neighbors": stage_neighbors, "exposures": stage_exposures,
          "panel": stage_panel, "export": stage_export}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default="data_parquet", help="data_parquet 目录")
    ap.add_argument("--stage", nargs="*", choices=list(STAGES), help="只运行这些阶段（默认全部）")
    args = ap.parse_args()
    out = Path(args.data)
    con = connect(out)
    for name in (args.stage or list(STAGES)):
        print(f"\n===== {name} =====", flush=True)
        STAGES[name](con, out)


if __name__ == "__main__":
    main()

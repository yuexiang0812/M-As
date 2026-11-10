#!/usr/bin/env python3
"""构建"竞争对手被并购 / 破产退出"事件数据集。

思路：对每家 focal 公司（gvkey）和每一年，用 Hoberg-Phillips 的 TNIC 相似度找出它的
产品市场竞争对手；如果某个对手被收购、申请破产或退市，focal 公司就受到一次竞争冲击。
先建"focal 公司 × 事件"的底层长表（exposures），任何 Top-K、任何口径都是对它的筛选和汇总。

用法（在存放 data_parquet/ 的目录下运行）:
    python build_rival_events.py                # 依次运行全部阶段
    python build_rival_events.py --stage events # 只运行某个阶段
阶段:
    events     事件表：并购（完成 / 取消 / 待定）、破产申请、退市（Compustat + CRSP）
    neighbors  每个公司-年份的 Top-100 对手和全部 TNIC-3 同行（含排名、相似度）
    exposures  focal 公司 × 事件的暴露长表
    panel      公司-年份面板（各口径 × 各范围的事件数、首次事件年份）和强度指标长表
    export     导出 Stata (.dta) 和汇总统计

输入（均在 data_parquet/ 下，由 build_parquet.py 生成）:
    ciq_transactions, ciq_gvkey, tnic_all/, tnic3, tnic3_hhi, fluidity,
    comp_funda, ccm_link, ccm_link_all, crsp_stocknames
输出（写入 data_parquet/，并登记到 catalog.csv）:
    rival_events, rival_acquirers, tnic_neighbors/, rival_market,
    rival_exposures, rival_panel_<timing>_<align>, rival_measures_<timing>_<align>
    其中 timing = ev（完成/生效日）或 ann（公告日），align = fis（财年）或 cal（日历年）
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
    con.sql("""CREATE OR REPLACE TABLE fyr_mode AS
        SELECT gvkey, mode(fyr) AS fyr FROM fy WHERE fyr IS NOT NULL GROUP BY 1""")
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
    # 退市记录事件是否能在 Capital IQ 中找到对应的已完成交易
    con.sql(f"""CREATE OR REPLACE TABLE ev2 AS
        SELECT e.*, CASE WHEN e.etype = 'reg_ma' THEN EXISTS (
                        SELECT 1 FROM ev_base m WHERE m.etype = 'ma' AND m.tgt_gvkey = e.tgt_gvkey
                          AND abs(date_diff('day', m.ev_date, e.ev_date)) <= {EXIT_CONFIRM_DAYS}) END AS has_ciq_deal
        FROM ev1 e""")

    # ---- 6. 收购方（每个事件 × 买方一行）----
    con.sql("""CREATE OR REPLACE TABLE buyers0 AS
        SELECT transactionid, relcompanyid AS acq_companyid, any_value(relcompanyname) AS acq_name,
               any_value(relcompanytype) AS acq_type_now, max(leadinvestorflag) AS lead_flag
        FROM ciq_transactions
        WHERE transactiontype = 'Merger/Acquisition' AND compreltotrans = 'Investor / Buyer' AND relcompanyid IS NOT NULL
        GROUP BY 1, 2""")
    # 完全重复的交易记录（同一目标、同一完成日）的买方并到主记录上
    con.sql("""CREATE OR REPLACE TABLE ev_tx AS
        SELECT e.event_id, e.tgt_gvkey, e.rank_year, coalesce(d.transactionid, e.transactionid) AS transactionid
        FROM ev_base e LEFT JOIN ma_dups d ON d.primary_tx = e.transactionid AND e.etype = 'ma'
        WHERE e.etype LIKE 'ma%'""")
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

    stage = out / "_stage"
    save(con, "ev2", stage / "events_base.parquet")
    save(con, "acq_base", stage / "acquirers_base.parquet")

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
STAGES = {"events": stage_events}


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

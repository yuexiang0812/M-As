#!/usr/bin/env python3
"""竞争对手事件数据的二次加工：取出某个口径的处理变量、自定义口径、生成 stacked DID 样本、导出 Stata。

依赖 build_rival_events.py 生成的 data_parquet/rival_*.parquet。在项目根目录下运行。

Python 用法:
    from rival_tools import treatment, custom_treatment, stacked, to_dta

    # 1) 现成口径：严格口径、Top-10（收购方和目标都在 focal 的前 10 名对手里）
    t = treatment("ma_riv", "k10")                 # gvkey, year, n, sim_sh, sale_sh, dhhi, ...

    # 2) 自定义口径：对暴露长表 rival_exposures 的任意筛选条件（SQL 语法）
    c = custom_treatment("etype = 'ma' AND valid AND NOT focal_is_acq "
                         "AND tgt_rank <= 10 AND acq_rank <= 20 AND tgt_sale >= 0.1 * focal_sale")

    # 3) stacked DID 样本（前后各 3 年；处理组是窗口内只有这一次事件的公司，对照组是窗口内没有事件的公司）
    s = stacked("ma_riv", "k10", window=3)
    s2 = stacked(treat=c, window=3, cov_start=2002)   # 用自定义口径
    to_dta(s, "stacked_ma_riv_k10.dta")

命令行:
    python code/python/rival_tools.py stack --family ma_riv --scope k10 --window 3 --out stacked_ma_riv_k10.dta
    python code/python/rival_tools.py custom --where "etype = 'ma' AND valid AND tgt_rank <= 10" --out my_treatment.dta
    python code/python/rival_tools.py list          # 列出所有口径和范围

口径 (family) 和范围 (scope) 的含义见 docs/rival_events.md。
事件年份的对齐方式：timing = ev（完成/生效日，默认）或 ann（公告日）；align = fis（财年，默认）或 cal（日历年）。
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_rival_events import FAMILIES, SCOPES  # noqa: E402  (导入时会自动安装依赖)

import duckdb  # noqa: E402
import pandas as pd  # noqa: E402

COVARS = ["conm", "prodmktfluid", "tnic3hhi", "tnic3tsimm", "n_tnic3", "sic", "sic3", "sic2", "manuf", "at", "sale"]
MEASURES = ["n", "n_tgt", "min_rank", "sim", "sim_sh", "sale_sh", "dhhi", "relsize_max", "deal_value"]


def _q(sql: str) -> pd.DataFrame:
    con = duckdb.connect()
    con.sql("SET enable_progress_bar=false")
    return con.sql(sql).df()


def panel_keys(data="data_parquet", timing="ev", align="fis", cols=COVARS) -> pd.DataFrame:
    """面板的全部公司-年份（gvkey, year）以及指定的协变量。"""
    p = (Path(data) / f"rival_panel_{timing}_{align}.parquet").as_posix()
    cols_sql = ", ".join(f'"{c}"' for c in ["gvkey", "year", *cols])
    return _q(f"""SELECT {cols_sql} FROM read_parquet('{p}') ORDER BY gvkey, "year\"""")


def _fill(t: pd.DataFrame, keys: pd.DataFrame, cov_start: int) -> pd.DataFrame:
    """按面板补齐：数据覆盖期内没有事件记 0，覆盖期之前记缺失。"""
    out = keys.merge(t, on=["gvkey", "year"], how="left")
    covered = out["year"] >= cov_start
    for c in ("n", "n_tgt", "sim", "sim_sh", "sale_sh", "dhhi", "deal_value"):
        if c in out:
            out[c] = out[c].astype("float64")
            out.loc[covered, c] = out.loc[covered, c].fillna(0)
            out.loc[~covered, c] = float("nan")
    return out


def treatment(family: str, scope: str, timing="ev", align="fis", data="data_parquet", fill=True) -> pd.DataFrame:
    """取出某个 口径 × 范围 的处理变量和强度指标（公司-年份层面）。

    n = 事件数（n > 0 即受处理），sim_sh = 被移除的相似度占比，sale_sh = 被移除的销售份额，
    dhhi = 模拟的 HHI 变化，min_rank = 被收购对手中最靠前的排名。
    fill=True 时返回完整面板（没有事件的公司-年份记 0）；fill=False 只返回有事件的行（含 2023 年之后）。
    """
    if family not in FAMILIES:
        raise ValueError(f"未知口径 {family}，可选: {', '.join(FAMILIES)}")
    if scope not in [s[0] for s in SCOPES]:
        raise ValueError(f"未知范围 {scope}，可选: {', '.join(s[0] for s in SCOPES)}")
    m = (Path(data) / f"rival_measures_{timing}_{align}.parquet").as_posix()
    t = _q(f"""SELECT gvkey, "year", {', '.join(MEASURES)} FROM read_parquet('{m}')
               WHERE family = '{family}' AND scope = '{scope}' ORDER BY gvkey, "year\"""")
    return _fill(t, panel_keys(data, timing, align, cols=[]), FAMILIES[family][2]) if fill else t


def custom_treatment(where: str, timing="ev", align="fis", data="data_parquet", fill=True,
                     cov_start=2002) -> pd.DataFrame:
    """用任意筛选条件（SQL）从暴露长表生成处理变量。

    常用列: etype ('ma', 'ma_cancelled', 'bankruptcy', 'reg_ma', 'reg_distress'), valid, focal_is_acq,
    tgt_rank, tgt_score, tgt_tnic3, acq_rank, acq_rank_t, acq_tnic3, buyer_class, horizontal_tnic3, same_sic3,
    post_exit, rank_lag, deal_value, pct_acquired, tgt_sale, focal_sale, acq_sale, tgt_exit_confirmed。
    """
    x = (Path(data) / "rival_exposures.parquet").as_posix()
    t = _q(f"""SELECT gvkey, yr_{timing}_{align} AS "year", count(*) AS n, count(DISTINCT tgt_gvkey) AS n_tgt,
                      min(tgt_rank) AS min_rank, sum(tgt_score) AS sim, sum(deal_value) AS deal_value
               FROM read_parquet('{x}') WHERE {where} GROUP BY 1, 2 ORDER BY 1, 2""")
    return _fill(t, panel_keys(data, timing, align, cols=[]), cov_start) if fill else t


def stacked(family: str = None, scope: str = None, treat: pd.DataFrame = None, window=3, clean=True,
            first_only=False, never_controls=False, balanced=True, cov_start=None,
            timing="ev", align="fis", data="data_parquet", covars=COVARS) -> pd.DataFrame:
    """生成 stacked DID 样本：每个事件年份 (cohort) 一个子样本，窗口为事件前后各 window 年。

    处理组: 当年有事件的公司。clean=True 时要求窗口内没有别的事件年份；first_only=True 时只用每家公司的首次事件。
    对照组: 窗口 [cohort - window, cohort + window] 内没有任何事件的公司；
            never_controls=True 时只用从未有过事件的公司。
    balanced=True 时只保留整个窗口都在数据覆盖期内的 cohort（Capital IQ 口径: 2002 + window ~ 2023 - window）。
    返回列: cohort, gvkey, year, rel_time, treated, post, n_event（处理组在事件年的事件数）, n_obs（窗口内的观测年数）
            以及协变量。回归时用 cohort × 公司、cohort × 年份 固定效应。
    """
    if treat is None:
        ev = treatment(family, scope, timing, align, data, fill=False)
        cov_start = cov_start or FAMILIES[family][2]
    else:
        ev = treat
    cov_start = cov_start or 2002
    ev = ev.loc[ev["n"] > 0, ["gvkey", "year", "n"]].drop_duplicates(["gvkey", "year"])
    ev = ev.sort_values(["gvkey", "year"]).reset_index(drop=True)
    g = ev.groupby("gvkey")["year"]
    gap_prev, gap_next = ev["year"] - g.shift(1), g.shift(-1) - ev["year"]
    ev["clean"] = (gap_prev.isna() | (gap_prev > window)) & (gap_next.isna() | (gap_next > window))
    ev["first"] = ev["year"] == g.transform("min")
    sel = ev[(ev["clean"] | (not clean)) & (ev["first"] | (not first_only))]

    keys = panel_keys(data, timing, align, covars)
    y_max = int(keys["year"].max())
    lo, hi = (cov_start + window, y_max - window) if balanced else (cov_start + 1, y_max)
    ever = set(ev["gvkey"])
    parts = []
    for e in range(lo, hi + 1):
        tr = sel.loc[sel["year"] == e, ["gvkey", "n"]].rename(columns={"n": "n_event"})
        if tr.empty:
            continue
        hit = ever if never_controls else set(ev.loc[ev["year"].between(e - window, e + window), "gvkey"])
        win = keys[keys["year"].between(e - window, e + window)]
        sub = win[win["gvkey"].isin(set(tr["gvkey"])) | ~win["gvkey"].isin(hit)].merge(tr, on="gvkey", how="left")
        sub.insert(0, "cohort", e)
        sub["treated"] = sub["n_event"].notna().astype("int8")
        sub["rel_time"] = (sub["year"] - e).astype("int8")
        sub["post"] = (sub["year"] >= e).astype("int8")
        sub["n_obs"] = sub.groupby("gvkey")["year"].transform("size").astype("int8")
        parts.append(sub)
    if not parts:
        raise ValueError("没有符合条件的事件，无法生成 stacked 样本。")
    out = pd.concat(parts, ignore_index=True)
    front = ["cohort", "gvkey", "year", "rel_time", "treated", "post", "n_event", "n_obs"]
    return out[front + [c for c in out.columns if c not in front]]


def _stata_int(s: pd.Series) -> pd.Series:
    """整数列用能放下的最小类型（可含缺失，Stata 会存成 byte / int / long 的缺失值）。"""
    v = s.dropna()
    lo, hi = (int(v.min()), int(v.max())) if len(v) else (0, 0)
    for dtype, (a, b) in (("Int8", (-127, 100)), ("Int16", (-32767, 32740)), ("Int32", (-2147483647, 2147483620))):
        if a <= lo and hi <= b:
            return s.astype(dtype)
    return s.astype("float64")


def to_dta(df: pd.DataFrame, path, labels: dict = None, float32=False) -> None:
    """导出 Stata (.dta, 版本 118)。整数和布尔列用最紧凑的类型（缺失值保留），日期存为 %td，
    过长的字符串截断到 244 字符。"""
    df = df.copy()
    dates = {}
    for c in df.columns:
        s = df[c]
        if pd.api.types.is_datetime64_any_dtype(s):
            df[c] = s.astype("datetime64[ns]")
            dates[c] = "td"
        elif pd.api.types.is_bool_dtype(s):                       # bool 或可含缺失的 boolean
            df[c] = s.astype("Int8")
        elif s.dtype == object and s.notna().any() and s.dropna().map(type).eq(bool).all():
            df[c] = s.astype("boolean").astype("Int8")
        elif pd.api.types.is_integer_dtype(s):
            df[c] = _stata_int(s)
        elif pd.api.types.is_float_dtype(s):
            v = s.dropna()
            if len(v) and (v % 1 == 0).all() and v.abs().max() < 2 ** 31:   # 实际是整数（因含缺失被读成浮点）
                df[c] = _stata_int(s.astype("Int64"))
            elif float32:
                df[c] = s.astype("float32")
        else:
            df[c] = s.astype("object").where(s.notna(), "").astype(str).str.slice(0, 244)
    labels = {k: v[:80] for k, v in (labels or {}).items() if k in df.columns}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    df.to_stata(path, write_index=False, version=118, convert_dates=dates, variable_labels=labels)


def save(df: pd.DataFrame, path: str) -> None:
    p = Path(path)
    if p.suffix == ".dta":
        to_dta(df, p)
    elif p.suffix == ".parquet":
        df.to_parquet(p, index=False)
    else:
        df.to_csv(p, index=False)
    print(f"已保存 {p} ({len(df):,} 行 × {df.shape[1]} 列)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data", default="data_parquet")
    common.add_argument("--timing", default="ev", choices=["ev", "ann"], help="ev = 完成/生效日, ann = 公告日")
    common.add_argument("--align", default="fis", choices=["fis", "cal"], help="fis = 财年, cal = 日历年")
    common.add_argument("--out", required=True, help="输出文件 (.dta / .parquet / .csv)")

    p = sub.add_parser("treat", parents=[common], help="取出某个口径 × 范围的处理变量")
    p.add_argument("--family", required=True)
    p.add_argument("--scope", required=True)

    p = sub.add_parser("custom", parents=[common], help="用自定义筛选条件生成处理变量")
    p.add_argument("--where", required=True, help="对 rival_exposures 的 SQL 筛选条件")
    p.add_argument("--cov-start", type=int, default=2002, help="数据从哪年开始覆盖")

    p = sub.add_parser("stack", parents=[common], help="生成 stacked DID 样本")
    p.add_argument("--family")
    p.add_argument("--scope")
    p.add_argument("--where", help="自定义筛选条件（代替 --family/--scope）")
    p.add_argument("--window", type=int, default=3)
    p.add_argument("--cov-start", type=int)
    p.add_argument("--not-clean", action="store_true", help="处理组不要求窗口内只有一次事件")
    p.add_argument("--first-only", action="store_true", help="只用每家公司的首次事件")
    p.add_argument("--never-controls", action="store_true", help="对照组只用从未有过事件的公司")
    p.add_argument("--unbalanced", action="store_true", help="保留窗口不完整的 cohort")

    sub.add_parser("list", help="列出所有口径和范围")
    args = ap.parse_args()

    if args.cmd == "list":
        print("口径 (family):")
        for f, (pred, acq, cov) in FAMILIES.items():
            acq_txt = "" if acq is None else " AND 买方也在同一范围内" if acq == "scope" else f" AND {acq[2:]}"
            print(f"  {f:<9} 自 {cov} 年  {pred}{acq_txt}")
        print("范围 (scope): " + ", ".join(s[0] for s in SCOPES))
    elif args.cmd == "treat":
        save(treatment(args.family, args.scope, args.timing, args.align, args.data), args.out)
    elif args.cmd == "custom":
        save(custom_treatment(args.where, args.timing, args.align, args.data, cov_start=args.cov_start), args.out)
    elif args.cmd == "stack":
        treat = custom_treatment(args.where, args.timing, args.align, args.data, fill=False) if args.where else None
        save(stacked(args.family, args.scope, treat, window=args.window, clean=not args.not_clean,
                     first_only=args.first_only, never_controls=args.never_controls, balanced=not args.unbalanced,
                     cov_start=args.cov_start, timing=args.timing, align=args.align, data=args.data), args.out)


if __name__ == "__main__":
    main()

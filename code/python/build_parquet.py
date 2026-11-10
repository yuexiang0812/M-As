#!/usr/bin/env python3
"""把原始数据统一转换为 Parquet，便于后续与 Capital IQ 数据合并。

用法（在项目根目录下运行；原始数据放在 raw/ 里，见 raw/README.md）:
    python code/python/build_parquet.py                   # 转换全部
    python code/python/build_parquet.py --skip-ciq        # 只转换 raw/dropbox_dataset/
    python code/python/build_parquet.py --only tnic_all   # 只转换某几张表（可多个）

输入:
    raw/dropbox_dataset/              Dropbox 文件夹的内容（原样保留，不修改）
    raw/rb5xgkozvjtmwrft.dta.zip      Capital IQ 交易数据（不需要解压）
    raw/z3icmcdmzzsnaec9.dta.zip      Capital IQ 代码对照表（不需要解压）
输出:
    data_parquet/<表名>.parquet       每张表一个文件；大表为目录（按年份分文件）
    data_parquet/catalog.csv          表清单：表名、路径、行数、列数、主键、来源、说明

统一的数据约定:
    - 列名一律小写
    - gvkey / gvkey1 / gvkey2 -> 整数 (Int32)，Compustat 的 "001004" 与 Hoberg 的 1004 可直接合并
    - cik、permno、permco 以及 Capital IQ 的各类 *id 列 -> 整数 (Int64)
    - 日期列 -> datetime；CUSIP、SIC、NAICS、ticker 等代码保留为字符串（保留前导零）
    - 空字符串 -> 缺失值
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
import re  # noqa: E402
import time  # noqa: E402
import zipfile  # noqa: E402
from pathlib import Path  # noqa: E402

import pandas as pd  # noqa: E402
import pyarrow as pa  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

COMPRESSION = "zstd"
GVKEY_COLS = {"gvkey", "gvkey1", "gvkey2"}
INT64_COLS = {"cik", "permno", "permco", "lpermno", "lpermco", "issuernm_id"}
# 看起来像数字但必须保留为字符串的代码列
CODE_COLS = {
    "cusip", "cusip9", "hdrcusip", "hdrcusip9", "ncusip", "tic", "ticker", "sic", "sich", "naics",
    "siccd", "naics_cd", "liid", "exchg", "fyr", "fyrc", "gsector", "ggroup", "gind", "gsubind",
    "spcindcd", "spcseccd", "addzip", "ein", "phone", "fax", "dlrsn", "stko", "idbflag",
    "priusa", "prican", "prirow", "state", "county", "incorp", "loc", "fic", "curcd",
}


# ---------------------------------------------------------------------------
# 通用清洗
# ---------------------------------------------------------------------------
def standardize(df: pd.DataFrame, date_formats: dict | None = None) -> pd.DataFrame:
    """按统一约定转换列类型。df 中的文本列应以字符串读入（保留前导零）。"""
    df.columns = [c.strip().lower() for c in df.columns]
    date_formats = dict(date_formats or {})
    # CCM 链接表的 linkenddt 用 "E" 表示至今有效：转为缺失日期，另存标记列 linkenddt_flag
    for c in ("linkdt", "linkenddt"):
        if c in df.columns and c not in date_formats:
            s = df[c].astype("string").str.strip()
            if s.isin(["B", "E"]).any():
                df[c + "_flag"] = s.where(s.isin(["B", "E"]))
            date_formats[c] = "%Y-%m-%d"
    for c in df.columns:
        s = df[c]
        if pd.api.types.is_string_dtype(s) or s.dtype == object:
            s = s.astype("string").str.strip().replace("", pd.NA)
        if c in GVKEY_COLS:
            df[c] = pd.to_numeric(s, errors="coerce").astype("Int32")
        elif c in INT64_COLS:
            df[c] = pd.to_numeric(s, errors="coerce").astype("Int64")
        elif c in date_formats:
            df[c] = pd.to_datetime(s.astype("string"), format=date_formats[c], errors="coerce")
        elif c in CODE_COLS:
            df[c] = s.astype("string")
        elif pd.api.types.is_string_dtype(s):
            df[c] = _infer(c, s)
        else:
            df[c] = s
    return df


DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _infer(name: str, s: pd.Series) -> pd.Series:
    nonnull = s.dropna()
    if nonnull.empty:
        return s
    sample = nonnull.sample(min(len(nonnull), 5000), random_state=0)
    # 日期: YYYY-MM-DD
    if sample.str.match(DATE_RE).mean() > 0.95:
        return pd.to_datetime(s, format="%Y-%m-%d", errors="coerce")
    # 数值（带前导零的视为代码，保留字符串）
    num = pd.to_numeric(nonnull, errors="coerce")
    if num.notna().all():
        has_leading_zero = sample.str.match(r"^0\d").any()
        if not has_leading_zero:
            out = pd.to_numeric(s, errors="coerce")
            if (out.dropna() % 1 == 0).all() and out.abs().max() < 2**53:
                return out.astype("Int64")
            return out.astype("float64")
    return s.astype("string")


def write(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False, compression=COMPRESSION)


# ---------------------------------------------------------------------------
# 各数据集
# ---------------------------------------------------------------------------
def read_csv_str(path, **kw) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""], low_memory=False, **kw)


def build_simple(src: Path, out: Path, name: str, rel: str, sep: str, **std_kw) -> Path:
    df = standardize(read_csv_str(src / rel, sep=sep), **std_kw)
    p = out / f"{name}.parquet"
    write(df, p)
    return p


def build_wrds_dta(src: Path, out: Path) -> Path:
    df = pd.read_stata(src / "wrds/WRDS SEC Analytics Suite_Historical GVKEY-CIK Link Table.dta")
    p = out / "wrds_gvkey_cik_link.parquet"
    write(standardize(df), p)
    return p


def build_cik_gvkey(src: Path, out: Path) -> Path:
    df = pd.read_parquet(src / "cik_gvkey/cik_gvkey.pq")
    for c in ("link_start_date", "link_end_date"):
        # 取值为 YYYYMMDD 或 "B"/"E"（表示从最早/至今），另存原始标记
        df[c + "_flag"] = df[c].where(df[c].isin(["B", "E"]))
    df = standardize(df, date_formats={
        "sec_start_date": "%Y%m%d", "sec_end_date": "%Y%m%d",
        "link_start_date": "%Y%m%d", "link_end_date": "%Y%m%d",
    })
    p = out / "cik_gvkey.parquet"
    write(df, p)
    return p


def build_tnic_all(src: Path, out: Path) -> Path:
    """23 GB 文本按年份逐个从 zip 中流式读取，每年写一个 parquet 文件，不需要解压。"""
    d = out / "tnic_all"
    d.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(src / "tnic_all/tnic_all_data.zip") as zf:
        members = sorted(m for m in zf.namelist() if m.endswith(".txt"))
        for m in members:
            year = int(re.search(r"(\d{4})", Path(m).name).group(1))
            target = d / f"tnicall_{year}.parquet"
            if target.exists():
                continue
            t0 = time.time()
            with zf.open(m) as fh:
                df = pd.read_csv(fh, sep="\t", dtype={"score": "float32", "gvkey1": "Int32",
                                                       "gvkey2": "Int32", "ball": "Int8", "year": "Int16"})
            df.columns = [c.strip().lower() for c in df.columns]
            write(df, target)
            print(f"    {Path(m).name}: {len(df):,} 行, {time.time() - t0:.0f} 秒", flush=True)
    return d


def build_stata_zip(zip_path: Path, out: Path, name: str, chunk_rows: int = 50_000) -> Path:
    """把 zip 中的大 .dta 分块读取并写成一个 parquet 文件（不需要解压）。

    字符串空值 -> 缺失；以 id 结尾的浮点列 -> Int64；*flag* 列 -> Int8；
    Stata 变量标签写入 parquet 元数据，并另存为 <name>_labels.csv。
    """
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from process_data import ZipStream  # 复用大块读取较快的 zip 流包装

    target = out / f"{name}.parquet"
    tmp = target.with_suffix(".parquet.part")
    zf = zipfile.ZipFile(zip_path)
    member = next(n for n in zf.namelist() if n.lower().endswith(".dta"))
    writer, schema, n, t0 = None, None, 0, time.time()
    with ZipStream(zf.open(member)) as fh, pd.read_stata(fh, chunksize=chunk_rows) as reader:
        labels = reader.variable_labels()
        nobs = reader._nobs
        for chunk in reader:
            for c in chunk.columns:
                s = chunk[c]
                if pd.api.types.is_string_dtype(s) or s.dtype == object:
                    chunk[c] = s.astype("string").replace("", pd.NA)
                elif s.dtype == "float64" and (c.endswith("id") or c.endswith("tradingitem")):
                    chunk[c] = s.astype("Int64")
                elif s.dtype == "float64" and "flag" in c:
                    chunk[c] = s.astype("Int8")
                elif pd.api.types.is_datetime64_any_dtype(s):
                    chunk[c] = s.astype("datetime64[s]")
            table = pa.Table.from_pandas(chunk, preserve_index=False, schema=schema)
            if writer is None:
                schema = table.schema.with_metadata({
                    b"variable_labels": pd.Series(labels).to_json(force_ascii=False).encode()})
                table = table.replace_schema_metadata(schema.metadata)
                writer = pq.ParquetWriter(tmp, schema, compression=COMPRESSION)
            writer.write_table(table)
            n += len(chunk)
            if (n // chunk_rows) % 20 == 0 or n == nobs:
                print(f"    {n:,} / {nobs:,} 行 ({n / nobs:.0%})，{time.time() - t0:,.0f} 秒", flush=True)
    writer.close()
    tmp.replace(target)
    pd.Series(labels, name="label").rename_axis("variable").to_csv(
        out / f"{name}_labels.csv", encoding="utf-8-sig")
    return target


def build_ciq_gvkey(out: Path) -> Path:
    """从 Capital IQ 代码对照表中提取 companyid <-> gvkey（带有效期）。"""
    sym = pd.read_parquet(out / "ciq_symbols.parquet", filters=[("symboltypecat", "==", "gvkey")],
                          dtype_backend="numpy_nullable")
    df = sym[["companyid", "companyname", "symbolvalue", "symboltypename", "startdate", "enddate",
              "activeflag", "objecttypename", "objectid"]].rename(columns={"symbolvalue": "gvkey_str"})
    df.insert(1, "gvkey", pd.to_numeric(df["gvkey_str"], errors="coerce").astype("Int32"))
    df = df.drop_duplicates().sort_values(["companyid", "startdate"], ignore_index=True)
    p = out / "ciq_gvkey.parquet"
    write(df, p)
    return p


# 表名 -> (构建函数, 主键, 来源, 说明)
def tables(src: Path, out: Path, ciq_zip: Path, sym_zip: Path):
    W = "wrds/"
    return {
        "tnic3": (lambda: build_simple(src, out, "tnic3", "tnic3/tnic3_data.txt", "\t"),
                  "year, gvkey1, gvkey2", "Hoberg-Phillips", "TNIC-3 行业同行配对及相似度得分"),
        "tnic_all": (lambda: build_tnic_all(src, out),
                     "year, gvkey1, gvkey2", "Hoberg-Phillips", "TNIC 全部配对（未设阈值），每年一个文件"),
        "tnic3_hhi": (lambda: build_simple(src, out, "tnic3_hhi", "TNIC3HHIdata/TNIC3HHIdata.txt", "\t"),
                      "gvkey, year", "Hoberg-Phillips", "TNIC-3 行业集中度 (HHI) 与总相似度"),
        "fluidity": (lambda: build_simple(src, out, "fluidity", "FluidityData/FluidityData.txt", "\t"),
                     "gvkey, year", "Hoberg-Phillips", "产品市场流动性 (product market fluidity)"),
        "comp_funda": (lambda: build_simple(src, out, "comp_funda", W + "Compustat Fundamentals Annual.csv", ","),
                       "gvkey, datadate", "WRDS Compustat", "Compustat 年度基本面"),
        "ccm_link": (lambda: build_simple(src, out, "ccm_link", W + "Compustat CRSP Link.csv", ","),
                     "gvkey, lpermno, linkdt", "WRDS CCM", "Compustat-CRSP 链接表（主要链接类型）"),
        "ccm_link_all": (lambda: build_simple(src, out, "ccm_link_all", W + "Compustat CRSP Link_All Linking Types.csv", ","),
                         "gvkey, lpermno, linkdt", "WRDS CCM", "Compustat-CRSP 链接表（全部链接类型）"),
        "crsp_stocknames": (lambda: build_simple(src, out, "crsp_stocknames", W + "CRSP Stock Header Information.csv", ","),
                            "permno, secinfostartdt", "WRDS CRSP", "CRSP 证券头信息"),
        "crsp_msf": (lambda: build_simple(src, out, "crsp_msf", W + "Monthly Stock File.csv", ","),
                     "permno, mthcaldt", "WRDS CRSP", "CRSP 月度股票文件"),
        "wrds_gvkey_cik_link": (lambda: build_wrds_dta(src, out),
                                "gvkey, cik", "WRDS SEC Analytics", "历史 GVKEY-CIK 对照表"),
        "cik_gvkey": (lambda: build_cik_gvkey(src, out),
                      "cik, gvkey", "Wenzhi Ding Std_Security_Code", "CIK-GVKEY 对照表（含 No Link 记录）"),
        "ciq_symbols": (lambda: build_stata_zip(sym_zip, out, "ciq_symbols", chunk_rows=200_000),
                        "companyid, symbolid", "S&P Capital IQ (WRDS)",
                        "Capital IQ 代码对照表：companyid 与 gvkey/CIK/CUSIP/ISIN/ticker 等，含有效期"),
        "ciq_gvkey": (lambda: build_ciq_gvkey(out),
                      "companyid, gvkey, startdate", "S&P Capital IQ (WRDS)",
                      "Capital IQ companyid 与 Compustat gvkey 对照（取自 ciq_symbols）"),
        "ciq_transactions": (lambda: build_stata_zip(ciq_zip, out, "ciq_transactions"),
                             "transactionid, companyrelid", "S&P Capital IQ", "Capital IQ 交易数据（并购、融资等）"),
    }


def describe_output(path: Path) -> tuple[int, int]:
    files = sorted(path.glob("*.parquet")) if path.is_dir() else [path]
    meta = [pq.ParquetFile(f).metadata for f in files]
    return sum(m.num_rows for m in meta), meta[0].num_columns


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", default="raw/dropbox_dataset", help="Dropbox 文件夹的内容")
    ap.add_argument("--ciq-zip", default="raw/rb5xgkozvjtmwrft.dta.zip", help="Capital IQ 交易数据 zip")
    ap.add_argument("--out", default="data_parquet", help="输出目录")
    ap.add_argument("--only", nargs="*", help="只构建这些表")
    ap.add_argument("--ciq-symbols-zip", default="raw/z3icmcdmzzsnaec9.dta.zip", help="Capital IQ 代码对照表 zip")
    ap.add_argument("--skip-ciq", action="store_true", help="跳过 Capital IQ 数据（交易数据和代码对照表）")
    ap.add_argument("--force", action="store_true", help="已存在的输出也重新生成")
    args = ap.parse_args()

    src, out, ciq_zip, sym_zip = Path(args.src), Path(args.out), Path(args.ciq_zip), Path(args.ciq_symbols_zip)
    if not src.is_dir():
        sys.exit(f"找不到 {src}/ 。请在项目根目录下运行，并把 Dropbox 文件夹的内容放到 {src}/ （见 raw/README.md）。")
    out.mkdir(parents=True, exist_ok=True)
    spec = tables(src, out, ciq_zip, sym_zip)
    names = args.only or [n for n in spec if not (args.skip_ciq and n.startswith("ciq_"))]

    catalog_path = out / "catalog.csv"
    catalog = pd.read_csv(catalog_path).set_index("table") if catalog_path.exists() else pd.DataFrame()
    for name in names:
        build, key, source, desc = spec[name]
        target = out / (name if name == "tnic_all" else f"{name}.parquet")
        done = target.exists() and (not target.is_dir() or len(list(target.glob("*.parquet"))) >= 36)
        if done and not args.force:
            print(f"[跳过] {name}: 已存在 {target}")
        else:
            print(f"[构建] {name} ...", flush=True)
            t0 = time.time()
            target = build()
            print(f"[完成] {name}: {time.time() - t0:,.0f} 秒", flush=True)
        rows, cols = describe_output(target)
        size = sum(f.stat().st_size for f in ([target] if target.is_file() else target.glob("*.parquet")))
        catalog.loc[name, ["path", "rows", "columns", "size_mb", "key", "source", "description"]] = [
            target.relative_to(out).as_posix(), rows, cols, round(size / 1e6, 1), key, source, desc]
        catalog[["rows", "columns"]] = catalog[["rows", "columns"]].astype("int64")
        catalog.rename_axis("table").to_csv(catalog_path)

    print("\n" + catalog.rename_axis("table").to_string())


if __name__ == "__main__":
    main()

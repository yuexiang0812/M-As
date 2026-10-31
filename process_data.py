#!/usr/bin/env python3
"""下载 Dropbox 上的 .dta.zip 数据包，解压到当前目录，用 pandas 读取并查看基本信息。

用法:
    python process_data.py

说明:
    该数据包压缩后约 1.1 GB，解压后的 .dta 约 43 GB（约 466 万行 × 161 列）。
    - 若当前目录所在磁盘空间足够，按要求解压到当前目录后读取；
    - 若空间不足，则不解压，直接从 zip 中流式读取 .dta（结果相同，只是不落盘）。
    无论哪种方式都用 pd.read_stata(..., chunksize=...) 分块读取，
    避免一次性把几十 GB 数据读进内存，并在全量数据上汇总基本信息。
"""

import importlib
import subprocess
import sys

# ---------------------------------------------------------------------------
# 0. 自动安装依赖
# ---------------------------------------------------------------------------
REQUIRED = {"requests": "requests", "pandas": "pandas", "numpy": "numpy"}


def ensure_packages(packages):
    for module, pip_name in packages.items():
        try:
            importlib.import_module(module)
        except ImportError:
            print(f"[依赖] 未检测到 {module}，正在安装 {pip_name} ...")
            subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", pip_name])


ensure_packages(REQUIRED)

import shutil  # noqa: E402
import time  # noqa: E402
import zipfile  # noqa: E402
from collections import Counter  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import requests  # noqa: E402

URL = (
    "https://www.dropbox.com/scl/fi/ftq4tofx7evi4f4lwdzp5/rb5xgkozvjtmwrft.dta.zip"
    "?rlkey=is87wcnvnd9qm2l9kngax4v0c&st=98gqepip&dl=1"
)
ZIP_NAME = "rb5xgkozvjtmwrft.dta.zip"
CHUNK_ROWS = 50_000       # 每块读取的行数（本数据每行约 9 KB，5 万行约 0.5 GB）
MAX_CATEGORIES = 30       # 字符串变量取值不超过该数目时，统计各取值频数


# ---------------------------------------------------------------------------
# 1. 下载
# ---------------------------------------------------------------------------
def download(url: str, dest: Path) -> Path:
    if dest.exists() and zipfile.is_zipfile(dest):
        print(f"[下载] 已存在有效的压缩包，跳过下载: {dest}")
        return dest
    print(f"[下载] {url}")
    tmp = dest.with_suffix(dest.suffix + ".part")
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length", 0))
        done, next_report = 0, 0.0
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(chunk_size=1 << 20):
                f.write(chunk)
                done += len(chunk)
                if total and done / total >= next_report:
                    print(f"  {done / 1e6:,.0f} / {total / 1e6:,.0f} MB ({done / total:.0%})", flush=True)
                    next_report += 0.1
    tmp.replace(dest)
    print(f"[下载] 完成: {dest} ({dest.stat().st_size / 1e6:,.1f} MB)")
    if not zipfile.is_zipfile(dest):
        raise RuntimeError("下载的文件不是有效的 zip 压缩包（链接可能失效或返回了网页）。")
    return dest


# ---------------------------------------------------------------------------
# 2. 解压到当前目录（空间不足时改为直接从 zip 中读取）
# ---------------------------------------------------------------------------
def extract_or_stream(zip_path: Path, target: Path):
    """返回 (dta 名称, 打开数据源的函数)。"""
    target = target.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        print(f"[解压] 压缩包内容:")
        for i in infos:
            print(f"  - {i.filename}  压缩 {i.compress_size / 1e9:.2f} GB -> 解压 {i.file_size / 1e9:.2f} GB")
        for i in infos:  # 防止 zip 路径穿越 (zip slip)
            if not (target / i.filename).resolve().is_relative_to(target):
                raise RuntimeError(f"压缩包中存在不安全的路径: {i.filename}")

        dta = [i for i in infos if i.filename.lower().endswith(".dta") and not i.filename.startswith("__MACOSX")]
        if not dta:
            raise FileNotFoundError("压缩包中没有找到 .dta 文件。")
        if len(dta) > 1:
            print(f"[提示] 找到多个 .dta 文件，使用第一个: {dta[0].filename}")
        member = dta[0]

        need = sum(i.file_size for i in infos)
        free = shutil.disk_usage(target).free
        out = target / member.filename
        if out.exists() and out.stat().st_size == member.file_size:
            print(f"[解压] 已存在解压后的文件，跳过解压: {out}")
            return member.filename, lambda: open(out, "rb")
        if free > need * 1.05:
            print(f"[解压] 正在解压到 {target} ...")
            zf.extractall(target)
            print(f"[解压] 完成")
            return member.filename, lambda: open(out, "rb")

    print(f"[解压] 磁盘剩余 {free / 1e9:.1f} GB，不足以解压 {need / 1e9:.1f} GB，"
          f"改为直接从 zip 中流式读取（不落盘）。")

    def open_from_zip():
        zf = zipfile.ZipFile(zip_path)
        return ZipStream(zf.open(member))

    return member.filename, open_from_zip


class ZipStream:
    """包装 zipfile 的解压流。

    ZipExtFile.read(n) 在 n 很大时会反复拼接 bytes，耗时随 n 平方增长
    （一次读 1 GB 要很久）。这里改用 read1 分段读取再一次性拼接，
    其余接口（seek/tell 等）直接转给原对象。
    """

    def __init__(self, raw):
        self._raw = raw

    def read(self, n=-1):
        if n is None or n < 0:
            return self._raw.read()
        parts, left = [], n
        while left > 0:
            data = self._raw.read1(min(left, 1 << 24))
            if not data:
                break
            parts.append(data)
            left -= len(data)
        return b"".join(parts)

    def __getattr__(self, name):
        return getattr(self._raw, name)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._raw.close()


# ---------------------------------------------------------------------------
# 3. 用 pandas.read_stata 分块读取，并在全量数据上累计统计量
# ---------------------------------------------------------------------------
class Summary:
    def __init__(self, columns, dtypes):
        self.cols = list(columns)
        self.dtypes = dtypes
        self.n = 0
        self.nonnull = pd.Series(0, index=self.cols, dtype="int64")
        self.num_cols = [c for c in self.cols if pd.api.types.is_numeric_dtype(dtypes[c])]
        self.date_cols = [c for c in self.cols if pd.api.types.is_datetime64_any_dtype(dtypes[c])]
        self.str_cols = [c for c in self.cols if c not in self.num_cols and c not in self.date_cols]
        self.sum = pd.Series(0.0, index=self.num_cols)
        self.sumsq = pd.Series(0.0, index=self.num_cols)
        self.min = pd.Series(np.inf, index=self.num_cols)
        self.max = pd.Series(-np.inf, index=self.num_cols)
        self.dmin = {c: pd.NaT for c in self.date_cols}
        self.dmax = {c: pd.NaT for c in self.date_cols}
        self.cats = {c: Counter() for c in self.str_cols}  # 取值过多的列会被移除

    def update(self, chunk: pd.DataFrame):
        # Stata 中缺失的字符串读出来是空串 ""，统一视为缺失
        for c in self.str_cols:
            chunk[c] = chunk[c].astype("string").replace("", pd.NA)
        self.n += len(chunk)
        self.nonnull += chunk.notna().sum()

        num = chunk[self.num_cols].astype("float64")
        self.sum += num.sum()
        self.sumsq += (num ** 2).sum()
        self.min = np.fmin(self.min, num.min())
        self.max = np.fmax(self.max, num.max())

        for c in self.date_cols:
            lo, hi = chunk[c].min(), chunk[c].max()
            if pd.notna(lo):
                self.dmin[c] = lo if pd.isna(self.dmin[c]) else min(self.dmin[c], lo)
                self.dmax[c] = hi if pd.isna(self.dmax[c]) else max(self.dmax[c], hi)

        for c in list(self.cats):
            self.cats[c].update(chunk[c].dropna().value_counts().to_dict())
            if len(self.cats[c]) > MAX_CATEGORIES:
                del self.cats[c]


def read_dta(name, opener):
    print(f"\n[读取] {name}（每块 {CHUNK_ROWS:,} 行）")
    t0 = time.time()
    with opener() as fh, pd.read_stata(fh, chunksize=CHUNK_ROWS) as reader:
        var_labels = reader.variable_labels()
        nobs = reader._nobs  # 总行数（pandas 未提供公开属性）
        head, summ = None, None
        for chunk in reader:
            if summ is None:
                head = chunk.head().copy()
                summ = Summary(chunk.columns, chunk.dtypes)
            summ.update(chunk)
            print(f"  已读取 {summ.n:,} / {nobs:,} 行 ({summ.n / nobs:.0%})，用时 {time.time() - t0:,.0f} 秒",
                  flush=True)
    return head, summ, var_labels, nobs


# ---------------------------------------------------------------------------
# 4. 查看基本信息
# ---------------------------------------------------------------------------
def describe(head, s: Summary, var_labels, nobs, file_size):
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 50)
    pd.set_option("display.max_rows", 500)
    pd.set_option("display.max_colwidth", 60)

    print("\n" + "=" * 80)
    print(f"数据维度: {nobs:,} 行 × {len(s.cols)} 列   (.dta 文件大小 {file_size / 1e9:.1f} GB)")
    print(f"变量类型: 数值 {len(s.num_cols)} 个, 日期 {len(s.date_cols)} 个, 字符串 {len(s.str_cols)} 个")

    print("\n--- 变量列表（类型 / 非缺失数 / 缺失比例 / 变量标签）---")
    info = pd.DataFrame({
        "dtype": [str(s.dtypes[c]) for c in s.cols],
        "非缺失数": s.nonnull.values,
        "缺失比例": (1 - s.nonnull / s.n).round(4).values,
        "标签": [var_labels.get(c, "") for c in s.cols],
    }, index=s.cols)
    print(info)

    print("\n--- 前 5 行（转置显示）---")
    print(head.T)

    print("\n--- 数值变量描述统计（全量数据）---")
    cnt = s.nonnull[s.num_cols]
    mean = s.sum / cnt.replace(0, np.nan)
    var = (s.sumsq - cnt * mean ** 2) / (cnt - 1).replace(0, np.nan)
    stats = pd.DataFrame({
        "count": cnt, "mean": mean, "std": np.sqrt(var.clip(lower=0)),
        "min": s.min.replace(np.inf, np.nan), "max": s.max.replace(-np.inf, np.nan),
    })
    print(stats[stats["count"] > 0].to_string(float_format=lambda x: f"{x:,.4g}"))
    empty = stats.index[stats["count"] == 0].tolist()
    if empty:
        print(f"  全部缺失的数值变量 ({len(empty)} 个): {', '.join(empty)}")

    print("\n--- 日期变量范围 ---")
    for c in s.date_cols:
        if s.nonnull[c]:
            print(f"  {c:<32} {s.dmin[c].date()} ~ {s.dmax[c].date()}   (非缺失 {s.nonnull[c]:,})")
        else:
            print(f"  {c:<32} 全部缺失")

    print(f"\n--- 字符串变量取值分布（仅限取值 ≤ {MAX_CATEGORIES} 种的变量）---")
    for c, counter in s.cats.items():
        if not counter:
            continue
        print(f"\n  [{c}] {var_labels.get(c, '')}")
        for v, k in counter.most_common():
            print(f"    {k:>12,}  {k / s.n:6.2%}  {v}")


def main():
    cwd = Path.cwd()
    zip_path = download(URL, cwd / ZIP_NAME)
    name, opener = extract_or_stream(zip_path, cwd)
    with zipfile.ZipFile(zip_path) as zf:
        file_size = zf.getinfo(name).file_size
    head, summ, var_labels, nobs = read_dta(name, opener)
    describe(head, summ, var_labels, nobs, file_size)


if __name__ == "__main__":
    main()

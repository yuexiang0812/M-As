#!/usr/bin/env python3
"""下载 Dropbox 上的 .dta.zip 数据包，解压到当前目录，用 pandas 读取并查看基本信息。

用法:
    python process_data.py
"""

import importlib
import subprocess
import sys

# ---------------------------------------------------------------------------
# 0. 自动安装依赖
# ---------------------------------------------------------------------------
REQUIRED = {"requests": "requests", "pandas": "pandas"}


def ensure_packages(packages):
    for module, pip_name in packages.items():
        try:
            importlib.import_module(module)
        except ImportError:
            print(f"[依赖] 未检测到 {module}，正在安装 {pip_name} ...")
            subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", pip_name])


ensure_packages(REQUIRED)

import zipfile  # noqa: E402
from pathlib import Path  # noqa: E402

import pandas as pd  # noqa: E402
import requests  # noqa: E402

URL = (
    "https://www.dropbox.com/scl/fi/ftq4tofx7evi4f4lwdzp5/rb5xgkozvjtmwrft.dta.zip"
    "?rlkey=is87wcnvnd9qm2l9kngax4v0c&st=98gqepip&dl=1"
)
ZIP_NAME = "rb5xgkozvjtmwrft.dta.zip"


# ---------------------------------------------------------------------------
# 1. 下载
# ---------------------------------------------------------------------------
def download(url: str, dest: Path) -> Path:
    print(f"[下载] {url}")
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length", 0))
        done = 0
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=1 << 20):
                f.write(chunk)
                done += len(chunk)
                if total:
                    print(f"\r  {done / 1e6:.1f} / {total / 1e6:.1f} MB", end="", flush=True)
    print(f"\n[下载] 完成: {dest} ({dest.stat().st_size / 1e6:.1f} MB)")
    if not zipfile.is_zipfile(dest):
        raise RuntimeError("下载的文件不是有效的 zip 压缩包（链接可能失效或返回了网页）。")
    return dest


# ---------------------------------------------------------------------------
# 2. 解压到当前目录
# ---------------------------------------------------------------------------
def extract(zip_path: Path, target: Path) -> list[Path]:
    target = target.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.namelist():
            # 防止 zip 路径穿越 (zip slip)
            if not (target / member).resolve().is_relative_to(target):
                raise RuntimeError(f"压缩包中存在不安全的路径: {member}")
        zf.extractall(target)
        names = zf.namelist()
    print(f"[解压] 已解压 {len(names)} 个文件到 {target}:")
    for n in names:
        print(f"  - {n}")
    return [target / n for n in names]


# ---------------------------------------------------------------------------
# 3. 读取 .dta
# ---------------------------------------------------------------------------
def find_dta(files: list[Path]) -> Path:
    dta = [p for p in files if p.suffix.lower() == ".dta" and "__MACOSX" not in p.parts]
    if not dta:
        raise FileNotFoundError("解压结果中没有找到 .dta 文件。")
    if len(dta) > 1:
        print(f"[提示] 找到多个 .dta 文件，使用第一个: {dta[0].name}")
    return dta[0]


# ---------------------------------------------------------------------------
# 4. 查看基本信息
# ---------------------------------------------------------------------------
def describe(df: pd.DataFrame, var_labels: dict) -> None:
    pd.set_option("display.width", 200)
    pd.set_option("display.max_columns", 50)

    print("\n" + "=" * 70)
    print(f"数据维度: {df.shape[0]:,} 行 × {df.shape[1]} 列")
    print(f"内存占用: {df.memory_usage(deep=True).sum() / 1e6:.1f} MB")

    print("\n--- df.info() ---")
    df.info()

    print("\n--- 变量标签 (Stata variable labels) ---")
    for col in df.columns:
        print(f"  {col:<30} {var_labels.get(col, '')}")

    print("\n--- 前 5 行 ---")
    print(df.head())

    print("\n--- 数值变量描述统计 ---")
    num = df.select_dtypes("number")
    if not num.empty:
        print(num.describe().T)

    print("\n--- 缺失值统计 (仅列出有缺失的变量) ---")
    miss = df.isna().sum()
    miss = miss[miss > 0].sort_values(ascending=False)
    if miss.empty:
        print("  无缺失值")
    else:
        print(pd.DataFrame({"缺失数": miss, "缺失比例": (miss / len(df)).round(4)}))


def main() -> pd.DataFrame:
    cwd = Path.cwd()
    zip_path = download(URL, cwd / ZIP_NAME)
    files = extract(zip_path, cwd)
    dta_path = find_dta(files)

    print(f"\n[读取] {dta_path.name}")
    with pd.io.stata.StataReader(dta_path) as reader:
        var_labels = reader.variable_labels()
    df = pd.read_stata(dta_path)  # convert_categoricals=True: 自动套用值标签

    describe(df, var_labels)
    return df


if __name__ == "__main__":
    main()

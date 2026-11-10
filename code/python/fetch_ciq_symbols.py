#!/usr/bin/env python3
"""下载 Capital IQ 代码对照表（companyid 与 gvkey/CIK/CUSIP/ISIN/ticker 等）到当前目录。

用法:
    python fetch_ciq_symbols.py

输出:
    z3icmcdmzzsnaec9.dta.zip   压缩后约 0.6 GB，解压后约 16 GB；不需要解压，
                               build_parquet.py 会直接从 zip 中读取并转成 parquet。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from process_data import download  # noqa: E402  (导入时会自动安装依赖)

URL = (
    "https://www.dropbox.com/scl/fi/3joaqoniluw54crx0yekm/z3icmcdmzzsnaec9.dta.zip"
    "?rlkey=qsnk3kl5y046frqwmgyrteecn&st=d1bt7bia&dl=1"
)
ZIP_NAME = "z3icmcdmzzsnaec9.dta.zip"

if __name__ == "__main__":
    download(URL, Path.cwd() / ZIP_NAME)

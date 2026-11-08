# M&A 数据处理

数据文件都不放在仓库里，只放脚本。在本地存放数据的文件夹里依次运行：

```bash
python process_data.py     # 下载 Capital IQ 交易数据 (rb5xgkozvjtmwrft.dta.zip, 1.1 GB；解压后 43 GB)
python fetch_folder.py     # 下载 Dropbox 文件夹 -> folder_data.zip (5.7 GB)，解压到 dropbox_dataset/，生成文件清单
python fetch_ciq_symbols.py  # 下载 Capital IQ 代码对照表 (z3icmcdmzzsnaec9.dta.zip, 0.6 GB；解压后 16 GB)
python build_parquet.py    # 把所有表格数据统一转成 Parquet -> data_parquet/ (约 3.1 GB)
```

依赖（requests、pandas、pyarrow、duckdb）会自动安装。全部跑完大约需要 1 小时，主要时间花在 TNIC 全部配对（23 GB 文本）和 Capital IQ（43 GB）的转换上。

## 调用数据

```python
from data_catalog import load, connect, catalog, schema

catalog()                                   # 所有表：行数、大小、主键、来源
schema("ciq_transactions")                  # 列名、类型、Capital IQ 变量标签

# pandas：只读需要的列和行
ma = load("ciq_transactions",
          columns=["transactionid", "announceddate", "tgtcompanyid", "relcompanyid", "compreltotrans"],
          filters=[("transactiontype", "==", "Merger/Acquisition")])

# DuckDB：大表直接用 SQL 查询和合并，不需要整表读进内存
con = connect()
con.sql("SELECT year, count(*) FROM tnic_all GROUP BY year ORDER BY year").df()
```

## 数据约定

- 列名一律小写；`gvkey` 为整数 (Compustat 的 `001004` = Hoberg 的 `1004`)
- `cik`、`permno`、`permco`、Capital IQ 的 `*id` 列为整数；日期为 datetime
- CUSIP、SIC、NAICS、ticker 等代码保留为字符串（不丢前导零）
- CCM 的 `linkenddt` 缺失表示至今有效（`linkenddt_flag == "E"`）
- `ciq_transactions` 每行是"交易 × 相关公司"，同一 `transactionid` 可能有多行

## 表

| 表 | 主键 | 来源 |
|---|---|---|
| `ciq_transactions` | transactionid, companyrelid | S&P Capital IQ |
| `ciq_symbols` | companyid, symbolid | Capital IQ 代码对照表（gvkey/CIK/CUSIP/ISIN/ticker，含有效期） |
| `ciq_gvkey` | companyid, gvkey, startdate | 由 `ciq_symbols` 提取的 companyid ↔ gvkey |
| `tnic3`, `tnic_all`（按年分文件） | year, gvkey1, gvkey2 | Hoberg-Phillips |
| `tnic3_hhi`, `fluidity` | gvkey, year | Hoberg-Phillips |
| `comp_funda` | gvkey, datadate | Compustat |
| `ccm_link`, `ccm_link_all` | gvkey, lpermno, linkdt | CRSP/Compustat Merged |
| `crsp_stocknames`, `crsp_msf` | permno | CRSP |
| `wrds_gvkey_cik_link`, `cik_gvkey` | gvkey, cik | WRDS SEC Analytics / Std_Security_Code |

注意：`crsp_msf`（Monthly Stock File）只有证券头信息，没有收益率、价格、股数。Capital IQ 交易数据本身没有 gvkey，
通过 `ciq_gvkey`（companyid ↔ gvkey，注意有效期 startdate/enddate）与其他表合并。

# 竞争对手并购与退出事件数据集

为"竞争压力 → 排放"的研究构建交错发生的竞争冲击：用 Hoberg-Phillips 的 TNIC 相似度确定每家公司（gvkey）每年的产品市场竞争对手，识别这些对手**被横向并购、被其他方式收购、申请破产或退市**的事件，生成可直接用于 DID 的公司-年份面板、强度指标和 stacked 样本。

完整的过程、规则、理由和质量检查见 **[docs/竞争对手事件数据集_说明报告.docx](docs/)**；变量和用法的速查见 [docs/rival_events.md](docs/rival_events.md)。

## 文件夹

```
M-As/
├── README.md                  本文件
├── raw/                       原始数据（不在版本库中，需自己放入，见 raw/README.md）
├── code/
│   ├── python/                Python 流程（完整、已运行，生成了交付数据）
│   └── stata/                 Stata 流程（与 Python 逐条对应，可独立从原始数据重建全部数据集）
├── docs/                      说明报告（Word）、速查文档、汇总统计
├── data_parquet/              Python 流程的中间与最终数据（运行后生成）
├── rival_stata/               Python 流程导出的最终 Stata 数据集（运行后生成；交付包中已附）
├── stata_build/               Stata 流程的中间文件（运行后生成）
└── stata_output/              Stata 流程的最终数据集（运行后生成）
```

## 运行

先按 [raw/README.md](raw/README.md) 把原始数据放进 `raw/`。以下命令都在项目根目录下运行。

**Python 流程**（Python 3.10+；依赖 pandas、pyarrow、duckdb、requests，缺少时会自动安装）：

```bash
python code/python/build_parquet.py
```

```bash
python code/python/build_rival_events.py
```

第一步把原始数据统一转成 Parquet（约 1 小时，主要是 TNIC 全配对和 Capital IQ 两个大文件）；第二步构建全部数据集（约 10 分钟），结果在 `data_parquet/` 和 `rival_stata/`。

**Stata 流程**（Stata 16+；需先解压 `raw/` 中的三个压缩包，见 raw/README.md）：

```stata
cd "D:/research/M-As"
do code/stata/00_master.do
```

结果在 `stata_output/`，日志在 `stata_build/logs/`。最后一步会把结果与 `rival_stata/` 中的 Python 版逐格比较。详见 [code/stata/README.md](code/stata/README.md)。

## 主要结果文件（`rival_stata/` 或 `stata_output/`）

| 文件 | 内容 |
|---|---|
| `rival_panel_ev_fis.dta` 等 4 个 | 公司-年份面板（188,422 行 × 484 列）：15 种事件口径 × 15 种对手范围的处理变量和首次事件年份；fluidity、HHI、Compustat 变量。四个版本对应事件年份的四种对齐方式（完成日/公告日 × 财年/日历年） |
| `rival_events.dta` | 事件表：每个事件一行（并购完成/取消/待定、破产申请、退市），含买方、横向标记、核对字段 |
| `rival_acquirers.dta` | 买方表：每个事件 × 买方一行 |
| `rival_exposures_ma.dta` 等 3 个 | 暴露长表：每个 focal 公司 × 事件一行，含目标和买方在 focal 对手中的排名、相似度 |
| `rival_measures_ev_fis.dta` | 强度指标：被移除的相似度占比、销售份额、模拟 ΔHHI 等 |
| `stacked_*_w3.dta` 13 个 | 现成的 stacked DID 样本（事件前后各 3 年） |

## Python 工具

```bash
python code/python/rival_tools.py list
```

```bash
python code/python/rival_tools.py custom --where "etype = 'ma' AND valid AND NOT focal_is_acq AND tgt_rank <= 10 AND acq_rank <= 20" --out my_treatment.dta
```

`code/python/data_catalog.py` 可以用 pandas 或 DuckDB 读取 `data_parquet/` 中的任意表：

```python
import sys; sys.path.insert(0, "code/python")
from data_catalog import load, connect, catalog
catalog()                                    # 所有表：行数、大小、主键、来源
con = connect()                              # DuckDB：每张表注册为同名视图
con.sql("SELECT etype, count(*) FROM rival_events GROUP BY 1").df()
```

## 数据约定

- 列名一律小写；`gvkey` 为整数（Compustat 的 `001004` = Hoberg 的 `1004`）
- `cik`、`permno`、Capital IQ 的 `*id` 列为整数；日期为日期类型
- CUSIP、SIC、ticker、退市原因代码等保留为字符串（不丢前导零）
- TNIC 的年份 = 财年结束日所在的日历年

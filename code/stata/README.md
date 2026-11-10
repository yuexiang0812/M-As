# Stata 版流程

这里的 do-file 与 `code/python/` 的 Python 流程一一对应，按相同的规则从原始数据重新构建全部最终数据集，方便用 Stata 审计每一步。

## 运行

1. 按 `raw/README.md` 把原始数据放进 `raw/`。Stata 不能直接读压缩包，需要解压三个文件；没解压的话，第 02、03 步会尝试用 Stata 的 `unzipfile` 自动解压。
2. 打开 Stata 16 或更高版本，把工作目录切换到项目根目录（包含 `raw/` 和 `code/` 的那个文件夹）。
3. 运行：

```stata
cd "D:/research/M-As"
do code/stata/00_master.do
```

输出：

- `stata_output/`：最终数据集，文件名与 Python 版的 `rival_stata/` 相同。
- `stata_build/`：中间文件，运行完可以删除。
- `stata_build/logs/`：每一步的日志，审计时看这里。

资源估计：内存建议 16 GB 以上；`raw/` 解压后约 90 GB，`stata_build/` 约 6 GB；总耗时约 3–6 小时，主要花在读 43 GB 的 Capital IQ 文件和 23 GB 的 TNIC 全配对文本上。

## 文件

| 文件 | 内容 | 对应 Python |
|---|---|---|
| `00_master.do` | 设置路径和参数，依次运行各步并分别记日志 | — |
| `_programs.do` | 共用小程序：核对参考值、组内一致性检查、排名年份、stacked 样本、结果比较 | — |
| `_reference_counts.do` | 参考值：交付版数据集的行数和关键计数（自动生成） | — |
| `01_import_compustat_crsp.do` | 导入 Compustat 年度数据、CCM 链接表、CRSP 证券头信息 | `build_parquet.py` |
| `02_import_hoberg.do` | 导入 TNIC-3、HHI、fluidity；按年拆分 TNIC-3 配对；准备 TNIC 全配对文本 | `build_parquet.py` |
| `03_import_capitaliq.do` | 导入 Capital IQ 交易数据（并购、破产）和 companyid–gvkey 对照 | `build_parquet.py` |
| `04_base_tables.do` | 基础表：TNIC 公司-年份、Compustat 按年汇总、退市记录 | `base_tables()` |
| `05_events.do` | 事件表：完成 / 取消 / 待定的并购、破产、退市；买方；公司自己的并购活动 | `stage_events` |
| `06_neighbors.do` | TNIC 近邻表（Top-100 对手和全部 TNIC-3 同行）和市场汇总 | `stage_neighbors` |
| `07_exposures.do` | 暴露长表（focal 公司 × 事件），最终的事件表和买方表 | `stage_exposures` |
| `08_panel.do` | 强度指标长表和公司-年份面板（四种年份对齐方式） | `stage_panel` |
| `09_stacked_export.do` | stacked DID 样本、汇总统计、导出最终数据集 | `stage_export`、`rival_tools.stacked()` |
| `10_compare_python.do` | 把 Stata 版输出与 Python 版逐格比较 | — |

## 三层检查

1. **硬性检查**：`assert`、`isid`、`confirm` 检查数据结构和逻辑，例如每个公司-年份只有一行、TNIC-3 配对是对称的、交易层面的字段在一笔交易的各行里相同。不满足就中止。
2. **参考值核对**：`ref_check` 把每一步的行数和关键计数与交付版数据集比较（参考值在 `_reference_counts.do`）。不符时默认中止；换用了不同版本的原始数据时，把 `00_master.do` 里的 `REF_STRICT` 设为 0，就只提示不中止。
3. **逐格比较**：第 10 步把最终数据集与 Python 版逐行逐列比较。数值允许 `1e-6` 的相对误差，因为浮点数求和的顺序不同会带来最后几位的差异。

## 注意

- 这套 do-file 是对照 Python 代码逐条翻译的，但**写作时没有在 Stata 中实际运行过**（编写环境里没有 Stata）。第一次运行如果在某一步报错，错误信息和日志会指出具体位置；第 10 步的比较会显示与 Python 版不一致的变量。
- 参数（排名年份往前找几年、去重的天数窗口等）在 `00_master.do` 开头，与 `code/python/build_rival_events.py` 中的同名参数一致；改动时两边要同步。
- 各步可以单独重跑：把 `00_master.do` 里对应的 `RUN_xx` 设为 1、其余设为 0。后面的步骤依赖前面步骤在 `stata_build/` 里的输出。

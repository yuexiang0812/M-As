# 竞争对手事件数据集（rival events）

## 目的

对每家公司（focal 公司，用 gvkey 标识）的每一年，用 Hoberg-Phillips 的 TNIC 相似度找出它的产品市场竞争对手。如果某个对手**被收购、申请破产或退市**，focal 公司的竞争压力就受到一次冲击。这些冲击发生在不同公司、不同年份，可以用作交错处理（staggered）的 DID，检验 fluidity（以及排放等结果变量）的变化。

数据集的核心是一张底层长表 `rival_exposures`：每行是"一家 focal 公司 × 一个事件"，记录被收购的对手在 focal 的对手中排第几、收购方排第几等。任何 Top-K、任何口径，都只是对这张表的筛选和汇总。

## 如何生成

在项目根目录下运行（先按 README 准备好 `raw/`，并跑完 `build_parquet.py`）：

```bash
python code/python/build_rival_events.py
```

全部五个阶段大约需要 10 分钟。也可以用 Stata 从原始数据重新构建全部数据集，见 `code/stata/README.md`。输出：

| 文件 | 内容 | 行数 |
|---|---|---|
| `data_parquet/rival_events.parquet` | 事件表，每个事件一行 | 22,583 |
| `data_parquet/rival_acquirers.parquet` | 并购事件的买方，每个事件 × 买方一行 | 13,491 |
| `data_parquet/tnic_neighbors/` | 每个公司-年份的 Top-100 对手和全部 TNIC-3 同行（每年一个文件） | 3,600 万 |
| `data_parquet/rival_market.parquet` | 公司-年份的对手汇总（Top-K 对手的相似度之和、销售额之和） | 188,422 |
| `data_parquet/rival_exposures.parquet` | **暴露长表**：focal 公司 × 事件 | 449 万 |
| `data_parquet/rival_panel_<对齐>.parquet` | **公司-年份面板**（4 个版本） | 188,422 |
| `data_parquet/rival_measures_<对齐>.parquet` | 强度指标长表（4 个版本） | 约 500 万 |
| `rival_stata/*.dta` | 以上各表的 Stata 版本，以及现成的 stacked DID 样本 | — |

`<对齐>` 有四种，决定一个事件算在哪一年：

| 后缀 | 事件日期 | 年份口径 |
|---|---|---|
| `ev_fis`（默认） | 完成/生效日 | focal 公司的财年（与 TNIC、fluidity 的年份口径一致） |
| `ev_cal` | 完成/生效日 | 日历年 |
| `ann_fis` | 公告日 | 财年 |
| `ann_cal` | 公告日 | 日历年 |

面板里的 `year` 是 TNIC 的年份口径：财年结束日所在的日历年。如果你的结果变量按日历年统计（例如 EPA 的排放数据），用 `_cal` 版本；如果按财年（Compustat、fluidity），用 `_fis` 版本。

## 事件

事件表 `rival_events` 里有六类事件（`etype`）：

| `etype` | 含义 | 来源 | 年份 | 事件数（有效） |
|---|---|---|---|---|
| `ma` | 已完成的控制权收购 | Capital IQ | 2002– | 5,723（5,691） |
| `ma_cancelled` | 已取消的控制权收购（安慰剂） | Capital IQ | 2002– | 1,332（792） |
| `ma_pending` | 已公告、尚未完成 | Capital IQ | 近几年 | 159（不使用） |
| `bankruptcy` | 破产申请 | Capital IQ | 2002– | 1,192（1,185） |
| `reg_ma` | 因并购退市 | CRSP 摘牌代码 + Compustat 退市原因 | 1989– | 8,891 |
| `reg_distress` | 因困境退市（因故摘牌、清算、破产） | CRSP 摘牌代码 + Compustat 退市原因 | 1989– | 5,286 |

规则：

- **目标公司必须是 TNIC 里的公司。** 用 Capital IQ 的 companyid–gvkey 对照表把目标公司对到 gvkey，并要求它在公告前 1–3 年内出现在 TNIC 中。
- **排名年份 `rank_year`** 是目标公司在公告之前最近的一个 TNIC 年份（`rank_lag` = 公告年 − 排名年份，绝大多数是 1）。所有排名和相似度都用这一年的 TNIC，避免用到事件发生之后的信息。
- **控制权收购**指 Capital IQ 标记为控制权发生变更的交易（`transchangeincontrol = 1`）；少数股权投资不算。
- **`valid`** 是默认使用的事件：
  - `ma`：同一目标公司一年内的多笔控制权交易只留一笔（最接近 Compustat/CRSP 退市日的那笔）。
  - `ma_cancelled`：同一目标一年内只留一笔，并且目标公司在公告后两年内没有被别人收购（否则竞争对手实际上还是消失了，不能当安慰剂）。
  - `bankruptcy`：同一公司一年内重复申请只留第一次。
- **核对用的标记**（不影响 `valid`，可自行加条件）：
  - `tgt_exit_confirmed`：交易完成日与 Compustat/CRSP 记录的并购退市日相差一年以内（有效 `ma` 事件中 80% 满足）。
  - `tgt_exits_tnic`、`tgt_exits_tnic1`：目标公司在事件当年（或次年）之后不再出现在 TNIC 中（97%）。没有退出的多是杠杆收购后仍披露年报的公司（如 HCA、Dell）。
  - `post_exit`：目标公司退市 180 天之后才完成的交易，即退市后的再次转手（如 Alltel 2007 年被私募收购，2009 年再被 Verizon 收购）。默认保留。
- **买方**在 `rival_acquirers` 中，每个买方一行；交易层面的汇总在事件表里：
  - `buyer_class`：`strategic`（买方都是经营性公司）、`financial`（都是投资机构/基金）、`mixed`、`unknown`。注意 Capital IQ 的公司类型是**当前**类型。
  - `acq_gvkey`：买方的 gvkey（多个买方时取与目标最相似的）。
  - `horizontal_tnic3`：买方与目标在排名年份互为 TNIC-3 同行。
  - `same_sic3`：买方与目标的 SIC 三位代码相同。
  - `acq_tgt_score`、`acq_rank_in_tgt`、`tgt_rank_in_acq`：买方与目标之间的相似度和相互排名。

## 对手的范围（scope）

对每个 focal 公司-年份，把所有相似度为正的公司按 TNIC 全配对得分从高到低排名（`tnic_neighbors` 表）。

| 范围 | 含义 |
|---|---|
| `k1`, `k3`, `k5`, `k10`, `k20`, `k50`, `k100` | 排名前 K 的对手 |
| `k1t` … `k100t` | 排名前 K，并且属于 TNIC-3 同行 |
| `tnic3` | 全部 TNIC-3 同行 |

两点说明：

- TNIC-3 同行就是相似度超过 Hoberg-Phillips 阈值的配对（粗细程度相当于 SIC 三位行业）。公司之间差别很大：2015 年 TNIC-3 同行数的中位数是 51，但四分之一的公司不足 11 家。
- 所以纯排名的 `k10` 对同行很少的公司会包含相似度很低的"对手"（例如汽车零部件商 Autoliv 的 Top-10 里出现了西北航空）。`k10t` 排除了这种情况，更干净；`k10` 的好处是每家公司都恰好有 10 个对手。两种都提供。

## 事件口径（family）

| 口径 | 含义 | 覆盖年份 |
|---|---|---|
| `ma_any` | 范围内的对手被收购，买方不限 | 2002– |
| `ma_strat` | 同上，且买方是经营性公司（排除纯财务投资者） | 2002– |
| `ma_fin` | 同上，但买方是纯财务投资者（对照：对手换了所有者但没有消失） | 2002– |
| `ma_sic` | 同上，且买方与目标同属 SIC 三位行业 | 2002– |
| `ma_hor` | 同上，且买方与目标互为 TNIC-3 同行 | 2002– |
| `ma_rivt` | 同上，且买方是 focal 的 TNIC-3 同行（任意排名） | 2002– |
| `ma_riv50` | 同上，且买方在 focal 的前 50 名对手里 | 2002– |
| **`ma_riv`** | **目标和买方都在 focal 的同一范围内**（两个对手合并，严格口径） | 2002– |
| `mc_any` | 安慰剂：范围内的对手被宣布收购，但交易取消 | 2002– |
| `mc_rivt` | 安慰剂：对应 `ma_rivt` 的取消交易 | 2002– |
| `mc_riv50` | 安慰剂：对应 `ma_riv50` 的取消交易 | 2002– |
| `mc_riv` | 安慰剂：被取消的对手间收购（对应 `ma_riv`） | 2002– |
| `bk` | 范围内的对手申请破产 | 2002– |
| `mx` | 范围内的对手因并购退市（没有买方信息） | 1989– |
| `dx` | 范围内的对手因困境退市 | 1989– |

所有并购口径都**排除 focal 公司自己是买方的交易**（那是 focal 自己的选择）。`ma_riv` 和 `mc_riv` 没有 `k1`、`k1t` 两个范围（目标和买方不可能同时排第一）。

几种口径的关系：严格口径 `ma_riv` 要求买方与目标在同一范围内；`ma_riv50`、`ma_rivt` 只放宽对买方的要求，机制不变（仍是 focal 的两个对手合并）；`ma_hor`、`ma_sic` 不要求买方是 focal 的对手，只要求买方与目标是同行（focal 的对手被它自己的竞争者吸收）；`ma_strat`、`ma_any` 最宽；`ma_fin` 是对照（对手被财务投资者买下后通常照常经营）。

## 面板变量

面板 `rival_panel_<对齐>` 每行是一个公司-年份（TNIC 的全部 188,422 个公司-年份，1988–2023）。

- **处理变量**：`<口径>_<范围>`，是当年的事件数。例如 `ma_riv_k10` = 当年有几笔"目标和买方都在 focal 前 10 名对手里"的收购完成。`> 0` 即受处理。
  - 数据未覆盖的年份是缺失值（Capital IQ 口径 2002 年以前，退市口径 1989 年以前）；覆盖期内没有事件是 0。
  - 2002 年的 Capital IQ 口径不完整：2001 年公告、2002 年完成的交易不在数据里。
- **首次事件年份**：`<口径>_<范围>_g`，同一公司各年取值相同，从未受处理则缺失。可直接用作 `csdid` 等估计量的 cohort 变量。
- **结果与控制变量**：`prodmktfluid`、`tnic3hhi`、`tnic3tsimm`、`n_tnic3`（TNIC-3 同行数），Compustat 变量（`at`、`sale`、`ceq`、`ib`、`xrd` 等，1998 年起），`sic`、`sic2`、`sic3`、`manuf`（SIC 2000–3999）。
- **公司自己的并购活动**：`own_acq_n`（当年完成的控制权收购笔数）、`own_acq_val`（金额）、`own_div_n`（剥离业务笔数）、`own_tgt_n`（自己成为收购目标的次数）。可作控制变量或用来剔除样本。

## 各口径的处理频率

按完成日、财年对齐（`ev_fis`），从数据覆盖的第一年到 2023 年。"干净事件"指同一公司前后 3 年内没有别的事件年份。全部 221 个 口径 × 范围 的数字在 [rival_summary_treatment.csv](rival_summary_treatment.csv)，各类事件的逐年数量在 [rival_summary_events_by_year.csv](rival_summary_events_by_year.csv)。

| 口径 | 范围 | 每年受处理的公司比例 | 曾受处理的公司 | 其中制造业 | 干净事件 |
|---|---|---|---|---|---|
| `ma_riv` | `k5` | 1.3% | 1,130 | 375 | 1,117 |
| `ma_riv` | `k10` | 3.7% | 2,479 | 813 | 2,424 |
| `ma_riv` | `k10t` | 3.3% | 2,207 | 649 | 2,160 |
| `ma_riv` | `k20` | 8.9% | 4,344 | 1,458 | 3,840 |
| `ma_riv` | `k20t` | 7.3% | 3,593 | 1,028 | 3,103 |
| `ma_riv` | `tnic3` | 40.0% | 6,972 | 2,575 | 1,596 |
| `ma_riv50` | `k10` | 8.1% | 4,281 | 1,432 | 3,910 |
| `ma_riv50` | `k10t` | 7.4% | 3,872 | 1,192 | 3,479 |
| `ma_rivt` | `k10t` | 11.4% | 4,675 | 1,596 | 3,322 |
| `ma_hor` | `k5t` | 8.0% | 4,309 | 1,463 | 3,856 |
| `ma_hor` | `k10t` | 14.6% | 5,684 | 2,003 | 3,953 |
| `ma_sic` | `k5t` | 8.4% | 4,557 | 1,758 | 3,923 |
| `ma_sic` | `k10t` | 15.1% | 5,882 | 2,246 | 3,915 |
| `ma_strat` | `k3t` | 9.6% | 5,225 | 2,080 | 4,627 |
| `ma_any` | `k1` | 4.4% | 3,232 | 1,210 | 3,222 |
| `ma_any` | `k3` | 12.4% | 6,159 | 2,389 | 5,274 |
| `ma_any` | `k5` | 19.7% | 7,444 | 2,918 | 4,954 |
| `ma_any` | `k10` | 34.6% | 8,741 | 3,465 | 3,029 |
| `ma_fin` | `k10t` | 5.3% | 2,869 | 642 | 2,496 |
| `mc_any` | `k10t` | 4.8% | 3,356 | 1,090 | 3,301 |
| `mc_riv50` | `k10t` | 0.9% | 798 | 308 | 798 |
| `mc_riv` | `k20` | 1.1% | 900 | 347 | 902 |
| `bk` | `k10t` | 5.7% | 3,485 | 1,389 | 3,077 |
| `dx` | `k10t` | 10.8% | 9,329 | 3,488 | 7,258 |
| `mx` | `k10t` | 27.7% | 13,155 | 4,536 | 6,115 |

怎么读这张表：

- 严格口径 `ma_riv` 在 `k10`、`k20` 下，每家受处理的公司通常只受处理一次，干净事件有两三千个，适合做 0/1 处理变量。
- 宽口径 `ma_any` 在 `k10` 及以上，三分之一以上的公司每年都受处理，干净事件反而变少；只适合用 `k1`、`k3`、`k5`，更大的范围应改用强度指标。
- 事件分散在各年：`ma_riv_k10` 每年有 88–259 家公司受处理（制造业 21–93 家），不集中在某一两年。

## 强度指标

`rival_measures_<对齐>` 是长表，每行是 公司 × 年 × 口径 × 范围（只有有事件的行）：

| 列 | 含义 |
|---|---|
| `n`, `n_tgt` | 事件数、涉及的对手个数 |
| `min_rank` | 被收购对手中最靠前的排名 |
| `sim`, `sim_sh` | 被收购对手的相似度之和，及其占范围内全部对手相似度的比例 |
| `sale_sh` | 被收购对手的销售额占"focal + 范围内全部对手"销售额的比例 |
| `dhhi` | 模拟的 HHI 变化 = 2 × 目标份额 × 买方份额（只在买方也在范围内时计算） |
| `relsize_max` | 被收购对手相对 focal 的最大规模（销售额之比） |
| `deal_value` | 交易金额合计（百万；币种见事件表的 `currency`，99% 为美元） |

范围大时（`k50`、`k100`、`tnic3`）几乎每家公司每年都有事件，0/1 处理变量没有区分度，应改用 `sim_sh`、`sale_sh` 这类连续指标。

## stacked DID 样本

`rival_stata/stacked_<口径>_<范围>_w3.dta` 是现成的 stacked 样本（事件前后各 3 年）：

- 每个事件年份（`cohort`）一个子样本。
- 处理组：当年有事件，且前后 3 年内没有别的事件年份的公司。
- 对照组：窗口内没有任何事件的公司。
- 只保留整个窗口都在数据覆盖期内的 cohort（Capital IQ 口径为 2005–2020）。
- 列：`cohort`, `gvkey`, `year`, `rel_time`, `treated`, `post`, `n_event`, `n_obs`，以及 fluidity、HHI、行业、规模等。

现成的 13 个：严格口径 `ma_riv` 的 `k10`、`k10t`、`k20`、`k20t`；放宽口径 `ma_riv50_k10t`、`ma_rivt_k10t`、`ma_hor_k5t`、`ma_sic_k5t`、`ma_any_k1`；对照与安慰剂 `ma_fin_k10t`、`mc_any_k10t`；破产与退出 `bk_k10t`、`dx_k10t`。其他组合用命令行生成（Python），或在 Stata 中调用 `rival_stack`（见 `code/stata/09_stacked_export.do`）：

```bash
python code/python/rival_tools.py stack --family ma_hor --scope k10t --window 3 --out stacked_ma_hor_k10t.dta
```

## 用法示例

Stata，stacked DID（`reghdfe` 需先安装：`ssc install ftools` 和 `ssc install reghdfe`）：

```stata
use rival_stata/stacked_ma_riv_k10_w3.dta, clear
egen firm_c = group(cohort gvkey)
egen year_c = group(cohort year)
gen treat_post = treated * post
reghdfe prodmktfluid treat_post, absorb(firm_c year_c) cluster(gvkey)

* 事件研究（以事件前一年为基期）
gen ev = rel_time + 3
reghdfe prodmktfluid ib2.ev#1.treated, absorb(firm_c year_c) cluster(gvkey)
```

Stata，把处理变量并到自己的公司-年份数据上（gvkey 在这里是数值型）：

```stata
merge 1:1 gvkey year using rival_stata/rival_panel_ev_cal.dta, ///
    keepusing(ma_riv_k10 ma_riv_k10_g ma_riv_k20 mc_any_k10t bk_k10t prodmktfluid) keep(master match)
gen treat = ma_riv_k10 > 0 if !missing(ma_riv_k10)
```

Python，自定义口径（对暴露长表的任意 SQL 筛选条件；在项目根目录下运行）：

```python
import sys; sys.path.insert(0, "code/python")
from rival_tools import treatment, custom_treatment, stacked, to_dta

t = treatment("ma_riv", "k10")          # 现成口径，含强度指标
c = custom_treatment("etype = 'ma' AND valid AND NOT focal_is_acq "
                     "AND tgt_rank <= 10 AND acq_rank <= 20 "       # 目标在前 10，买方在前 20
                     "AND tgt_sale >= 0.1 * focal_sale "            # 目标规模至少是 focal 的 10%
                     "AND rank_lag = 1 AND tgt_exit_confirmed")     # 更严格的事件筛选
s = stacked(treat=c, window=3)
to_dta(s, "stacked_custom.dta")
```

暴露长表 `rival_exposures` 的主要列：

| 列 | 含义 |
|---|---|
| `gvkey`, `event_id`, `tgt_gvkey` | focal 公司、事件、目标公司 |
| `tgt_rank`, `tgt_score`, `tgt_tnic3` | 目标公司在 focal 对手中的排名、相似度、是否 TNIC-3 同行 |
| `acq_rank`, `acq_score`, `acq_rank_t`, `acq_tnic3` | 买方在 focal 对手中的排名、相似度；`acq_rank_t` 只在买方是 TNIC-3 同行时有值 |
| `focal_rank_in_tgt` | 反过来，focal 在目标公司的对手中排第几 |
| `focal_is_acq` | focal 自己是买方 |
| `etype`, `valid`, `buyer_class`, `horizontal_tnic3`, `same_sic3`, `post_exit`, `rank_lag` | 事件属性（同事件表） |
| `focal_sale`, `tgt_sale`, `acq_sale`, `deal_value`, `pct_acquired` | 规模 |
| `ann_date`, `ev_date`, `yr_ann_cal`, `yr_ann_fis`, `yr_ev_cal`, `yr_ev_fis` | 日期和四种对齐方式下的事件年份 |

## 注意事项

识别方面：

1. **并购浪潮。** 并购往往集中发生在受冲击的行业，而行业冲击本身也可能影响结果变量。建议加行业 × 年份固定效应，用取消交易（`mc_*`）做安慰剂，并检验事前趋势。
2. **fluidity 可能受机械影响。** Fluidity 是用其他公司 10-K 词汇的变化计算的。对手被收购后不再提交 10-K，它的词从词库中消失，本身就可能改变 focal 的 fluidity。事件当年的变化要谨慎解读，建议重点看 t+1 及以后。
3. **剂量反应。** 效应应该随排名递减（Top-3 > Top-10 > Top-50）。也可以用"排名刚好在 K 之外"的对手被收购作对照：例如 `ma_any_k20 > 0 & ma_any_k10 == 0`。
4. **先定主定义。** 口径很多，建议在跑回归之前先定下主定义（例如 `ma_riv_k10` 或 `ma_riv_k10t`），其余作为稳健性检验。

数据方面：

5. **严格口径会漏掉一部分横向并购。** `ma_riv` 和 `ma_hor` 要求买方是 TNIC 里的美国上市公司。以下情况识别不到：
   - 买方是外国公司或私营公司（如拜耳收购孟山都）；
   - Capital IQ 登记的买方是上市公司的子公司（如 Verizon 通过 Cellco Partnership 收购 Alltel）；
   - 买方与目标的 10-K 文本相似度低（如宣伟收购威士伯，TNIC 相似度低于阈值）。`ma_sic` 口径可以补上一部分。
6. **Capital IQ 数据从 2002 年开始。** 2002 年以前受过处理的公司会被当作未受处理。
7. **`mx` 在 2002 年以前无法排除 focal 自己是买方的情况**（那时没有买方信息）。
8. **TNIC 中母子公司可能同时出现**（如 United Airlines Holdings 和 United Airlines Inc），各占一个对手名额。
9. **销售份额**用 Compustat 的 `sale`（1998 年起），少数以加元报告的公司没有换算。
10. **CRSP 困境退市的原因代码**（`BKPY`、`FING`、`INSC`、`LP`、`DELQ` 等）是按代码含义归类的，原始代码保留在事件表的 `tgt_crsp_delaction`、`tgt_crsp_delreason` 中，使用前建议对照 CRSP 文档确认。

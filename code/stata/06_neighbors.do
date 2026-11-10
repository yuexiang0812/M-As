*==============================================================================
* 06_neighbors.do —— TNIC 近邻表：每个公司-年份的 Top-100 对手和全部 TNIC-3 同行
*（对应 Python：code/python/build_rival_events.py 的 stage_neighbors，以及 stage_exposures 中提取
*  收购方-目标相似度的部分）
*
* 输入
*   raw/dropbox_dataset/tnic_all/tnic_all_data/tnicallYYYY.txt   TNIC 全配对（每年一个，共约 10 亿行）
*   stata_build/src/tnic3_YYYY.dta                                 TNIC-3 配对
*   stata_build/stage/acquirers_base.dta                           需要提取相似度的 目标-收购方 配对
* 输出（stata_build/nb/）
*   nb_YYYY.dta     近邻表：year gvkey rival rival_rank score in_tnic3
*   pp_YYYY.dta     目标-收购方 配对在全配对中的相似度（可能为 0）
*   market.dta      每个公司-年份的"市场"汇总（各范围内对手的相似度之和、销售额之和）
*
* 规则
*   - 对每家公司（gvkey1），把所有相似度为正的其他公司按相似度从高到低排名；
*     相似度相同时按对方 gvkey 从小到大，保证结果可重复
*   - 保留排名前 100 的对手，另外保留排名在 100 以外但属于 TNIC-3 同行的对手
*   - 相似度按单精度（float）读入，与 Python 流程相同（排名只取决于大小顺序）
*
* 耗时：每年读入一个 0.3-1.4 GB 的文本，36 年合计约 1-2 小时
*==============================================================================

local TA "$RAW/dropbox_dataset/tnic_all/tnic_all_data"

* 需要提取相似度的 目标-收购方 配对（按排名年份）
use rank_year tgt_gvkey acq_gvkey using "$BUILD/stage/acquirers_base.dta" if !missing(acq_gvkey), clear
duplicates drop
rename (tgt_gvkey acq_gvkey) (gvkey1 gvkey2)
assert gvkey1 != gvkey2
save "$BUILD/stage/pairs_needed.dta", replace

* 对手的销售额（按日历年）
use gvkey y sale using "$BUILD/base/fy.dta", clear
rename (gvkey y) (rival year)
tempfile fy_rival
save `fy_rival'

local mfiles
forvalues y = $TNIC_Y0/$TNIC_Y1 {
    timer clear 2
    timer on 2

    * 本年需要提取相似度的配对
    use rank_year gvkey1 gvkey2 using "$BUILD/stage/pairs_needed.dta" if rank_year == `y', clear
    drop rank_year
    local npairs = _N
    tempfile pairs
    save `pairs', emptyok

    *--------------------------------------------------------------------------
    * 1. 读入本年的全配对（只读前三列：score gvkey1 gvkey2）
    *--------------------------------------------------------------------------
    import delimited using "`TA'/tnicall`y'.txt", delimiters(tab) varnames(1) case(lower) ///
        colrange(1:3) asfloat clear
    ref_check tnicall_rows_`y' `=_N'
    confirm numeric variable score gvkey1 gvkey2
    drop if gvkey1 == gvkey2                        // 去掉公司自身（自身配对没有相似度）
    assert !missing(score)

    *--------------------------------------------------------------------------
    * 2. 标记 TNIC-3 同行；每个 TNIC-3 配对都应出现在全配对中
    *--------------------------------------------------------------------------
    merge 1:1 gvkey1 gvkey2 using "$BUILD/src/tnic3_`y'.dta", gen(_m3)
    assert _m3 != 2
    gen byte in_tnic3 = _m3 == 3
    drop _m3

    *--------------------------------------------------------------------------
    * 3. 提取 目标-收购方 配对的相似度（包括相似度为 0 的配对）
    *--------------------------------------------------------------------------
    if `npairs' > 0 {
        merge 1:1 gvkey1 gvkey2 using `pairs', gen(_mp)
        drop if _mp == 2                            // 配对不在全配对中（如买方当年不在 TNIC）：相似度缺失
        preserve
        keep if _mp == 3
        keep gvkey1 gvkey2 score
        rename (gvkey1 gvkey2 score) (tgt_gvkey acq_gvkey acq_tgt_score)
        save "$BUILD/nb/pp_`y'.dta", replace emptyok
        restore
        drop _mp
    }

    *--------------------------------------------------------------------------
    * 4. 排名：只排相似度为正的配对
    *--------------------------------------------------------------------------
    drop if score <= 0
    count if in_tnic3
    ref_check tnic3_pairs_`y' `r(N)'               // TNIC-3 配对的相似度都为正
    gen float _negscore = -score
    sort gvkey1 _negscore gvkey2
    by gvkey1: gen long rival_rank = _n
    keep if rival_rank <= $MAX_RANK | in_tnic3
    drop _negscore

    * 信息：TNIC-3 同行通常恰好是相似度最高的前 n 个；少数公司因剔除上下游关系而不连续
    bysort gvkey1: egen _mx = max(cond(in_tnic3, rival_rank, .))
    by gvkey1: egen _nt = total(in_tnic3)
    by gvkey1: gen byte _f = _n == 1
    quietly count if _f & _nt > 0 & _mx != _nt
    local noncontig = r(N)
    quietly count if _f
    local nfirms = r(N)
    drop _mx _nt _f

    rename (gvkey1 gvkey2) (gvkey rival)
    gen int year = `y'
    keep year gvkey rival rival_rank score in_tnic3
    order year gvkey rival rival_rank score in_tnic3
    sort gvkey rival_rank
    isid gvkey rival
    ref_check nb_rows_`y' `=_N'
    compress
    save "$BUILD/nb/nb_`y'.dta", replace

    *--------------------------------------------------------------------------
    * 5. 市场汇总：范围内对手的相似度之和、销售额之和、TNIC-3 同行数
    *    求和时保留 SQL 的语义：组内全部缺失 → 结果缺失（而不是 0）
    *--------------------------------------------------------------------------
    merge m:1 rival year using `fy_rival', keep(master match) nogen keepusing(sale)
    gen double _s = score
    gen double sim_tnic3  = _s   if in_tnic3
    gen double sale_tnic3 = sale if in_tnic3
    gen long n_tnic3 = in_tnic3
    local sums sim_tnic3 sale_tnic3
    local cnts n_tnic3
    local ord  n_tnic3 sim_tnic3 sale_tnic3
    foreach k of global KS {
        gen double sim_k`k'   = _s   if rival_rank <= `k'
        gen double sale_k`k'  = sale if rival_rank <= `k'
        gen long   n_k`k't    = rival_rank <= `k' & in_tnic3
        gen double sim_k`k't  = _s   if rival_rank <= `k' & in_tnic3
        gen double sale_k`k't = sale if rival_rank <= `k' & in_tnic3
        local sums `sums' sim_k`k' sale_k`k' sim_k`k't sale_k`k't
        local cnts `cnts' n_k`k't
        local ord  `ord' sim_k`k' sale_k`k' n_k`k't sim_k`k't sale_k`k't
    }
    local csums
    foreach v of local sums {
        gen byte c_`v' = !missing(`v')
        local csums `csums' c_`v'
    }
    collapse (sum) `sums' `cnts' `csums', by(year gvkey)
    sum_keep_missing `sums'
    order year gvkey `ord'
    tempfile m`y'
    save `m`y''
    local mfiles `mfiles' `m`y''

    timer off 2
    quietly timer list 2
    di as txt "  `y'：" as res %6.0fc `nfirms' as txt " 家公司；TNIC-3 排名不连续的公司 " as res `noncontig' ///
        as txt "；用时 " as res %5.1f r(t2) / 60 as txt " 分钟"
}

clear
append using `mfiles'
isid gvkey year
sort gvkey year
ref_check market_rows `=_N'
compress
label data "每个公司-年份的对手汇总：TNIC-3 同行数，各范围内对手的相似度之和、销售额之和"
save "$BUILD/nb/market.dta", replace

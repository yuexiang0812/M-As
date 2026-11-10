*==============================================================================
* 08_panel.do —— 强度指标长表 和 公司-年份面板（四种年份对齐方式各一份）
*（对应 Python：code/python/build_rival_events.py 的 stage_panel）
*
* 输出（stata_build/meas/）
*   rival_measures_<v>.dta   强度指标长表：gvkey × year × 口径(family) × 范围(scope)，只含有事件的行
*   rival_panel_<v>.dta      公司-年份面板：188,422 行 × 484 列
*   其中 <v> = ev_fis / ev_cal / ann_fis / ann_cal（完成日或公告日 × 财年或日历年）
*
* 范围（scope）——对手按 TNIC 全配对相似度排名
*   k1 … k100     排名前 K 的对手
*   k1t … k100t   排名前 K 且属于 TNIC-3 同行
*   tnic3         全部 TNIC-3 同行
*
* 口径（family）——对暴露行的筛选；所有并购口径都剔除 focal 自己是买方的交易
*   ma_any    对手被收购（已完成的控制权收购），买方不限
*   ma_strat  买方是经营性公司（不含纯财务投资者）
*   ma_fin    买方是纯财务投资者（对照组：对手换了所有者但没有消失）
*   ma_sic    买方与目标同属 SIC 三位行业
*   ma_hor    买方与目标互为 TNIC-3 同行
*   ma_rivt   买方是 focal 的 TNIC-3 同行（任意排名）
*   ma_riv50  买方在 focal 的前 50 名对手里
*   ma_riv    买方与目标都在 focal 的同一范围内（严格口径：两个对手合并）
*   mc_any / mc_rivt / mc_riv50 / mc_riv   安慰剂：同样的定义，但交易最终被取消
*   bk        对手申请破产（Capital IQ）
*   mx        对手因并购退市（CRSP/Compustat，自 1989 年起）
*   dx        对手因困境退市（CRSP/Compustat，自 1989 年起）
*
* 强度指标（每个 focal × 年 × 口径 × 范围）
*   n            事件数（暴露行数）            n_tgt     涉及的不同对手个数
*   min_rank     被收购对手中最靠前的排名      sim       被收购对手的相似度之和
*   sim_sh       被收购对手相似度 / 范围内全部对手相似度之和
*   sale_sh      被收购对手销售额 / (focal 销售额 + 范围内全部对手销售额)
*   dhhi         模拟的 HHI 变化 = 2 × 目标份额 × 买方份额（只在买方也在范围内时计算）
*   relsize_max  被收购对手相对 focal 的最大规模（销售额之比）
*   deal_value   交易金额合计（百万，交易货币）
*   求和时：全部为缺失 → 缺失（SQL 语义）
*
* 面板变量
*   <口径>_<范围>      当年事件数；数据未覆盖的年份为缺失（Capital IQ 口径 2002 年前，退市口径 1989 年前），
*                     覆盖期内没有事件为 0
*   <口径>_<范围>_g    首次事件年份（所有年份中最早的，包括 2023 年以后的事件）；从未受处理为缺失
*   own_acq_n 等      focal 自己的并购活动（2002 年起）
*==============================================================================

local SCOPES k1 k3 k5 k10 k20 k50 k100 k1t k3t k5t k10t k20t k50t k100t tnic3
local FAMS   ma_any ma_strat ma_fin ma_sic ma_hor ma_rivt ma_riv50 ma_riv mc_any mc_rivt mc_riv50 mc_riv bk mx dx
local scopeacq ma_riv mc_riv          // 买方须与目标在同一范围内的口径（没有 k1、k1t 两个范围）

local p_ma_any   `"etype == "ma" & valid == 1 & focal_is_acq == 0"'
local p_ma_strat `"etype == "ma" & valid == 1 & focal_is_acq == 0 & inlist(buyer_class, "strategic", "mixed")"'
local p_ma_fin   `"etype == "ma" & valid == 1 & focal_is_acq == 0 & buyer_class == "financial""'
local p_ma_sic   `"etype == "ma" & valid == 1 & focal_is_acq == 0 & same_sic3 == 1"'
local p_ma_hor   `"etype == "ma" & valid == 1 & focal_is_acq == 0 & horizontal_tnic3 == 1"'
local p_ma_rivt  `"etype == "ma" & valid == 1 & focal_is_acq == 0 & acq_tnic3 == 1"'
local p_ma_riv50 `"etype == "ma" & valid == 1 & focal_is_acq == 0 & acq_rank <= 50"'
local p_ma_riv   `"etype == "ma" & valid == 1 & focal_is_acq == 0"'
local p_mc_any   `"etype == "ma_cancelled" & valid == 1 & focal_is_acq == 0"'
local p_mc_rivt  `"etype == "ma_cancelled" & valid == 1 & focal_is_acq == 0 & acq_tnic3 == 1"'
local p_mc_riv50 `"etype == "ma_cancelled" & valid == 1 & focal_is_acq == 0 & acq_rank <= 50"'
local p_mc_riv   `"etype == "ma_cancelled" & valid == 1 & focal_is_acq == 0"'
local p_bk       `"etype == "bankruptcy" & valid == 1"'
local p_mx       `"etype == "reg_ma" & focal_is_acq == 0"'
local p_dx       `"etype == "reg_distress""'
foreach f of local FAMS {
    local cov_`f' 2002
}
local cov_mx 1989
local cov_dx 1989

* 范围的参数：K 和是否要求 TNIC-3
foreach sc of local SCOPES {
    if "`sc'" == "tnic3" {
        local k_`sc' 999999
        local t_`sc' 1
    }
    else if substr("`sc'", -1, 1) == "t" {
        local k_`sc' = substr("`sc'", 2, strlen("`sc'") - 2)
        local t_`sc' 1
    }
    else {
        local k_`sc' = substr("`sc'", 2, .)
        local t_`sc' 0
    }
}

*------------------------------------------------------------------------------
* 每个范围的"市场"：focal 在该范围内全部对手的相似度之和、销售额之和（排名年份）
*------------------------------------------------------------------------------
foreach sc of local SCOPES {
    use gvkey year sim_`sc' sale_`sc' using "$BUILD/nb/market.dta", clear
    rename (year sim_`sc' sale_`sc') (rank_year m_sim m_sale)
    save "$BUILD/meas/mkt_`sc'.dta", replace
}

*------------------------------------------------------------------------------
* 面板的基础部分：TNIC 公司-年份 + fluidity + HHI + Compustat（同一日历年取财年结束日最晚的一行）
*------------------------------------------------------------------------------
use gvkey year tnic3tsimm tnic3hhi using "$BUILD/src/tnic3_hhi.dta", clear
merge 1:1 gvkey year using "$BUILD/src/fluidity.dta", keep(master match) nogen keepusing(prodmktfluid)
merge 1:1 gvkey year using "$BUILD/nb/market.dta", keep(master match) nogen keepusing(n_tnic3 sim_tnic3 sale_tnic3)
replace n_tnic3 = 0 if missing(n_tnic3)
merge 1:1 gvkey year using "$BUILD/base/funda1.dta", keep(master match) nogen
merge m:1 gvkey using "$BUILD/base/comp_hdr.dta", keep(master match) nogen keepusing(conm sic_hdr)
gen sic = real(sich)
replace sic = sic_hdr if missing(sic)
gen sic3 = floor(sic / 10)
gen sic2 = floor(sic / 100)
gen byte manuf = inrange(sic, 2000, 3999) if !missing(sic)
gen fyr_n = real(fyr)
drop fyr sich sic_hdr
rename fyr_n fyr
order gvkey year conm prodmktfluid tnic3hhi tnic3tsimm n_tnic3 sim_tnic3 sale_tnic3 sic sic3 sic2 manuf ///
    datadate fyear fyr at sale ceq seq che lt re ib xrd xint txditc txdi pstk pstkl pstkrv prstkc csho ///
    prcc_f dvpsx_f curcd exchg cik
assert c(k) == 38
isid gvkey year
save "$BUILD/meas/panel_base.dta", replace

*------------------------------------------------------------------------------
* 变量标签（英文，与 Python 版导出的 .dta 相同）
*------------------------------------------------------------------------------
local lab_ma_any   "rival acquired (completed control deal), any buyer"
local lab_ma_strat "rival acquired by an operating company"
local lab_ma_fin   "rival acquired by a financial buyer"
local lab_ma_sic   "rival acquired by a buyer in the same SIC3"
local lab_ma_hor   "rival acquired by its TNIC-3 peer"
local lab_ma_rivt  "rival acquired by a TNIC-3 peer of focal"
local lab_ma_riv50 "rival acquired by a top-50 rival of focal"
local lab_ma_riv   "rival acquired by another rival of focal"
local lab_mc_any   "placebo: cancelled control bid for rival"
local lab_mc_rivt  "placebo: cancelled bid by TNIC-3 peer of focal"
local lab_mc_riv50 "placebo: cancelled bid by top-50 rival"
local lab_mc_riv   "placebo: cancelled bid by another rival"
local lab_bk       "rival bankruptcy filing (Capital IQ)"
local lab_mx       "rival delisted via M&A (CRSP/Compustat)"
local lab_dx       "rival distress delisting (CRSP/Compustat)"
foreach sc of local SCOPES {
    if "`sc'" == "tnic3"   local slab_`sc' "all TNIC-3 peers"
    else if `t_`sc''       local slab_`sc' "top-`k_`sc'' & TNIC-3 peers"
    else                   local slab_`sc' "top-`k_`sc'' rivals"
}

*==============================================================================
* 四种年份对齐方式
*==============================================================================
foreach v in ev_fis ev_cal ann_fis ann_cal {
    timer clear 3
    timer on 3
    local timing = substr("`v'", 1, strpos("`v'", "_") - 1)
    local align  = substr("`v'", strpos("`v'", "_") + 1, .)

    use gvkey tgt_gvkey rank_year tgt_rank tgt_score tgt_tnic3 acq_rank acq_rank_t acq_tnic3 focal_is_acq ///
        etype valid buyer_class horizontal_tnic3 same_sic3 focal_sale tgt_sale acq_sale deal_value yr_`v' ///
        using "$BUILD/stage/rival_exposures.dta", clear
    rename yr_`v' yr
    tempfile X
    save `X'

    *--------------------------------------------------------------------------
    * 强度指标：每个 口径 × 范围 分别汇总
    *--------------------------------------------------------------------------
    local rfiles
    foreach f of local FAMS {
        foreach sc of local SCOPES {
            local r_`f'_`sc'                         // 清空上一轮的记录
        }
        use `X' if (`p_`f'') & yr >= `cov_`f'', clear
        foreach sc of local SCOPES {
            local isacq : list f in scopeacq
            if `isacq' & inlist("`sc'", "k1", "k1t") continue
            local k = `k_`sc''
            local t = `t_`sc''
            * 买方也在范围内：TNIC-3 范围看买方作为 TNIC-3 同行的排名，否则看买方的排名
            local acqin "((`t' == 1 & acq_rank_t <= `k') | (`t' == 0 & acq_rank <= `k'))"
            preserve
            quietly keep if tgt_rank <= `k' & (`t' == 0 | tgt_tnic3 == 1)
            if `isacq' quietly keep if `acqin'
            if _N > 0 {
                quietly merge m:1 gvkey rank_year using "$BUILD/meas/mkt_`sc'.dta", keep(master match) nogen
                gen double t_sim     = tgt_score
                gen double t_sim_sh  = tgt_score / m_sim
                gen double _mkt      = focal_sale + cond(missing(m_sale), 0, m_sale)
                quietly replace _mkt = . if _mkt == 0
                gen double t_sale_sh = tgt_sale / _mkt
                gen double t_dhhi    = 2 * (tgt_sale / _mkt) * (acq_sale / _mkt) if `acqin'
                gen double t_relsize = tgt_sale / cond(focal_sale == 0, ., focal_sale)
                gen double t_deal    = deal_value
                gen byte c_sim_sh     = !missing(t_sim_sh)
                gen byte c_sale_sh    = !missing(t_sale_sh)
                gen byte c_dhhi       = !missing(t_dhhi)
                gen byte c_deal_value = !missing(t_deal)
                gen byte _one = 1
                bysort gvkey yr tgt_gvkey: gen byte _ftgt = _n == 1
                keep gvkey yr tgt_rank _one _ftgt t_* c_*
                collapse (sum) n = _one n_tgt = _ftgt sim = t_sim sim_sh = t_sim_sh sale_sh = t_sale_sh ///
                    dhhi = t_dhhi deal_value = t_deal c_sim_sh c_sale_sh c_dhhi c_deal_value ///
                    (min) min_rank = tgt_rank (max) relsize_max = t_relsize, by(gvkey yr)
                sum_keep_missing sim_sh sale_sh dhhi deal_value
                rename yr year
                gen family = "`f'"
                gen scope  = "`sc'"
                order gvkey year family scope n n_tgt min_rank sim sim_sh sale_sh dhhi relsize_max deal_value
                tempfile r_`f'_`sc'
                quietly save `r_`f'_`sc''
                local rfiles `rfiles' `r_`f'_`sc''
            }
            restore
        }
    }

    clear
    append using `rfiles'
    isid gvkey year family scope
    sort family scope gvkey year
    ref_check meas_rows_`v' `=_N'
    compress
    label data "强度指标长表（`v'）：gvkey × year × 口径 × 范围"
    save "$BUILD/meas/rival_measures_`v'.dta", replace

    * 首次事件年份：每个 gvkey × 口径 × 范围 的最早事件年份
    keep gvkey year family scope
    collapse (min) g = year, by(gvkey family scope)
    gen combo = family + "_" + scope
    drop family scope
    reshape wide g, i(gvkey) j(combo) string
    tempfile gwide
    save `gwide'

    *--------------------------------------------------------------------------
    * focal 自己的并购活动，按同样的口径对齐年份
    *--------------------------------------------------------------------------
    use gvkey role ann_date ev_date deal_value using "$BUILD/stage/own_events.dta", clear
    if "`timing'" == "ev" gen _d = ev_date
    else                  gen _d = ann_date
    gen int _y0 = year(_d)
    preserve
    use gvkey y fyr using "$BUILD/base/fy.dta", clear
    rename y _y0
    tempfile fyo
    save `fyo'
    restore
    merge m:1 gvkey _y0 using `fyo', keep(master match) nogen
    merge m:1 gvkey using "$BUILD/base/fyr_mode.dta", keep(master match) nogen
    gen _fm = cond(!missing(fyr), fyr, cond(!missing(fyr_mode), fyr_mode, 12))
    if "`align'" == "fis" gen int year = _y0 + (month(_d) > _fm)
    else                  gen int year = _y0
    gen byte _acq = role == "acq"
    gen byte _div = role == "div"
    gen byte _tgt = role == "tgt"
    gen double _val = deal_value if role == "acq"
    collapse (sum) own_acq_n = _acq own_acq_val = _val own_div_n = _div own_tgt_n = _tgt, by(gvkey year)
    tempfile own
    save `own'

    *--------------------------------------------------------------------------
    * 面板：基础部分 + 自己的并购活动 + 各 口径 × 范围 的事件数 + 首次事件年份
    *--------------------------------------------------------------------------
    use "$BUILD/meas/panel_base.dta", clear
    merge 1:1 gvkey year using `own', keep(master match) nogen
    foreach w in own_acq_n own_acq_val own_div_n own_tgt_n {
        quietly replace `w' = 0 if missing(`w') & year >= 2002
        quietly replace `w' = . if year < 2002
    }
    recast int own_acq_n own_div_n own_tgt_n

    local combos
    foreach f of local FAMS {
        local isacq : list f in scopeacq
        foreach sc of local SCOPES {
            if `isacq' & inlist("`sc'", "k1", "k1t") continue
            local c `f'_`sc'
            local combos `combos' `c'
            if "`r_`c''" != "" {
                quietly merge 1:1 gvkey year using `r_`c'', keep(master match) nogen keepusing(n)
                rename n `c'
            }
            else {
                gen `c' = .
            }
            quietly replace `c' = 0 if missing(`c') & year >= `cov_`f''
            quietly replace `c' = . if year < `cov_`f''
            recast int `c'
            local L "# `lab_`f''; `slab_`sc''"
            local L = usubstr("`L'", 1, 80)               // Stata 变量标签最长 80 个字符
            label variable `c' "`L'"
        }
    }

    quietly merge m:1 gvkey using `gwide', keep(master match) nogen
    foreach c of local combos {
        capture confirm variable g`c'
        if _rc {
            gen int `c'_g = .
        }
        else {
            rename g`c' `c'_g
            recast int `c'_g
        }
        local f = substr("`c'", 1, strrpos("`c'", "_") - 1)
        local sc = substr("`c'", strrpos("`c'", "_") + 1, .)
        local L "first year: `lab_`f''; `slab_`sc''"
        local L = usubstr("`L'", 1, 80)
        label variable `c'_g "`L'"
    }
    * 检查：不应剩下不在组合清单中的首次年份变量
    capture ds gma_* gmc_* gbk_* gmx_* gdx_*
    if _rc == 0 {
        di as err "  多余的变量：`r(varlist)'"
        exit 9
    }
    local gvars
    foreach c of local combos {
        local gvars `gvars' `c'_g
    }
    order gvkey year conm prodmktfluid tnic3hhi tnic3tsimm n_tnic3 sim_tnic3 sale_tnic3 sic sic3 sic2 manuf ///
        datadate fyear fyr at sale ceq seq che lt re ib xrd xint txditc txdi pstk pstkl pstkrv prstkc csho ///
        prcc_f dvpsx_f curcd exchg cik own_acq_n own_acq_val own_div_n own_tgt_n `combos' `gvars'

    assert c(k) == 484
    isid gvkey year
    sort gvkey year
    ref_check panel_rows_`v' `=_N'
    ref_check panel_cols_`v' `=c(k)'
    if "`v'" == "ev_fis" {
        foreach c in ma_riv_k10 ma_riv_k10t ma_riv_k20 ma_riv50_k10t ma_rivt_k10t ma_hor_k5t ma_any_k1 ///
                     mc_any_k10t bk_k10t dx_k10t {
            count if `c' > 0 & !missing(`c')
            ref_check panel_treated_`c' `r(N)'
        }
    }
    * 标签
    label variable gvkey "Compustat gvkey (focal firm)"
    label variable year "TNIC year = calendar year of fiscal year end"
    label variable conm "company name (Compustat)"
    label variable prodmktfluid "product market fluidity (Hoberg-Phillips-Prabhala)"
    label variable tnic3hhi "TNIC-3 HHI"
    label variable tnic3tsimm "TNIC-3 total similarity"
    label variable n_tnic3 "number of TNIC-3 peers"
    label variable sim_tnic3 "sum of raw similarity scores over TNIC-3 peers"
    label variable sale_tnic3 "sum of sales of TNIC-3 peers"
    label variable sic "SIC code (historical if available, else header)"
    label variable sic3 "3-digit SIC"
    label variable sic2 "2-digit SIC"
    label variable manuf "manufacturing (SIC 2000-3999)"
    label variable own_acq_n "# completed control acquisitions by focal (any target)"
    label variable own_acq_val "total value of focal's completed control acquisitions (\$m)"
    label variable own_div_n "# completed divestitures of units by focal"
    label variable own_tgt_n "# control bids for focal announced"
    compress
    label data "公司-年份面板（`v'）：竞争对手事件的处理变量与首次事件年份"
    save "$BUILD/meas/rival_panel_`v'.dta", replace

    timer off 3
    quietly timer list 3
    di as txt "  `v'：面板 " as res %9.0fc _N as txt " 行 × " as res c(k) as txt " 列，用时 " ///
        as res %5.1f r(t3) / 60 as txt " 分钟"
}

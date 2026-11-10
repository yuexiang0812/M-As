*==============================================================================
* 09_stacked_export.do —— stacked DID 样本、汇总统计、导出最终数据集
*（对应 Python：code/python/build_rival_events.py 的 stage_export，以及 rival_tools.py 的 stacked()）
*
* 输出（stata_output/，文件名与 Python 版的 rival_stata/ 相同）
*   rival_panel_<v>.dta             公司-年份面板（4 个）
*   rival_measures_<v>.dta          强度指标长表（4 个；Python 版只导出了 ev_fis 一个）
*   rival_events.dta                事件表
*   rival_acquirers.dta             买方表
*   rival_exposures_ma.dta          暴露长表：并购类事件（ma、ma_cancelled、ma_pending）
*   rival_exposures_bk.dta          暴露长表：破产
*   rival_exposures_reg.dta         暴露长表：退市（reg_ma、reg_distress）
*   stacked_<口径>_<范围>_w3.dta    现成的 stacked DID 样本（13 个）
*   rival_summary_treatment.csv     各 口径 × 范围 的处理频率
*   rival_summary_events_by_year.csv 各类事件的逐年数量
*
* 说明：与 Python 版导出的 .dta 一样，字符串截断到 244 个字符（只影响公告标题和很长的买方名单）
*==============================================================================

local MEAS  "$BUILD/meas/rival_measures_ev_fis.dta"
local PANEL "$BUILD/meas/rival_panel_ev_fis.dta"

*------------------------------------------------------------------------------
* 1. stacked DID 样本（按完成日、财年对齐；窗口 ±3 年；处理组只用"干净事件"）
*    其他组合可以同样调用 rival_stack，例如：
*      rival_stack, family(ma_hor) scope(k10t) window(3) cov(2002) measures("`MEAS'") panel("`PANEL'") ///
*          out("stata_output/stacked_ma_hor_k10t_w3.dta")
*------------------------------------------------------------------------------
local W $STACK_WINDOW
local stacks ma_riv:k10 ma_riv:k10t ma_riv:k20 ma_riv:k20t ma_riv50:k10t ma_rivt:k10t ma_hor:k5t ///
    ma_sic:k5t ma_any:k1 ma_fin:k10t mc_any:k10t bk:k10t dx:k10t
foreach s of local stacks {
    gettoken f sc : s, parse(":")
    local sc = subinstr("`sc'", ":", "", 1)
    local cov = cond(inlist("`f'", "mx", "dx"), 1989, 2002)
    rival_stack, family(`f') scope(`sc') window(`W') cov(`cov') measures("`MEAS'") panel("`PANEL'") ///
        out("$OUT/stacked_`f'_`sc'_w`W'.dta")
    ref_check stack_rows_`f'_`sc'_w`W' `=_N'
    * 结构检查：每个 cohort 内，处理组公司都在事件年有观测；rel_time 在窗口内
    assert inrange(rel_time, -`W', `W')
    assert treated == !missing(n_event)
    quietly count if treated & rel_time == 0
    di as txt "    `f' × `sc'：处理组事件 " as res %6.0fc r(N) as txt "，cohort " as res cohort[1] as txt "-" as res cohort[_N]
}

*------------------------------------------------------------------------------
* 2. 汇总：各类事件的逐年数量
*------------------------------------------------------------------------------
use "$BUILD/stage/rival_events.dta", clear
gen int year = year(ev_date)
gen byte _ma = etype == "ma" & valid
gen byte ma = _ma
gen byte ma_strategic        = _ma & inlist(buyer_class, "strategic", "mixed")
gen byte ma_acq_in_tnic      = _ma & n_acq_tnic > 0
gen byte ma_same_sic3        = _ma & same_sic3 == 1
gen byte ma_horizontal_tnic3 = _ma & horizontal_tnic3 == 1
gen byte n_ma_cancelled      = etype == "ma_cancelled" & valid
gen byte n_bankruptcy        = etype == "bankruptcy" & valid
gen byte n_reg_ma            = etype == "reg_ma"
gen byte n_reg_distress      = etype == "reg_distress"
collapse (sum) ma ma_strategic ma_acq_in_tnic ma_same_sic3 ma_horizontal_tnic3 n_ma_cancelled n_bankruptcy ///
    n_reg_ma n_reg_distress, by(year)
rename (n_ma_cancelled n_bankruptcy n_reg_ma n_reg_distress) (ma_cancelled bankruptcy reg_ma reg_distress)
export delimited using "$OUT/rival_summary_events_by_year.csv", replace

*------------------------------------------------------------------------------
* 3. 汇总：各 口径 × 范围 的处理频率（按完成日、财年对齐，从数据覆盖的第一年到 2023 年）
*    干净事件 = 同一公司前后 3 年内没有别的事件年份（在全部年份上判断），只统计面板内的事件
*------------------------------------------------------------------------------
use gvkey year family scope using "`MEAS'", clear
sort family scope gvkey year
by family scope gvkey: gen _gp = year - year[_n-1]
by family scope gvkey: gen _gn = year[_n+1] - year
gen byte clean = (missing(_gp) | _gp > 3) & (missing(_gn) | _gn > 3)
keep if year <= 2023
merge m:1 gvkey year using "`PANEL'", keep(match) nogen keepusing(conm)    // 只保留面板内的公司-年份
drop conm
collapse (sum) clean_events = clean, by(family scope)
tempfile clean
save `clean'

use "`PANEL'", clear
local FAMS   ma_any ma_strat ma_fin ma_sic ma_hor ma_rivt ma_riv50 ma_riv mc_any mc_rivt mc_riv50 mc_riv bk mx dx
local SCOPES k1 k3 k5 k10 k20 k50 k100 k1t k3t k5t k10t k20t k50t k100t tnic3
tempname ph
tempfile summ
postfile `ph' str10 family str6 scope int from_year long firm_years long treated_firm_years ///
    double share_treated long ever_treated_firms long ever_treated_manuf_firms long firm_years_2plus_events ///
    using `summ'
foreach f of local FAMS {
    local cov = cond(inlist("`f'", "mx", "dx"), 1989, 2002)
    foreach sc of local SCOPES {
        if inlist("`f'", "ma_riv", "mc_riv") & inlist("`sc'", "k1", "k1t") continue
        local c `f'_`sc'
        quietly count if year >= `cov'
        local fy = r(N)
        quietly count if year >= `cov' & `c' > 0 & !missing(`c')
        local tr = r(N)
        quietly count if year >= `cov' & `c' > 1 & !missing(`c')
        local two = r(N)
        quietly gen byte _t  = `c' > 0 & !missing(`c')
        quietly gen byte _tm = _t & manuf == 1
        quietly bysort gvkey: egen byte _e  = max(_t)
        quietly by gvkey: egen byte _em = max(_tm)
        quietly by gvkey: gen byte _f = _n == 1
        quietly count if _f & _e
        local ever = r(N)
        quietly count if _f & _em
        local everm = r(N)
        drop _t _tm _e _em _f
        post `ph' ("`f'") ("`sc'") (`cov') (`fy') (`tr') (round(`tr' / `fy', 0.0001)) (`ever') (`everm') (`two')
    }
}
postclose `ph'
use `summ', clear
merge 1:1 family scope using `clean', keep(master match) nogen
replace clean_events = 0 if missing(clean_events)
export delimited using "$OUT/rival_summary_treatment.csv", replace
list family scope share_treated ever_treated_firms ever_treated_manuf_firms clean_events ///
    if family == "ma_riv" & inlist(scope, "k5", "k10", "k10t", "k20", "k20t"), noobs abbreviate(24)

*------------------------------------------------------------------------------
* 4. 导出最终数据集
*------------------------------------------------------------------------------
foreach v in ev_fis ev_cal ann_fis ann_cal {
    use "$BUILD/meas/rival_panel_`v'.dta", clear
    trunc_strings
    save "$OUT/rival_panel_`v'.dta", replace
    use "$BUILD/meas/rival_measures_`v'.dta", clear
    save "$OUT/rival_measures_`v'.dta", replace
}
use "$BUILD/stage/rival_events.dta", clear
trunc_strings
label data "事件表：并购（完成/取消/待定）、破产申请、退市"
save "$OUT/rival_events.dta", replace

use "$BUILD/stage/rival_acquirers.dta", clear
trunc_strings
label data "并购事件的买方"
save "$OUT/rival_acquirers.dta", replace

use "$BUILD/stage/rival_exposures.dta" if substr(etype, 1, 2) == "ma", clear
label data "暴露长表：并购类事件（ma、ma_cancelled、ma_pending）"
save "$OUT/rival_exposures_ma.dta", replace
use "$BUILD/stage/rival_exposures.dta" if etype == "bankruptcy", clear
label data "暴露长表：破产申请"
save "$OUT/rival_exposures_bk.dta", replace
use "$BUILD/stage/rival_exposures.dta" if substr(etype, 1, 3) == "reg", clear
label data "暴露长表：退市（reg_ma、reg_distress）"
save "$OUT/rival_exposures_reg.dta", replace

di as txt "  最终数据集已导出到 $OUT/"

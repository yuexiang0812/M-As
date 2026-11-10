*==============================================================================
* 07_exposures.do —— 暴露长表（focal 公司 × 事件），以及最终的事件表、买方表
*（对应 Python：code/python/build_rival_events.py 的 stage_exposures）
*
* 输出（stata_build/stage/）
*   rival_events.dta      事件表（每个事件一行，62 列）
*   rival_acquirers.dta   买方表（每个事件 × 买方一行）
*   rival_exposures.dta   暴露长表（每个 focal 公司 × 事件一行，36 列；参考值 4,493,368 行）
*
* 暴露的定义
*   对事件 e（目标公司 T，排名年份 y），凡是在 y 年把 T 排进自己 Top-100 对手、或把 T 列为 TNIC-3 同行
*   的公司 i，都生成一行 (i, e)，记录：
*     tgt_rank / tgt_score / tgt_tnic3      T 在 i 的对手中的排名、相似度、是否 TNIC-3 同行
*     focal_rank_in_tgt                     反过来，i 在 T 的对手中的排名
*     acq_rank / acq_score / acq_rank_t     买方在 i 的对手中的最好排名、最高相似度、作为 TNIC-3 同行的最好排名
*     acq_gvkey_best                        排名最靠前的那个买方
*     focal_is_acq                          i 自己就是买方之一（这类暴露在所有并购口径中剔除）
*   年份对齐：yr_ev_* 用完成日，yr_ann_* 用公告日；*_cal 用日历年，*_fis 用 i 的财年
*   （财年 = 财年结束日所在的日历年，与 TNIC、fluidity 的年份口径相同）
*==============================================================================

use rank_year using "$BUILD/stage/events_base.dta", clear
quietly levelsof rank_year, local(years)

local efiles
local pfiles
foreach y of local years {
    use event_id tgt_gvkey rank_year using "$BUILD/stage/events_base.dta" if rank_year == `y', clear
    drop rank_year
    tempfile evy`y'
    save `evy`y''

    use event_id acq_companyid acq_gvkey tgt_gvkey rank_year using "$BUILD/stage/acquirers_base.dta" ///
        if rank_year == `y' & !missing(acq_gvkey), clear
    drop rank_year
    local nacq = _N
    tempfile acqy`y'
    save `acqy`y'', emptyok

    * 近邻表的两个改名版本：反向（focal 在目标对手中的排名）、正向/反向的 目标-买方 关系
    use gvkey rival rival_rank using "$BUILD/nb/nb_`y'.dta", clear
    rename (gvkey rival rival_rank) (tgt_gvkey gvkey focal_rank_in_tgt)
    tempfile nbrev`y'
    save `nbrev`y''

    *--------------------------------------------------------------------------
    * (1) 暴露行：目标公司出现在哪些 focal 公司的近邻表中
    *--------------------------------------------------------------------------
    use year gvkey rival rival_rank score in_tnic3 using "$BUILD/nb/nb_`y'.dta", clear
    rename (year rival rival_rank score in_tnic3) (rank_year tgt_gvkey tgt_rank tgt_score tgt_tnic3)
    joinby tgt_gvkey using `evy`y''
    merge m:1 tgt_gvkey gvkey using `nbrev`y'', keep(master match) nogen

    *--------------------------------------------------------------------------
    * (2) 买方在 focal 对手中的排名，以及 focal 自己是否是买方
    *--------------------------------------------------------------------------
    local have_aq 0
    if `nacq' > 0 {
        preserve
        use gvkey rival rival_rank score in_tnic3 using "$BUILD/nb/nb_`y'.dta", clear
        rename rival acq_gvkey
        joinby acq_gvkey using `acqy`y''
        if _N > 0 {
            gen _rt = rival_rank if in_tnic3
            bysort event_id gvkey (rival_rank acq_gvkey): gen double _best = acq_gvkey[1]
            collapse (min) acq_rank = rival_rank acq_rank_t = _rt (max) acq_score = score acq_gvkey_best = _best, ///
                by(event_id gvkey)
            tempfile aq`y'
            save `aq`y''
            local have_aq 1
        }
        use event_id acq_gvkey using `acqy`y'', clear
        rename acq_gvkey gvkey
        duplicates drop
        gen byte focal_is_acq = 1
        tempfile fa`y'
        save `fa`y''
        restore
        if `have_aq' merge m:1 event_id gvkey using `aq`y'', keep(master match) nogen
        merge m:1 event_id gvkey using `fa`y'', keep(master match) nogen
    }
    if !`have_aq' {
        gen long   acq_rank = .
        gen long   acq_rank_t = .
        gen float  acq_score = .
        gen double acq_gvkey_best = .
    }
    capture confirm variable focal_is_acq
    if _rc gen byte focal_is_acq = .
    replace focal_is_acq = 0 if missing(focal_is_acq)
    gen byte acq_tnic3 = !missing(acq_rank_t)
    tempfile e`y'
    save `e`y'', emptyok
    local efiles `efiles' `e`y''

    *--------------------------------------------------------------------------
    * (3) 每个 事件 × 买方：买方与目标的相似度（来自全配对，可为 0）、相互排名、是否互为 TNIC-3 同行
    *--------------------------------------------------------------------------
    if `nacq' > 0 {
        use gvkey rival rival_rank in_tnic3 using "$BUILD/nb/nb_`y'.dta", clear
        rename (gvkey rival rival_rank in_tnic3) (tgt_gvkey acq_gvkey acq_rank_in_tgt pair_tnic3)
        tempfile fwd`y'
        save `fwd`y''
        use gvkey rival rival_rank using "$BUILD/nb/nb_`y'.dta", clear
        rename (gvkey rival rival_rank) (acq_gvkey tgt_gvkey tgt_rank_in_acq)
        tempfile bwd`y'
        save `bwd`y''

        use `acqy`y'', clear
        quietly describe using "$BUILD/nb/pp_`y'.dta"
        if r(N) > 0 merge m:1 tgt_gvkey acq_gvkey using "$BUILD/nb/pp_`y'.dta", keep(master match) nogen
        else        gen float acq_tgt_score = .
        merge m:1 tgt_gvkey acq_gvkey using `fwd`y'', keep(master match) nogen
        merge m:1 acq_gvkey tgt_gvkey using `bwd`y'', keep(master match) nogen
        replace pair_tnic3 = 0 if missing(pair_tnic3)
        keep event_id acq_companyid acq_tgt_score acq_rank_in_tgt tgt_rank_in_acq pair_tnic3
        tempfile p`y'
        save `p`y''
        local pfiles `pfiles' `p`y''
    }
    di as txt "  排名年份 `y'：暴露行已生成"
}

clear
append using `pfiles'
isid event_id acq_companyid
tempfile acq_pair
save `acq_pair'

*==============================================================================
* 买方表：补上与目标的相似度和相互排名，以及买方的行业和规模
*==============================================================================
use gvkey y sale at_ sich using "$BUILD/base/fy.dta", clear
rename (gvkey y) (acq_gvkey rank_year)
tempfile fy_acq
save `fy_acq'
use gvkey sic_hdr using "$BUILD/base/comp_hdr.dta", clear
rename gvkey acq_gvkey
tempfile hdr_acq
save `hdr_acq'

use "$BUILD/stage/acquirers_base.dta", clear
merge 1:1 event_id acq_companyid using `acq_pair', keep(master match) nogen
* 买方与目标互为 TNIC-3 同行：只对 TNIC 中的买方有定义
gen byte acq_tgt_tnic3 = cond(missing(pair_tnic3), 0, pair_tnic3) if acq_in_tnic == 1
merge m:1 acq_gvkey rank_year using `fy_acq', keep(master match) nogen
merge m:1 acq_gvkey using `hdr_acq', keep(master match) nogen
gen acq_sic = cond(!missing(sich), sich, sic_hdr)
rename (sale at_) (acq_sale acq_at)
keep event_id acq_companyid acq_name acq_type_now acq_class lead_flag acq_gvkey acq_in_tnic acq_tgt_score ///
    acq_rank_in_tgt tgt_rank_in_acq acq_tgt_tnic3 acq_sic acq_sale acq_at
order event_id acq_companyid acq_name acq_type_now acq_class lead_flag acq_gvkey acq_in_tnic acq_tgt_score ///
    acq_rank_in_tgt tgt_rank_in_acq acq_tgt_tnic3 acq_sic acq_sale acq_at
sort event_id acq_companyid
isid event_id acq_companyid
ref_check acq_rows `=_N'
compress
save "$BUILD/stage/rival_acquirers.dta", replace

*==============================================================================
* 事件表：补上交易层面的买方汇总和横向标记
*   buyer_class：strategic（买方都是经营性公司）、financial（都是投资机构/基金）、mixed、unknown
*   acq_gvkey：有 gvkey 的买方中与目标最相似的一个
*   horizontal_tnic3：任一买方与目标在排名年份互为 TNIC-3 同行
*   same_sic3 / same_sic2：上述买方与目标的 SIC 三位 / 两位代码相同
*==============================================================================
* 买方名单：按 gvkey（缺失放最后）、名称排序，用 "; " 连接
use event_id acq_name acq_gvkey using "$BUILD/stage/rival_acquirers.dta", clear
sort event_id acq_gvkey acq_name
gen str1 _names = ""
by event_id: replace _names = acq_name if _n == 1
by event_id: replace _names = cond(acq_name == "", _names[_n-1], ///
    cond(_names[_n-1] == "", acq_name, _names[_n-1] + "; " + acq_name)) if _n > 1
by event_id: keep if _n == _N
keep event_id _names
rename _names acq_names
tempfile names
save `names'

use "$BUILD/stage/rival_acquirers.dta", clear
gen byte _one  = 1
gen byte _oper = acq_class == "operating"
gen byte _fin  = acq_class == "financial"
gen byte _gv   = !missing(acq_gvkey)
gen byte _nogv = missing(acq_gvkey)
gen double _negs = -acq_tgt_score
sort event_id _nogv _negs acq_gvkey
by event_id: gen double _best = acq_gvkey[1]
collapse (sum) n_buyers = _one n_oper = _oper n_fin = _fin n_acq_gvkey = _gv n_acq_tnic = acq_in_tnic ///
    (max) acq_tgt_score hor_any = acq_tgt_tnic3 best_gvkey = _best ///
    (min) acq_rank_in_tgt tgt_rank_in_acq, by(event_id)
rename best_gvkey acq_gvkey
tempfile s
save `s'

use event_id acq_gvkey acq_sic acq_sale using "$BUILD/stage/rival_acquirers.dta" if !missing(acq_gvkey), clear
bysort event_id acq_gvkey: keep if _n == 1
tempfile m
save `m'

use "$BUILD/stage/events_base.dta", clear
merge 1:1 event_id using `s', keep(master match) nogen
merge 1:1 event_id using `names', keep(master match) nogen
merge 1:1 event_id acq_gvkey using `m', keep(master match) nogen
foreach v in n_buyers n_oper n_fin n_acq_gvkey n_acq_tnic {
    replace `v' = 0 if missing(`v')
}
gen byte _is_ma = substr(etype, 1, 2) == "ma"          // ma、ma_cancelled、ma_pending
gen buyer_class = ""
replace buyer_class = "strategic" if n_oper >  0 & n_fin == 0
replace buyer_class = "financial" if n_oper == 0 & n_fin >  0
replace buyer_class = "mixed"     if n_oper >  0 & n_fin >  0
replace buyer_class = "unknown"   if buyer_class == ""
replace buyer_class = ""          if !_is_ma
gen byte horizontal_tnic3 = cond(missing(hor_any), 0, hor_any) if _is_ma
gen byte same_sic2 = floor(tgt_sic / 100) == floor(acq_sic / 100) if !missing(tgt_sic) & !missing(acq_sic)
gen byte same_sic3 = floor(tgt_sic / 10)  == floor(acq_sic / 10)  if !missing(tgt_sic) & !missing(acq_sic)
drop _is_ma hor_any n_oper n_fin

order event_id etype source valid tgt_gvkey tgt_name tgt_conm ann_date ev_date close_date cancel_date ///
    rank_year rank_lag near_dup post_exit tgt_acq_after tgt_n_deals status pct_acquired deal_value currency ///
    attitude approach acct_method n_buyers n_acq_gvkey n_acq_tnic buyer_class acq_names acq_gvkey ///
    acq_tgt_score horizontal_tnic3 acq_rank_in_tgt tgt_rank_in_acq tgt_sic acq_sic same_sic2 same_sic3 ///
    tgt_sale tgt_at acq_sale tgt_first_tnic tgt_last_tnic tgt_exits_tnic tgt_exits_tnic1 tgt_exit_confirmed ///
    has_ciq_deal ciq_event_id tgt_reg_type tgt_reg_date tgt_dlrsn tgt_dldte tgt_crsp_delaction ///
    tgt_crsp_delreason tgt_crsp_delpayment tgt_crsp_exit_dt tgt_type_now tgt_status_now ciq_statusid ///
    transactionid tgt_companyid headline
keep event_id-headline
assert c(k) == 62
isid event_id
ref_check events_rows `=_N'
count if etype == "ma" & valid & horizontal_tnic3 == 1
ref_check evf_ma_valid_horizontal `r(N)'
count if etype == "ma" & valid & same_sic3 == 1
ref_check evf_ma_valid_same_sic3 `r(N)'
count if etype == "ma" & valid & inlist(buyer_class, "strategic", "mixed")
ref_check evf_ma_valid_strategic `r(N)'
sort etype ev_date event_id
compress
save "$BUILD/stage/rival_events.dta", replace

*==============================================================================
* 暴露表：补上事件属性、规模和年份对齐
*==============================================================================
use gvkey y fyr using "$BUILD/base/fy.dta", clear
rename y _y
tempfile fy_fyr
save `fy_fyr'
use gvkey y sale using "$BUILD/base/fy.dta", clear
rename (y sale) (rank_year focal_sale)
tempfile fy_focal
save `fy_focal'
use gvkey y sale using "$BUILD/base/fy.dta", clear
rename (gvkey y sale) (acq_gvkey_best rank_year acq_sale)
tempfile fy_best
save `fy_best'

clear
append using `efiles'
merge m:1 event_id using "$BUILD/stage/rival_events.dta", keep(master match) nogen assert(match using) ///
    keepusing(etype source valid post_exit rank_lag buyer_class horizontal_tnic3 same_sic3 deal_value ///
              pct_acquired tgt_exits_tnic1 tgt_exit_confirmed tgt_sale ann_date ev_date)
* 公告日早于完成日；少数交易记录的完成日反而更早，此时以较早者为公告日
replace ann_date = min(ann_date, ev_date)

* focal 公司的财年结束月份：事件日所在日历年的 fyr → 该公司最常用的 fyr → 12 月
gen int _y = year(ev_date)
merge m:1 gvkey _y using `fy_fyr', keep(master match) nogen
merge m:1 gvkey using "$BUILD/base/fyr_mode.dta", keep(master match) nogen
gen focal_fyr = cond(!missing(fyr), fyr, cond(!missing(fyr_mode), fyr_mode, 12))
drop _y fyr fyr_mode

merge m:1 gvkey rank_year using `fy_focal', keep(master match) nogen
merge m:1 acq_gvkey_best rank_year using `fy_best', keep(master match) nogen

* 事件年份：财年 = 事件月份晚于财年结束月份时算下一财年
gen int yr_ann_cal = year(ann_date)
gen int yr_ann_fis = year(ann_date) + (month(ann_date) > focal_fyr)
gen int yr_ev_cal  = year(ev_date)
gen int yr_ev_fis  = year(ev_date) + (month(ev_date) > focal_fyr)

order event_id etype source valid gvkey tgt_gvkey rank_year rank_lag tgt_rank tgt_score tgt_tnic3 ///
    focal_rank_in_tgt acq_gvkey_best acq_rank acq_score acq_rank_t acq_tnic3 focal_is_acq buyer_class ///
    horizontal_tnic3 same_sic3 post_exit deal_value pct_acquired tgt_exits_tnic1 tgt_exit_confirmed ///
    focal_sale tgt_sale acq_sale focal_fyr ann_date ev_date yr_ann_cal yr_ann_fis yr_ev_cal yr_ev_fis
keep event_id-yr_ev_fis
assert c(k) == 36
isid event_id gvkey
assert gvkey != tgt_gvkey
assert inrange(focal_fyr, 1, 12)
ref_check expo_rows `=_N'
foreach et in ma ma_cancelled ma_pending bankruptcy reg_ma reg_distress {
    count if etype == "`et'"
    ref_check expo_`et' `r(N)'
}
count if focal_is_acq
ref_check expo_focal_is_acq `r(N)'
sort gvkey ev_date event_id
compress
save "$BUILD/stage/rival_exposures.dta", replace

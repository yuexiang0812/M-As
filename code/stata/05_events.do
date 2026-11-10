*==============================================================================
* 05_events.do —— 事件表：竞争对手被收购（完成 / 取消 / 待定）、破产申请、退市
*（对应 Python：code/python/build_rival_events.py 的 stage_events）
*
* 输出（stata_build/stage/）
*   events_base.dta     每个事件一行（参考值 22,583 行）
*   acquirers_base.dta  每个事件 × 买方一行
*   own_events.dta      每家公司自己的并购活动（收购别人 / 被收购 / 剥离业务）
*   ma_dups.dta         完全重复的已完成交易 → 主交易
*
* 事件类型 etype
*   ma            已完成的控制权收购：lateststatus = Closed/Effective 且 transchangeincontrol = 1
*   ma_cancelled  已取消的控制权收购（安慰剂）：lateststatus = Cancelled 且控制权变更 = 1
*   ma_pending    已公告未完成：lateststatus = Announced 且控制权变更 = 1（不进入任何口径）
*   bankruptcy    破产申请（Capital IQ 的 Bankruptcy 交易）
*   reg_ma        因并购退市（CRSP 摘牌代码 / Compustat 退市原因，见第 04 步）
*   reg_distress  因困境退市（同上）
*
* 共同规则
*   - 目标公司必须能对上 gvkey，且在公告前 1~3 年内出现在 TNIC 中；
*     排名年份 rank_year = 公告前最近的那个 TNIC 年份（之后所有排名、相似度都用这一年的 TNIC）
*   - valid = 默认使用的事件（各类的去重规则见下）
*==============================================================================

local LK  "$BUILD/base/lk.dta"
local TNY "$BUILD/base/tny_keys.dta"

* 退市记录，变量名改为目标公司口径，供合并
use gvkey reg_type reg_date dlrsn dldte delaction delreason delpayment crsp_exit_dt last_reg_date ///
    using "$BUILD/base/reg.dta", clear
rename gvkey tgt_gvkey
tempfile reg_tgt
save `reg_tgt'

*==============================================================================
* 1. 并购交易：每笔交易一行
*==============================================================================
use "$BUILD/src/ciq_tx.dta" if transactiontype == "Merger/Acquisition", clear
* 交易层面的字段在同一笔交易的各行里完全相同（各行只是相关公司不同）
assert_const tgtcompanyid tgtcompanyname tgtcompanytype tgtcompanystatus announceddate closingdate ///
    effectivedate canceleddate lateststatus transchangeincontrol transstake transactionsize ///
    localcurrency dealattitude dealapproach accountingmethod, by(transactionid)
* 收购比例在各行之间可能不同（不同买方的份额），取最大值
bysort transactionid: egen double pct_acquired = max(percentacquired)
by transactionid: keep if _n == 1
ref_check src_ciq_ma_deals `=_N'
keep transactionid tgtcompanyid tgtcompanyname tgtcompanytype tgtcompanystatus announceddate closingdate ///
    effectivedate canceleddate lateststatus transchangeincontrol transstake pct_acquired transactionsize ///
    localcurrency dealattitude dealapproach accountingmethod
rename (tgtcompanyid tgtcompanyname tgtcompanytype tgtcompanystatus announceddate closingdate effectivedate ///
        canceleddate lateststatus transchangeincontrol transstake transactionsize localcurrency dealattitude ///
        dealapproach accountingmethod) ///
       (tgt_companyid tgt_name tgt_type_now tgt_status_now ann_date close_date eff_date cancel_date status ///
        cic stake deal_value currency attitude approach acct_method)
merge 1:1 transactionid using "$BUILD/src/ma_headline.dta", nogen assert(match)
save "$BUILD/stage/ma_deal.dta", replace

* 目标公司 → gvkey，排名年份
map_target, lk("`LK'") tny("`TNY'") lagmax($RANK_LAG_MAX)
gen etype = ""
replace etype = "ma"           if inlist(status, "Closed", "Effective") & cic == 1
replace etype = "ma_cancelled" if status == "Cancelled" & cic == 1
replace etype = "ma_pending"   if status == "Announced" & cic == 1
keep if etype != ""
merge m:1 tgt_gvkey using `reg_tgt', keep(master match) nogen
save "$BUILD/stage/ma_e0.dta", replace

*==============================================================================
* 2. 已完成的控制权收购
*   (a) 同一目标、同一完成日的多笔记录视为重复记录：按金额从大到小（缺失放最后）、交易号排序，第一笔为主记录
*   (b) 同一目标在 365 天内的多笔交易归为一组（相邻两笔间隔不超过 365 天即同组）
*   (c) 每组只留一笔（valid）：优先完成日最接近 Compustat/CRSP 退市日的，再按金额、完成日（晚的优先）、交易号
*   (d) post_exit：完成日晚于目标最后一次退市日 180 天以上（退市后的再次转手），只标记不剔除
*==============================================================================
use "$BUILD/stage/ma_e0.dta" if etype == "ma", clear
gen ev_date = close_date
replace ev_date = eff_date if missing(ev_date)
replace ev_date = ann_date if missing(ev_date)
format ev_date %td
assert !missing(ev_date)

gen double _negdv = -deal_value
sort tgt_gvkey ev_date _negdv transactionid
by tgt_gvkey ev_date: gen dup_rank = _n
by tgt_gvkey ev_date: gen double primary_tx = transactionid[1]
preserve
keep transactionid primary_tx
isid transactionid
save "$BUILD/stage/ma_dups.dta", replace
restore
keep if dup_rank == 1

sort tgt_gvkey ev_date transactionid
by tgt_gvkey: gen prev_ev = ev_date[_n-1]
gen byte _new = missing(prev_ev) | (ev_date - prev_ev > $NEAR_DUP_DAYS)
by tgt_gvkey: gen cluster = sum(_new)

gen exit_gap_days = min(abs(ev_date - dldte), abs(ev_date - crsp_exit_dt))
gen _negev = -ev_date
sort tgt_gvkey cluster exit_gap_days _negdv _negev transactionid
by tgt_gvkey cluster: gen pick = _n
by tgt_gvkey: gen tgt_n_deals = _N
gen byte post_exit = !missing(last_reg_date) & ev_date > last_reg_date + $POST_EXIT_DAYS
drop _*

ref_check ev_ma `=_N'
count if pick == 1
ref_check ev_ma_valid `r(N)'
count if pick > 1
ref_check ev_ma_near_dup `r(N)'
count if post_exit
ref_check ev_ma_post_exit `r(N)'
isid transactionid
save "$BUILD/stage/ma_c.dta", replace

*==============================================================================
* 3. 已取消的控制权收购（安慰剂）
*   (a) 同一目标、同一公告日只留一笔；同一目标 365 天内归为一组，每组留一笔
*   (b) 目标公司在公告后 730 天内被收购（Capital IQ 完成交易，或 Compustat/CRSP 并购退市）：
*       竞争对手其实还是消失了，不能当安慰剂 → tgt_acq_after = 1，valid = 0
*==============================================================================
use tgt_gvkey ev_date using "$BUILD/stage/ma_c.dta", clear
rename ev_date c_ev_date
tempfile cdates
save `cdates'

use "$BUILD/stage/ma_e0.dta" if etype == "ma_cancelled", clear
gen ev_date = ann_date
format ev_date %td
gen double _negdv = -deal_value
sort tgt_gvkey ann_date _negdv transactionid
by tgt_gvkey ann_date: gen dup_rank = _n
keep if dup_rank == 1
sort tgt_gvkey ev_date transactionid
by tgt_gvkey: gen prev_ev = ev_date[_n-1]
gen byte _new = missing(prev_ev) | (ev_date - prev_ev > $NEAR_DUP_DAYS)
by tgt_gvkey: gen cluster = sum(_new)
gen _negev = -ev_date
sort tgt_gvkey cluster _negdv _negev transactionid
by tgt_gvkey cluster: gen pick = _n
by tgt_gvkey: gen tgt_n_deals = _N
gen byte post_exit = !missing(last_reg_date) & ev_date > last_reg_date + $POST_EXIT_DAYS

preserve
keep transactionid tgt_gvkey ann_date
joinby tgt_gvkey using `cdates', unmatched(master)
gen byte _hit = inrange(c_ev_date, ann_date, ann_date + $CANCEL_ACQ_DAYS)
collapse (max) _hit, by(transactionid)
tempfile hits
save `hits'
restore
merge 1:1 transactionid using `hits', nogen assert(match)
gen byte tgt_acq_after = _hit | (reg_type == "ma" & inrange(reg_date, ann_date, ann_date + $CANCEL_ACQ_DAYS))
drop _*

ref_check ev_ma_cancelled `=_N'
count if pick == 1 & !post_exit & !tgt_acq_after
ref_check ev_ma_cancelled_valid `r(N)'
count if tgt_acq_after
ref_check ev_mc_tgt_acq_after `r(N)'
isid transactionid
save "$BUILD/stage/ma_k.dta", replace

*==============================================================================
* 4. 破产申请：同一目标同一天只留一笔；与上一次申请相隔不超过 365 天的视为同一次（valid = 0）
*==============================================================================
use "$BUILD/src/ciq_tx.dta" if transactiontype == "Bankruptcy", clear
assert_const tgtcompanyid tgtcompanyname tgtcompanytype tgtcompanystatus announceddate statusid, by(transactionid)
bysort transactionid: keep if _n == 1
ref_check src_ciq_bk_deals `=_N'
keep transactionid tgtcompanyid tgtcompanyname tgtcompanytype tgtcompanystatus announceddate statusid
rename (tgtcompanyid tgtcompanyname tgtcompanytype tgtcompanystatus announceddate statusid) ///
       (tgt_companyid tgt_name tgt_type_now tgt_status_now ann_date ciq_statusid)
map_target, lk("`LK'") tny("`TNY'") lagmax($RANK_LAG_MAX)
gen ev_date = ann_date
format ev_date %td
sort tgt_gvkey ann_date transactionid
by tgt_gvkey ann_date: gen dup_rank = _n
keep if dup_rank == 1
sort tgt_gvkey ev_date transactionid
by tgt_gvkey: gen prev_ev = ev_date[_n-1]
gen byte first_in_cluster = missing(prev_ev) | (ev_date - prev_ev > $NEAR_DUP_DAYS)
by tgt_gvkey: gen tgt_n_deals = _N

ref_check ev_bankruptcy `=_N'
count if first_in_cluster
ref_check ev_bankruptcy_valid `r(N)'
save "$BUILD/stage/bk_e.dta", replace

*==============================================================================
* 5. 退市记录定义的事件（可回溯到 1989 年，没有收购方信息）
*==============================================================================
use "$BUILD/base/reg.dta" if inlist(reg_type, "ma", "distress") & !missing(reg_date), clear
add_rank_year, gvkey(gvkey) date(reg_date) tny("`TNY'") lagmax($RANK_LAG_MAX)
drop if missing(rank_year)
count if reg_type == "ma"
ref_check ev_reg_ma `r(N)'
count if reg_type == "distress"
ref_check ev_reg_distress `r(N)'
save "$BUILD/stage/reg_e.dta", replace

*==============================================================================
* 6. 合并成统一的事件表
*==============================================================================
local evcols event_id etype source transactionid tgt_gvkey tgt_companyid tgt_name ann_date ev_date ///
    close_date cancel_date rank_year valid near_dup post_exit tgt_acq_after tgt_n_deals status ///
    pct_acquired deal_value currency attitude approach acct_method headline tgt_type_now ///
    tgt_status_now ciq_statusid

* 6a. 已完成
use "$BUILD/stage/ma_c.dta", clear
gen event_id = "M" + strtrim(string(transactionid, "%20.0f"))
gen source = "ciq"
gen byte valid = pick == 1
gen byte near_dup = pick > 1
gen byte tgt_acq_after = .
gen double ciq_statusid = .
keep `evcols'
tempfile p1
save `p1'

* 6b. 已取消
use "$BUILD/stage/ma_k.dta", clear
gen event_id = "M" + strtrim(string(transactionid, "%20.0f"))
gen source = "ciq"
gen byte valid = pick == 1 & !post_exit & !tgt_acq_after
gen byte near_dup = pick > 1
gen double ciq_statusid = .
keep `evcols'
tempfile p2
save `p2'

* 6c. 待定（不进入任何口径）
use "$BUILD/stage/ma_e0.dta" if etype == "ma_pending", clear
gen event_id = "M" + strtrim(string(transactionid, "%20.0f"))
gen source = "ciq"
gen ev_date = ann_date
gen byte valid = 0
gen byte near_dup = 0
gen byte post_exit = 0
gen byte tgt_acq_after = .
gen tgt_n_deals = 1
gen double ciq_statusid = .
ref_check ev_ma_pending `=_N'
keep `evcols'
tempfile p3
save `p3'

* 6d. 破产
use "$BUILD/stage/bk_e.dta", clear
gen event_id = "B" + strtrim(string(transactionid, "%20.0f"))
gen etype = "bankruptcy"
gen source = "ciq"
gen close_date = .
gen cancel_date = .
gen byte valid = first_in_cluster
gen byte near_dup = !first_in_cluster
gen byte post_exit = 0
gen byte tgt_acq_after = .
foreach v in status currency attitude approach acct_method headline {
    gen `v' = ""
}
gen double pct_acquired = .
gen double deal_value = .
keep `evcols'
tempfile p4
save `p4'

* 6e. 退市记录
use "$BUILD/stage/reg_e.dta", clear
gen event_id = cond(reg_type == "ma", "XM", "XD") + strtrim(string(gvkey, "%12.0f"))
gen etype = "reg_" + reg_type
rename (reg_source gvkey conm) (source tgt_gvkey tgt_name)
gen double transactionid = .
gen double tgt_companyid = .
gen ann_date = reg_date
gen ev_date = reg_date
gen close_date = .
gen cancel_date = .
gen byte valid = 1
gen byte near_dup = 0
gen byte post_exit = 0
gen byte tgt_acq_after = .
gen tgt_n_deals = 1
foreach v in status currency attitude approach acct_method headline tgt_type_now tgt_status_now {
    gen `v' = ""
}
gen double pct_acquired = .
gen double deal_value = .
gen double ciq_statusid = .
keep `evcols'
tempfile p5
save `p5'

use `p1', clear
append using `p2' `p3' `p4' `p5'
format ann_date ev_date close_date cancel_date %td
isid event_id
ref_check events_rows `=_N'
assert !missing(tgt_gvkey) & !missing(rank_year) & !missing(ev_date) & !missing(ann_date)
assert inlist(etype, "ma", "ma_cancelled", "ma_pending", "bankruptcy", "reg_ma", "reg_distress")

*==============================================================================
* 7. 目标公司的核对信息：TNIC 首末年份、退市记录、行业、规模
*==============================================================================
preserve
use "$BUILD/base/tnf.dta", clear
rename (gvkey first_tnic last_tnic) (tgt_gvkey tgt_first_tnic tgt_last_tnic)
tempfile tnf_tgt
save `tnf_tgt'
restore
merge m:1 tgt_gvkey using `tnf_tgt', keep(master match) nogen
assert !missing(tgt_last_tnic)          // 目标公司都出现在 TNIC 中（有排名年份）

preserve
use gvkey conm dlrsn dldte delaction delreason delpayment crsp_exit_dt reg_type reg_date sic_hdr ///
    using "$BUILD/base/reg.dta", clear
rename (gvkey conm dlrsn dldte delaction delreason delpayment crsp_exit_dt reg_type reg_date) ///
       (tgt_gvkey tgt_conm tgt_dlrsn tgt_dldte tgt_crsp_delaction tgt_crsp_delreason tgt_crsp_delpayment ///
        tgt_crsp_exit_dt tgt_reg_type tgt_reg_date)
tempfile reg_info
save `reg_info'
use gvkey y sale at_ sich using "$BUILD/base/fy.dta", clear
rename (gvkey y sale at_) (tgt_gvkey rank_year tgt_sale tgt_at)
tempfile fy_tgt
save `fy_tgt'
restore
merge m:1 tgt_gvkey using `reg_info', keep(master match) nogen
merge m:1 tgt_gvkey rank_year using `fy_tgt', keep(master match) nogen

gen rank_lag = year(ann_date) - rank_year
gen byte tgt_exits_tnic  = tgt_last_tnic <= year(ev_date)
gen byte tgt_exits_tnic1 = tgt_last_tnic <= year(ev_date) + 1
gen byte tgt_exit_confirmed = tgt_reg_type == "ma" & abs(ev_date - tgt_reg_date) <= $EXIT_CONFIRM_DAYS
gen tgt_sic = cond(!missing(sich), sich, sic_hdr)
drop sich sic_hdr
assert inrange(rank_lag, 1, $RANK_LAG_MAX)
count if etype == "ma" & tgt_exit_confirmed
ref_check ev_ma_exit_confirmed `r(N)'

*==============================================================================
* 8. 退市记录中的并购退出：找出对应的 Capital IQ 已完成交易（同一目标、日期相差 365 天以内）
*    多笔时：优先有效事件，再取日期最接近的，再按事件编号
*==============================================================================
preserve
keep if etype == "ma"
keep event_id tgt_gvkey ev_date valid transactionid
rename (event_id ev_date valid transactionid) (m_event_id m_ev_date m_valid m_tx)
tempfile mlist
save `mlist'
restore

preserve
keep if etype == "reg_ma"
keep event_id tgt_gvkey ev_date
joinby tgt_gvkey using `mlist'
gen _gap = abs(m_ev_date - ev_date)
keep if _gap <= $EXIT_CONFIRM_DAYS
gen byte _negv = -m_valid
sort event_id _negv _gap m_event_id
by event_id: keep if _n == 1
keep event_id m_event_id m_tx
rename (m_event_id m_tx) (ciq_event_id ciq_tx)
tempfile regciq
save `regciq'
restore
merge 1:1 event_id using `regciq', keep(master match) nogen
gen byte has_ciq_deal = ciq_event_id != "" if etype == "reg_ma"
count if etype == "reg_ma" & has_ciq_deal == 1
ref_check ev_reg_ma_has_ciq `r(N)'

* 各类事件的数量
tab etype valid, missing
compress
save "$BUILD/stage/events_base.dta", replace

*==============================================================================
* 9. 买方：每笔交易 × 买方一行
*==============================================================================
use transactionid transactiontype relcompanyid relcompanyname relcompanytype compreltotrans leadinvestorflag ///
    using "$BUILD/src/ciq_tx.dta" ///
    if transactiontype == "Merger/Acquisition" & compreltotrans == "Investor / Buyer" & !missing(relcompanyid), clear
fill_group_value relcompanyname, by(transactionid relcompanyid)
fill_group_value relcompanytype, by(transactionid relcompanyid)
bysort transactionid relcompanyid: egen double lead_flag = max(leadinvestorflag)
by transactionid relcompanyid: keep if _n == 1
keep transactionid relcompanyid relcompanyname relcompanytype lead_flag
rename (relcompanyid relcompanyname relcompanytype) (acq_companyid acq_name acq_type_now)
save "$BUILD/stage/buyers0.dta", replace

* 每个事件对应的交易：
*   已完成：主交易及其完全重复的记录（买方合并到一起）
*   已取消、待定：交易本身
*   退市记录中的并购退出：对应的 Capital IQ 交易（用于识别 focal 公司自己是收购方的情况）
use event_id etype tgt_gvkey rank_year transactionid using "$BUILD/stage/events_base.dta" if etype == "ma", clear
drop etype
rename transactionid primary_tx
joinby primary_tx using "$BUILD/stage/ma_dups.dta"
tempfile tx1
save `tx1'
bysort event_id: gen byte _f = _n == 1
count if _f
ref_check ev_ma `r(N)'                    // 每个已完成事件都找到了自己的主交易

use event_id etype tgt_gvkey rank_year transactionid using "$BUILD/stage/events_base.dta" ///
    if inlist(etype, "ma_cancelled", "ma_pending"), clear
drop etype
tempfile tx2
save `tx2'

use event_id etype tgt_gvkey rank_year ciq_tx using "$BUILD/stage/events_base.dta" ///
    if etype == "reg_ma" & !missing(ciq_tx), clear
drop etype
rename ciq_tx primary_tx
joinby primary_tx using "$BUILD/stage/ma_dups.dta"

append using `tx1' `tx2'
keep event_id tgt_gvkey rank_year transactionid
joinby transactionid using "$BUILD/stage/buyers0.dta"

* 每个事件 × 买方一行（同一买方出现在多笔重复交易中时合并）
fill_group_value acq_name, by(event_id acq_companyid)
fill_group_value acq_type_now, by(event_id acq_companyid)
bysort event_id acq_companyid: egen double _lead = max(lead_flag)
by event_id acq_companyid: keep if _n == 1
replace lead_flag = _lead
drop _lead transactionid

* 买方 companyid → gvkey（不能等于目标公司自己的 gvkey）
*   一个 companyid 对多个 gvkey 时：优先排名年份在 TNIC 中的，再取 gvkey 小的
rename acq_companyid companyid
joinby companyid using "`LK'", unmatched(master)
drop _merge
rename companyid acq_companyid
replace gvkey = . if gvkey == tgt_gvkey
rename gvkey acq_gvkey
gen long tny_gvkey = acq_gvkey
gen int  tny_y = rank_year
merge m:1 tny_gvkey tny_y using "`TNY'", keep(master match) gen(_m)
gen byte _in = _m == 3
gen byte _negin = -_in
sort event_id acq_companyid _negin acq_gvkey
by event_id acq_companyid: keep if _n == 1

gen acq_class = "other"
replace acq_class = "operating" if inlist(acq_type_now, "Public Company", "Private Company", "Corporate Investment Arm")
replace acq_class = "financial" if inlist(acq_type_now, "Private Investment Firm", "Public Investment Firm", ///
    "Private Fund", "Public Fund", "Financial Service Investment Arm")
replace acq_class = "unknown" if acq_type_now == ""
gen byte acq_in_tnic = !missing(acq_gvkey) & _in
keep event_id tgt_gvkey rank_year acq_companyid acq_name acq_type_now lead_flag acq_class acq_gvkey acq_in_tnic
order event_id tgt_gvkey rank_year acq_companyid acq_name acq_type_now lead_flag acq_class acq_gvkey acq_in_tnic
isid event_id acq_companyid
ref_check acq_rows `=_N'
count if !missing(acq_gvkey)
ref_check acq_with_gvkey `r(N)'
count if acq_in_tnic
ref_check acq_in_tnic `r(N)'
tab acq_class
compress
save "$BUILD/stage/acquirers_base.dta", replace

*==============================================================================
* 10. 每家公司自己的并购活动（作控制变量或剔除样本用）
*   acq：作为买方完成的控制权收购；tgt：作为目标被提出控制权收购（任何状态）；
*   div：作为卖方剥离子公司/业务单元（已完成的控制权交易）
*==============================================================================
use transactionid transactiontype relcompanyid compreltotrans compreltype using "$BUILD/src/ciq_tx.dta" ///
    if transactiontype == "Merger/Acquisition" & compreltotrans == "Seller / Distributing Company" & ///
       inlist(compreltype, "Prior Subsidiary/Operating Unit", "Current Subsidiary/Operating Unit") & ///
       !missing(relcompanyid), clear
keep transactionid relcompanyid
rename relcompanyid companyid
duplicates drop
tempfile sellers
save `sellers'

use transactionid tgt_companyid ann_date close_date eff_date status cic deal_value using "$BUILD/stage/ma_deal.dta", clear
gen ev_date = close_date
replace ev_date = eff_date if missing(ev_date)
replace ev_date = ann_date if missing(ev_date)
format ev_date %td
gen byte completed = inlist(status, "Closed", "Effective") & cic == 1
tempfile deals
save `deals'

* 作为买方
use transactionid acq_companyid using "$BUILD/stage/buyers0.dta", clear
merge m:1 transactionid using `deals', keep(match) nogen
keep if completed
rename acq_companyid companyid
joinby companyid using "`LK'"
gen role = "acq"
keep gvkey role transactionid ann_date ev_date deal_value
tempfile o1
save `o1'

* 作为目标
use `deals' if cic == 1, clear
rename tgt_companyid companyid
joinby companyid using "`LK'"
gen role = "tgt"
replace ev_date = ann_date
keep gvkey role transactionid ann_date ev_date deal_value
tempfile o2
save `o2'

* 作为卖方（剥离）
use `sellers', clear
merge m:1 transactionid using `deals', keep(match) nogen
keep if completed
joinby companyid using "`LK'"
gen role = "div"
keep gvkey role transactionid ann_date ev_date deal_value

append using `o1' `o2'
merge m:1 gvkey using "$BUILD/base/tnf.dta", keep(match) nogen keepusing(last_tnic)   // 只保留 TNIC 中的公司
drop last_tnic
duplicates drop
ref_check own_rows `=_N'
foreach r in acq tgt div {
    count if role == "`r'"
    ref_check own_`r' `r(N)'
}
compress
save "$BUILD/stage/own_events.dta", replace

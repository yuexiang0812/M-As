*==============================================================================
* 04_base_tables.do —— 各步骤共用的基础表
*（对应 Python：code/python/build_rival_events.py 的 base_tables() 和 stage_events 第 1 部分）
*
* 输出（stata_build/base/）
*   tny.dta / tny_keys.dta   TNIC 公司-年份（gvkey, y）；tny_keys 是同一张表，变量名改为 tny_gvkey, tny_y
*   tnf.dta                  每个 gvkey 在 TNIC 中的首末年份
*   fy.dta                   Compustat 按"日历年"汇总（同一日历年有两个财年结束日时取较晚的非缺失值）
*   fyr_mode.dta             每家公司最常用的财年结束月份
*   funda1.dta               Compustat 每个公司-日历年取财年结束日最晚的一行（第 08 步面板用）
*   comp_hdr.dta             公司层面：名称、退市原因 dlrsn、退市日 dldte、SIC
*   crsp_g.dta               每个 gvkey 对应的 CRSP 证券及其摘牌代码
*   reg.dta                  每个 gvkey 的退市记录（Compustat 退市原因 + CRSP 摘牌代码合并判断）
*==============================================================================

*------------------------------------------------------------------------------
* 1. TNIC 公司-年份
*------------------------------------------------------------------------------
use gvkey year using "$BUILD/src/tnic3_hhi.dta", clear
rename year y
isid gvkey y
ref_check tny_rows `=_N'
save "$BUILD/base/tny.dta", replace
rename (gvkey y) (tny_gvkey tny_y)
save "$BUILD/base/tny_keys.dta", replace

use "$BUILD/base/tny.dta", clear
collapse (min) first_tnic = y (max) last_tnic = y, by(gvkey)
ref_check tnf_rows `=_N'
save "$BUILD/base/tnf.dta", replace

*------------------------------------------------------------------------------
* 2. Compustat 按日历年汇总（年份口径与 TNIC 一致：财年结束日所在的日历年）
*    规则：对每个变量，在该日历年内"该变量非缺失"的记录中取财年结束日最晚的那一条
*    （与 DuckDB 的 arg_max(变量, datadate) 相同；只影响同一日历年有两个财年结束日的 552 个公司-年份）
*------------------------------------------------------------------------------
use gvkey datadate sale at fyr sich using "$BUILD/src/comp_funda.dta", clear
gen int y = year(datadate)
gen fyr_n  = real(fyr)
gen sich_n = real(sich)
foreach v in sale at fyr_n sich_n {
    gen _d = datadate if !missing(`v')
    bysort gvkey y: egen _m = max(_d)
    gen double `v'_y = `v' if datadate == _m
    drop _d _m
}
keep gvkey y sale_y at_y fyr_n_y sich_n_y
collapse (max) sale_y at_y fyr_n_y sich_n_y, by(gvkey y)
rename (sale_y at_y fyr_n_y sich_n_y) (sale at_ fyr sich)
ref_check fy_rows `=_N'
isid gvkey y
assert inrange(fyr, 1, 12) | missing(fyr)
save "$BUILD/base/fy.dta", replace

* 每家公司最常用的财年结束月份（次数相同时取最近使用的；再并列取月份小的）
use gvkey y fyr using "$BUILD/base/fy.dta" if !missing(fyr), clear
collapse (count) _cnt = y (max) _maxy = y, by(gvkey fyr)
gsort gvkey -_cnt -_maxy fyr
by gvkey: keep if _n == 1
keep gvkey fyr
rename fyr fyr_mode
isid gvkey
save "$BUILD/base/fyr_mode.dta", replace

* 每个公司-日历年取财年结束日最晚的一行（第 08 步面板中的 Compustat 变量）
use "$BUILD/src/comp_funda.dta", clear
gen int year = year(datadate)
bysort gvkey year (datadate): keep if _n == _N
isid gvkey year
keep gvkey year datadate fyear fyr at sale ceq seq che lt re ib xrd xint txditc txdi pstk pstkl pstkrv ///
    prstkc csho prcc_f dvpsx_f curcd exchg cik sich
save "$BUILD/base/funda1.dta", replace

*------------------------------------------------------------------------------
* 3. 公司层面信息（CCM 全部链接类型中，这些字段在同一 gvkey 的各行相同）
*------------------------------------------------------------------------------
use gvkey conm dlrsn dldte sic using "$BUILD/src/ccm_link_all.dta", clear
foreach v in conm dlrsn dldte sic {
    fill_group_value `v', by(gvkey)
}
bysort gvkey: keep if _n == 1
gen sic_hdr = real(sic)
drop sic
ref_check comp_hdr_rows `=_N'
isid gvkey
save "$BUILD/base/comp_hdr.dta", replace

*------------------------------------------------------------------------------
* 4. CRSP 摘牌信息：每个 gvkey 取一个 CRSP 证券
*    条件：链接一直有效到该证券的终止日（结束日缺失 = 至今有效，或结束日不早于终止日前 31 天）
*    多个时：优先主要链接 (linkprim = P 或 C)，再取终止日最晚的，再取 permno 小的
*------------------------------------------------------------------------------
use permno securityenddt delactiontype delstatustype delreasontype delpaymenttype ///
    using "$BUILD/src/crsp_header.dta", clear
isid permno
rename (securityenddt delactiontype delstatustype delreasontype delpaymenttype) ///
       (crsp_enddt delaction delstatus delreason delpayment)
tempfile crsp_hdr
save `crsp_hdr'

use gvkey lpermno linkprim linkenddt using "$BUILD/src/ccm_link.dta", clear
rename lpermno permno
merge m:1 permno using `crsp_hdr', keep(match) nogen
keep if missing(linkenddt) | linkenddt >= crsp_enddt - 31
gen byte _prim = inlist(linkprim, "P", "C")
gsort gvkey -_prim -crsp_enddt permno
by gvkey: keep if _n == 1
keep gvkey permno crsp_enddt delaction delstatus delreason delpayment
isid gvkey
save "$BUILD/base/crsp_g.dta", replace

*------------------------------------------------------------------------------
* 5. 退市记录：每个 gvkey 一行
*    CRSP 摘牌类型 crsp_type：
*      MER（并购）→ ma；GLI（清算）→ distress；
*      GDR（因故摘牌）且原因属于困境类（破产、拖欠、资本不足、价格过低等）→ distress；
*      N/A 或缺失 → 无；其余 → other
*    Compustat 退市原因 comp_type：01 并购、06 杠杆收购 → ma；02 破产、03 清算 → distress；其余 → other
*    合并：CRSP 能判断为 ma/distress 时用 CRSP（日期也用 CRSP 的证券终止日）；
*          否则用 Compustat（日期用 dldte）；都不能判断时记为 other
*------------------------------------------------------------------------------
use "$BUILD/base/comp_hdr.dta", clear
merge 1:1 gvkey using "$BUILD/base/crsp_g.dta", keep(master match) nogen

gen crsp_exit_dt = crsp_enddt if delaction != "" & delaction != "N/A"
format crsp_exit_dt %td
gen crsp_type = ""
replace crsp_type = "ma"       if delaction == "MER"
replace crsp_type = "distress" if delaction == "GLI"
replace crsp_type = "distress" if delaction == "GDR" & ( ///
    inlist(delreason, "BKPY", "DELQ", "EQRQ", "FARG", "FDCV", "FING", "INSC", "INSF", "LP") | ///
    inlist(delreason, "MTMK", "PUBI", "SERQ", "SHLD", "VIO", "UNAV"))
replace crsp_type = "other"    if crsp_type == "" & delaction != "" & delaction != "N/A"

gen comp_type = ""
replace comp_type = "ma"       if inlist(dlrsn, "01", "06")
replace comp_type = "distress" if inlist(dlrsn, "02", "03")
replace comp_type = "other"    if comp_type == "" & dlrsn != ""

gen reg_type   = ""
gen reg_date   = .
gen reg_source = ""
replace reg_type   = crsp_type    if inlist(crsp_type, "ma", "distress")
replace reg_date   = crsp_exit_dt if inlist(crsp_type, "ma", "distress")
replace reg_source = "crsp"       if inlist(crsp_type, "ma", "distress")
replace reg_type   = comp_type    if reg_type == "" & inlist(comp_type, "ma", "distress")
replace reg_date   = dldte        if reg_source == "" & inlist(comp_type, "ma", "distress")
replace reg_source = "compustat"  if reg_source == "" & inlist(comp_type, "ma", "distress")
* 两边都不能判断为 ma/distress：类型取 CRSP 的（否则 Compustat 的），日期取 Compustat 的（否则 CRSP 的）
replace reg_type   = cond(crsp_type != "", crsp_type, comp_type) if reg_source == ""
replace reg_date   = cond(!missing(dldte), dldte, crsp_exit_dt)  if reg_source == ""
format reg_date %td
* 最后一次退市的日期（Compustat 与 CRSP 中较晚的一个）
gen last_reg_date = max(dldte, crsp_exit_dt)
format last_reg_date %td

isid gvkey
assert inlist(reg_type, "", "ma", "distress", "other")
assert !missing(reg_date) if inlist(reg_type, "ma", "distress")
tab reg_type reg_source, missing
save "$BUILD/base/reg.dta", replace

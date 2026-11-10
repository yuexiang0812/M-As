*==============================================================================
* 01_import_compustat_crsp.do —— 导入 WRDS 下载的 Compustat / CRSP 文件
*（对应 Python：code/python/build_parquet.py 中 comp_funda、ccm_link、ccm_link_all、crsp_stocknames 四张表）
*
* 输入（raw/dropbox_dataset/wrds/）
*   Compustat Fundamentals Annual.csv            Compustat 年度基本面
*   Compustat CRSP Link.csv                      CCM 链接表（主要链接类型）：gvkey ↔ permno
*   Compustat CRSP Link_All Linking Types.csv    CCM 链接表（全部链接类型）：含公司退市原因 dlrsn、退市日 dldte
*   CRSP Stock Header Information.csv            CRSP 证券头信息：含摘牌代码 DelActionType 等
* 输出（stata_build/src/）
*   comp_funda.dta  ccm_link.dta  ccm_link_all.dta  crsp_header.dta
*
* 统一约定（与 Python 流程相同）
*   - 变量名一律小写
*   - gvkey、cik、permno、permco 转为数值（Compustat 的 "001004" → 1004，可直接与 Hoberg 数据合并）
*   - 日期转为 Stata 日期（%td）
*   - CUSIP、SIC、ticker、财年月份 fyr、退市原因 dlrsn 等代码保留为字符串（不丢前导零，例如 dlrsn = "01"）
*   - 全部先按字符串读入（stringcols(_all)），再显式转换，避免 Stata 自动猜类型时丢掉前导零
*==============================================================================

local W "$RAW/dropbox_dataset/wrds"
foreach f in "Compustat Fundamentals Annual.csv" "Compustat CRSP Link.csv" ///
             "Compustat CRSP Link_All Linking Types.csv" "CRSP Stock Header Information.csv" {
    confirm file "`W'/`f'"
}

* 小工具：把 YYYY-MM-DD 字符串转为 Stata 日期；允许空值和指定的特殊代码（如 "E"）
capture program drop _todate
program define _todate
    version 16
    syntax varname [, allow(string)]
    quietly gen _d = date(`varlist', "YMD")
    if "`allow'" != "" {
        local cond `"`varlist' == """'
        foreach a of local allow {
            local cond `"`cond' | `varlist' == "`a'""'
        }
        assert !missing(_d) | `cond'
    }
    else {
        assert !missing(_d) | `varlist' == ""
    }
    drop `varlist'
    rename _d `varlist'
    format `varlist' %td
end


*------------------------------------------------------------------------------
* 1. Compustat 年度基本面
*------------------------------------------------------------------------------
import delimited using "`W'/Compustat Fundamentals Annual.csv", ///
    varnames(1) case(lower) stringcols(_all) delimiters(",") bindquote(strict) encoding("utf-8") clear
ref_check src_comp_funda_rows `=_N'

local num gvkey cik fyear at ceq che lt pstk pstkl pstkrv re seq txditc ib sale txdi xint xrd prstkc csho dvpsx_f prcc_f
destring `num', replace
confirm numeric variable `num'           // 若有非数字内容，destring 不会转换，这里会报错
_todate datadate

assert !missing(gvkey) & !missing(datadate)
isid gvkey datadate                      // 每个公司-财年结束日一行
assert inrange(real(fyr), 1, 12) if fyr != ""   // 财年结束月份 1-12
label data "Compustat 年度基本面（WRDS 下载）"
compress
save "$BUILD/src/comp_funda.dta", replace


*------------------------------------------------------------------------------
* 2. CCM 链接表（主要链接类型）
*    linkenddt = "E" 表示链接至今有效：日期记为缺失，另存标记 linkenddt_flag
*------------------------------------------------------------------------------
import delimited using "`W'/Compustat CRSP Link.csv", ///
    varnames(1) case(lower) stringcols(_all) delimiters(",") bindquote(strict) encoding("utf-8") clear
ref_check src_ccm_link_rows `=_N'

destring gvkey lpermno lpermco cik, replace
confirm numeric variable gvkey lpermno lpermco cik
gen linkenddt_flag = linkenddt if inlist(linkenddt, "B", "E")
_todate linkdt
_todate linkenddt, allow(B E)
_todate ipodate
_todate dldte

assert !missing(gvkey) & !missing(lpermno) & !missing(linkdt)
assert inlist(linkprim, "P", "C", "J", "N")
assert missing(linkenddt) == (linkenddt_flag == "E")       // 只有 "E" 的链接没有结束日
assert !missing(dldte) if dlrsn != ""
label data "CRSP/Compustat Merged 链接表（主要链接类型）"
compress
save "$BUILD/src/ccm_link.dta", replace


*------------------------------------------------------------------------------
* 3. CCM 链接表（全部链接类型）：这里主要用公司层面的 conm、dlrsn（退市原因）、dldte（退市日）、sic
*------------------------------------------------------------------------------
import delimited using "`W'/Compustat CRSP Link_All Linking Types.csv", ///
    varnames(1) case(lower) stringcols(_all) delimiters(",") bindquote(strict) encoding("utf-8") clear
ref_check src_ccm_link_all_rows `=_N'

destring gvkey lpermno lpermco cik, replace
confirm numeric variable gvkey lpermno lpermco cik
gen linkenddt_flag = linkenddt if inlist(linkenddt, "B", "E")
_todate linkdt, allow(B)
_todate linkenddt, allow(B E)
_todate ipodate
_todate dldte

assert !missing(gvkey)
* 退市原因是两位数字代码（01 并购，02 破产，03 清算，04 反向收购，06 杠杆收购，09 转为私有，10 不再报告，...）
assert dlrsn == "" | regexm(dlrsn, "^[0-9][0-9]$")
assert !missing(dldte) if dlrsn != ""                     // 有退市原因就有退市日
* （反过来不成立：原始数据中有 5 行有退市日但没有退市原因，按原样保留）
label data "CRSP/Compustat Merged 链接表（全部链接类型）"
compress
save "$BUILD/src/ccm_link_all.dta", replace


*------------------------------------------------------------------------------
* 4. CRSP 证券头信息（CIZ 格式）：每个 permno 一行，含摘牌代码
*    DelActionType: MER 并购, GDR 因故摘牌, GEX 转换交易所, GLI 清算, N/A 未摘牌, ...
*------------------------------------------------------------------------------
import delimited using "`W'/CRSP Stock Header Information.csv", ///
    varnames(1) case(lower) stringcols(_all) delimiters(",") bindquote(strict) encoding("utf-8") clear
ref_check src_crsp_hdr_rows `=_N'

destring permno permco, replace
confirm numeric variable permno permco
_todate secinfostartdt
_todate secinfoenddt
_todate securitybegdt
_todate securityenddt

assert !missing(permno) & !missing(securityenddt)
isid permno                               // 每个 permno 一行（第 04 步依赖这一点）
assert delactiontype != ""
label data "CRSP 证券头信息（CIZ 格式）"
compress
save "$BUILD/src/crsp_header.dta", replace

program drop _todate

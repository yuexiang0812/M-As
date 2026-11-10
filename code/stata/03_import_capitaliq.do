*==============================================================================
* 03_import_capitaliq.do —— 导入 Capital IQ 数据
*（对应 Python：code/python/build_parquet.py 中 ciq_transactions、ciq_symbols、ciq_gvkey 三张表）
*
* 输入（raw/）
*   rb5xgkozvjtmwrft.dta   Capital IQ 交易数据（43 GB，466 万行 × 161 列；每行 = 一笔交易 × 一个相关公司）
*   z3icmcdmzzsnaec9.dta   Capital IQ 代码对照表（16 GB，3,292 万行；companyid ↔ gvkey/CIK/CUSIP/ISIN/ticker）
*   （若只有 .dta.zip，会先尝试用 unzipfile 解压）
* 输出（stata_build/src/、stata_build/base/）
*   src/ciq_tx.dta         只保留并购和破产两类交易、只保留用到的列（约 206 万行）
*   src/ma_headline.dta    并购交易的公告标题（每笔交易一行）
*   src/ciq_gvkey.dta      代码对照表中 gvkey 类型的全部记录
*   base/lk.dta            companyid ↔ gvkey 对照（只用常规 gvkey），每个 (companyid, gvkey) 一行
*
* 说明
*   - 两个大文件按行存储，Stata 读取时仍要扫描整个文件，各需几分钟到十几分钟
*   - 只读需要的列和行，内存占用约 2-3 GB
*==============================================================================

*------------------------------------------------------------------------------
* 0. 需要时先解压
*------------------------------------------------------------------------------
foreach f in rb5xgkozvjtmwrft z3icmcdmzzsnaec9 {
    capture confirm file "$RAW/`f'.dta"
    if _rc {
        capture confirm file "$RAW/`f'.dta.zip"
        if _rc {
            di as err "  找不到 raw/`f'.dta，也找不到 raw/`f'.dta.zip（见 raw/README.md）"
            exit 601
        }
        di as txt "  解压 raw/`f'.dta.zip ..."
        local here "`c(pwd)'"
        quietly cd "$RAW"
        capture noisily unzipfile "`f'.dta.zip", replace
        local rc = _rc
        quietly cd "`here'"
        if `rc' {
            di as err "  自动解压失败。请用解压软件把 raw/`f'.dta.zip 解压到 raw/ 下，再重新运行。"
            exit `rc'
        }
        confirm file "$RAW/`f'.dta"
    }
}

*------------------------------------------------------------------------------
* 1. 交易数据：只保留并购 (Merger/Acquisition) 和破产 (Bankruptcy) 两类交易
*------------------------------------------------------------------------------
local keepvars transactionid transactiontype tgtcompanyid tgtcompanyname tgtcompanytype tgtcompanystatus ///
    announceddate closingdate effectivedate canceleddate lateststatus statusid transchangeincontrol ///
    transstake percentacquired transactionsize localcurrency dealattitude dealapproach accountingmethod ///
    relcompanyid relcompanyname relcompanytype compreltotrans compreltype leadinvestorflag

use `keepvars' using "$RAW/rb5xgkozvjtmwrft.dta" ///
    if inlist(transactiontype, "Merger/Acquisition", "Bankruptcy"), clear

count if transactiontype == "Merger/Acquisition"
ref_check src_ciq_ma_rows `r(N)'
count if transactiontype == "Bankruptcy"
ref_check src_ciq_bk_rows `r(N)'

* 结构检查
confirm numeric variable transactionid tgtcompanyid relcompanyid announceddate closingdate effectivedate canceleddate
assert !missing(transactionid) & !missing(tgtcompanyid)
assert !missing(announceddate)                          // 每笔交易都有公告日
assert_const transactiontype, by(transactionid)         // 一笔交易只属于一类
bysort transactionid: gen byte _first = _n == 1
count if _first & transactiontype == "Merger/Acquisition"
ref_check src_ciq_ma_deals `r(N)'
count if _first & transactiontype == "Bankruptcy"
ref_check src_ciq_bk_deals `r(N)'
drop _first

* 控制权变更标记：1 = 是，2 = 否
assert inlist(transchangeincontrol, 1, 2, .)
compress
label data "Capital IQ 交易数据：并购与破产两类，只含用到的列"
save "$BUILD/src/ciq_tx.dta", replace

*------------------------------------------------------------------------------
* 2. 并购交易的公告标题（字段较长，单独读取以节省内存）
*------------------------------------------------------------------------------
use transactionid transactiontype transannheadline using "$RAW/rb5xgkozvjtmwrft.dta" ///
    if transactiontype == "Merger/Acquisition", clear
assert_const transannheadline, by(transactionid)
bysort transactionid: keep if _n == 1
ref_check src_ciq_ma_deals `=_N'
keep transactionid transannheadline
rename transannheadline headline
compress
save "$BUILD/src/ma_headline.dta", replace

*------------------------------------------------------------------------------
* 3. 代码对照表：取 gvkey 类型的记录
*    主要的 "S&P GVKey" 链接没有有效期（startdate、enddate 为空），是固定对应关系；
*    另有少量特殊 gvkey（预估报表 ProForma、ETF、剥离前/后 PreDvst/PostDvst 等），只保留但不用于匹配
*------------------------------------------------------------------------------
use companyid companyname symbolvalue symboltypename symboltypecat startdate enddate activeflag ///
    objecttypename objectid using "$RAW/z3icmcdmzzsnaec9.dta" if symboltypecat == "gvkey", clear
drop symboltypecat
rename symbolvalue gvkey_str
gen long gvkey = real(gvkey_str)
assert !missing(gvkey) & !missing(companyid)            // gvkey 都是数字
duplicates drop
ref_check src_ciq_gvkey_rows `=_N'
order companyid gvkey companyname gvkey_str symboltypename startdate enddate activeflag objecttypename objectid
sort companyid startdate
compress
label data "Capital IQ 代码对照表：gvkey 类型的记录"
save "$BUILD/src/ciq_gvkey.dta", replace

* companyid ↔ gvkey（只用常规 gvkey）
keep if inlist(symboltypename, "S&P GVKey", "GvKey - Public/Private/Public")
keep companyid gvkey
duplicates drop
ref_check lk_pairs `=_N'
isid companyid gvkey
* 绝大多数 companyid 只对应一个 gvkey
bysort companyid: gen _k = _N
by companyid: gen byte _tag = _n == 1
count if _tag
local n_cid = r(N)
count if _tag & _k == 1
di as txt "  共 " as res %9.0fc `n_cid' as txt " 个 companyid，其中只对应一个 gvkey 的占 " ///
    as res %5.1f 100 * r(N) / `n_cid' as txt "%"
drop _k _tag
sort companyid gvkey
label data "Capital IQ companyid ↔ gvkey（常规 gvkey）"
save "$BUILD/base/lk.dta", replace

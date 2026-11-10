*==============================================================================
* 02_import_hoberg.do —— 导入 Hoberg-Phillips 数据
*（对应 Python：code/python/build_parquet.py 中 tnic3_hhi、fluidity、tnic3 三张表）
*
* 输入（raw/dropbox_dataset/）
*   TNIC3HHIdata/TNIC3HHIdata.txt     每个公司-年份：TNIC-3 总相似度 tnic3tsimm、HHI tnic3hhi
*   FluidityData/FluidityData.txt     每个公司-年份：产品市场流动性 prodmktfluid
*   tnic3/tnic3_data.txt              TNIC-3 同行配对（相似度超过阈值的公司对，粗细相当于 SIC 三位行业）
*   tnic_all/tnic_all_data.zip        TNIC 全部配对（不设阈值），每年一个文本文件；第 06 步逐年读取
* 输出（stata_build/src/）
*   tnic3_hhi.dta  fluidity.dta  tnic3_YYYY.dta（每年一个：该年的 TNIC-3 配对，不含自身配对）
*
* 说明
*   - TNIC 的年份 = 财年结束日所在的日历年（Hoberg-Phillips 的约定）
*   - TNIC-3 数据里每对公司出现两次（A-B 与 B-A），并含公司自身的配对（A-A），后者在这里去掉
*==============================================================================

local H "$RAW/dropbox_dataset"

*------------------------------------------------------------------------------
* 1. TNIC-3 HHI：公司-年份面板的"骨架"（第 08 步的面板就是这 188,422 个公司-年份）
*------------------------------------------------------------------------------
import delimited using "`H'/TNIC3HHIdata/TNIC3HHIdata.txt", delimiters(tab) varnames(1) case(lower) asdouble clear
ref_check src_tnic3hhi_rows `=_N'
confirm numeric variable gvkey year tnic3tsimm tnic3hhi
assert !missing(gvkey) & !missing(year)
isid gvkey year
assert inrange(year, $TNIC_Y0, $TNIC_Y1)
compress
label data "Hoberg-Phillips TNIC-3 HHI 与总相似度"
save "$BUILD/src/tnic3_hhi.dta", replace

*------------------------------------------------------------------------------
* 2. 产品市场流动性 fluidity（Hoberg, Phillips and Prabhala 2014）
*------------------------------------------------------------------------------
import delimited using "`H'/FluidityData/FluidityData.txt", delimiters(tab) varnames(1) case(lower) asdouble clear
ref_check src_fluidity_rows `=_N'
confirm numeric variable year gvkey prodmktfluid
isid gvkey year
compress
label data "Hoberg-Phillips-Prabhala 产品市场流动性"
save "$BUILD/src/fluidity.dta", replace

*------------------------------------------------------------------------------
* 3. TNIC-3 配对：按年拆分，只保留 gvkey1、gvkey2（第 06 步用来标记"是否 TNIC-3 同行"）
*------------------------------------------------------------------------------
import delimited using "`H'/tnic3/tnic3_data.txt", delimiters(tab) varnames(1) case(lower) asdouble clear
ref_check src_tnic3_rows `=_N'
confirm numeric variable year gvkey1 gvkey2 score
keep year gvkey1 gvkey2
compress
isid year gvkey1 gvkey2
* 每对公司双向出现：A-B 存在则 B-A 也存在
preserve
rename (gvkey1 gvkey2) (gvkey2 gvkey1)
tempfile mirror
save `mirror'
restore
merge 1:1 year gvkey1 gvkey2 using `mirror', nogen assert(match)
di as txt "  [检查通过] TNIC-3 配对是对称的"

tempfile t3
save `t3'
forvalues y = $TNIC_Y0/$TNIC_Y1 {
    use `t3' if year == `y' & gvkey1 != gvkey2, clear
    ref_check tnic3_pairs_`y' `=_N'
    keep gvkey1 gvkey2
    sort gvkey1 gvkey2
    save "$BUILD/src/tnic3_`y'.dta", replace
}

*------------------------------------------------------------------------------
* 4. TNIC 全配对：确认每年的文本文件已解压
*    zip 内的路径是 tnic_all_data/tnicallYYYY.txt；解压到 raw/dropbox_dataset/tnic_all/ 下
*------------------------------------------------------------------------------
local TA "`H'/tnic_all"
capture confirm file "`TA'/tnic_all_data/tnicall$TNIC_Y1.txt"
if _rc {
    di as txt "  未找到解压后的 TNIC 全配对文本，尝试用 unzipfile 解压 tnic_all_data.zip（解压后约 23 GB）..."
    confirm file "`TA'/tnic_all_data.zip"
    local here "`c(pwd)'"
    quietly cd "`TA'"
    capture noisily unzipfile "tnic_all_data.zip", replace
    local rc = _rc
    quietly cd "`here'"
    if `rc' {
        di as err "  自动解压失败。请用解压软件把 tnic_all_data.zip 解压到 `TA'/ 下（得到 tnic_all_data/ 文件夹），再重新运行。"
        exit `rc'
    }
}
forvalues y = $TNIC_Y0/$TNIC_Y1 {
    confirm file "`TA'/tnic_all_data/tnicall`y'.txt"
}
di as txt "  [检查通过] TNIC 全配对文本 $TNIC_Y0-$TNIC_Y1 共 " $TNIC_Y1 - $TNIC_Y0 + 1 " 个文件都在"

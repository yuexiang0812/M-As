*==============================================================================
* _programs.do —— 各步骤共用的小程序（由 00_master.do 自动载入）
*
*   ref_check          把本次运行的计数与参考值比较
*   assert_const       检查：同一组内若干变量取值完全一致
*   fill_group_value   每组取唯一的非缺失值（等价于 SQL 的 any_value），并检查它确实唯一
*   add_rank_year      为每行找出锚定日期之前 1~3 年内、该公司最近的 TNIC 年份
*   map_target         Capital IQ 目标公司 companyid → gvkey，并确定排名年份
*   sum_keep_missing   collapse 之后，把"全部为缺失"的分组和设回缺失（SQL 的 sum 语义）
*   trunc_strings      把所有字符串截断到 244 个字符（与 Python 导出的 .dta 一致）
*   rival_stack        生成 stacked DID 样本
*   compare_dta        把 Stata 版输出与 Python 版输出逐格比较
*==============================================================================
version 16


* ---------------------------------------------------------------------------
* ref_check 名称 数值
*   与 _reference_counts.do 中的 REF_名称 比较。
*   一致：显示"核对通过"；不一致：REF_STRICT = 1 时中止，否则只提示。
* ---------------------------------------------------------------------------
capture program drop ref_check
program define ref_check
    version 16
    args name actual
    if `"`actual'"' == "" {
        di as err "ref_check `name'：缺少数值"
        exit 198
    }
    local expect "${REF_`name'}"
    if "`expect'" == "" {
        di as txt "  [记录] `name' = " as res %15.0fc `actual' as txt "（没有参考值）"
    }
    else if `actual' == `expect' {
        di as txt "  [核对通过] `name' = " as res %15.0fc `actual'
    }
    else {
        di as err "  [核对不符] `name'：本次 = " %15.0fc `actual' "，参考值 = " %15.0fc `expect'
        if "$REF_STRICT" == "1" {
            di as err "  REF_STRICT = 1，中止运行。若换用了不同版本的原始数据，可在 00_master.do 里把 REF_STRICT 设为 0。"
            exit 9
        }
    }
end


* ---------------------------------------------------------------------------
* assert_const 变量列表, by(分组变量)
*   检查：同一组内这些变量的取值完全一致（缺失也算一种取值）。
* ---------------------------------------------------------------------------
capture program drop assert_const
program define assert_const
    version 16
    syntax varlist, by(string)
    sort `by'
    foreach v of local varlist {
        capture by `by': assert `v' == `v'[1]
        if _rc {
            di as err "  [检查失败] `v' 在同一 (`by') 内取值不唯一"
            exit 9
        }
    }
    di as txt "  [检查通过] 同一 (`by') 内取值一致：`varlist'"
end


* ---------------------------------------------------------------------------
* fill_group_value 变量, by(分组变量)
*   每组内取唯一的非缺失值，填到组内每一行（全组缺失则保持缺失）。
*   同时检查：组内的非缺失值确实只有一个。
* ---------------------------------------------------------------------------
capture program drop fill_group_value
program define fill_group_value
    version 16
    syntax varname, by(string)
    capture confirm string variable `varlist'
    if _rc == 0 {
        * 字符串：空串排在最前，组内最后一个即非空值
        bysort `by' (`varlist'): assert `varlist' == `varlist'[_N] | `varlist' == ""
        quietly by `by': replace `varlist' = `varlist'[_N]
    }
    else {
        * 数值：缺失排在最后，组内第一个即非缺失值
        bysort `by' (`varlist'): assert `varlist' == `varlist'[1] | missing(`varlist')
        quietly by `by': replace `varlist' = `varlist'[1]
    }
end


* ---------------------------------------------------------------------------
* add_rank_year, gvkey(变量) date(日期变量) tny(文件) [lagmax(3)]
*   新建 rank_year：在 year(date)-1, year(date)-2, ..., year(date)-lagmax 中，
*   该 gvkey 出现在 TNIC 中的最近一年；找不到则缺失。
*   tny 文件：变量 tny_gvkey tny_y，每个 TNIC 公司-年份一行。
* ---------------------------------------------------------------------------
capture program drop add_rank_year
program define add_rank_year
    version 16
    syntax , gvkey(varname) date(varname) tny(string) [lagmax(integer 3)]
    capture drop rank_year
    quietly gen int rank_year = .
    forvalues L = 1/`lagmax' {
        quietly gen long tny_gvkey = `gvkey'
        quietly gen int  tny_y     = year(`date') - `L'
        quietly merge m:1 tny_gvkey tny_y using "`tny'", keep(master match) gen(_m_rank)
        quietly replace rank_year = tny_y if _m_rank == 3 & missing(rank_year)
        drop tny_gvkey tny_y _m_rank
    }
end


* ---------------------------------------------------------------------------
* map_target, lk(文件) tny(文件) [lagmax(3)]
*   内存中：每笔交易一行，含 transactionid、tgt_companyid、ann_date。
*   结果：只保留目标公司能对上 gvkey、且公告前 1~3 年内在 TNIC 中的交易；新增 tgt_gvkey、rank_year。
*   同一个 companyid 对应多个 gvkey 时：取排名年份最近的；再并列取 gvkey 较小的。
* ---------------------------------------------------------------------------
capture program drop map_target
program define map_target
    version 16
    syntax , lk(string) tny(string) [lagmax(integer 3)]
    isid transactionid
    tempfile deals
    quietly save `deals'
    keep transactionid tgt_companyid ann_date
    rename tgt_companyid companyid
    joinby companyid using "`lk'"
    add_rank_year, gvkey(gvkey) date(ann_date) tny("`tny'") lagmax(`lagmax')
    quietly gen int _neg_ry = -rank_year
    sort transactionid _neg_ry gvkey
    quietly by transactionid: keep if _n == 1
    quietly drop if missing(rank_year)
    keep transactionid gvkey rank_year
    rename gvkey tgt_gvkey
    quietly merge 1:1 transactionid using `deals', keep(match) nogen
end


* ---------------------------------------------------------------------------
* sum_keep_missing 变量列表
*   配合 collapse 使用：collapse 前为每个要求和的变量 v 生成 c_v = !missing(v)，
*   collapse 时同时求和 v 和 c_v；之后调用本程序，把 c_v == 0 的分组的 v 设为缺失。
*   （Stata 对全缺失的组求和得 0，SQL 得缺失；这里统一为 SQL 的做法。）
* ---------------------------------------------------------------------------
capture program drop sum_keep_missing
program define sum_keep_missing
    version 16
    syntax varlist
    foreach v of local varlist {
        quietly replace `v' = . if c_`v' == 0
        drop c_`v'
    }
end


* ---------------------------------------------------------------------------
* trunc_strings
*   把所有字符串变量截断到 244 个字符（Unicode 字符，非字节），与 Python 导出的 .dta 相同。
* ---------------------------------------------------------------------------
capture program drop trunc_strings
program define trunc_strings
    version 16
    quietly ds, has(type string)
    foreach v in `r(varlist)' {
        quietly replace `v' = usubstr(`v', 1, 244) if ustrlen(`v') > 244
    }
    * compress 会把 strL 转成定长字符串，并把数值变量压到最小的存储类型
    quietly compress
end


* ---------------------------------------------------------------------------
* rival_stack, family() scope() window(3) cov(2002) measures(文件) panel(文件) out(文件)
*   生成 stacked DID 样本（与 code/python/rival_tools.py 的 stacked() 默认设置相同）：
*   - 事件：强度指标表中该 口径 × 范围 有事件的 (gvkey, year)
*   - 每个事件年份 e 一个子样本（cohort），窗口 [e - window, e + window]
*   - 处理组：e 年有事件、且前后 window 年内没有别的事件年份的公司（"干净事件"）
*   - 对照组：窗口内没有任何事件的公司
*   - 只保留整个窗口都在数据覆盖期内的 cohort：cov + window ≤ e ≤ 面板最后一年 - window
* ---------------------------------------------------------------------------
capture program drop rival_stack
program define rival_stack
    version 16
    syntax , family(string) scope(string) window(integer) cov(integer) ///
        measures(string) panel(string) out(string)

    * 事件列表与"干净事件"标记
    use gvkey year n family scope using "`measures'" if family == "`family'" & scope == "`scope'" & n > 0, clear
    drop family scope
    isid gvkey year
    sort gvkey year
    by gvkey: gen _gap_prev = year - year[_n-1]
    by gvkey: gen _gap_next = year[_n+1] - year
    gen byte _clean = (missing(_gap_prev) | _gap_prev > `window') & (missing(_gap_next) | _gap_next > `window')
    tempfile ev
    quietly save `ev'

    * 面板中的协变量
    use gvkey year conm prodmktfluid tnic3hhi tnic3tsimm n_tnic3 sic sic3 sic2 manuf at sale using "`panel'", clear
    summarize year, meanonly
    local ymax = r(max)
    tempfile keys
    quietly save `keys'

    local lo = `cov' + `window'
    local hi = `ymax' - `window'
    local parts
    forvalues e = `lo'/`hi' {
        use gvkey year n _clean using `ev' if year == `e' & _clean, clear
        drop year _clean
        if _N == 0 continue
        rename n n_event
        tempfile tr`e'
        quietly save `tr`e''

        use gvkey year using `ev' if inrange(year, `e' - `window', `e' + `window'), clear
        drop year
        quietly duplicates drop
        gen byte _hit = 1
        tempfile hit`e'
        quietly save `hit`e''

        use `keys' if inrange(year, `e' - `window', `e' + `window'), clear
        quietly merge m:1 gvkey using `tr`e'', keep(master match) nogen
        quietly merge m:1 gvkey using `hit`e'', keep(master match) nogen
        quietly keep if !missing(n_event) | missing(_hit)
        drop _hit
        gen int  cohort   = `e'
        gen byte treated  = !missing(n_event)
        gen byte rel_time = year - `e'
        gen byte post     = year >= `e'
        bysort gvkey: gen byte n_obs = _N
        tempfile part`e'
        quietly save `part`e''
        local parts `parts' `part`e''
    }
    clear
    append using `parts'
    order cohort gvkey year rel_time treated post n_event n_obs
    sort cohort gvkey year
    isid cohort gvkey year
    label data "stacked DID 样本：`family' × `scope'，窗口 ±`window' 年"
    quietly compress
    save "`out'", replace
end


* ---------------------------------------------------------------------------
* compare_dta, stata(文件) python(文件) key(关键变量) [tol(1e-6)]
*   按关键变量一一对应后逐列比较。数值：reldif <= tol 视为相同（两边都缺失也算相同）；
*   字符串：完全相同。结果写入 r(n_bad)（不一致的格子数）。
* ---------------------------------------------------------------------------
capture program drop compare_dta
program define compare_dta, rclass
    version 16
    syntax , stata(string) python(string) key(string) [tol(real 1e-6)]
    di as txt _n "{hline 100}" _n "比较：" as res "`stata'" as txt _n "  与：" as res "`python'"

    use "`python'", clear
    quietly ds
    local pyvars `r(varlist)'
    local pyonly
    foreach v of local pyvars {
        if !`: list v in key' rename `v' _py_`v'
    }
    tempfile py
    quietly save `py'

    use "`stata'", clear
    quietly ds
    local stvars `r(varlist)'
    isid `key'
    quietly merge 1:1 `key' using `py'
    quietly count if _merge == 1
    local only_st = r(N)
    quietly count if _merge == 2
    local only_py = r(N)
    quietly count if _merge == 3
    local both = r(N)
    di as txt "  行：两边都有 " as res %12.0fc `both' as txt "；只在 Stata 版 " as res %9.0fc `only_st' ///
        as txt "；只在 Python 版 " as res %9.0fc `only_py'
    quietly keep if _merge == 3
    drop _merge

    local n_bad = 0
    local missing_cols
    foreach v of local stvars {
        if `: list v in key' continue
        capture confirm variable _py_`v'
        if _rc {
            local missing_cols `missing_cols' `v'
            continue
        }
        capture confirm string variable `v'
        local st_str = (_rc == 0)
        capture confirm string variable _py_`v'
        local py_str = (_rc == 0)
        if `st_str' != `py_str' {
            * 一边是字符串、一边是数值：只有两边都"全为空"时才算一致
            if `st_str' quietly count if `v' != "" | !missing(_py_`v')
            else        quietly count if !missing(`v') | _py_`v' != ""
        }
        else if `st_str' {
            quietly count if `v' != _py_`v'
        }
        else {
            quietly count if (missing(`v') != missing(_py_`v')) | ///
                (!missing(`v') & !missing(_py_`v') & reldif(`v', _py_`v') > `tol')
        }
        if r(N) > 0 {
            di as err "  [不一致] `v'：" %9.0fc r(N) " 行"
            local n_bad = `n_bad' + r(N)
        }
    }
    foreach v of local pyvars {
        if `: list v in key' continue
        if !`: list v in stvars' local pyonly `pyonly' `v'
    }
    if "`missing_cols'" != "" di as err "  只在 Stata 版的列：`missing_cols'"
    if "`pyonly'" != ""       di as err "  只在 Python 版的列：`pyonly'"
    local n_bad = `n_bad' + `only_st' + `only_py'
    if `n_bad' == 0 & "`missing_cols'`pyonly'" == "" {
        di as txt "  [一致] 全部 " %12.0fc `both' " 行、" `: word count `stvars'' " 列相同（数值容差 `tol'）"
    }
    return scalar n_bad = `n_bad'
    return scalar n_cols_diff = `: word count `missing_cols' `pyonly''
end

*==============================================================================
* 10_compare_python.do —— 把 Stata 版的最终数据集与 Python 版逐格比较
*
* 比较对象
*   stata_output/*.dta              本 Stata 流程的输出
*   rival_stata/*.dta               Python 流程导出的同名文件（交付数据集；若没有这个文件夹则跳过）
*   docs/rival_summary_*.csv        Python 流程的汇总统计
*
* 比较方式（compare_dta，见 _programs.do）
*   - 按关键变量一一对应，报告只在一边出现的行
*   - 数值：相对误差 reldif(x, y) ≤ COMPARE_TOL（默认 1e-6）视为相同；两边都缺失也算相同
*     （浮点求和的顺序不同会带来最后几位的差异，因此不要求完全相等）
*   - 字符串：完全相同
*==============================================================================

capture confirm file "$PYOUT/rival_events.dta"
if _rc {
    di as txt "  没有找到 Python 版的输出（$PYOUT/rival_events.dta），跳过比较。"
    exit
}

local tol $COMPARE_TOL
local total_bad 0
local n_files 0

* 文件名 关键变量
local f1  rival_events            event_id
local f2  rival_acquirers         event_id acq_companyid
local f3  rival_exposures_ma      event_id gvkey
local f4  rival_exposures_bk      event_id gvkey
local f5  rival_exposures_reg     event_id gvkey
local f6  rival_panel_ev_fis      gvkey year
local f7  rival_panel_ev_cal      gvkey year
local f8  rival_panel_ann_fis     gvkey year
local f9  rival_panel_ann_cal     gvkey year
local f10 rival_measures_ev_fis   gvkey year family scope
local i 11
foreach s in ma_riv_k10 ma_riv_k10t ma_riv_k20 ma_riv_k20t ma_riv50_k10t ma_rivt_k10t ma_hor_k5t ma_sic_k5t ///
             ma_any_k1 ma_fin_k10t mc_any_k10t bk_k10t dx_k10t {
    local f`i' stacked_`s'_w3 cohort gvkey year
    local ++i
}
local nf = `i' - 1

forvalues j = 1/`nf' {
    gettoken name key : f`j'
    capture confirm file "$PYOUT/`name'.dta"
    if _rc {
        di as txt _n "  Python 版没有 `name'.dta，跳过"
        continue
    }
    compare_dta, stata("$OUT/`name'.dta") python("$PYOUT/`name'.dta") key(`key') tol(`tol')
    local total_bad = `total_bad' + r(n_bad) + r(n_cols_diff)
    local ++n_files
}

* 汇总统计（CSV）
foreach pair in "rival_summary_events_by_year year" "rival_summary_treatment family scope" {
    gettoken name key : pair
    capture confirm file "$ROOT/docs/`name'.csv"
    if _rc continue
    import delimited using "$ROOT/docs/`name'.csv", varnames(1) case(lower) clear
    tempfile py
    save `py'
    import delimited using "$OUT/`name'.csv", varnames(1) case(lower) clear
    tempfile st
    save `st'
    compare_dta, stata(`st') python(`py') key(`key') tol(`tol')
    local total_bad = `total_bad' + r(n_bad) + r(n_cols_diff)
    local ++n_files
}

di as txt _n "{hline 100}"
if `total_bad' == 0 {
    di as txt "比较完成：`n_files' 个文件与 Python 版完全一致（数值容差 `tol'）。"
}
else {
    di as err "比较完成：共有 `total_bad' 处不一致（逐文件明细见上）。"
    di as err "请对照日志检查对应步骤；若只是个别浮点数在容差附近，可适当放宽 COMPARE_TOL。"
}
di as txt "{hline 100}"

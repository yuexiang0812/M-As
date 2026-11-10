*==============================================================================
* 00_master.do —— Stata 版完整流程：从原始数据到全部最终数据集
*
* 这套 do-file 与 Python 流程（code/python/）一一对应，按相同的规则从原始数据重新构建
* 全部最终数据集；最后一步把结果与 Python 版的交付数据逐格比较。
*
* 用法
*   1. 按 raw/README.md 把原始数据放进 raw/，并解压三个文件（Stata 不能直接读压缩包）。
*      若未解压，第 02、03 步会尝试用 Stata 的 unzipfile 自动解压。
*   2. 打开 Stata（16 或更高版本），把工作目录切换到项目根目录（含 raw/、code/ 的那个文件夹）：
*         cd "D:/research/M-As"
*   3. 运行：
*         do code/stata/00_master.do
*
* 输出
*   stata_output/        最终数据集（文件名与 Python 版的 rival_stata/ 相同，可逐个对照）
*   stata_build/         中间文件（运行完可以删除）
*   stata_build/logs/    每一步的日志（审计时请看这里）
*
* 资源（估计，视机器而定）
*   内存：建议 16 GB 以上（第 06 步每次读入一年的 TNIC 全配对，最多约 5700 万行）
*   磁盘：raw/ 解压后约 90 GB；stata_build/ 约 6 GB；stata_output/ 约 2 GB
*   时间：约 3-6 小时，主要花在第 03 步（读 43 GB 的 Capital IQ 文件）和第 06 步（读 23 GB 的 TNIC 文本）
*
* 每一步都包含：
*   - 文件头说明：目的、输入、输出、规则
*   - assert / isid：数据结构与逻辑的硬性检查，不满足就中止
*   - ref_check：把行数、事件数与交付版数据集（参考值）核对
*==============================================================================
version 16
clear all
set more off
set varabbrev off          // 禁止变量名缩写，避免误引用变量
set linesize 120

* ---------------------------------------------------------------------------
* 路径：默认项目根目录 = 当前工作目录
* ---------------------------------------------------------------------------
global ROOT  "`c(pwd)'"
global RAW   "$ROOT/raw"
global CODE  "$ROOT/code/stata"
global BUILD "$ROOT/stata_build"
global OUT   "$ROOT/stata_output"
global PYOUT "$ROOT/rival_stata"          // Python 版交付的 Stata 文件（第 10 步与之比较；没有则跳过）
global LOGS  "$BUILD/logs"

capture confirm file "$ROOT/raw/README.md"
if _rc {
    di as err "当前目录不是项目根目录（找不到 raw/README.md）。请先 cd 到包含 raw/ 和 code/ 的文件夹。"
    exit 601
}
foreach d in "$BUILD" "$BUILD/src" "$BUILD/base" "$BUILD/stage" "$BUILD/nb" "$BUILD/meas" "$LOGS" "$OUT" {
    capture mkdir "`d'"
}

* ---------------------------------------------------------------------------
* 参数（与 code/python/build_rival_events.py 中的同名参数一致；改动需两边同步）
* ---------------------------------------------------------------------------
global RANK_LAG_MAX      3      // 排名年份 = 事件公告前最近的 TNIC 年份，最多往前找 3 年
global NEAR_DUP_DAYS     365    // 同一目标公司在此天数内的多笔控制权交易只算一次
global POST_EXIT_DAYS    180    // 交易完成日晚于目标退市日超过此天数：标记为退市后的再次转手
global CANCEL_ACQ_DAYS   730    // 取消的交易若目标在此天数内被收购，不作为安慰剂
global EXIT_CONFIRM_DAYS 365    // 交易完成日与 Compustat/CRSP 并购退市日相差在此以内：确认退出
global MAX_RANK          100    // 近邻表保留的最大排名（另保留全部 TNIC-3 同行）
global KS      "1 3 5 10 20 50 100"
global TNIC_Y0 1988
global TNIC_Y1 2023
global STACK_WINDOW 3

* ---------------------------------------------------------------------------
* 核对开关
* ---------------------------------------------------------------------------
global REF_STRICT  1        // 1 = 计数与参考值不符时中止；0 = 只提示
global COMPARE_TOL 1e-6     // 第 10 步比较数值时允许的相对误差

* ---------------------------------------------------------------------------
* 要运行的步骤（1 = 运行，0 = 跳过；后面的步骤依赖前面步骤的输出）
* ---------------------------------------------------------------------------
global RUN_01 1    // 导入 Compustat / CRSP
global RUN_02 1    // 导入 Hoberg-Phillips（TNIC-3、HHI、fluidity），准备 TNIC 全配对文本
global RUN_03 1    // 导入 Capital IQ（交易数据、companyid-gvkey 对照）
global RUN_04 1    // 基础表
global RUN_05 1    // 事件表
global RUN_06 1    // TNIC 近邻表（最耗时）
global RUN_07 1    // 暴露长表
global RUN_08 1    // 强度指标与公司-年份面板
global RUN_09 1    // stacked 样本、汇总统计、导出最终数据集
global RUN_10 1    // 与 Python 版结果比较

do "$CODE/_programs.do"
do "$CODE/_reference_counts.do"

* ---------------------------------------------------------------------------
* 逐步运行，每步单独记日志
* ---------------------------------------------------------------------------
capture program drop run_step
program define run_step
    version 16
    args num name
    if "${RUN_`num'}" != "1" {
        di as txt "跳过第 `num' 步：`name'"
        exit
    }
    capture log close _step
    quietly log using "$LOGS/`num'_`name'.log", replace text name(_step)
    di as txt _n "{hline 100}" _n "第 `num' 步：`name'    开始于 `c(current_date)' `c(current_time)'" _n "{hline 100}"
    timer clear 1
    timer on 1
    capture noisily do "$CODE/`num'_`name'.do"
    local rc = _rc
    timer off 1
    quietly timer list 1
    if `rc' {
        di as err _n "第 `num' 步出错（错误代码 `rc'），已中止。详见日志：$LOGS/`num'_`name'.log"
        log close _step
        exit `rc'
    }
    di as txt _n "第 `num' 步完成，用时 " as res %8.1f r(t1)/60 as txt " 分钟"
    log close _step
end

run_step 01 import_compustat_crsp
run_step 02 import_hoberg
run_step 03 import_capitaliq
run_step 04 base_tables
run_step 05 events
run_step 06 neighbors
run_step 07 exposures
run_step 08 panel
run_step 09 stacked_export
run_step 10 compare_python

di as txt _n "{hline 100}" _n "全部完成。最终数据集在 $OUT/，日志在 $LOGS/。" _n "{hline 100}"

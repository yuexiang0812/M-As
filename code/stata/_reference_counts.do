*==============================================================================
* _reference_counts.do —— 参考值（由 Python 流程生成的交付版数据集统计得到）
*
* 用途：各 do-file 用 ref_check 把本次 Stata 运行得到的行数/计数与这里的参考值核对。
*       参考值来自同一批原始数据经 Python 流程（code/python/）得到的交付版数据集。
*       如果你换用了更新的原始数据，计数自然会变：把 00_master.do 里的 REF_STRICT 设为 0，
*       不符时只提示、不中断。
*
* 本文件由脚本自动生成，请勿手工修改。
*==============================================================================

* ---- 原始数据（导入后的行数） ----
global REF_src_comp_funda_rows = 327906
global REF_src_ccm_link_rows = 32824
global REF_src_ccm_link_all_rows = 110124
global REF_src_crsp_hdr_rows = 40518
global REF_src_tnic3hhi_rows = 188422
global REF_src_fluidity_rows = 182963
global REF_src_tnic3_rows = 27161830
global REF_src_ciq_gvkey_rows = 148133
global REF_src_ciq_ma_rows = 1921479
global REF_src_ciq_bk_rows = 143646
global REF_src_ciq_ma_deals = 1167133
global REF_src_ciq_bk_deals = 28851

* ---- Capital IQ 与 gvkey 对照 ----
global REF_lk_pairs = 146476

* ---- TNIC 全配对：每年的行数（含自身配对） ----
global REF_tnicall_rows_1988 = 14032516
global REF_tnicall_rows_1989 = 30082941
global REF_tnicall_rows_1990 = 30753384
global REF_tnicall_rows_1991 = 31426370
global REF_tnicall_rows_1992 = 32536941
global REF_tnicall_rows_1993 = 38563462
global REF_tnicall_rows_1994 = 44767768
global REF_tnicall_rows_1995 = 47976871
global REF_tnicall_rows_1996 = 56818927
global REF_tnicall_rows_1997 = 56595105
global REF_tnicall_rows_1998 = 53660585
global REF_tnicall_rows_1999 = 50570251
global REF_tnicall_rows_2000 = 45678278
global REF_tnicall_rows_2001 = 38152431
global REF_tnicall_rows_2002 = 32485197
global REF_tnicall_rows_2003 = 28364707
global REF_tnicall_rows_2004 = 26964799
global REF_tnicall_rows_2005 = 25957608
global REF_tnicall_rows_2006 = 25379600
global REF_tnicall_rows_2007 = 24431922
global REF_tnicall_rows_2008 = 21918315
global REF_tnicall_rows_2009 = 19718471
global REF_tnicall_rows_2010 = 18416805
global REF_tnicall_rows_2011 = 17390515
global REF_tnicall_rows_2012 = 16637331
global REF_tnicall_rows_2013 = 17069467
global REF_tnicall_rows_2014 = 18241123
global REF_tnicall_rows_2015 = 18040013
global REF_tnicall_rows_2016 = 17231982
global REF_tnicall_rows_2017 = 16716117
global REF_tnicall_rows_2018 = 16710504
global REF_tnicall_rows_2019 = 16884763
global REF_tnicall_rows_2020 = 17121257
global REF_tnicall_rows_2021 = 20807837
global REF_tnicall_rows_2022 = 20215874
global REF_tnicall_rows_2023 = 16638381

* ---- TNIC-3：每年的配对数（不含自身） ----
global REF_tnic3_pairs_1988 = 307870
global REF_tnic3_pairs_1989 = 634720
global REF_tnic3_pairs_1990 = 658184
global REF_tnic3_pairs_1991 = 693530
global REF_tnic3_pairs_1992 = 782308
global REF_tnic3_pairs_1993 = 934140
global REF_tnic3_pairs_1994 = 1021066
global REF_tnic3_pairs_1995 = 1088774
global REF_tnic3_pairs_1996 = 1190430
global REF_tnic3_pairs_1997 = 1131390
global REF_tnic3_pairs_1998 = 1086472
global REF_tnic3_pairs_1999 = 1166928
global REF_tnic3_pairs_2000 = 1115134
global REF_tnic3_pairs_2001 = 950392
global REF_tnic3_pairs_2002 = 838004
global REF_tnic3_pairs_2003 = 776166
global REF_tnic3_pairs_2004 = 714566
global REF_tnic3_pairs_2005 = 694218
global REF_tnic3_pairs_2006 = 704850
global REF_tnic3_pairs_2007 = 678694
global REF_tnic3_pairs_2008 = 610740
global REF_tnic3_pairs_2009 = 527696
global REF_tnic3_pairs_2010 = 505442
global REF_tnic3_pairs_2011 = 495696
global REF_tnic3_pairs_2012 = 480342
global REF_tnic3_pairs_2013 = 509008
global REF_tnic3_pairs_2014 = 575358
global REF_tnic3_pairs_2015 = 593656
global REF_tnic3_pairs_2016 = 576818
global REF_tnic3_pairs_2017 = 586990
global REF_tnic3_pairs_2018 = 640186
global REF_tnic3_pairs_2019 = 665470
global REF_tnic3_pairs_2020 = 696568
global REF_tnic3_pairs_2021 = 856474
global REF_tnic3_pairs_2022 = 819078
global REF_tnic3_pairs_2023 = 666050

* ---- 近邻表：每年的行数 ----
global REF_nb_rows_1988 = 539993
global REF_nb_rows_1989 = 959079
global REF_nb_rows_1990 = 985440
global REF_nb_rows_1991 = 1012344
global REF_nb_rows_1992 = 1089801
global REF_nb_rows_1993 = 1256966
global REF_nb_rows_1994 = 1368127
global REF_nb_rows_1995 = 1430756
global REF_nb_rows_1996 = 1532068
global REF_nb_rows_1997 = 1474188
global REF_nb_rows_1998 = 1427805
global REF_nb_rows_1999 = 1490093
global REF_nb_rows_2000 = 1420609
global REF_nb_rows_2001 = 1233059
global REF_nb_rows_2002 = 1103972
global REF_nb_rows_2003 = 1024481
global REF_nb_rows_2004 = 959230
global REF_nb_rows_2005 = 943632
global REF_nb_rows_2006 = 952763
global REF_nb_rows_2007 = 918730
global REF_nb_rows_2008 = 845572
global REF_nb_rows_2009 = 759712
global REF_nb_rows_2010 = 732916
global REF_nb_rows_2011 = 712255
global REF_nb_rows_2012 = 690114
global REF_nb_rows_2013 = 718432
global REF_nb_rows_2014 = 784040
global REF_nb_rows_2015 = 798439
global REF_nb_rows_2016 = 781042
global REF_nb_rows_2017 = 787609
global REF_nb_rows_2018 = 838997
global REF_nb_rows_2019 = 863806
global REF_nb_rows_2020 = 905364
global REF_nb_rows_2021 = 1086616
global REF_nb_rows_2022 = 1051838
global REF_nb_rows_2023 = 888260

* ---- 基础表 ----
global REF_tny_rows = 188422
global REF_tnf_rows = 19162
global REF_fy_rows = 327354
global REF_comp_hdr_rows = 46538
global REF_crsp_hdr_rows = 40518

* ---- 事件表 ----
global REF_events_rows = 22583
global REF_ev_ma = 5723
global REF_ev_ma_valid = 5691
global REF_ev_ma_cancelled = 1332
global REF_ev_ma_cancelled_valid = 792
global REF_ev_ma_pending = 159
global REF_ev_ma_pending_valid = 0
global REF_ev_bankruptcy = 1192
global REF_ev_bankruptcy_valid = 1185
global REF_ev_reg_ma = 8891
global REF_ev_reg_ma_valid = 8891
global REF_ev_reg_distress = 5286
global REF_ev_reg_distress_valid = 5286
global REF_ev_ma_near_dup = 32
global REF_ev_ma_post_exit = 162
global REF_ev_ma_exit_confirmed = 4568
global REF_ev_mc_tgt_acq_after = 476
global REF_ev_reg_ma_has_ciq = 4541

* ---- 买方表与公司自己的并购活动 ----
global REF_acq_rows = 13491
global REF_acq_with_gvkey = 7531
global REF_acq_in_tnic = 5248
global REF_own_rows = 111880
global REF_own_acq = 76881
global REF_own_tgt = 10581
global REF_own_div = 24418

* ---- 市场汇总与暴露长表 ----
global REF_market_rows = 188422
global REF_expo_rows = 4493368
global REF_expo_ma = 1215455
global REF_expo_ma_cancelled = 216178
global REF_expo_ma_pending = 34075
global REF_expo_bankruptcy = 211242
global REF_expo_reg_ma = 2054903
global REF_expo_reg_distress = 761515
global REF_expo_focal_is_acq = 4222
global REF_evf_ma_valid_horizontal = 1763
global REF_evf_ma_valid_same_sic3 = 1984
global REF_evf_ma_valid_strategic = 4496

* ---- 强度指标与面板 ----
global REF_meas_rows_ev_fis = 5862103
global REF_panel_rows_ev_fis = 188422
global REF_panel_cols_ev_fis = 484
global REF_meas_rows_ev_cal = 5854627
global REF_panel_rows_ev_cal = 188422
global REF_panel_cols_ev_cal = 484
global REF_meas_rows_ann_fis = 5792096
global REF_panel_rows_ann_fis = 188422
global REF_panel_cols_ann_fis = 484
global REF_meas_rows_ann_cal = 5770786
global REF_panel_rows_ann_cal = 188422
global REF_panel_cols_ann_cal = 484
global REF_panel_treated_ma_riv_k10 = 3666
global REF_panel_treated_ma_riv_k10t = 3292
global REF_panel_treated_ma_riv_k20 = 8840
global REF_panel_treated_ma_riv50_k10t = 7363
global REF_panel_treated_ma_rivt_k10t = 11354
global REF_panel_treated_ma_hor_k5t = 7957
global REF_panel_treated_ma_any_k1 = 4358
global REF_panel_treated_mc_any_k10t = 4786
global REF_panel_treated_bk_k10t = 5689
global REF_panel_treated_dx_k10t = 19888

* ---- stacked 样本的行数 ----
global REF_stack_rows_bk_k10t_w3 = 380883
global REF_stack_rows_dx_k10t_w3 = 647547
global REF_stack_rows_ma_any_k1_w3 = 385825
global REF_stack_rows_ma_fin_k10t_w3 = 382886
global REF_stack_rows_ma_hor_k5t_w3 = 326954
global REF_stack_rows_ma_riv50_k10t_w3 = 334610
global REF_stack_rows_ma_riv_k10_w3 = 405114
global REF_stack_rows_ma_riv_k10t_w3 = 415131
global REF_stack_rows_ma_riv_k20_w3 = 311514
global REF_stack_rows_ma_riv_k20t_w3 = 346291
global REF_stack_rows_ma_rivt_k10t_w3 = 296809
global REF_stack_rows_ma_sic_k5t_w3 = 318274
global REF_stack_rows_mc_any_k10t_w3 = 383544


# 假设选表全对（gold 上下文）＝ SQL 生成环节天花板基线

本报告开头即明确：`--gold-context` 打开，第二轮写 SQL 的 `{schema_context}` 用每题 `case["models"]`（gold 表集合）渲染，第一轮 `select` 整条跳过；这是「表信息完全正确」前提下，当前生成 / 修复闭环的**下游天花板基线**，是后续调优 SQL 生成环节的起点读数。报告只陈列这一臂的读数，只报数、不作因果结论。

## 1. 口径与固定参数

- run-id：`official-2026-12-16-es2-20261214-list-top20-r03-nothink-select-r1-gold-context`；档：`C`（`manifest.configs == ["C"]`）；题数 198，全部进分母，不剔样本。
- 评测集 `cases/es2_official.20261214.json`（198 题）；`cases_sha256=74c356c1203684ff4c04d1bc7e8f59f42949423a6fbc28a162f5cd5a630c5599`。
- 模型 `Qwen3-32B-GPTQ-Int4`、temperature 0.0、top_p 1.0、max_tokens 8192、关 thinking（`LLM_DISABLE_THINKING=1`）。
- `--context select --fair-context --value-domain-columns --rounds 4 --start generate --dialect hive --emit catalog`，未加 `--grade`；`--top-n 20 --rerank-weight 0.3 --prior-weight 1.0 --column-desc-budget 800`；`--prior-questions '200道问题SQL清单-20261214.md'`；缓存 `retrieval/index.json`。
- 本臂开关：`--two-round --gold-context`；`--rules-full` 未开。
- `final_ok` 取末轮 `compile_sql()['ok']`；「首轮编译通过数」取 `rounds[0].compile.ok`；「用了几轮」取 `rounds_used`。
- 执行等价复用 `exec_lab.judge.judge_case()`：gold SQL 取 `case["fixed_sql"]`，模型 SQL 取 `rounds[-1]["sql"]`；列数不等即 `mismatch`，否则按位置对齐列、忽略列名/别名与行序、数值归一、NULL 用哨兵，行多重集相等才 `match`；翻译或执行失败为 `cannot_run`。只读挂载 `data/local_sample/aw_hive.duckdb`（READ_ONLY ATTACH + `USE aw_hive` + `SET search_path`，复用 `sample_lab` 既有 Hive 宏）。判据结果只进本报告的列，不写回 `trace["grade"]`、不进 prompt / 磁带 key、不替换既有判据、不新增等价归一判据。

## 2. 计数（分母 198）

- 末轮编译通过（`final_ok`）：**192/198**。
- 首轮（`rounds[0]`）编译通过：**188/198**。
- 执行等价三态：`match` **61** / `mismatch` **117** / `cannot_run` **20**；三者之和 **198**（= 分母 198）。
- 调用量：第一轮 `select` 0 次；第二轮 `generate`（round 1 / config None）198 次；修复轮按编译结果触发，按实际录到的磁带行数计。

## 3. 逐题表（198 行）

| 题号 | gold 表 | 末轮 final_ok | 执行等价（match\|mismatch\|cannot_run） | 用了几轮 |
|---|---|---|---|---|
| E2-01 | dwd_device_history_track_di | true | match | 1 |
| E2-02 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-03 | dwd_device_history_track_di | true | match | 1 |
| E2-04 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-05 | dwd_device_history_track_di | true | match | 1 |
| E2-06 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-07 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-08 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-09 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-10 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-11 | dim_did_info_kudu, dwd_device_history_track_di | true | mismatch | 1 |
| E2-12 | dwd_aoi_info | true | match | 1 |
| E2-13 | dwd_aoi_info | true | mismatch | 1 |
| E2-14 | dwd_aoi_info | true | match | 1 |
| E2-15 | dwd_aoi_info, dwd_device_history_track_di | true | match | 1 |
| E2-16 | dwd_aoi_info, dwd_device_history_track_di | true | mismatch | 1 |
| E2-17 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-18 | dws_cell_work_residence_mi | true | mismatch | 1 |
| E2-19 | dwd_device_history_track_di | true | match | 1 |
| E2-20 | dwd_ios_daa_bhv_hi, ods_android_daa_1h | false | mismatch | 4 |
| E2-21 | dwd_device_history_track_di | true | match | 1 |
| E2-22 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-23 | dwd_device_history_track_di | true | match | 1 |
| E2-24 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-25 | dwd_ios_daa_bhv_hi, ods_android_daa_1h | false | mismatch | 4 |
| E2-26 | dwd_device_history_track_di | true | match | 1 |
| E2-27 | dwd_device_history_track_di | true | match | 1 |
| E2-28 | dim_cell_info | true | mismatch | 1 |
| E2-29 | dim_app_id_info | true | mismatch | 1 |
| E2-30 | dim_did_info_kudu | true | match | 1 |
| E2-31 | dim_did_info_kudu | true | match | 1 |
| E2-32 | dwd_ios_daa_bhv_hi, ods_android_daa_1h | false | mismatch | 4 |
| E2-33 | dwd_ios_daa_bhv_hi, ods_android_daa_1h | true | mismatch | 1 |
| E2-34 | dim_app_id_info, dwd_device_app_all | true | mismatch | 1 |
| E2-35 | dim_app_id_info, dwd_device_app_all | true | match | 1 |
| E2-36 | dwd_device_history_track_di | true | match | 1 |
| E2-37 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-38 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-39 | dwd_device_history_track_di | true | cannot_run | 1 |
| E2-40 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-41 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-42 | dwd_device_history_track_di | true | cannot_run | 1 |
| E2-43 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-44 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-45 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-46 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-47 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-48 | dim_app_id_info, dwd_device_app_all, dwd_device_history_track_di | true | mismatch | 1 |
| E2-49 | dim_app_id_info, dwd_device_app_all, dwd_device_history_track_di | true | mismatch | 1 |
| E2-50 | dwd_device_history_track_di | true | cannot_run | 1 |
| E2-51 | dwd_device_history_track_di | true | cannot_run | 1 |
| E2-52 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-53 | dwd_device_history_track_di | true | cannot_run | 1 |
| E2-54 | dwd_device_history_track_di | true | cannot_run | 1 |
| E2-55 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-56 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-57 | dim_did_info_kudu | true | mismatch | 1 |
| E2-58 | dim_app_id_info, dwd_device_app_all | true | match | 1 |
| E2-59 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-60 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-61 | dim_app_id_info, dwd_device_app_all, dwd_device_history_track_di | true | mismatch | 1 |
| E2-62 | dim_app_id_info, dwd_device_app_all, dwd_device_history_track_di | true | mismatch | 1 |
| E2-63 | dim_did_info_kudu | true | match | 1 |
| E2-64 | dim_did_info_kudu | true | match | 1 |
| E2-65 | dim_did_info_kudu | true | match | 1 |
| E2-66 | dim_app_id_info, dim_did_info_kudu, dwd_device_app_all, dwd_device_history_track_di | true | cannot_run | 1 |
| E2-67 | dim_app_id_info, dwd_device_app_all | true | mismatch | 1 |
| E2-68 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-69 | dim_app_id_info, dwd_device_app_all, dwd_device_history_track_di | false | cannot_run | 4 |
| E2-70 | dim_app_id_info, dwd_device_app_all, dwd_device_history_track_di | true | mismatch | 1 |
| E2-71 | dim_app_id_info, dwd_device_app_all, dwd_device_history_track_di | true | mismatch | 1 |
| E2-72 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-73 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-74 | dim_app_id_info, dwd_device_app_all, dwd_device_history_track_di | true | mismatch | 2 |
| E2-75 | dwd_device_history_track_di | true | cannot_run | 1 |
| E2-76 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-77 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-78 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-79 | dwd_device_history_track_di | false | cannot_run | 4 |
| E2-80 | dwd_risk_ip_geo_all_v3 | true | match | 1 |
| E2-81 | dwd_risk_ip_geo_all_v3 | true | match | 1 |
| E2-82 | dwd_risk_ip_geo_all_v3 | true | match | 1 |
| E2-83 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-84 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-85 | dwd_device_history_track_di | true | match | 1 |
| E2-86 | dwd_device_history_track_di | true | match | 1 |
| E2-87 | dwd_device_history_track_di | true | match | 1 |
| E2-88 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-89 | dwd_device_history_track_di | true | cannot_run | 1 |
| E2-90 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-91 | dwd_device_history_track_di | true | match | 1 |
| E2-92 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-93 | dwd_device_install_uninstall_list | true | match | 1 |
| E2-94 | dwd_device_install_uninstall_list | true | match | 2 |
| E2-95 | dwd_device_install_uninstall_list | true | mismatch | 1 |
| E2-96 | dwd_device_install_uninstall_list | true | mismatch | 1 |
| E2-97 | dwd_device_install_uninstall_list | true | match | 1 |
| E2-98 | dwd_device_install_uninstall_list | true | match | 1 |
| E2-99 | dwd_device_install_uninstall_list | true | cannot_run | 1 |
| E2-100 | dwd_ipv6_report_di | true | match | 1 |
| E2-101 | dws_did_install_app_mi | true | mismatch | 1 |
| E2-102 | dws_did_install_app_mi | true | match | 1 |
| E2-103 | dws_did_install_app_mi | true | mismatch | 1 |
| E2-104 | dws_did_install_app_mi | true | mismatch | 1 |
| E2-105 | dws_did_install_app_mi | false | match | 4 |
| E2-106 | dws_did_only_install_app_mi | true | mismatch | 1 |
| E2-107 | dws_szlm_open_category_did_mi | true | match | 1 |
| E2-108 | dws_szlm_open_category_did_mi | true | mismatch | 1 |
| E2-109 | dws_szlm_open_category_did_mi | true | match | 1 |
| E2-110 | dim_app_category | true | mismatch | 1 |
| E2-111 | dwd_did_wifi_conn_di | true | mismatch | 1 |
| E2-112 | dwd_did_wifi_conn_di | true | mismatch | 1 |
| E2-113 | dwd_did_wifi_conn_di | true | mismatch | 1 |
| E2-114 | dwd_did_wifi_conn_di | true | mismatch | 1 |
| E2-115 | dwd_did_wifi_conn_di | true | mismatch | 1 |
| E2-116 | dws_did_wifi_conn_mi | true | match | 1 |
| E2-117 | dws_did_wifi_conn_mi | true | match | 1 |
| E2-118 | dwd_trace_wifi_di | true | mismatch | 1 |
| E2-119 | dwd_trace_wifi_di | true | match | 1 |
| E2-120 | dwd_trace_wifi_di | true | cannot_run | 1 |
| E2-121 | dwd_trace_wifi_di | true | match | 1 |
| E2-122 | dim_ap_location_in_geohash | true | cannot_run | 1 |
| E2-123 | dwd_ip_risk_score_di | true | match | 1 |
| E2-124 | dwd_ip_risk_score_di | true | mismatch | 1 |
| E2-125 | dim_did_info_kudu | true | mismatch | 1 |
| E2-126 | dwd_ip_risk_score_di | true | match | 1 |
| E2-127 | dwd_ip_risk_score_di | true | mismatch | 1 |
| E2-128 | dwd_ip_risk_score_di | true | mismatch | 1 |
| E2-129 | dwd_ip_device_base_score_di | true | mismatch | 1 |
| E2-130 | dim_cell_info | true | mismatch | 1 |
| E2-131 | dwd_ip_decay_score_di | true | mismatch | 1 |
| E2-132 | dwd_ip_risk_device_score_di | true | mismatch | 1 |
| E2-133 | dwd_ip_risk_device_score_di | true | match | 1 |
| E2-134 | dwd_ip_device_base_score_di, dwd_ip_risk_device_score_di | true | match | 1 |
| E2-135 | dws_cell_work_residence_mi | true | mismatch | 1 |
| E2-136 | dws_cell_work_residence_mi | true | match | 1 |
| E2-137 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-138 | dws_ip_seg_work_residence_mi | true | mismatch | 1 |
| E2-139 | dws_device_work_residence_mi | true | mismatch | 1 |
| E2-140 | dws_device_work_residence_mi | true | mismatch | 1 |
| E2-141 | dws_did_aoi_type_mi | true | mismatch | 1 |
| E2-142 | ods_android_daa_1h | true | match | 1 |
| E2-143 | dws_did_aoi_type_mi | true | mismatch | 1 |
| E2-144 | dws_device_industry_pref_mi | true | mismatch | 1 |
| E2-145 | dws_device_industry_pref_mi | true | match | 1 |
| E2-146 | dws_device_industry_pref_mi, dws_szlm_open_category_did_mi | true | match | 1 |
| E2-147 | dwd_industr_label | true | mismatch | 1 |
| E2-148 | dwd_szlm_did_cell18_di | true | mismatch | 1 |
| E2-149 | dws_szlm_did_cell18_mi | true | mismatch | 1 |
| E2-150 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-151 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-152 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-153 | dwd_device_history_track_di | true | cannot_run | 1 |
| E2-154 | dwd_device_history_track_di | true | cannot_run | 1 |
| E2-155 | dwd_device_history_track_di | true | match | 1 |
| E2-156 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-157 | dwd_overseas_device_accompany_di | true | mismatch | 1 |
| E2-158 | dwd_overseas_device_accompany_di | true | match | 1 |
| E2-159 | dwd_overseas_device_accompany_di | true | mismatch | 1 |
| E2-160 | dwd_overseas_device_accompany_di | true | mismatch | 1 |
| E2-161 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-162 | dwd_szlm_did_hour_di | true | match | 1 |
| E2-163 | dwd_szlm_did_hour_di | true | mismatch | 1 |
| E2-164 | dim_cell_info | true | mismatch | 1 |
| E2-165 | dim_cell_info | true | match | 1 |
| E2-166 | dws_did_report_hour | true | mismatch | 1 |
| E2-167 | dwd_szlm_statis_province_di | true | mismatch | 1 |
| E2-168 | dwd_szlm_statis_province_di | true | mismatch | 1 |
| E2-169 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-170 | dwd_szlm_statis_country_di | true | cannot_run | 1 |
| E2-171 | dwd_szlm_statis_scene_di | true | mismatch | 1 |
| E2-172 | dwd_szlm_statis_scene_di | true | mismatch | 1 |
| E2-173 | dwd_szlm_statis_category_scene_di | true | match | 1 |
| E2-174 | dwd_szlm_statis_di | true | match | 1 |
| E2-175 | dwd_szlm_statis_di | true | mismatch | 1 |
| E2-176 | dwd_szlm_did_ip_di | true | match | 1 |
| E2-177 | dwd_szlm_did_ip_di | true | mismatch | 1 |
| E2-178 | dws_szlm_did_ip_block_mi | true | match | 1 |
| E2-179 | ads_szlm_ip_block_mi | true | match | 1 |
| E2-180 | dwd_szlm_all_city_level_did_di | true | mismatch | 1 |
| E2-181 | ods_android_daa_1h | true | match | 1 |
| E2-182 | dwd_ios_daa_bhv_hi | true | mismatch | 1 |
| E2-183 | ods_android_daa_1h | true | cannot_run | 1 |
| E2-184 | dim_did_mapping | true | match | 1 |
| E2-185 | ods_android_daa_1h | true | mismatch | 1 |
| E2-186 | ods_android_daa_1h | true | match | 1 |
| E2-187 | dwd_did_label_di | true | mismatch | 1 |
| E2-188 | dwd_device_network_record_di | true | mismatch | 1 |
| E2-189 | dwd_did_wifi_conn_di | true | mismatch | 1 |
| E2-190 | dwd_szlm_did_ip_di | true | match | 1 |
| E2-191 | dim_cell_info | true | mismatch | 1 |
| E2-192 | dwd_device_history_track_di | true | mismatch | 2 |
| E2-193 | dwd_device_history_track_di | true | cannot_run | 2 |
| E2-194 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-195 | dwd_device_history_track_di | true | match | 1 |
| E2-196 | dwd_device_history_track_di | true | cannot_run | 1 |
| E2-197 | dwd_device_history_track_di | true | mismatch | 1 |
| E2-198 | dwd_device_history_track_di | true | mismatch | 1 |

## 4. 异常记录

- `cannot_run` 共 20 题，原因摘要按题号如下（`cannot_run` 不等于模型答错：gold 本身跑不动、翻译或执行失败都落这一档）：
- `E2-39`：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-42`：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-50`：golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20261022", expected format is (YYYY-MM-DD) when casting from source column
- `E2-51`：golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20261022", expected format is (YYYY-MM-DD) when casting from source column
- `E2-53`：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-54`：golden:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'substring(TIMESTAMP, INTEGER_LITERAL, INTEGER_LITER
- `E2-66`：final:exec_error:BinderException:Binder Error: Table "a" does not have a column named "update_dt"  Candidate bindings: : "dt"  LINE 1: ... WHERE app.cate
- `E2-69`：final:parse_error:ParseError
- `E2-75`：final:exec_error:BinderException:Binder Error: aggregate function calls cannot be nested  LINE 1: ...ELECT ROUND(COUNT(DISTINCT CASE WHEN DATE_DIFF('DAY'
- `E2-79`：final:parse_error:ParseError
- `E2-89`：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-99`：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types '-(VARCHAR, VARCHAR)'. You might need to add explici
- `E2-120`：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'hour(VARCHAR)'. You might need to add explicit type
- `E2-122`：golden:exec_error:BinderException:Binder Error: Cannot compare values of type VARCHAR and type INTEGER_LITERAL - an explicit cast is required  LINE 1: SEL
- `E2-153`：golden:exec_error:BinderException:Binder Error: Referenced column "crawl_time" not found in FROM clause! Candidate bindings: "lat", "aoi_id", "city", "pro
- `E2-154`：golden:exec_error:BinderException:Binder Error: Referenced column "crawl_time" not found in FROM clause! Candidate bindings: "lat", "aoi_id", "city", "pro
- `E2-170`：final:exec_error:BinderException:Binder Error: column "android_did_cnt" must appear in the GROUP BY clause or must be part of an aggregate function. Eith
- `E2-183`：golden:exec_error:BinderException:Binder Error: column "did" must appear in the GROUP BY clause or must be part of an aggregate function. Either add it to
- `E2-193`：golden:exec_error:BinderException:Binder Error: Referenced column "SECOND" not found in FROM clause! Candidate bindings: "accuracy"  LINE 1: ... (PARTITIO
- `E2-196`：golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20261016", expected format is (YYYY-MM-DD) when casting from source column

## 5. 边界

- 本地库是 `sample_lab` 建的抽样/合成数据，不代表生产库真实分布；执行等价读数只在这套数据上成立，未新增数据 / cubes。
- 本报告为单次录制的原始读数：198 题恒进分母，截断 / 抛错 / 解析异常按题号记录并按未命中入分母，不重试、不补样本。
- 人工判断列不填；只报数、不作因果结论、不自动判分、不出总分、不做统计检验。

# ES2 官方全集真值质量:清单 SQL 全量编译诊断

> 纯离线复核;清单原文、语义层、旧缓存均未改动。

## 1. 归一化规则(只在生成 cases 时做,清单 .md 不动)

1. 字面 `\n` 还原成真实换行(清单 Q192 一处)。
2. FROM/JOIN 的表引用只留末段短名:`aw_hive.final_szlm.xxx` → `xxx`。
   物理全名原文保留在 `expected_physical_sql`,人工对照可看。

指纹:清单 `200道问题SQL清单-修订.md` sha256 = `7369e27ce22108b84e1a09b063f002c1879a3649a181069c890ec58f0bc706c6`

## 2. 修前:清单 SQL 直接编译

拒绝 198 / 198 题。按 (phase, error) 计数:

- `validation` / `table_not_found`: 194
- `parse` / `unsupported_syntax`: 4

<details><summary>修前拒绝清单(题号 + phase + error + hints.missing)</summary>

```
    Q1 validation   table_not_found            missing=dwd_device_history_track_di
    Q2 validation   table_not_found            missing=dwd_device_history_track_di
    Q3 validation   table_not_found            missing=dwd_device_history_track_di
    Q4 validation   table_not_found            missing=dwd_device_history_track_di
    Q5 validation   table_not_found            missing=dwd_device_history_track_di
    Q6 validation   table_not_found            missing=dwd_device_history_track_di
    Q7 validation   table_not_found            missing=dwd_device_history_track_di
    Q8 validation   table_not_found            missing=dwd_device_history_track_di
    Q9 validation   table_not_found            missing=dwd_device_history_track_di
   Q10 validation   table_not_found            missing=dwd_device_history_track_di
   Q11 validation   table_not_found            missing=dwd_device_history_track_di
   Q12 validation   table_not_found            missing=dwd_aoi_info
   Q13 validation   table_not_found            missing=dwd_aoi_info
   Q14 validation   table_not_found            missing=dwd_aoi_info
   Q15 validation   table_not_found            missing=dwd_device_history_track_di
   Q16 validation   table_not_found            missing=dwd_device_history_track_di
   Q17 validation   table_not_found            missing=dwd_device_history_track_di
   Q18 validation   table_not_found            missing=dws_cell_work_residence_mi
   Q19 validation   table_not_found            missing=dwd_device_history_track_di
   Q20 parse        unsupported_syntax         missing=None
   Q21 validation   table_not_found            missing=dwd_device_history_track_di
   Q22 validation   table_not_found            missing=dwd_device_history_track_di
   Q23 validation   table_not_found            missing=dwd_device_history_track_di
   Q24 validation   table_not_found            missing=dwd_device_history_track_di
   Q25 parse        unsupported_syntax         missing=None
   Q26 validation   table_not_found            missing=dwd_device_history_track_di
   Q27 validation   table_not_found            missing=dwd_device_history_track_di
   Q28 validation   table_not_found            missing=dim_cell_info
   Q29 validation   table_not_found            missing=dim_app_id_info
   Q30 validation   table_not_found            missing=dim_did_info_kudu
   Q31 validation   table_not_found            missing=dim_did_info_kudu
   Q32 parse        unsupported_syntax         missing=None
   Q33 parse        unsupported_syntax         missing=None
   Q34 validation   table_not_found            missing=dwd_device_app_all
   Q35 validation   table_not_found            missing=dwd_device_app_all
   Q36 validation   table_not_found            missing=dwd_device_history_track_di
   Q37 validation   table_not_found            missing=dwd_device_history_track_di
   Q38 validation   table_not_found            missing=dwd_device_history_track_di
   Q39 validation   table_not_found            missing=dwd_device_history_track_di
   Q40 validation   table_not_found            missing=dwd_device_history_track_di
   Q41 validation   table_not_found            missing=dwd_device_history_track_di
   Q42 validation   table_not_found            missing=dwd_device_history_track_di
   Q43 validation   table_not_found            missing=dwd_device_history_track_di
   Q44 validation   table_not_found            missing=dwd_device_history_track_di
   Q45 validation   table_not_found            missing=dwd_device_history_track_di
   Q46 validation   table_not_found            missing=dwd_device_history_track_di
   Q47 validation   table_not_found            missing=dwd_device_history_track_di
   Q48 validation   table_not_found            missing=dwd_device_history_track_di
   Q49 validation   table_not_found            missing=dwd_device_history_track_di
   Q50 validation   table_not_found            missing=dwd_device_history_track_di
   Q51 validation   table_not_found            missing=dwd_device_history_track_di
   Q52 validation   table_not_found            missing=dwd_device_history_track_di
   Q53 validation   table_not_found            missing=dwd_device_history_track_di
   Q54 validation   table_not_found            missing=dwd_device_history_track_di
   Q55 validation   table_not_found            missing=dwd_device_history_track_di
   Q58 validation   table_not_found            missing=dwd_device_history_track_di
   Q59 validation   table_not_found            missing=dim_did_info_kudu
   Q60 validation   table_not_found            missing=dwd_device_app_all
   Q61 validation   table_not_found            missing=dwd_device_history_track_di
   Q62 validation   table_not_found            missing=dwd_device_history_track_di
   Q63 validation   table_not_found            missing=dwd_device_history_track_di
   Q64 validation   table_not_found            missing=dwd_device_history_track_di
   Q65 validation   table_not_found            missing=dim_did_info_kudu
   Q66 validation   table_not_found            missing=dim_did_info_kudu
   Q67 validation   table_not_found            missing=dim_did_info_kudu
   Q68 validation   table_not_found            missing=dwd_device_history_track_di
   Q69 validation   table_not_found            missing=dwd_device_app_all
   Q70 validation   table_not_found            missing=dwd_device_history_track_di
   Q71 validation   table_not_found            missing=dwd_device_app_all
   Q72 validation   table_not_found            missing=dwd_device_app_all
   Q73 validation   table_not_found            missing=dwd_device_app_all
   Q74 validation   table_not_found            missing=dwd_device_history_track_di
   Q75 validation   table_not_found            missing=dwd_device_history_track_di
   Q76 validation   table_not_found            missing=dwd_device_app_all
   Q77 validation   table_not_found            missing=dwd_device_history_track_di
   Q78 validation   table_not_found            missing=dwd_device_history_track_di
   Q79 validation   table_not_found            missing=dwd_device_history_track_di
   Q80 validation   table_not_found            missing=dwd_device_history_track_di
   Q81 validation   table_not_found            missing=dwd_device_history_track_di
   Q82 validation   table_not_found            missing=dwd_risk_ip_geo_all_v3
   Q83 validation   table_not_found            missing=dwd_risk_ip_geo_all_v3
   Q84 validation   table_not_found            missing=dwd_risk_ip_geo_all_v3
   Q85 validation   table_not_found            missing=dwd_device_history_track_di
   Q86 validation   table_not_found            missing=dwd_device_history_track_di
   Q87 validation   table_not_found            missing=dwd_device_history_track_di
   Q88 validation   table_not_found            missing=dwd_device_history_track_di
   Q89 validation   table_not_found            missing=dwd_device_history_track_di
   Q90 validation   table_not_found            missing=dwd_device_history_track_di
   Q91 validation   table_not_found            missing=dwd_device_history_track_di
   Q92 validation   table_not_found            missing=dwd_device_history_track_di
   Q93 validation   table_not_found            missing=dwd_device_history_track_di
   Q94 validation   table_not_found            missing=dwd_device_history_track_di
   Q95 validation   table_not_found            missing=dwd_device_install_uninstall_list
   Q96 validation   table_not_found            missing=dwd_device_install_uninstall_list
   Q97 validation   table_not_found            missing=dwd_device_install_uninstall_list
   Q98 validation   table_not_found            missing=dwd_device_install_uninstall_list
   Q99 validation   table_not_found            missing=dwd_device_install_uninstall_list
  Q100 validation   table_not_found            missing=dwd_device_install_uninstall_list
  Q101 validation   table_not_found            missing=dwd_device_install_uninstall_list
  Q102 validation   table_not_found            missing=dwd_ipv6_report_di
  Q103 validation   table_not_found            missing=dws_did_install_app_mi
  Q104 validation   table_not_found            missing=dws_did_install_app_mi
  Q105 validation   table_not_found            missing=dws_did_install_app_mi
  Q106 validation   table_not_found            missing=dws_did_install_app_mi
  Q107 validation   table_not_found            missing=dws_did_install_app_mi
  Q108 validation   table_not_found            missing=dws_did_only_install_app_mi
  Q109 validation   table_not_found            missing=dws_szlm_open_category_did_mi
  Q110 validation   table_not_found            missing=dws_szlm_open_category_did_mi
  Q111 validation   table_not_found            missing=dws_szlm_open_category_did_mi
  Q112 validation   table_not_found            missing=dim_app_category
  Q113 validation   table_not_found            missing=dwd_did_wifi_conn_di
  Q114 validation   table_not_found            missing=dwd_did_wifi_conn_di
  Q115 validation   table_not_found            missing=dwd_did_wifi_conn_di
  Q116 validation   table_not_found            missing=dwd_did_wifi_conn_di
  Q117 validation   table_not_found            missing=dwd_did_wifi_conn_di
  Q118 validation   table_not_found            missing=dws_did_wifi_conn_mi
  Q119 validation   table_not_found            missing=dws_did_wifi_conn_mi
  Q120 validation   table_not_found            missing=dwd_trace_wifi_di
  Q121 validation   table_not_found            missing=dwd_trace_wifi_di
  Q122 validation   table_not_found            missing=dwd_trace_wifi_di
  Q123 validation   table_not_found            missing=dwd_trace_wifi_di
  Q124 validation   table_not_found            missing=dim_ap_location_in_geohash
  Q125 validation   table_not_found            missing=dwd_ip_risk_score_di
  Q126 validation   table_not_found            missing=dwd_ip_risk_score_di
  Q127 validation   table_not_found            missing=dim_did_info_kudu
  Q128 validation   table_not_found            missing=dwd_ip_risk_score_di
  Q129 validation   table_not_found            missing=dwd_ip_risk_score_di
  Q130 validation   table_not_found            missing=dwd_ip_risk_score_di
  Q131 validation   table_not_found            missing=dwd_ip_device_base_score_di
  Q132 validation   table_not_found            missing=dim_cell_info
  Q133 validation   table_not_found            missing=dwd_ip_decay_score_di
  Q134 validation   table_not_found            missing=dwd_ip_risk_device_score_di
  Q135 validation   table_not_found            missing=dwd_ip_risk_device_score_di
  Q136 validation   table_not_found            missing=dwd_ip_device_base_score_di
  Q137 validation   table_not_found            missing=dws_cell_work_residence_mi
  Q138 validation   table_not_found            missing=dws_cell_work_residence_mi
  Q139 validation   table_not_found            missing=dwd_device_history_track_di
  Q140 validation   table_not_found            missing=dws_ip_seg_work_residence_mi
  Q141 validation   table_not_found            missing=dws_device_work_residence_mi
  Q142 validation   table_not_found            missing=dws_device_work_residence_mi
  Q143 validation   table_not_found            missing=dws_did_aoi_type_mi
  Q144 validation   table_not_found            missing=ods_android_daa_1h
  Q145 validation   table_not_found            missing=dws_did_aoi_type_mi
  Q146 validation   table_not_found            missing=dws_device_industry_pref_mi
  Q147 validation   table_not_found            missing=dws_device_industry_pref_mi
  Q148 validation   table_not_found            missing=dws_szlm_open_category_did_mi
  Q149 validation   table_not_found            missing=dwd_industr_label
  Q150 validation   table_not_found            missing=dwd_szlm_did_cell18_di
  Q151 validation   table_not_found            missing=dws_szlm_did_cell18_mi
  Q152 validation   table_not_found            missing=dwd_overseas_trace_di
  Q153 validation   table_not_found            missing=dwd_overseas_trace_di
  Q154 validation   table_not_found            missing=dwd_overseas_trace_di
  Q155 validation   table_not_found            missing=dwd_overseas_trace_di
  Q156 validation   table_not_found            missing=dwd_overseas_trace_di
  Q157 validation   table_not_found            missing=dwd_device_history_track_di
  Q158 validation   table_not_found            missing=dwd_overseas_trace_di
  Q159 validation   table_not_found            missing=dwd_overseas_device_accompany_di
  Q160 validation   table_not_found            missing=dwd_overseas_device_accompany_di
  Q161 validation   table_not_found            missing=dwd_overseas_device_accompany_di
  Q162 validation   table_not_found            missing=dwd_overseas_device_accompany_di
  Q163 validation   table_not_found            missing=dwd_device_history_track_di
  Q164 validation   table_not_found            missing=dwd_szlm_did_hour_di
  Q165 validation   table_not_found            missing=dwd_szlm_did_hour_di
  Q166 validation   table_not_found            missing=dim_cell_info
  Q167 validation   table_not_found            missing=dim_cell_info
  Q168 validation   table_not_found            missing=dws_did_report_hour
  Q169 validation   table_not_found            missing=dwd_szlm_statis_province_di
  Q170 validation   table_not_found            missing=dwd_szlm_statis_province_di
  Q171 validation   table_not_found            missing=dwd_device_history_track_di
  Q172 validation   table_not_found            missing=dwd_szlm_statis_country_di
  Q173 validation   table_not_found            missing=dwd_szlm_statis_scene_di
  Q174 validation   table_not_found            missing=dwd_szlm_statis_scene_di
  Q175 validation   table_not_found            missing=dwd_szlm_statis_category_scene_di
  Q176 validation   table_not_found            missing=dwd_szlm_statis_di
  Q177 validation   table_not_found            missing=dwd_szlm_statis_di
  Q178 validation   table_not_found            missing=dwd_szlm_did_ip_di
  Q179 validation   table_not_found            missing=dwd_szlm_did_ip_di
  Q180 validation   table_not_found            missing=dws_szlm_did_ip_block_mi
  Q181 validation   table_not_found            missing=ads_szlm_ip_block_mi
  Q182 validation   table_not_found            missing=dwd_szlm_all_city_level_did_di
  Q183 validation   table_not_found            missing=ods_android_daa_1h
  Q184 validation   table_not_found            missing=dwd_ios_daa_bhv_hi
  Q185 validation   table_not_found            missing=ods_android_daa_1h
  Q186 validation   table_not_found            missing=dim_did_mapping
  Q187 validation   table_not_found            missing=ods_android_daa_1h
  Q188 validation   table_not_found            missing=ods_android_daa_1h
  Q189 validation   table_not_found            missing=dwd_did_label_di
  Q190 validation   table_not_found            missing=dwd_device_network_record_di
  Q191 validation   table_not_found            missing=dwd_did_wifi_conn_di
  Q192 validation   table_not_found            missing=dwd_szlm_did_ip_di
  Q193 validation   table_not_found            missing=dim_cell_info
  Q194 validation   table_not_found            missing=dwd_device_history_track_di
  Q195 validation   table_not_found            missing=dwd_device_history_track_di
  Q196 validation   table_not_found            missing=dwd_device_history_track_di
  Q197 validation   table_not_found            missing=dwd_device_history_track_di
  Q198 validation   table_not_found            missing=dwd_device_history_track_di
  Q199 validation   table_not_found            missing=dwd_device_history_track_di
  Q200 validation   table_not_found            missing=dwd_device_history_track_di
```

</details>

## 3. 修后:cases 的 fixed_sql 编译

拒绝 7 / 198 题。按 (phase, error) 计数:

- `parse` / `unsupported_syntax`: 4  —— 顶层 UNION / 集合运算:编译器只放行单条只读 SELECT
- `validation` / `column_not_found`: 2  —— TIMESTAMPDIFF(SECOND, ...) 的 SECOND 被校验器当列名
- `validation` / `unsupported_syntax`: 1  —— 同 model 自连接:编译器不支持同一语义对象出现两个别名

| 清单Q | E2 题号 | phase | error | hints(原样) | 性质与处理 |
|---|---|---|---|---|---|
| Q20 | E2-20 | `parse` | `unsupported_syntax` | `{"statement_types": ["Union"], "supported": ["单条 SELECT(可含 CTE / 派生表 / JOIN / 聚合 / WHERE / GROUP BY / HAVING / ORDER BY / LIMIT)"]}` | 顶层 UNION / 集合运算:编译器只放行单条只读 SELECT;标注豁免 |
| Q25 | E2-25 | `parse` | `unsupported_syntax` | `{"statement_types": ["Union"], "supported": ["单条 SELECT(可含 CTE / 派生表 / JOIN / 聚合 / WHERE / GROUP BY / HAVING / ORDER BY / LIMIT)"]}` | 顶层 UNION / 集合运算:编译器只放行单条只读 SELECT;标注豁免 |
| Q32 | E2-32 | `parse` | `unsupported_syntax` | `{"statement_types": ["Union"], "supported": ["单条 SELECT(可含 CTE / 派生表 / JOIN / 聚合 / WHERE / GROUP BY / HAVING / ORDER BY / LIMIT)"]}` | 顶层 UNION / 集合运算:编译器只放行单条只读 SELECT;标注豁免 |
| Q33 | E2-33 | `parse` | `unsupported_syntax` | `{"statement_types": ["Union"], "supported": ["单条 SELECT(可含 CTE / 派生表 / JOIN / 聚合 / WHERE / GROUP BY / HAVING / ORDER BY / LIMIT)"]}` | 顶层 UNION / 集合运算:编译器只放行单条只读 SELECT;标注豁免 |
| Q107 | E2-105 | `validation` | `unsupported_syntax` | `{"aliases": ["a", "b"], "model": "dws_did_install_app_mi", "supported": ["单条 SELECT(可含 CTE / 派生表 / JOIN / 聚合 / WHERE / GROUP BY / HAVING / ORDER BY / LIMIT)"]}` | 同 model 自连接:编译器不支持同一语义对象出现两个别名;标注豁免 |
| Q156 | E2-154 | `validation` | `column_not_found` | `{"available": ["aoi_id", "aoi_id_list", "appname", "bssid", "city"], "found_in": [], "missing": "SECOND"}` | TIMESTAMPDIFF(SECOND, ...) 的 SECOND 被校验器当列名;标注豁免 |
| Q195 | E2-193 | `validation` | `column_not_found` | `{"available": ["accuracy", "aoi_id", "city", "country", "did"], "found_in": [], "missing": "SECOND"}` | TIMESTAMPDIFF(SECOND, ...) 的 SECOND 被校验器当列名;标注豁免 |

修掉 191 题的编译拒绝;剩 7 题,全部是编译器能力边界,不是清单笔误、不是语义层缺列,故按规格「标注豁免」而非改语义层或改清单语义。

## 4. 这 7 题在指标里怎么算

全部 198 题进分母,不剔除、不调分母。理由:`final_ok` 与首轮通过率看的是**模型新生成 SQL** 能否编译,与标准答案 SQL 是否可编译无关;表集合命中的 gold 来自清单 SQL 的 FROM/JOIN 表映射,这 7 题同样可提取。报告另把这 7 题单列一节,让影响可见。

## 5. 未做的事

- 未改 `semantic_schema/`(语义层改动会改变 `semantic_root_sha256`,混进来无法归因)。
- 未改 `200道问题SQL清单-修订.md` 原文。
- 未为凑可编译而改写 UNION / 自连接 / TIMESTAMPDIFF 的语义。

# 智能问数指标口径（Metrics）

给 GenBI agent 翻译的指标名称 → 物理字段/聚合表达式映射。
每条规则用英文指标别名（SQL 友好）+ 中文名称 + 计算方式 + 数据来源。

## 全局设备与活跃

| 中文指标 | 英文别名 | 计算方式 | 数据来源 | 备注 |
|----------|----------|----------|----------|------|
| 设备总数 | device_count | `SUM(all_did_cnt)` | ads_szlm_statis_df | 全局设备量 |
| 安卓设备数 | android_device_count | `SUM(android_did_cnt)` | ads_szlm_statis_df | |
| iOS 设备数 | ios_device_count | `SUM(ios_did_cnt)` | ads_szlm_statis_df | |
| 轨迹总数 | trace_count | `SUM(trace_cnt)` | ads_szlm_statis_df | |
| 有轨迹的设备数 | trace_device_count | `SUM(trace_did_cnt)` | ads_szlm_statis_df | |
| 每日总记录数 | daily_records | `SUM(all_cnt)` | ads_szlm_statis_df | 含安卓/iOS DNA+DAA |

## 标识归一化覆盖

| 中文指标 | 英文别名 | 计算方式 | 数据来源 |
|----------|----------|----------|----------|
| OAID 覆盖设备数 | oaid_device_count | `SUM(oaid_did_cnt)` | ads_szlm_statis_df |
| IDFA 覆盖设备数 | idfa_device_count | `SUM(idfa_did_cnt)` | ads_szlm_statis_df |
| Google 广告 ID 覆盖 | google_id_device_count | `SUM(google_did_cnt)` | ads_szlm_statis_df |
| 任一广告 ID 覆盖 | any_ad_id_device_count | `SUM(oaid_idfa_google_did_cnt)` | ads_szlm_statis_df |
| OAID 渗透率 | oaid_penetration | `oaid_did_cnt / all_did_cnt` | ads_szlm_statis_df |
| IDFA 渗透率 | idfa_penetration | `idfa_did_cnt / all_did_cnt` | ads_szlm_statis_df |

## 省份 / 国家维度

| 中文指标 | 英文别名 | 计算方式 | 数据来源 |
|----------|----------|----------|----------|
| 省级设备数 | device_count_by_province | `SUM(all_did_cnt)` GROUP BY country, province | ads_szlm_statis_province_df |
| 省级轨迹数 | trace_count_by_province | `SUM(trace_cnt)` GROUP BY country, province | ads_szlm_statis_province_df |
| 国家级设备数 | device_count_by_country | `SUM(all_did_cnt)` GROUP BY country | ads_szlm_statis_country_df |
| 国家级轨迹数 | trace_count_by_country | `SUM(trace_cnt)` GROUP BY country | ads_szlm_statis_country_df |

## APP 安装 / 分类

| 中文指标 | 英文别名 | 计算方式 | 数据来源 |
|----------|----------|----------|----------|
| 月度 APP 安装设备数 | app_install_device_count_monthly | `SUM(all_did_cnt)` GROUP BY app_name, mt | ads_szlm_statis_install_app_mi |
| 分类时段平均轨迹 | category_hourly_avg_trace | `avg_trace_cnt` | ads_szlm_statis_category_hour_mi |
| APP 分类 | app_category | 通过 `dim_app_category` 的 category/sec_category 字段 | dim_app_category |

## IP 风险

| 中文指标 | 英文别名 | 计算方式 | 数据来源 |
|----------|----------|----------|----------|
| IP 对应设备数 | devices_per_ip | `device_cnt` | dwd_ip_risk_score_di |
| 风险设备数（IP 端） | risk_device_count | `risk_device_cnt` | dwd_ip_risk_score_di |
| 风险设备占比 | risk_device_ratio | `risk_device_ratio` | dwd_ip_risk_score_di |
| 总风险评分 | total_risk_score | `total_risk_score` | dwd_ip_risk_score_di |
| 风险严重分 | risk_severity_score | `risk_severity_score` | dwd_ip_risk_score_di |
| L1 / L2 / L3 风险设备数 | risk_l1/l2/l3_count | `l1_count / l2_count / l3_count` | dwd_ip_risk_score_di |
| 风险等级 | risk_level | `risk_level`（字符串） | dwd_ip_device_risk_level_di |

## 轨迹明细分析（建议用 trace_behavior cube）

| 中文指标 | 英文别名 | 计算方式 |
|----------|----------|----------|
| 轨迹记录数 | trace_record_count | `COUNT(*)` |
| 活跃设备数 | active_device_count | `COUNT(DISTINCT did)` |
| 活跃 IP 数 | active_ip_count | `COUNT(DISTINCT ip)` |
| 各 AOI 到访次数 | aoi_trace_count | `COUNT(*)` GROUP BY aoi_id |

## 设备职住

| 中文指标 | 英文别名 | 计算方式 | 数据来源 |
|----------|----------|----------|----------|
| 在职/住设备数 | work_residence_device_count | `COUNT(DISTINCT did)` GROUP BY label | dws_device_work_residence_mi |
| 置信度均值 | confidence_avg | `AVG(confidence)` | dws_device_work_residence_mi |
| POI 匹配距离均值 | poi_match_distance_avg | `AVG(poi_match_distance_m)` | dws_device_work_residence_mi |

## 设备画像与历史轨迹（2026-11-10 新增）

| 中文指标 | 英文别名 | 计算方式 | 数据来源 |
|----------|----------|----------|----------|
| 设备画像设备数 | device_profile_count | `COUNT(DISTINCT did)` | dim_did_info_kudu |
| OAID 覆盖量 | oaid_device_count | `COUNT(DISTINCT oaid)` | dim_did_info_kudu |
| OAID MD5 去重量 | oaid_md5_device_count | `COUNT(DISTINCT MD5(oaid))` | dim_did_info_kudu |
| 品牌分布设备数 | vendor_device_count | `COUNT(DISTINCT did)` GROUP BY device_vendor | dim_did_info_kudu |
| 历史轨迹数 | history_trace_cnt | `COUNT(*)` | dwd_device_history_track_di |
| 历史轨迹设备数 | history_trace_device_cnt | `COUNT(DISTINCT did)` | dwd_device_history_track_di |
| AOI 命中率 | aoi_hit_rate | `AOI 非空轨迹数 / 轨迹总数` | dwd_device_history_track_di |
| IP 填充率 | ip_fill_rate | `IP 非空轨迹数 / 轨迹总数` | dwd_device_history_track_di |
| 高误差轨迹占比 | high_error_ratio | `accuracy>100 轨迹数 / 轨迹总数` | dwd_device_history_track_di |
| 每设备日均轨迹 | trace_per_device_day | `COUNT(*) / COUNT(DISTINCT did)` | dwd_device_history_track_di |
| 单点设备占比 | single_trace_device_ratio | `单日仅 1 条轨迹的设备数 / 设备数` | view_device_trace_daily_cnt |

## 境外轨迹与伴随

| 中文指标 | 英文别名 | 计算方式 | 数据来源 |
|----------|----------|----------|----------|
| 境外轨迹数 | overseas_trace_cnt | `COUNT(*)` | dwd_device_history_track_di（`country != '中国'`） |
| 境外设备数 | overseas_device_cnt | `COUNT(DISTINCT did)` | dwd_device_history_track_di（`country != '中国'`）/ dim_overseas_did |
| 境外伴随对数 | accompany_pair_cnt | `COUNT(*)` | dwd_overseas_device_accompany_di |
| 伴随双方 IP 一致占比 | same_ip_pair_ratio | `ip=accompany_ip 的对数 / 总对数` | dwd_overseas_device_accompany_di |
| 伴随时间差 | accompany_time_diff | `AVG/MAX(time_diff)` 秒 | dwd_overseas_device_accompany_di |

## APP 类别 / 行业偏好

| 中文指标 | 英文别名 | 计算方式 | 数据来源 |
|----------|----------|----------|----------|
| 每设备安装 APP 数 | app_cnt_per_device | `COUNT(DISTINCT app_name)` GROUP BY did, mt | view_device_app_cnt_mi |
| 安装 APP 数分位数 | app_cnt_p50/p90/p99 | `PERCENTILE_APPROX(app_cnt, p)` | view_device_app_cnt_mi |
| 每设备新增安装 APP 数 | only_install_app_cnt | `COUNT(DISTINCT app_name)` GROUP BY did, mt | view_device_only_install_app_cnt_mi |
| 类别覆盖设备数 | category_device_cnt | `COUNT(DISTINCT did)` GROUP BY category, mt | dws_szlm_open_category_did_mi |
| 每设备偏好类别数 | category_cnt_per_device | `COUNT(DISTINCT category)` GROUP BY did, mt | view_device_category_cnt_mi |
| 高偏好类别设备占比 | high_pref_device_ratio | `cat_cnt≥阈值 设备数 / 设备数`（当前阈值 5，待业务方确认） | view_device_category_cnt_mi |
| 行业偏好设备数 | industry_device_cnt | `COUNT(DISTINCT did)` GROUP BY industry_pref, mt | dws_device_industry_pref_mi |
| 行业访问次数 | industry_visit_cnt | `SUM(visit_cnt)` GROUP BY industry_pref, mt | dws_device_industry_pref_mi |

## WiFi 连接与热点

| 中文指标 | 英文别名 | 计算方式 | 数据来源 |
|----------|----------|----------|----------|
| WIFI 连接设备数 | wifi_conn_device_cnt | `COUNT(DISTINCT did)` | dwd_did_wifi_conn_di |
| WIFI 连接次数 | wifi_conn_cnt | `SUM(conn_cnt)` | dwd_did_wifi_conn_di |
| 设备连接天数 | conn_day_cnt | `conn_day_cnt` | dws_did_wifi_conn_mi |
| 常驻 AP 数 | ap_over_100d_cnt | `COUNT(*) WHERE appear_days≥阈值`（当前阈值 100，待业务方确认） | dim_ap_location_in_geohash |

## IP 风险（基础/衰减/设备评分/地理）

| 中文指标 | 英文别名 | 计算方式 | 数据来源 |
|----------|----------|----------|----------|
| 风险 IP 数 | risk_ip_cnt | `COUNT(DISTINCT ip)` | dwd_ip_risk_score_di / dwd_ip_risk_device_score_di |
| 风险标签 IP 段数 | risk_tag_ip_range_cnt | `COUNT(*)` GROUP BY risk_tag, dt | dwd_ip_risk_base_di |
| 衰减分均值 | avg_fading_score | `AVG(fading_score)` | dwd_ip_decay_score_di |
| 设备风险分分位 | device_risk_score_p50/p90/p99 | `PERCENTILE_APPROX(device_risk_score, p)` | dwd_ip_risk_device_score_di |
| 风险设备标签数 | risk_device_label_cnt | `COUNT(DISTINCT did)` GROUP BY tag | dwd_device_risk_level_di |
| 地理风险 IP 段数 | geo_risk_ip_range_cnt | `COUNT(*)` GROUP BY country/province | szlm_ip_risk_done_sorted_location |

## 职住 / AOI / 基站 / 场景

| 中文指标 | 英文别名 | 计算方式 | 数据来源 |
|----------|----------|----------|----------|
| 工作地设备数 | work_device_cnt | `SUM(work_device_cnt)` | dws_cell_work_residence_mi |
| 居住地设备数 | residence_device_cnt | `SUM(residence_device_cnt)` | dws_cell_work_residence_mi |
| 工作-居住差值 | work_residence_diff | `ABS(工作设备数 - 居住设备数)` | dws_cell_work_residence_mi / dws_ip_seg_work_residence_mi |
| 到访 AOI 类别设备数 | aoi_type_device_cnt | `COUNT(DISTINCT did)` GROUP BY aoi_classname | dws_did_aoi_type_mi |
| AOI 点位数 | aoi_cnt | `COUNT(DISTINCT id)` | dwd_aoi_info |
| 基站数 | cell_cnt | `COUNT(*)` | dim_cell_info |
| 基站坐标覆盖率 | cell_coord_ratio | `有经纬度基站数 / 基站数` | dim_cell_info |
| 中国基站占比 | cn_cell_ratio | `mcc='460' 基站数 / 基站数` | dim_cell_info |
| 场景设备数 | scene_device_cnt | `SUM(all_did_cnt)` GROUP BY scene, dt | dwd_szlm_statis_scene_di |
| 分类×场景设备数 | category_scene_device_cnt | `SUM(all_did_cnt)` GROUP BY category, scene, dt | dwd_szlm_statis_category_scene_di |
| 分时活跃设备数 | hour_active_device_cnt | `COUNT(DISTINCT did)` GROUP BY hour_time | dwd_szlm_did_hour_di |

## 标识 / DNA / 网段 / 标签

| 中文指标 | 英文别名 | 计算方式 | 数据来源 |
|----------|----------|----------|----------|
| 双标识设备数 | dual_id_device_cnt | `COUNT(DISTINCT oaid_idfa)>=2` 的设备数 | view_device_oaid_idfa_cnt |
| 安卓品牌设备数 | android_brand_device_cnt | `COUNT(DISTINCT did)` GROUP BY brand | dwd_android_dna_info_hi |
| Android API 分布 | android_api_device_cnt | `COUNT(DISTINCT did)` GROUP BY android_api | dwd_android_dna_info_hi |
| iOS IDFA 缺失率 | idfa_missing_rate | `1 - COUNT(DISTINCT idfa)/COUNT(DISTINCT did)` | dwd_ios_dna_info_hi |
| DAA 出口 /24 网段设备数 | subnet24_device_cnt | `COUNT(DISTINCT did)` GROUP BY 前三段 | view_android_daa_ip |
| 每日标签覆盖设备数 | label_device_cnt | `COUNT(DISTINCT did)` GROUP BY dt | dwd_did_label_di |
| 每设备上报小时数 | report_hour_cnt | `COUNT(DISTINCT hour)` GROUP BY did | dws_did_report_hour |
| 全量安装包设备数 | pkg_install_device_cnt | `COUNT(DISTINCT did)` GROUP BY app_pkg | view_device_app_install_all |

## 使用提示

1. 对"按时间 + 维度"的查询，**优先查对应的 ads/dws 表而不是 dwd 明细表**——
   - 月度 APP 安装 → ads_szlm_statis_install_app_mi（而不是 dwd_device_install_di_all_kudu）
   - 省份设备分布 → ads_szlm_statis_province_df（而不是 dwd_trace_di 聚合）
2. 所有数值指标都是**非空整型 / 浮点**，但汇总表的 `*_cnt` 字段默认可能是 BIGINT。
3. 百分比指标如风险设备占比、渗透率，字段本身已是浮点，**不要再次除以 100**。

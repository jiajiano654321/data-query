# 智能问数术语表（Glossary）

面向 GenBI agent 翻译的中英对照 + 业务定义。

## 核心实体

| 术语 | 英文 | 定义 | 对应模型 |
|------|------|------|----------|
| 设备 | Device | 数盟 did，经过多源标识归一后的唯一设备标识 | dim_did_info_di.did, dwd_* 表 did |
| did | Device ID | 设备唯一标识，由设备多源标识（IDFA/OAID/IMEI/MAC/AAID/...）融合而成 | 所有含 did 的表 |
| IDFA | Identifier for Advertisers | iOS 广告标识符（10+ 字符） | dim_did_info_di.idfa |
| OAID | Open Anonymous Device Identifier | Android 匿名设备标识符 | dim_did_info_di.oaid |
| IMEI | International Mobile Equipment Identity | 移动设备国际身份码 | dim_did_info_di.imei1 / imei2 |
| IMSI | International Mobile Subscriber Identity | 国际移动用户识别码 | dim_did_info_di.imsi1 / imsi2 |
| 轨迹 | Trace | 设备上报的 GPS / WiFi / IP 位置点 | dwd_trace_di, dwd_trace_wifi_di |
| 轨迹点 | Trace Point | 单个位置快照（含经纬度、网络类型、IP、AOI、S2 网格等） | dwd_trace_di 每行 |
| AOI | Area of Interest | 兴趣区域（POI 周边圆形区域或用户自定义区域） | dwd_aoi_info |
| POI | Point of Interest | 兴趣点（商业设施、公共机构等） | dim_bd_poi_info |
| S2 Cell | S2 Geometry Cell | Google S2 离散化地理网格（level 12/15/18） | dwd_trace_di.s2_token_* |
| Cell 网格 | Cell Grid | dsp 库提供的基站 / S2 网格行政区划映射 | dim_cellid13_country |
| WiFi 热点 | WiFi AP | SSID + BSSID 组合 | dim_ap_location_in_geohash |
| BSSID | Basic Service Set ID | WiFi MAC 地址 | dwd_trace_di.bssid |
| SSID | Service Set Identifier | WiFi 名称 | dwd_trace_di.ssid |
| 基站 | Cell | 移动通信基站（MCC/MNC/LAC/CI/TAC/NCI/PCI） | dim_cell_info |
| IP 段 | IP Range | 连续 IP 地址段 (minip ~ maxip)，表达为 32 位整数 | global_ip_scene_sorted, aiwen_geoip_street_multi_all_sorted |
| IP 场景 | IP Scene | 按段归属的网络使用场景（蜂窝/WiFi/IDC/CDN/代理...） | global_ip_scene_sorted.scene |
| 代理 IP | Proxy IP | 已知代理服务器 IP | ip_proxy_unique |
| IP 风险 | IP Risk | IP 维度综合风险评级与评分 | dwd_ip_risk_score_di |
| L1 / L2 / L3 风险 | Risk Level | 风险三级，L3 最高 | dwd_ip_device_risk_level_di.risk_level |
| 标签 | Label | 设备或 APP 的分类/归属标签 | dim_label, ads_did_label_mi |
| 职住 | Work/Residence | 通过轨迹聚类识别的设备工作地 / 居住地 | dws_device_work_residence_mi |
| 历史轨迹 | History Trace | 含时间戳、精度、定位方式的历史位置点，用于会话/围栏/精度分析 | dwd_device_history_track_di |
| 境外轨迹 | Overseas Trace | 设备在中国大陆以外产生的轨迹点 | dwd_overseas_trace_di |
| 时空伴随 | Spatio-temporal Accompany | 两台设备在相近时间、相近位置出现形成的伴随对 | dwd_overseas_device_accompany_di |
| 驻留会话 | Stay Session | 按相邻轨迹点时间差（默认 30 分钟）切分出的连续停留片段 | 计算口径，见 rules R-011 |
| 单点设备 | Single-point Device | 单日只有 1 条轨迹的设备 | view_device_trace_daily_cnt |
| 网格职住 | Cell Work/Residence | 按 S2 Cell18 网格汇总的工作/居住/流动设备数 | dws_cell_work_residence_mi |
| IP 段职住 | IP Segment Work/Residence | 按 IP C 段汇总的工作/居住/流动设备数 | dws_ip_seg_work_residence_mi |
| 安装列表 | Install List | `dwd_did_install_app_di.app_list`，逗号分隔的应用名列表 | dwd_did_install_app_di |
| 安装 bitmap | Install Bitmap | `install_list/uninstall_list` 二进制位图，编码待确认 | dwd_device_install_uninstall_list |
| 场景 | Scene | IP/设备使用场景（蜂窝、WiFi、IDC、代理等） | dwd_szlm_statis_scene_di / dwd_szlm_did_ip_di |
| 城市线级 | City Level | 一线/新一线/二线等城市分级 | dim_city_level |
| 分时活跃 | Hourly Activity | 按小时段统计的设备活跃 | dwd_szlm_did_hour_di |

## 时间分区口径

| 字段 | 含义 | 格式 | 使用场景 |
|------|------|------|----------|
| `dt` | 统计日期（日表分区） | `YYYYMMDD` | ads/dwd 日级表 |
| `mt` | 月份（月表分区） | `YYYYMM` | ads/dws 月级表 |

## 数仓分层

| layer | 含义 | 使用场景 |
|-------|------|----------|
| dim  | 维度表 | 标准参照：设备维表、APP 维表、地理维表 |
| ods  | 原始数据层 | 原始代理 IP 等，不直接用于 NL→SQL |
| dwd  | 明细层 | dwd_trace_di / dwd_device_install_di 等明细 |
| dws  | 汇总层 | 按 did/IP/AOI 汇总 |
| ads  | 应用层 | 直接对业务查询友好的宽表与统计 |

## 地区/国家缩写参考（非穷举，查询前需先确认实际值）

业务讨论和问题描述中偶尔会用缩写指代地区。以下是项目中曾出现过的常见对应关系，**仅供识别用户意图，不应直接写入 SQL**：

| 缩写 | 完整名称 | 字段名 | 注意事项 |
|---|---|---|---|
| XZ | 西藏自治区 | province | 必须与"中国"联合判断：`country = '中国' AND province = '西藏自治区'` |
| XJ | 新疆维吾尔自治区 | province | 同上，不可直接 `province = '新疆'` |
| IN | 印度 | country | 单值 `country = '印度'`；**注意 IN 也是 SQL 关键字，写条件时需用 country 字段而非 IN 操作符** |
| HK | 香港特别行政区 | province | 同上，需与 `country = '中国'` 联合 |
| TW | 台湾省 | province | 同上 |
| SG | 新加坡 | country | 单值 `country = '新加坡'` |

**重要**：
- 这些缩写**不是维表中的实际值**——维表用完整官方名称（见 business_rules R-013）
- 遇到缩写冲突时（如 `IN` 既是印度又是印尼、`CA` 既是加拿大又是加州），**必须先 `SELECT DISTINCT country` 或 `SELECT DISTINCT province` 确认实际值**
- 查询条件里写完整官方名称，不要写缩写

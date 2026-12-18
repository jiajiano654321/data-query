# 数盟智能问数 · Wren MDL 语义层

> 本目录是 2026-11-10 交付的 **Wren MDL 语义层**，基于
> `http://192.168.9.26:8765/` 暴露的 5 个库 / 167 张表的物理结构
> 以及智能问数项目的历史查询需求归纳而成。当前规模：
> **165 个 model、165 个 cube**（一表一 model、一 model 一 cube；无 view、无 relationship），
> 供 Wren Engine / DB-GPT / LangChain 等接入自然语言→SQL。

## 一、项目布局（Wren schema_version:5）

```
schema/
├── wren_project.yml                # 项目描述（catalog/schema/data_source）
├── relationships.yml               # 跨模型等值 JOIN 定义（61 条）
├── models/                         # 77 个模型，每模型一个目录
│   ├── dim_did_info_kudu/metadata.yml          # 设备快照维表（新增）
│   ├── dwd_device_history_track_di/metadata.yml# 历史轨迹明细
│   ├── dwd_overseas_trace_di/metadata.yml      # 境外轨迹（新增）
│   ├── dws_szlm_open_category_did_mi/metadata.yml
│   ├── dwd_ip_risk_base_di/metadata.yml        # IP 风险基础分（新增）
│   └── ...
├── views/                          # 11 个视图（app_list 展开 / 每设备聚合）
│   ├── view_device_install_app_daily/metadata.yml
│   ├── view_device_app_install_all/metadata.yml
│   ├── view_device_app_cnt_mi/metadata.yml
│   ├── view_device_only_install_app_cnt_mi/metadata.yml
│   ├── view_device_category_cnt_mi/metadata.yml
│   ├── view_device_aoi_type_cnt_mi/metadata.yml
│   ├── view_device_ip_block_cnt_mi/metadata.yml
│   ├── view_device_trace_daily_cnt/metadata.yml
│   ├── view_device_cell18_month_trace/metadata.yml
│   ├── view_device_oaid_idfa_cnt/metadata.yml
│   └── view_android_daa_ip/metadata.yml
├── cubes/                          # 58 个 cube
│   ├── daily_overview/  province_overview/  country_overview/
│   ├── device_profile/  device_daily_profile/  device_history_trace/
│   ├── trace_behavior/  wifi_trace_behavior/  device_trace_daily_count/
│   ├── overseas_trace/  overseas_accompany/
│   ├── app_install_daily/  app_install_monthly/  device_app_install_count/
│   ├── app_category_preference/  industry_preference/  app_category_dim/
│   ├── wifi_connection_daily/  wifi_connection_monthly/  wifi_ap_profile/
│   ├── ip_risk_summary/  ip_risk_base/  ip_risk_decay/  ip_risk_device_score/
│   ├── ip_risk_geo/  ip_block_profile/  device_ip_block_count/
│   ├── work_residence_profile/  cell_work_residence/  ip_seg_work_residence/
│   ├── aoi_profile/  aoi_visit_type/  base_cell_profile/
│   ├── scene_stats/  category_scene_stats/  device_hour_activity/
│   └── ...
└── knowledge/                      # GenBI agent 上下文
    ├── knowledge.yml
    ├── rules/business_rules.md    # 20 条强制业务规则（R-001 ~ R-020）
    ├── glossary/smart_data_query_glossary.md
    └── metrics/metric_definitions.md
```

## 二、如何被 Wren 加载

`wren context build`（或 `wren engine` 直接消费）会执行：

1. 读 `wren_project.yml` 拿到 catalog/schema/data_source/schema_version。
2. 扫描 `models/<name>/metadata.yml` → 编译为 Manifest 中的 models。
3. 读 `relationships.yml` → 注册等值 JOIN 路径（**只支持 `a.col = b.col`**）。
4. 扫描 `views/`、`cubes/` → 编译 View / Cube 对象。
   - View 用 `statement` 保存 SQL，供 cube 作为 `base_object`。
5. 读 `knowledge/**/*` → 注入 agent context。

运行时，wren-engine 解析 NL→SQL 查询时：
- 通过 **description 向量召回** 找到最相关的 models/columns；
- 用 relationship 图自动规划 JOIN；
- Cube 被 `wren cube query` 结构化查询绕过 GROUP BY；
- Rules/Metrics/Glossary 按 knowledge.yml 声明的 chunk 检索方式加载。

## 三、主要业务域 → cube 映射

| 需求主题 | 覆盖范围 | 主要 cube | 关键口径 |
|---|---|---|---|
| 设备历史轨迹 | 轨迹点数、去重设备、覆盖国家/省份、首次到达比较、会话切分、地理围栏 | `device_history_trace`、`device_trace_daily_count` | 轨迹 `COUNT(*)`、设备 `COUNT(DISTINCT did)`、AOI/IP 命中率、精度分桶、lat/lon 围栏 |
| GPS / WiFi 轨迹 | 经纬度围栏、AOI 命中率、省市/小时/SSID 聚合 | `trace_behavior`、`wifi_trace_behavior` | 按 AOI/省市/SSID/小时聚合；中国用 `country='中国'` |
| 境外轨迹与伴随 | 境外设备数、伴随对、IP 一致占比、时间差分桶 | `overseas_trace`、`overseas_accompany` | 境外设备数、伴随对、IP 一致占比、时间差分桶 |
| 设备画像 | OS/厂商/机型分布、OAID/IDFA 覆盖、指纹库总量 | `device_profile`、`device_daily_profile` | OS/厂商/机型、OAID/IDFA 覆盖、MD5 去重 |
| 日/省/国家统计 | 跨天 SUM、跨期去重回明细 | `daily_overview`、`province_overview`、`country_overview`、`daily_increment_stats` | 跨天 `SUM`，跨期去重回明细 |
| APP 安装/类别偏好 | 每设备安装数分位数、类别≥5 占比、行业加权 | `app_install_monthly`、`app_install_daily`、`device_app_install_count`、`app_category_preference`、`industry_preference` | 每设备安装数 p50/p90/p99、类别≥5 占比、行业加权 |
| WiFi 连接 | 连接设备/次数/天数分桶、AP 出现天数 | `wifi_connection_daily`、`wifi_connection_monthly`、`wifi_ap_profile` | 连接设备/次数/天数分桶、AP 出现天数 |
| IP 风险 | 风险 IP 数、设备占比、评分分位、风险标签 | `ip_risk_summary`、`ip_risk_base`、`ip_risk_decay`、`ip_risk_device_score`、`ip_risk_device_label`、`ip_risk_geo`、`ip_block_profile` | 风险 IP 数、设备占比、评分分位、风险标签 |
| 职住 | 工作/居住/流动设备数、簇数与差值 | `work_residence_profile`、`cell_work_residence`、`ip_seg_work_residence`、`work_residence_base` | 工作/居住/流动设备数、簇数与差值 |
| AOI / 基站 | AOI 点位、类别覆盖、坐标覆盖率、MCC=460 | `aoi_profile`、`aoi_visit_type`、`device_aoi_type_count`、`base_cell_profile` | AOI 点位、类别覆盖、坐标覆盖率、MCC=460 |
| 场景 / IP 段 | 场景设备/IP、/24 段设备数 | `scene_stats`、`category_scene_stats`、`ip_block_profile`、`device_ip_block_count` | 场景设备/IP、/24 段设备数 |
| 分时/小时上报 | 小时曲线、星期类型 | `device_hour_activity` | 小时曲线、星期类型 |
| 安装卸载 bitmap | 仅设备级计数，应用级待确认 | `app_install_uninstall_daily` | **仅设备级计数，应用级待确认** |

## 四、关键设计取舍

### 4.1 元数据来源
所有字段/类型/注释来自只读 API：

| Endpoint | 用途 |
|----------|------|
| `GET /api/dbs` | 列出库 |
| `GET /api/tables?db_name=` | 列表（含 theme_domain、warehouse_layer、granularity） |
| `GET /api/fields?table_id=` | 列字段（含 field_type、field_comment） |
| `GET /api/search?q=` | 关键词搜索 |

**⚠️ 元数据系统本身不执行 SQL**：无法抽样验证字段真实分布、无法运行 `SHOW CREATE TABLE`、无法确认真实主键/外键约束。所有 `primary_key` 判定都是**人为硬编码**。

### 4.2 类型归一化
统一归一成无精度大写：`bigint→BIGINT`、`int→INTEGER`、`double→DOUBLE`、
`decimal→DECIMAL`、`datetime/timestamp→TIMESTAMP`、`date→DATE`、
`string/varchar/char→VARCHAR`、`json/array/map→JSON`、`bool→BOOLEAN`、
其他未知类型 → `VARCHAR` 兜底。

### 4.3 主键判定
Wren 强制 `primary_key` 是**单列**：
- did 维表（`dim_did_info_kudu`、`dim_overseas_did`、`bds_device_work_residence_final_m`）设 `did`；
- AOI/APP 映射等设 `id`；
- 轨迹/评分/IP 段等明细与复合键表不设 `primary_key`，在 `properties.primary_key_note` 说明。

### 4.4 业务别名修复
`dwd_trace_di` / `dwd_trace_wifi_di` 的设备标识列是 `deviceifa`，
model 里追加计算列 `did`（`expression: deviceifa`），统一参与 relationship。

### 4.5 View 的用途
- `view_device_install_app_daily`：把 `app_list` 按逗号展开为 did+dt+app_name；
- `view_device_*_cnt_mi`：把月表按 did+mt 聚合成"每设备数量"，用于分位数与占比。

### 4.6 未纳入/仅部分纳入的表
| 类别 | 处理 | 原因 |
|------|------|------|
| DNA 超宽表 | **仅纳入必要列**（did/brand/model/android_api/idfa/ip/day） | 130~251 列，含敏感字段；整表暴露会造成字段歧义 |
| ODS 原始日志 | 仅纳入 `ods_android_daa_1h` 必要列 | 语义与 dwd 重复 |
| 各平台内部日报 | 未纳入 | 无自然语言查询价值 |

## 五、阻断 / 待确认

| # | 问题 | 影响面 | 建议修复路径 |
|---|------|--------|--------------|
| A | **catalog 未知**：元数据无 catalog 字段，当前 `catalog: ''` 占位。 | 全部 model | 接入时用物理数据源确认（Hive 可能是 `hf_bigdata` / `spark_catalog`） |
| B | **data_source 类型待确认**：元数据标 hive，实际可能是 ClickHouse/Spark/DuckDB。 | 全部 cube | 部署方确认后改 `wren_project.yml` |
| C | **无 SQL 查询接口**：无法抽样验证 did 唯一性、分布、主键。 | 全部主键/口径 | 申请只读查询权限后抽样校验 |
| D | **安装卸载 bitmap 编码未知**：`install_list/uninstall_list` 为 varbinary。 | 7 条安装卸载题 | 确认位图位序与包名映射后补 view；当前只做设备级计数 |
| E | **跨 schema**：`dim_cellid13_country` 在 `dsp` 库；`dim_ap_location_in_geohash` 在 `locate_db`。 | 3 个跨库 model | 统一 catalog 后生效，或拆项目 |
| F | **网格职住 Cell18→Cell13 长度不一致**：join 条件为推断。 | `cell_work_residence` | 抽样确认编码前缀规则 |
| G | **城市线级/省市名称口径**：省表可能简写、城市线级表为中文枚举。 | 省市筛选 | 查询前 `SELECT DISTINCT` 确认实际值 |
| H | **比例类 ADS 字段不可直接 AVG**：需先 SUM 分子分母。 | IP/轨迹占比 | 已写入 rules R-012，cube 已按此实现 |
| I | **省份表无 Android/iOS 设备数拆分**：只有 DAA/DNA 记录数。 | 省份 OS 占比 | 用 `country_overview` 或 `device_profile` 替代 |
| J | **`dwd_ip_risk_base_di` 等表无物理分区元数据**：dt 是否每日全量待确认。 | IP 风险趋势 | 需查询接口抽样确认 |

## 六、校验状态

```
✓ 77 个 models/ 全部 YAML parse + 结构合法
✓ 11 个 views/ YAML parse，statement 字段完整
✓ 58 个 cubes 全部 YAML parse，base_object 均存在
✓ cube measure/dimension 引用的列在对应 model/view 中存在
✓ 61 条 relationships condition 引用的列在对应 model 中存在
✓ knowledge/ 规则、指标、术语已补全
✓ 覆盖轨迹/设备画像/IP 风险/APP 安装/标签等主要业务域
✗ mdl.schema.json 的编译产物校验未跑（需要 wren-engine 编译后验证）
✗ 真实数据抽样未做（需要查询接口权限）
✗ wren-engine 本地无安装，未跑 wren context build
```

建议下一步：
1. **申请查询接口只读权限** → 抽样验证主键唯一性、did 覆盖率、IP 段表行数分布、bitmap 编码；
2. **确认 catalog 与 data_source 类型** → 填回 `wren_project.yml`；
3. **安装 wren-engine / wren CLI** → 跑 `wren context build` 生成 manifest 并做 JSON schema 校验；
4. 接入 GenBI 后，按真实失败 case 反哺 cube / relationship / knowledge。

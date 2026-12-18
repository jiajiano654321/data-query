# 智能问数业务规则（Rules）

本文件面向 GenBI agent，描述自然语言→SQL 时必须遵守的业务口径与过滤规则。
每条规则编号可在日志中追踪命中情况。

## R-001 分区过滤强制生效
所有查询 `dwd_*` / `dws_*` / `ads_*` 表时，**必须** 带上分区字段过滤：
- 日表：`WHERE dt = 'YYYYMMDD'` 或 `dt BETWEEN 'YYYYMMDD' AND 'YYYYMMDD'`
- 月表：`WHERE mt = 'YYYYMM'` 或 `mt BETWEEN 'YYYYMM' AND 'YYYYMM'`
未加分区过滤视为查询错误，应返回提示让用户补全时间范围。

## R-002 模糊匹配设备标识的统一写法
- IDFA / OAID / IMEI / IMSI 等**原始标识符已脱敏**，**不要** 按精确值查询
- 应按 `did` 或聚合维度查询
- 设备 ID 字段名：`did`（设备维表/轨迹表通用），部分旧表用 `deviceifa`，语义相同

## R-003 IP 区间匹配禁止用 relationship
`global_ip_scene_sorted` 和 `aiwen_geoip_street_multi_all_sorted` 是 **IP 段区间表**
（字段 `minip`/`maxip` 是 IP 整数）。Wren relationship 只支持等值连接，因此：

**NL→SQL 应生成子查询 JOIN 模式**，例如：
```sql
SELECT d.did, scene.scene
FROM dwd_trace_di d
JOIN global_ip_scene_sorted scene
  ON INET_ATON(d.ip) BETWEEN scene.minip AND scene.maxip
WHERE d.dt = '20261109'
```
不要写成 `JOIN model_a ON ...` 形式。

## R-004 风险等级含义
- `L1` / `L2` / `L3`：IP 风险分三级，L3 为最高风险
- risk_level 取值：字符串类型，可能是 `"L1"` / `"L2"` / `"L3"` / `"normal"`
- risk_score 范围：根据规则集变化，建议只做相对比较

## R-005 中国省份 / 城市名称的写法
- 省份/城市维表里的名称是**完整官方名称**（如"广东省""深圳市"），**不要** 用简称
- 城市线级表 dim_city_level 的 city_level 字段：`一线城市` `新一线` `二线` ...

## R-006 指标的口径细节
- "设备数" = `COUNT(DISTINCT did)`，**不要** 用 `COUNT(*)`
- "轨迹数" = `COUNT(*)` 或 ADS 层 `trace_cnt`
- "活跃设备" = 有轨迹的设备（可配合 `trace_did_cnt` 或明细表过滤）
- 轨迹主题三张表的选型见 R-018（字段能力边界），根据查询所需的字段/能力选择。
- IP 相关指标优先查汇总表 `dwd_ip_risk_score_di` / `dwd_szlm_did_ip_di`，不要直接查明细

## R-007 敏感信息字段禁止 SELECT
DNA 超宽表（android/ios/harmony dna）默认不整表暴露。2026-11-10 版仅纳入
`dwd_android_dna_info_hi` / `dwd_ios_dna_info_hi` 的必要列（did、brand、model、
android_api、idfa、ip、day），其余敏感字段未建模。
轨迹表中的 `bd__deviceid` / `imei` / `imsi` 等敏感字段，默认不暴露给 NL→SQL，
如必须查询，应走显式授权流程。

## R-008 跨库连接的 catalog 占位
`locate_db` 和 `dsp` 库下的表在 Wren 模型里 catalog 字段暂为空字符串占位。
实际 wren-engine 加载时需要把 catalog 替换成真实 Hive catalog 名（见 README）。

## R-009 composite primary_key 声明
多数 DWS / ADS 表主键是复合的（did+mt / did+label_id+mt 等），Wren 不支持
在 relationship 里用复合键 join。遇到这类表：
- 如果 join 目标只有 did 在另一端唯一（如设备维表），用 did 做 MANY_TO_ONE 可行
- 不要试图用复合键做 JOIN，会退化成笛卡尔 + 过滤

## R-010 地理围栏距离计算
"到过某点 1km/500m/100m 内" 不能写成等值 JOIN，必须用球面距离。
`ST_POINT` 参数顺序是**经度在前、纬度在后**，距离单位是米：
```sql
WHERE ST_DISTANCE_SPHERE(
  ST_POINT(lon, lat),
  ST_POINT({用户指定经度}, {用户指定纬度})
) <= {距离阈值}
```
- `{用户指定经度}/{纬度}` 来自用户问题描述或外部地理编码，**不要在规则里硬编码具体坐标**。
- 围栏与 dt 分区过滤必须同时存在。
- `device_history_trace` / `overseas_trace` cube 的 lat/lon 是 DOUBLE；`trace_behavior` 的 lat/lon 为字符串，需 `CAST(... AS DOUBLE)`。

## R-011 驻留会话切分
"驻留/停留会话/停留时长" 需按设备 + 相邻轨迹点时间差切会话：
```sql
WITH ordered AS (
  SELECT did, ts,
         LAG(ts) OVER (PARTITION BY did ORDER BY ts) AS prev_ts
  FROM final_szlm.dwd_device_history_track_di
  WHERE dt BETWEEN '...' AND '...'
)
SELECT did, ts,
       SUM(CASE WHEN prev_ts IS NULL OR UNIX_TIMESTAMP(ts) - UNIX_TIMESTAMP(prev_ts) > 1800
                THEN 1 ELSE 0 END)
         OVER (PARTITION BY did ORDER BY ts) AS session_id
FROM ordered
```
- 30 分钟（1800 秒）为默认会话阈值；用户明确说 1 小时则改 3600。
- `dwd_device_history_track_di.ts` 是 TIMESTAMP，必须用它而不是 dt 做相邻点计算。
- 停留时长 = 同一 session 内 MAX(ts) - MIN(ts)。

## R-012 分位数、移动平均与占比
- 分位数统一用 `PERCENTILE_APPROX(expr, p)`，p 取 0.5/0.9/0.99；cube 已内置常用 p50/p90/p99。
- "7 日移动平均" 不能在 cube measure 里二次聚合，需用窗口：
  `AVG(SUM(device_count)) OVER (ORDER BY dt ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)`。
- 占比一律"先分别求和再相除"：`SUM(分子) / NULLIF(SUM(分母), 0)`，
  不要对行级比例再 `AVG`。
- 跨期去重设备数必须回明细表 `COUNT(DISTINCT did)`；ADS 日表的 `*_did_cnt` 相加只是"设备日累计"。

## R-013 国家与省份口径
- 国家维度用 `country`，省份维度用 `province`，**不要把国家名写进 province 字段**。
  比如印度是 `country = '印度'`，不是 `province = '印度'`。
- **省份/城市用维表里的完整官方名称**，不要用简称或外文缩写。
  - "新疆"必须写"新疆维吾尔自治区"，不能只写"新疆"
  - "西藏"必须写"西藏自治区"，不能只写"西藏"
  - 查询前若不确定值的实际写法，先用 `SELECT DISTINCT province` 或 `SELECT DISTINCT country` 确认
- 中国数据统一 `country = '中国'`；如遇到 `China` 英文值，以维表实际值为准，不要混用。
- 业务判断如"境外设备" = `country != '中国'`；但台湾/港澳是否算境外由业务方确认，不要固化。

## R-014 APP 安装明细的 app_list 解析
`dwd_did_install_app_di.app_list` 是逗号分隔的应用名列表，按应用统计时必须展开：
```sql
SELECT did, dt, app_name
FROM final_szlm.dwd_did_install_app_di
LATERAL VIEW explode_split(CAST(app_list AS STRING), ',') t AS app_name
WHERE dt = 'YYYYMMDD'
```
- 已封装为视图 `view_device_install_app_daily` / cube `app_install_daily`，优先使用。
- 应用名是中文展示名（如"小红书"），不是包名；包名口径查 `dim_app_category.pkg`
  或 `device_app_install_all.app_list`（map 包名→版本）。
- "维语 APP"等集合用 `app_name IN (...)` 或 `app_name LIKE '%维语%'`，
  具体应用名以 `dim_app_category.name/show_name` 为准。

## R-015 安装卸载 bitmap 待确认
`dwd_device_install_uninstall_list.install_list` / `uninstall_list` 为 varbinary
二进制列表，疑似 bitmap 编码，位序与包名映射未确认。
- 当前只做设备级计数（`COUNT(DISTINCT did)`），应用级安装/卸载次数待确认后补 view。
- `device_app_install_all.app_list` 是 map（包名→版本），可直接 `MAP_CONTAINS_KEY`，
  不是 bitmap。
- `dwd_did_install_app_di.app_list` 的参考 SQL 使用 `CAST(app_list AS STRING)` +
  逗号展开，见 R-014。

## R-016 每设备小时数 / 标签覆盖 / 网段聚合
以下三类查询结构有固定模式，直接套用：

**① 每设备上报小时数分布**：先在子查询里按设备 GROUP BY 算 `COUNT(DISTINCT hour)`，再外层 GROUP BY 这个计数做分布：
```sql
SELECT report_hour_cnt, COUNT(*) AS device_cnt
FROM (
  SELECT did, COUNT(DISTINCT hour) AS report_hour_cnt
  FROM final_szlm.dws_did_report_hour
  WHERE dt BETWEEN 'YYYYMMDD' AND 'YYYYMMDD'
  GROUP BY did
) t
GROUP BY report_hour_cnt
ORDER BY report_hour_cnt
```
**② 每日标签覆盖设备数**：`SELECT dt, COUNT(DISTINCT did) ... GROUP BY dt`，
表 `dwd_did_label_di`，cube `device_label_daily`。

**③ 出口 IP 的 /24 网段聚合**：先把逗号分隔的 client_ip 展开成多行，再用 `SUBSTR` 取前三段：
```sql
SELECT SUBSTR(ip, 1, LENGTH(ip) - LENGTH(SPLIT_PART(ip, '.', 4)) - 1) AS subnet_24,
       COUNT(DISTINCT did) AS device_cnt
FROM (
  SELECT did, ip
  FROM final_szlm.ods_android_daa_1h
  LATERAL VIEW explode_split(client_ip, ',') t AS ip
  WHERE day = 'YYYYMMDD'
) t
GROUP BY SUBSTR(ip, 1, LENGTH(ip) - LENGTH(SPLIT_PART(ip, '.', 4)) - 1)
ORDER BY device_cnt DESC
```

**④ 全量安装 APP**：用 `device_app_install_all` 表，`app_list` 是 map 类型，
包名匹配用 `MAP_CONTAINS_KEY(app_list, 'pkg_name')`；或直接用视图
`view_device_app_install_all` + cube `app_install_all` 按 `app_pkg IN (...)` 过滤。

## R-017 cube 选择优先级
同一主题有 ADS/DWS 汇总与 DWD 明细时：
1. 先看是否有对应 cube（`daily_overview`、`province_overview`、`country_overview`、
   `app_install_monthly`、`ip_risk_summary`、`work_residence_profile` 等）；
2. 月度/日度趋势优先 DWS/ADS；跨期去重、分位数、会话、围栏回 DWD；
3. 设备属性分布优先 `device_profile`（快照）或 `device_daily_profile`（按 dt）；
4. 轨迹主题三张表的选型见 R-018，根据所需能力选择。

## R-018 三张轨迹表的能力边界
语义层有三张轨迹表，各自字段集合不同，**根据查询所需的字段/能力来选表**，不是按题目选表：

| 表 | 粒度 | 关键字段 | 能做什么 | 不能做什么 |
|---|---|---|---|---|
| **dwd_device_history_track_di** | 一行一个轨迹点 | ts（TIMESTAMP）、lat/lon（DOUBLE）、country/province/city、type、accuracy | 轨迹点数 COUNT(*)、去重设备数 COUNT(DISTINCT did)、覆盖国家/省份/AOI 数、首次到达时间比较（MIN(CASE WHEN ... ts END) + HAVING）、驻留会话切分（窗口 LAG/ts）、地理围栏（ST_DISTANCE_SPHERE） | —（字段最全的主力轨迹明细表） |
| **dwd_trace_di** | 一行一个 GPS 轨迹点 | deviceifa、crawl_time（VARCHAR）、lon/lat（DOUBLE）、aoi_id | 经纬度地理围栏、AOI 命中率 | **已停止更新**，且与 `dwd_device_history_track_di` 加 `type='gps'` 等价，不应再作为默认选表；**没有 ts 列**，不能做时间顺序比较（MIN/MAX ts）、会话切分、按时间分组统计轨迹数 |
| **dwd_szlm_trace_did_di** | 一行一个 did+country+province+dt | did、country、province、dt | 极简单表去重（如"到过某国的去重设备数"）——仅限不需要时间逻辑的场景 | **只有 4 列，没有 ts/lon/lat**，不能做时间顺序比较、会话切分、地理围栏、轨迹点数 |

选型判断步骤：
1. 查询需要时间顺序比较、首次到达时间、会话切分吗？→ **有 ts 才能做** → 选 `dwd_device_history_track_di`
2. 查询需要经纬度围栏但不涉及时间逻辑吗？→ 选 `dwd_device_history_track_di` 加 `type='gps'`（与 `dwd_trace_di` 等价，后者已停止更新）
3. 查询只需要"去重设备数 + 国家/省份"且不需要时间逻辑吗？→ 选 `dwd_szlm_trace_did_di` 也行，但它的结果与主力表在同一时间范围下应一致，**建议统一用主力表**

**物理约束**（非业务判断，是 schema 事实）：
- `dwd_trace_di` 没有 ts 字段（只有 crawl_time VARCHAR）
- `dwd_szlm_trace_did_di` 没有 ts / lon / lat 字段
- 这两张表做不了时间顺序比较，是**字段缺失导致能力缺失**，不是"命令禁止"

## R-019 MIN(CASE WHEN ... ts END) + HAVING 时间比较模板
该模板适用于**首次到达时间比较**（A 发生在 B 之前）和**双向到访判断**（两边都到过）。

### 通用模板（结构固定，条件 A/B 由用户自然语言意图决定）

```sql
-- ① 单边方向比较：条件 A 首次时间 [早于/晚于] 条件 B 首次时间
SELECT COUNT(*) FROM (
  SELECT did,
         MIN(CASE WHEN [条件A] THEN ts END) AS t_a,
         MIN(CASE WHEN [条件B] THEN ts END) AS t_b
  FROM final_szlm.dwd_device_history_track_di
  WHERE ([条件A 或 条件B])
    AND dt BETWEEN 'YYYYMMDD' AND 'YYYYMMDD'
  GROUP BY did
  HAVING t_a [<>] t_b          -- 两边都 IS NOT NULL 自然成立
) t;

-- ② 双向到访（两边都到过，不比较时间）：用 COUNT DISTINCT CASE
SELECT COUNT(*) FROM (
  SELECT did
  FROM final_szlm.dwd_device_history_track_di
  WHERE ([条件A 或 条件B])
    AND dt BETWEEN 'YYYYMMDD' AND 'YYYYMMDD'
  GROUP BY did
  HAVING COUNT(DISTINCT CASE WHEN [条件A] THEN 1 END) = 1
     AND COUNT(DISTINCT CASE WHEN [条件B] THEN 1 END) = 1
) t;
```

### 硬约束（由 schema 结构决定，不是业务约定）
- **必须用 `dwd_device_history_track_di.ts`（TIMESTAMP）**——不能用 dt（日期粒度不够），也不能用 dwd_trace_di（没有 ts）或 dwd_szlm_trace_did_di（没有 ts）
- WHERE 先过滤出涉及的国家/省份，减少扫描量
- 外层用 `COUNT(*)` 不是 `COUNT(DISTINCT did)`——内层已 GROUP BY did 去重

## R-020 DID / OAID / IDFA 无效值过滤约定
**是否需要过滤无效值，取决于业务方的统计口径，不在规则里固化。**

### 各场景默认行为（供参考，实际以业务方查询意图为准）

| 场景 | 默认行为 | 理由 |
|---|---|---|
| COUNT(DISTINCT did) | **不加 DID 过滤** | SQL 标准：COUNT DISTINCT 自动排除 NULL；空串和全零占位是否算无效由业务方决定 |
| COUNT(DISTINCT oaid / idfa) | **加 `IS NOT NULL AND != ''`** | 广告 ID 查询通常明确要"有有效 ID 的设备覆盖量" |
| GROUP BY did 做分布统计 | **不加 DID 过滤** | 如果要排除空值，用户自然语言里会说"有效设备" |

### 判定依据
- 用户问题里没说"有效设备""真实设备""排除无效" → **默认不加**
- 用户明确说"有效设备"或业务方确认口径 → 显式加 `did IS NOT NULL AND did != '' AND did != '000000000000000000000000000000000000'`

### 口径统一
- **本规则是"是否过滤无效值"的权威来源**，experience.md 里相关经验以本规则为准

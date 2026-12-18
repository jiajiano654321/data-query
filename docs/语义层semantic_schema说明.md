# 语义层 `semantic_schema/` 说明

> 版本：v1.0
> 生成时间：2026-12-08
> 最后更新：2026-12-08
> 适用范围：`sql_compiler` / `repair_lab` 的开发者，以及接入 Wren MDL 的使用者
> 编写依据：2026-12-08 对磁盘 YAML 的实测 + `load_layer()` / `compile_sql()` 实跑结果

---

## 文档变更记录

| 版本 | 日期 | 更新内容 | 对照来源 |
|------|------|----------|----------|
| v1.0 | 2026-12-08 | 初始版本：按磁盘实物重建语义层说明，覆盖目录、五类 YAML 字段规范、加载自检、消费链路、已知文档漂移 | 本仓库无 `stories.md` / `DESIGN.md`，故不按 Story 编号对齐，改按「文件 / 模块」组织 |

> 本文只描述**当前磁盘上的 `semantic_schema/`**。同目录下的 [README.md](../semantic_schema/README.md) 是 2026-11-10 交付时写的旧版说明，其中的规模数字与布局已与实物不符（见 [§9 已知文档漂移](#9-已知文档漂移与待确认问题)），本文不改动它。

---

## 1. 系统概述

`semantic_schema/` 是**数盟智能问数**的语义层（Wren MDL 风格 YAML）：把 `http://192.168.9.26:8765/` 元数据系统里的物理表，翻译成「自然语言 → SQL」可消费的语义对象（model / relationship / cube / knowledge）。

在仓库里它同时服务两条链路：

| 链路 | 怎么用 | 读到什么 |
|------|--------|----------|
| `sql_compiler`（迭代 1） | `load_layer()` 把 YAML 读成只读的 `SemanticLayer`，`compile_sql()` 把 Agent 写的「模型 SQL」编译成「物理 SQL」 | `project.yml`、`models/`、`relationships.yml`（`views/` 可选）；**故意不读 `cubes/` 与 `knowledge/`** |
| `repair_lab`（迭代 2） | `--semantic-root semantic_schema` 加载同一份语义层，按 case 裁剪出 `schema_context` 塞进 prompt，再把编译器返回的错误 JSON 喂回 LLM 修 SQL | 同上，只用 model / view / relationship 三类对象 |

定位：**纯元数据，离线、只读**。语义层不连数据库、不执行 SQL；`sql_compiler/` 与 `semantic_schema/` 在迭代 2 实验中全程只读，收尾做过哈希复核（358 文件、0 变化）。

---

## 2. 现状速览（2026-12-08 实测）

| 对象 | 数量 | 说明 |
|------|------|------|
| `models/<name>/metadata.yml` | **170** | 一表一 model，`table_reference.table` 与目录名 170/170 相同 |
| `cubes/<name>/metadata.yml` | **170** | 一 model 一 cube，`base_object` 全部指向同名 model，名字集合与 models 完全一致 |
| `relationships.yml` 中的关系 | **11** | 全部 `MANY_TO_ONE`，`condition` 均为单个 `a.col = b.col` |
| `views/` | **0（目录不存在）** | `load_layer()` 允许缺省；测试夹具 `tests/fixtures/semantic_min/` 里有 1 个 view 作机制演示 |
| model 列总数 | **2705** | 去重后 1287 个列名；2348 列带 `sample_values` |
| 计算列 | **0** | 2705 列的 `is_calculated` 全为 `false`；当前编译器的计算列展开等价于空操作 |
| cube measure / dimension | **1493 / 1864** | measure 全部为 `SUM` ×612、`AVG` ×612、`COUNT` ×269；dimension 的 `expression` 全部等于列名 |
| `knowledge/` | **4 个文件** | `knowledge.yml` + 规则 / 术语 / 指标三份 Markdown；20 条业务规则 R-001 ~ R-020 |
| `load_layer('semantic_schema')` | **0 errors / 0 warnings** | 170 model / 11 relationship / 0 view；`project_catalog=aw_hive`、`project_schema=final_szlm` |
| `tests/test_real_layer.py` | **3 passed** | 真实语义层的加载、catalog 冲突机制、真实表 + 真实关系 JOIN |

⚠️ 旧 README 声称「165 model / 165 cube、无 view、无 relationship」，又在同一篇里写「77 model / 11 view / 58 cube / 61 relationship」；`project.yml` 的 `note` 又写「74 个核心模型、11 个视图、58 个 cube」。**以上数字都不是当前实物，一律以本表为准。**

---

## 3. 目录结构（实物）

```
semantic_schema/
├── README.md                        # 2026-11-10 旧版交付说明，数字/布局已漂移，保留不动
├── project.yml                      # 项目级默认：catalog / schema / data_source
├── relationships.yml                # 11 条跨模型等值 JOIN
├── models/<name>/metadata.yml        # 170 个模型，每个一个目录
├── cubes/<name>/metadata.yml         # 170 个 cube，每个一个目录
└── knowledge/                       # GenBI agent 上下文（sql_compiler 不读）
    ├── knowledge.yml                # schema_version: 1 + agent_hint 检索提示
    ├── rules/business_rules.md      # R-001 ~ R-020 业务口径
    ├── glossary/smart_data_query_glossary.md  # 中英术语 + dt/mt + 数仓分层
    └── metrics/metric_definitions.md          # 中文指标 → 英文别名 → 计算方式 → 来源表
```

注意几处与 Wren 官方文档/旧 README 不一致的地方：

- 项目文件叫 **`project.yml`**，不是 `wren_project.yml`；
- **没有** `views/` 目录；
- `cubes/` 下的目录名是**物理表名**（如 `ads_szlm_statis_country_mi/`），不是旧 README 列出的 `daily_overview` / `device_profile` 这类业务主题名；
- `models/` 与 `cubes/` 一一对应，共 340 个 `metadata.yml`。

---

## 4. 文件字段规范

### 4.1 `project.yml`（项目级）

```yaml
schema_version: 5
name: szlm_intelligent_data_query
version: "0.1.0"
catalog: aw_hive        # [待确认] 注释里仍写「推断为 hf_bigdata」，与值不符
schema: final_szlm
data_source: hive
properties:
  description / owner / metadata_source / note
```

`load_layer()` **实际只读 `catalog` 和 `schema` 两个字段**，且用途有限：

- 只用来与 model 的 `properties.full_name` 做 catalog 冲突检测，以及回显在 `SemanticLayer` 上；
- **不会**拿它补全 model 里缺失的 catalog/schema（`PhysicalTable.render()` 缺段就跳过）；
- `schema_version` / `name` / `version` / `data_source` / `properties` 是 Wren CLI 的元数据，编译器忽略。

### 4.2 `models/<name>/metadata.yml`（模型）

```yaml
name: dim_did_info_kudu
table_reference:
  catalog: ''            # 170 个 model 全为空串
  schema: ''             # 170 个 model 全为空串
  table: dim_did_info_kudu
cached: false            # 170 个全为 false
columns:
- name: did
  type: VARCHAR
  is_calculated: false
  not_null: false        # 2705 列全为 false
  is_primary_key: true   # 可选；共 220 列带此标记
  properties:
    description: 设备唯一标识
    sample_values: ['00488V2RURCYRR411', '0074374DVBGA6AK71', ...]
primary_key: did         # 可选；102 个 model 有，值均为单列字符串
properties:
  cn_name / description / description_raw / layer / topic / sub_topic
  granularity / granularity_note / update_freq / update_period / update_mode
  unique_key_note / unique_key_inferred / core_scene / standard_name
  full_name: aw_hive.final_szlm.dim_did_info_kudu
  column_note / source_note / ddl_note   # 少量 model 才有
```

| 字段 | 编译器是否读 | 规则 / 实测 |
|------|--------------|-------------|
| `name` | ✅ | 语义名；缺省时用目录名兜底。Agent 在 SQL 里写的表名就是它 |
| `table_reference.table` | ✅ | 真实表名；优先级高于 `name`。实物 170/170 与目录名相同（恒等映射） |
| `table_reference.catalog/schema` | ✅ | 只认**非空显式值**（会 `.strip()`）。实物全空，所以往下走 `full_name` 反推 |
| `properties.full_name` | ✅ | 反推物理名：三段 → 前两段是 catalog/schema；两段 → 只有 schema。**必须是 2 或 3 段，且末段必须等于真实表名** |
| `columns[].name/type/is_calculated` | ✅ | `columns` 是对外可见列清单；`type` 只作元数据登记，不做校验 |
| `columns[].expression` | ✅ | 仅 `is_calculated: true` 时必填，且必须能被 sqlglot 在当前 dialect 下解析；实物 0 个 |
| `columns[].properties.*` / `not_null` / `is_primary_key` / `primary_key` / `cached` | ❌ | 供 Wren / GenBI 与人阅读；`load_layer()` 完全不读 |
| `properties.layer/topic/...` | ❌ | 业务分类元数据（见下表） |

`full_name` 分布：161 个三段（`aw_hive.final_szlm` ×155、`aw_hive.locate_db` ×3、`aw_hive.dsp` ×2、`aw_hive.bigworktest` ×1），9 个两段（`final_szlm` ×7、`dsp` ×1、`platform` ×1）。三段的前缀与 `project.yml` 的 `catalog: aw_hive` 一致，因此今天**没有** `catalog_conflict` 警告；两段的那 9 个 model 缺 catalog，在 `--emit catalog` 下会降级成 `schema.table` 并触发 `catalog_unresolved`。

列类型实测分布：`VARCHAR` 1807、`BIGINT` 556、`DOUBLE` 148、`DATE` 92、`BOOLEAN` 80、`TIMESTAMP` 11、`JSON` 10、`INT` 1。模型业务分类：`layer` = dwd 64 / ads 43 / dim 37 / dws 21 / ods 5；`topic` = 设备 80 / 区域·点位 35 / APP 26 / IP 21 / 网络 5 / 未说明 3。

### 4.3 `relationships.yml`（关系）

```yaml
relationships:
- name: dwd_trace_di_dim_did_info_kudu
  models: [dwd_trace_di, dim_did_info_kudu]   # 11 条全为 2 个 model
  join_type: MANY_TO_ONE                       # 11 条全为此值
  condition: dim_did_info_kudu.did = dwd_trace_di.deviceifa
  properties:
    source: result1110.json join parse
    sql_count: 2
```

`load_layer()` 只读 `name` 与 `condition`；`models` / `join_type` / `properties` 是 Wren 侧元数据。约束：`condition` 必须是**能被解析的单个 `a.col = b.col` 等式**（不支持多条件、表达式、区间 JOIN），等式两端的 model 与列都必须真实存在。Agent 写 `JOIN` 时可以省略 `ON`，编译器按此表补连接条件。

当前 11 条全量清单：

| # | name | condition |
|---|------|-----------|
| 1 | `dwd_aoi_info_dwd_device_history_track_di` | `dwd_aoi_info.id = dwd_device_history_track_di.aoi_id` |
| 2 | `dws_device_industry_pref_mi_dws_szlm_open_category_did_mi` | `dws_device_industry_pref_mi.did = dws_szlm_open_category_did_mi.did` |
| 3 | `dwd_ip_device_base_score_di_dwd_ip_risk_device_score_di` | `dwd_ip_device_base_score_di.ip = dwd_ip_risk_device_score_di.ip` |
| 4 | `dwd_aoi_info_dwd_trace_di` | `dwd_aoi_info.id = dwd_trace_di.aoi_id` |
| 5 | `bds_device_work_residence_final_m_dwd_device_install_uninstall_list` | `bds_device_work_residence_final_m.did = dwd_device_install_uninstall_list.did` |
| 6 | `dwd_device_install_uninstall_list_dim_app_category` | `dim_app_category.pkg = dwd_device_install_uninstall_list.shang_apk` |
| 7 | `dwd_trace_di_dim_did_info_kudu` | `dim_did_info_kudu.did = dwd_trace_di.deviceifa` |
| 8 | `dwd_trace_di_dim_app_category` | `dim_app_category.name = dwd_trace_di.appname` |
| 9 | `dwd_did_install_app_di_dwd_trace_di` | `dwd_did_install_app_di.did = dwd_trace_di.deviceifa` |
| 10 | `device_app_install_all_dwd_device_history_track_di` | `device_app_install_all.did = dwd_device_history_track_di.did` |
| 11 | `dim_overseas_did_dwd_device_history_track_di` | `dim_overseas_did.did = dwd_device_history_track_di.did` |

> IP 段区间表（`minip`/`maxip`）按业务规则 R-003 **不能**用 relationship，必须子查询 `BETWEEN` JOIN；这类关系刻意没有登记。

### 4.4 `cubes/<name>/metadata.yml`（数据集）

```yaml
name: ads_szlm_statis_country_mi
base_object: ads_szlm_statis_country_mi   # 170/170 与 model 同名
measures:
- name: row_cnt
  expression: COUNT(*)
  type: BIGINT
  properties: {description: 总行数}
- name: all_cnt_sum
  expression: SUM(all_cnt)
  type: BIGINT
- name: all_cnt_avg
  expression: AVG(all_cnt)
  type: DOUBLE
dimensions:
- {name: country, expression: country, type: VARCHAR}
time_dimensions:                          # 112 个 cube 有
- {name: mt, expression: mt, type: DATE}
properties:
  description: '[国家维度月度活跃统计表] 配套 cube'
  auto_generated: true                   # 170/170 均为 true
```

生成规律：每个 cube 固定带 `row_cnt = COUNT(*)`；有 `did` 列的 32 个 cube 带 `did_cnt = COUNT(DISTINCT did)`；数值列一律机械生成 `SUM(x)` / `AVG(x)`；字符/时间列进 `dimensions`。`time_dimensions` 常见 `dt`(DATE ×45)、`mt`(DATE ×29)、`year`(BIGINT ×16)、`day`(DATE ×11)、`hour`(BIGINT ×8)。

⚠️ **编译器不读 `cubes/`**（[layer.py:12](../sql_compiler/layer.py#L12) 明确标注「本迭代故意不读」）。cube 是给 Wren Engine / GenBI 的结构化聚合入口；同时机械生成的 `AVG` 对比例类 ADS 字段不适用（业务规则 R-012 要求「先分别求和再相除」），使用时需自行判断口径。

### 4.5 `views/<name>/metadata.yml`（视图，当前为空）

目录不存在时 `load_layer()` 直接跳过。若要新增，格式与 [测试夹具](../tests/fixtures/semantic_min/views/v_order_summary/metadata.yml) 一致：

```yaml
name: v_order_summary
statement: 'SELECT customer_id, net_revenue AS net_revenue FROM orders'
properties: {description: 'orders 摘要视图'}
```

约束：`statement` 必填、必须能解析且是**单条 SELECT**；投影别名就是视图对外的列清单（`*` 会被忽略）；视图名不能与 model 名冲突。旧 README 列出的 11 个 `view_*` 对象**目前都不存在**。

### 4.6 `knowledge/`（知识层）

| 文件 | 内容 | 谁消费 |
|------|------|--------|
| `knowledge.yml` | `schema_version: 1`；`properties.agent_hint` 说明检索方式：规则按 `## R-xxx` 分段命中、不要整篇注入；glossary 做术语对齐；metrics 做 NL → 指标口径映射 | Wren / GenBI agent |
| `rules/business_rules.md` | R-001 ~ R-020：分区过滤、脱敏标识、IP 区间 JOIN、风险等级、省名写法、设备数口径、敏感字段、catalog 占位、复合主键、地理围栏、占比口径、三张轨迹表能力边界等 | GenBI agent |
| `glossary/smart_data_query_glossary.md` | 核心实体中英对照、`dt`/`mt` 分区格式、dim/ods/dwd/dws/ads 分层 | GenBI agent |
| `metrics/metric_definitions.md` | 中文指标 → 英文别名 → 聚合表达式 → 来源表 | GenBI agent |

**`sql_compiler` 与 `repair_lab` 都不读 `knowledge/`**：离线编译/评测链路里，规则只通过 prompt 文本与 case 数据表达，不经过知识层检索。知识层文档里引用的 `view_*` / 业务主题 cube 名，多数在实物中不存在（见 §9）。

---

## 5. `load_layer()` 加载与自检规则

入口：[sql_compiler/layer.py](../sql_compiler/layer.py)，签名 `load_layer(root, dialect='hive') -> LoadResult`。处理顺序固定为 `project.yml → models/ → views/ → relationships.yml → 汇总 warning`；目录一律 `sorted()` 遍历，保证「第一条错误」可复现。

### 5.1 物理表名推导优先级

| 项 | 优先级 |
|----|--------|
| 表名 | `table_reference.table` > YAML 的 `name` |
| catalog / schema | `table_reference` 里非空显式值 > `properties.full_name` 反推（三段取前两段、两段只取 schema） |
| 缺段 | 跳过，**不用 `project.yml` 兜底**；`--emit catalog` 时降级输出并给 `catalog_unresolved` 警告 |

### 5.2 自检清单（全部归属 `phase='layer'`）

| 代号 | 检查 | 失败时的 `hints.detail` |
|------|------|-------------------------|
| A | `full_name` 必须是 2/3 段且末段等于真实表名 | `full_name 与表名不一致: ...` |
| B | 计算列必须有 `expression`，且能被 sqlglot 按 dialect 解析 | `计算列缺少 expression` / `expression 解析失败: ...` |
| C | 同一 model 内计算列名不能与物理列名重名 | `计算列与物理列重名: [...]` |
| D | 计算列表达式引用的列必须在本 model 内存在，且不能引用别的 model | `引用了别的 model: ...` / `引用了不存在的列: ...` |
| E | view 的 `statement` 必填、可解析、是单条 SELECT，且名字不与 model 冲突 | `view 缺少 statement` / `statement 不是 SELECT` / `view 名与 model 名冲突` |
| F | relationship 的 `condition` 是单个 `a.col = b.col`，两端 model/列都存在 | `condition 不是单个 a.col = b.col` / `引用了不存在的列: ...` |

### 5.3 错误与警告契约

- 加载期**收集全部错误**再一次性返回（与 `compile_sql()` 的 fail-fast 相反），方便一次修完 YAML；但 CLI 只输出 `errors[0]`。
- 错误统一为 `{'phase': 'layer', 'error': 'semantic_layer_error', 'hints': {file, definition, detail}}`；语义层写错该改 YAML，不是改 Agent 的 SQL。
- **只要 `errors` 非空，`LoadResult.layer` 必为 `None`**，杜绝拿半残语义层继续编译。
- `warnings` 不阻断加载：加载期只有 `catalog_conflict`（full_name 的 catalog 与 `project.yml` 不一致，只汇总数量、不替用户选边）。今天真实语义层 0 条。
- 编译结果里另有两类警告：`catalog_unresolved`（展开期，`--emit catalog` 但表缺 catalog）、`unverified_physical_columns`（编译器恒定追加，提示物理列清单来自元数据、未经真实数据库验证）。

---

## 6. 消费链路

### 6.1 `sql_compiler`：模型 SQL → 物理 SQL

```bash
python -m sql_compiler "SELECT deviceifa FROM dwd_trace_di" \
  --semantic-root semantic_schema --dialect hive --emit catalog
```

`compile_sql()` 六步流水线：`parse → validate_semantic(宽松) → expand → emit_sql → 重新 parse 物理 SQL → validate_physical(严格)`。`expand` 负责视图内联、计算列展开、无 `ON` 的 JOIN 按 relationship 补条件、语义表名映射成物理名。`Options` 默认 `dialect='hive'`、`emit='catalog'`、`max_expansion_depth=10`。

`emit` 三种输出形态（`PhysicalTable.render()`）：

| emit | 输出 | 示例 |
|------|------|------|
| `bare` | 只表名 | `dwd_trace_di` |
| `schema` | `schema.table` | `final_szlm.dwd_trace_di` |
| `catalog`（默认） | `catalog.schema.table` | `aw_hive.final_szlm.dwd_trace_di` |

实跑示例（2026-12-08）：

| 模型 SQL | 物理 SQL | 关键行为 |
|----------|----------|----------|
| `SELECT deviceifa FROM dwd_trace_di` | `SELECT deviceifa FROM aw_hive.final_szlm.dwd_trace_di` | 表名按 `full_name` 三段展开；带 `unverified_physical_columns` 警告 |
| `SELECT a.deviceifa FROM dwd_trace_di a JOIN dim_did_info_kudu b` | `SELECT a.deviceifa FROM aw_hive.final_szlm.dwd_trace_di AS a JOIN final_szlm.dim_did_info_kudu AS b ON a.deviceifa = b.did` | 省略 `ON` 由第 7 条关系补全；`dim_did_info_kudu` 的 `full_name` 只有两段 → 降级为 `schema.table` + `catalog_unresolved` |

因为实物 0 个计算列、0 个 view、表名恒等映射，今天编译器生效的只有**表名映射**与**关系 JOIN 补全**；计算列 / 视图展开机制由 `tests/fixtures/semantic_min/` 的 3 model + 1 view + 2 relationship 小夹具验证。

### 6.2 `repair_lab`：裁剪后的 prompt 上下文

- CLI 的 `--semantic-root` 默认 `semantic_schema`；[cli.py:107](../repair_lab/cli.py#L107) 调 `load_layer()`，`errors` 非空即报错退出。
- [cases.py:85 `render_context()`](../repair_lab/cases.py#L85) 按 `case['models']` 只渲染被点名的 model（列名 + 计算列表达式）、引用了这些 model 的 view、两端都在子集里的 relationship。真实语义层 170 model / 2705 列全塞进 prompt 既浪费 token 又干扰对照实验。
- 所有名字、列、关系都排序（`sorted(set(models))`），保证同一 case 每次得到**逐字节相同**的上下文——这段文本参与磁带 key 计算，变化会导致离线回放抛 `CassetteMiss`。
- 渲染结果填入 [prompts/generate.txt](../prompts/generate.txt) 的 `{schema_context}`，模板明确要求「SQL 里的表名必须写语义名，列名必须来自清单；JOIN 可以不写 ON，由语义层关系补全」。
- `trace.py` 的 `sha256_tree(semantic_root)` 把整个语义层目录的指纹写进 manifest（见 [repair_lab/README.md](../repair_lab/README.md)）。**改动 `semantic_schema/` 任何文件都会改变实验输入指纹**，旧磁带/旧报告不能当作同一输入复核。

### 6.3 相关测试

| 测试 | 断言 |
|------|------|
| [tests/test_real_layer.py](../tests/test_real_layer.py) | 170 model / 11 relationship / 0 view / 0 error / 0 `catalog_conflict`；真实表 SELECT 与真实关系 JOIN 能编译 |
| [tests/test_s2gs_official.py](../tests/test_s2gs_official.py) | 正式评测集在真实语义层上加载 |
| [tests/fixtures/semantic_min/](../tests/fixtures/semantic_min/) | 合成小语义层：3 model、1 view、2 relationship、1 个计算列 `net_revenue = gross_revenue - tax` |

---

## 7. 通用规范 / 约定

1. **一表一 model、一 model 一 cube**：`models/<name>/metadata.yml` 与 `cubes/<name>/metadata.yml` 同名配对。
2. **语义名即目录名**：`name`、`table_reference.table`、`base_object`、目录名四者一致（当前 170/170）。
3. **类型归一**：统一大写无精度；实物出现 8 种类型（见 §4.2）。旧 README 写「int→INTEGER、decimal→DECIMAL」，实物并无 `INTEGER` / `DECIMAL`，反而有 1 个 `INT`。
4. **主键是人为判定**：`primary_key` 只认单列，102 个 model 声明；另有 220 列带 `is_primary_key: true`（含复合键）。元数据系统没有 SQL 查询接口，唯一性未经抽样验证；编译器完全不读这两个字段。
5. **`dt` / `mt` 分区**：日表 `dt='YYYYMMDD'`，月表 `mt='YYYYMM'`；业务规则 R-001 要求 `dwd_*/dws_*/ads_*` 查询必须带分区过滤。
6. **设备口径**：设备数 = `COUNT(DISTINCT did)`，轨迹数 = `COUNT(*)`；部分旧表用 `deviceifa`，与 `did` 语义相同（关系表直接用 `deviceifa` 连接，没有加计算列）。
7. **只读约束**：实验链路里 `sql_compiler/` 与 `semantic_schema/` 全程只读；任何修改都要同步考虑指纹与磁带重录。
8. **catalog 三段名**：三段 `full_name` 前缀须与 `project.yml` 一致；缺 catalog 就降级，不静默补全。

---

## 8. 新增 / 修改一个模型的操作清单

以新增 `models/foo/metadata.yml` 为例：

1. 建 `models/foo/metadata.yml`，写 `name: foo`、`table_reference: {catalog: '', schema: '', table: foo}`、`columns[]`（每列 `name/type/is_calculated: false`）、`properties.full_name`。
2. `full_name` 用三段 `aw_hive.final_szlm.foo`（或两段 `final_szlm.foo`，但会触发 `catalog_unresolved`）；**末段必须等于 `table_reference.table`**，否则自检 A 报错。跨库表用对应的 `aw_hive.locate_db` / `aw_hive.dsp` 等前缀。
3. 如需计算列，写 `is_calculated: true` + `expression`，表达式只能引用本 model 已有列，不能与物理列重名（自检 B/C/D）。
4. 如需跨表 JOIN，在 `relationships.yml` 追加一条 `condition: foo.col = bar.col`；两端 model/列必须已存在（自检 F）。**只支持单个等值条件**。
5. 若给 Wren 用，再补 `cubes/foo/metadata.yml`（`base_object: foo` + measures/dimensions）；`sql_compiler` 不会读它。
6. 若涉及新术语 / 指标 / 口径，同步更新 `knowledge/` 下三份 Markdown。
7. 验证：

```bash
# 加载自检（应为 0 errors，并留意 warnings）
.venv/Scripts/python.exe -c "from sql_compiler import load_layer; r=load_layer('semantic_schema'); print(len(r.errors), r.warnings, len(r.layer.models))"

# 真实语义层相关测试（注意 test_real_layer.py 里硬编码了 170 / 11，新增后需同步改断言）
.venv/Scripts/python.exe -m pytest tests/test_real_layer.py -q

# 端到端编译一条 SQL
.venv/Scripts/python.exe -m sql_compiler "SELECT col FROM foo" --semantic-root semantic_schema
```

8. **改完要意识到**：`semantic_root_sha256` 变化 → `repair_lab` 旧磁带回放会 `CassetteMiss`，需要重录并重新出报告；`sql_compiler/` 与 `semantic_schema/` 的只读基线哈希也要同步更新。

---

## 9. 已知文档漂移与待确认问题

| # | 问题 | 实物 / 影响面 | 建议 |
|---|------|----------------|------|
| A | 旧 README 规模数字自相矛盾且过时 | 头部写 165/165 无 relationship；§1 与 §6 写 77 model / 11 view / 58 cube / 61 relationship；实物 170 / 170 / **0 view** / **11 relationship** | 以本文 §2 为准；若要修 README，需整篇按实物重写 |
| B | `project.yml` 的 `note` 与注释过时 | `note` 写「74 个核心模型、11 个视图、58 个 cube」；catalog 注释写「推断为 hf_bigdata」但值是 `aw_hive` | 部署时确认物理 catalog 后统一改文案 |
| C | 旧 README §4.4 声称给 `dwd_trace_di` 加了计算列 `did` | 实物 0 个计算列；关系表直接用 `dwd_trace_di.deviceifa` 连接 | 若需统一列名，按 §8 步骤 3 真正补一个计算列 |
| D | 旧 README §3 与 `knowledge/` 引用的 cube / view 名不存在 | 如 `device_history_trace`、`trace_behavior`、`view_device_trace_daily_cnt`；实物 cube 全部以物理表命名，且无 `views/` | 接入 GenBI 前做一次引用完整性检查 |
| E | R-008 与旧 README 说「catalog 为空占位」 | 实物 `table_reference.catalog` 确为空，但 `full_name` 161/170 带 `aw_hive` 前缀，`project.yml` 也是 `aw_hive` | 明确区分「table_reference 空」与「full_name 三段」两种写法 |
| F | catalog / data_source 物理真值未确认 | 元数据系统无 catalog 字段、无 SQL 查询接口；`hive` 可能实为 Spark/ClickHouse | 接入时用真实数据源确认后回填 `project.yml` |
| G | 9 个两段 `full_name` 缺 catalog | `--emit catalog` 时降级成 `schema.table` 并报 `catalog_unresolved`（如 `dim_did_info_kudu`） | 确认这些表的 catalog 后补齐三段 |
| H | 主键 / 列清单 / `sample_values` 未经真实数据抽样 | 主键人为硬编码；编译器恒定给 `unverified_physical_columns` 警告 | 申请只读查询权限后抽样校验 |
| I | cube 自动生成 `AVG` 与比例口径冲突 | 1493 个 measure 里有 612 个 `AVG`；R-012 规定占比必须 `SUM(分子)/NULLIF(SUM(分母),0)` | 用 cube 前按业务规则复核，别直接采信自动生成的 measure |
| J | 关系仅 11 条，且只支持等值 JOIN | IP 区间（R-003）、地理围栏（R-010）等场景无法用 relationship 表达，需子查询 | 保持现状并在 prompt / 规则里说明，勿误以为「缺关系」 |
| K | `knowledge/` 未接入离线链路 | `sql_compiler` / `repair_lab` 都不读；R-001 分区过滤等规则目前只靠 prompt 文本传达 | 若要做 GenBI 上线，需单独接 Wren knowledge 检索并验证命中 |
| L | 安装/卸载 bitmap 编码未知（旧 README §5 D） | `install_list`/`uninstall_list` 为 varbinary，位序与包名映射待确认 | 确认后再补 view / cube；当前口径只到设备级计数 |

> 已消解的历史漂移：[2026-11-23 设计文档](superpowers/specs/2026-11-23-sql-compiler-iteration1-design.md) 曾记录「`project.yml` 的 `hf_bigdata` 与 `full_name` 的 `aw_hive` 冲突」；今天 `project.yml` 已是 `aw_hive`，161 个三段 `full_name` 与之一致，`load_layer()` 无 `catalog_conflict` 警告。

---

## 10. 校验状态

```
✓ 170 个 models/*/metadata.yml 全部 load_layer() 可解析、0 个定义错误
✓ 170 个 cubes/*/metadata.yml 与 model 一一对应（编译器不读，未做语义校验）
✓ 11 条 relationships condition 均为单个等值式，两端 model/列 100% 存在
✓ 0 个 views/（目录缺省被正确跳过）
✓ knowledge/ 4 个文件齐备，20 条规则 R-001 ~ R-020
✓ tests/test_real_layer.py 3 passed；真实 SELECT 与真实关系 JOIN 编译通过
✗ 真实数据抽样未做（无查询接口权限）：主键唯一性、列清单、sample_values 均未经数据库验证
✗ Wren Engine / wren CLI 未安装：mdl.schema.json 编译产物与 knowledge 注入未跑通
✗ cubes 的 base_object / measure 引用未做自动完整性校验（当前不参与编译）
```

---

## 附：相关文档

- [semantic_schema/README.md](../semantic_schema/README.md) — 2026-11-10 旧版交付说明（数字已漂移）
- [docs/迭代2代码讲解.md](迭代2代码讲解.md) — `sql_compiler` / `repair_lab` 逐模块讲解
- [docs/迭代2结论分析报告.md](迭代2结论分析报告.md)、[docs/迭代2固定起点判分分析报告.md](迭代2固定起点判分分析报告.md) — 真实语义层上的实验结果
- [docs/superpowers/specs/2026-11-23-sql-compiler-iteration1-design.md](superpowers/specs/2026-11-23-sql-compiler-iteration1-design.md) — 语义层基线实测（170/170/11/0）与文档漂移记录
- [200道问题SQL清单-修订.md](../200道问题SQL清单-修订.md) — 语义层面向的业务问题清单

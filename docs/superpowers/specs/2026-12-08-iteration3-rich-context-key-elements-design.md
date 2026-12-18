# 迭代 3 第一步 + 第三步设计：富上下文全量注入与关键要素判分

> 日期：2026-12-08
> 状态：已按用户确认的设计落稿（用户确认原文：「可以的，就按A来」）
> 来源：用户对「现在开始进行迭代3」的口述方案、[repair_lab/README.md](../../../repair_lab/README.md)、
> [docs/语义层semantic_schema说明.md](../语义层semantic_schema说明.md)、
> [cases/s2gs_official.json](../../../cases/s2gs_official.json)、
> [repair_lab/cases.py](../../../repair_lab/cases.py)、[repair_lab/grading.py](../../../repair_lab/grading.py)。
> 提交：本仓库不是 git repo，跳过（与前三份 spec 一致）。

用户诉求原文（要点）：

1. 第一步：「先验证"这些信息到底有没有用"……只改加载代码，把 YAML 里的说明、样本值、枚举值、主键标记、业务规则，全部加载进内存。先不做任何检索、不做任何裁剪，直接全量塞进 prompt——但只塞 case 声明的那几个 model 的」。
2. 第一步验证：「拿迭代 2 的 31 道题，跑两组对照——对照组：迭代 2 的"只有名字"的上下文；实验组：补全了"名字 + 说明 + 样本值 + 业务规则"的上下文。看什么：最终 SQL 跟标准答案的"关键要素"对上了多少……如果实验组跟对照组差不多，说明这些业务信息对 AI 写 SQL 没啥帮助——那就到此为止」。
3. 第三步：「判分要升级……做"关键要素比对"就够了，比四样东西：用了哪几张表 / 聚合函数对不对 / 分组维度对不对 / 过滤条件对不对。这四样用代码从 SQL 里抠出来，跟标准答案逐项比……比迭代 2 的 T1/T2 严，但比"完全等价"简单得多」。
4. 本轮范围：「先按照这个思路，把第一步，第三步先做起来吧」（第二步的检索工程留到结论出来之后）。

---

## 1. 目标与非目标

**目标**：

- G1 把语义层 YAML 与知识层 Markdown 里被 `load_layer()` 丢弃的业务信息读进内存，形成一个只读、可复用的元数据索引（也是第二步检索的语料底座）。
- G2 提供 `--context names|rich` 单变量开关：rich 时把 case 声明的那几个 model 的**完整**说明 / 样本值 / 枚举值 / 主键标记 / 分区标记 / 粒度，加上业务规则全文，全量追加进 `{schema_context}`；names 时与迭代 2 逐字节一致。
- G3 把「最终 SQL 与标准答案的关键要素对上了多少」做成可复算的离线判分：四要素（表 / 聚合 / 分组 / 过滤）逐项比对 + 0~4 分，并提供纯读盘的两组对照脚本，让「信息有没有用」能被数字判定。
- G4 保持装置原有的可复现性：四份 prompt 模板不动、旧磁带可回放、判分不进磁带 key、产物无时间戳。

**非目标**：

- 不做第二步：字面匹配 / 向量相似度检索、10–15 张表召回、列裁剪、主键与 JOIN 键无条件带上、桥接表补全、90% 召回率指标。
- 不录真实 LLM：本轮只实现 + 离线验证；新 run-id 的真实录制按 [repair_lab/README.md](../../../repair_lab/README.md) §运行的约定，在代码与离线测试完成后**单独向用户确认**才执行。
- 不改 `sql_compiler/`、`semantic_schema/`、`prompts/` 四份模板、A/B/C 三档反馈、`cases/s2gs_official.json`、已有磁带与已有 `traces/`。
- 不连数据库、不执行 SQL、不引入 Agent 框架、零新依赖（只用已有的 PyYAML / sqlglot / 标准库）。
- 不求「两条 SQL 完全等价」（不做 AST 等价判定），不改 `targeted_ok` 的语义，不重写迭代 2 的结论报告。

---

## 2. 已确认的决策

| # | 议题 | 结论 |
| --- | --- | --- |
| D1 | 实现路线 | **方案 A**：`repair_lab/` 内新增只读 rich 元数据索引 + `render_rich_context()` + `--context` 开关；不扩 `sql_compiler/models.py` / `layer.py`，避免违反「编译器只读」约束与改动 157 个测试 / manifest 指纹语义 |
| D2 | 实验组 LLM 回答来源 | **先实现 + 离线验证，录制另行确认**：对照组复用已有 `traces/official-2026-12-08-unified`（`--start broken --grade --rounds 4`）；实验组先用注入式假回答验证链路，真实 LLM 录制等用户单独确认 |
| D3 | 判分口径 | **独立新增，不动 `targeted_ok`**：`grade['key_elements']` 给四项 bool + 0~4 分，`grade['schema']=3`；`t1` / `t2` / `t4` / `targeted_ok` 原样保留，`summary` 追加关键要素计数，历史报告口径不变 |
| D4 | 对照组稳定性 | `--context names` 为默认值且是默认路径；`render_context()` 一个字符不改，rich 内容只通过新增函数**追加**，旧磁带 / 旧产物逐字节可复现 |
| D5 | 业务规则注入 | 不检索、不裁剪：`business_rules.md` 按 `## R-xxx` 切成 20 个有序 chunk 全部载入内存，实验组 prompt 附**全文**；规则不是 model 级信息，因此不受「只塞 case 声明的那几个 model」限制 |
| D6 | 关键要素归一化 | sqlglot AST 提取 + `node.sql(normalize=True)` / 压空白 / 去列的表限定；表 / 分组用集合，聚合 / 过滤用多重集（含 DISTINCT 与参数、重复合取支）；AND 重排、`!=` 与 `<>`、表别名差异不影响结果 |
| D7 | 对照脚本 | 新 `repair_lab/compare.py` 纯读盘，直接吃两个 run 目录按 case × config 重算得分，不要求重跑或改写历史 trace |
| D8 | 解析失败 | 最终 SQL 解析不了时记 `parse_ok=false`、四要素空集 → 该项全不过，不崩、不抛异常 |

---

## 3. 现状与可行性实测（2026-12-08，只读探查）

- `sql_compiler/layer.py:150-189` 只从每列取 `name` / `is_calculated` / `expression`，`Model` 只有 `name` / `physical` / `columns` / `physical_columns` / `calculated`；`properties.description` / `sample_values` / `enum_values` / `db_distinct_values` / `is_primary_key` / `is_partition` 和 model 级 `primary_key` / `properties` 全部在加载时丢弃。
- `semantic_schema/` 实物：170 个 `models/*/metadata.yml`、2705 列（2348 列带 `sample_values`、185 列带 `enum_values`、190 列带 `db_distinct_values`、220 列 `is_primary_key`、102 个 model 有 `primary_key`）；`knowledge/rules/business_rules.md` 共 20 条规则 R-001~R-020（9216 字符），`load_layer()` 完全不读 `knowledge/`。
- `cases/s2gs_official.json` 31 题：`models` 数量分布 1 个 ×22、2 个 ×6、3 个 ×3；全部 31 条都有 `fixed_sql` 可作四要素标准答案。
- 体量实测：每 case 的 model 富信息中位数 1271 字符、最大 13358 字符（S2-11 的 `dwd_ios_daa_bhv_hi`）；渲染后实测 `names` 上下文 129~1059 字符，`rich` 上下文 10799~25660 字符（中位数 11513，平均多约 12796 字符）。按 D5 全量注入，不静默截断；真录制时若端点上下文不足，明确报错由用户决定。
- 可行性实测：对 31 条 `fixed_sql` 用 sqlglot 提取 `exp.Table` / `exp.AggFunc` / `Group` / `Where` / `Having` 全部成功，覆盖子查询、`MIN(CASE WHEN ...)`、`HAVING` 比较、`OR` 括号组、JOIN 别名等形态；归一化后 `WHERE` 条件重排与 `!=`/`<>` 得到同一组 canonical 字符串。

---

## 4. 架构与组件

| 组件 | 职责 | 依赖 |
| --- | --- | --- |
| `repair_lab/metadata.py`（新） | `load_metadata(root)` 读全部 model YAML 与业务规则 Markdown，返回只读 `MetadataIndex`（model 级说明 / 主键 / 粒度，按列名索引的列级说明 / 样本值 / 枚举值 / 分区与主键标记，20 个有序规则 chunk）。不检索、不裁剪、不改写语义层 | PyYAML、标准库 |
| `repair_lab/cases.py`（追加） | `render_rich_context(layer, models, metadata)`：原样调 `render_context()`，再按固定顺序追加选中 model 的富信息与规则全文；输出逐字节稳定 | `metadata.py`、`sql_compiler` 的 layer 只读 |
| `repair_lab/loop.py` / `cli.py`（小改） | 透传 `context` 模式到 `run_case()`；`--context names|rich`，默认 `names`；rich 时 `manifest.options.context='rich'` | `cases.py` |
| `repair_lab/grading.py`（追加） | `extract_elements(sql)` + `compare_elements(golden, final)`，把 `key_elements` 挂进 `grade_case()` 结果；`schema` 升到 3 | sqlglot |
| `repair_lab/trace.py`（小改） | `summary` 追加 `key_elements_pass` / `key_elements_score` 计数（仍是纯计数） | — |
| `repair_lab/compare.py`（新） | 纯读盘对照：两个 run 目录 × A/B/C × 31 case，重算关键要素得分，输出 Markdown 表（两组总分、四项各自命中数、逐 case 差值） | `grading.py`、标准库 |

**数据流**：`load_metadata(root)` → `render_rich_context()` → `{schema_context}` → prompt → 磁带 key（rich 必然换 `--run-id`）→ `grade_case()` 挂 `key_elements` → `write_run()` → `compare.py` 读两组 trace。判分与对照都是纯离线，不进 prompt、不进磁带 key、不写时间戳、不联网。

**不变式**：排序键全部固定（model 名、列名、字段名、规则编号），重复 model 与输入顺序不影响输出；`write_json` 的 `sort_keys` / LF / UTF-8 约定不变；`--context names` 与 `--grade` 关闭时产物形状与迭代 2 逐字节一致。

---

## 5. 第一步细则：加载什么、注入什么

**加载进内存（全部 170 个 model，不做筛选）**：

- model 级：`properties.description` / `cn_name` / `topic` / `sub_topic` / `granularity` / `core_scene` / `layer` / `update_period`、`primary_key`、`properties.unique_key_note`。
- 列级（按列名索引）：`name` / `type`、`properties.description` / `sample_values` / `enum_values` / `db_distinct_values` / `is_partition`、`is_primary_key`。
- 知识层：`knowledge/rules/business_rules.md` 按 `## R-xxx` 切成 20 个 chunk，保留编号与正文；`knowledge.yml` 的 `agent_hint` 只作加载校验，不注入 prompt。
- 缺失字段一律 `None` / `()`，空文件不崩；`sample_values` 等列表转为 tuple，保证只读与确定性。

**注入 prompt（仅 case 声明的 model，全量、不裁剪）**：

```
<render_context() 原文，与迭代 2 逐字节一致>
- model <名> 业务信息
  说明: ... / 中文名: ... / 主题: ... / 粒度: ... / 核心场景: ... / 主键: ...
  列 <列名>: 说明: ...; 样本值: a | b | c; 枚举值: ...; 分区: 是; 主键: 是
  ...（按列名排序）
...（按 model 名排序）
- 业务规则
  ## R-001 ...（原文）
  ...（按编号 R-001..R-020）
```

字段名与分隔符固定，值里的换行压成空格；排序稳定；没有值的字段整段跳过（不写 `None`）。业务规则全文每 case 附一次，不做按问题检索。

---

## 6. 第三步细则：关键要素比对

**`extract_elements(sql)` 返回**：`parse_ok`、`tables`（集合）、`aggregates`（多重集）、`group_by`（集合）、`filters`（多重集）。

- `tables`：全部 `exp.Table` 的名字，小写；排除 `WITH` 里定义的 CTE 别名。
- `aggregates`：每个 `exp.AggFunc` 规范成 `func(DISTINCT? arg)`；`arg` 为 `*` 或归一化表达式（去列的表限定、压空白、小写）；`COUNT(DISTINCT did)` 与 `COUNT(*)` 是不同零件。
- `group_by`：所有 `Group` 的表达式归一化后的列名集合；无 `GROUP BY` 为空集（多分组一列即不相等）。
- `filters`：所有 `Where` / `Having` 的 AND 合取支逐条归一化（去表限定、压空白、`normalize=True`、去外层括号）；`(country='印度' OR (...))` 这样的 OR 组整条作为一个零件，不拆散；`dt BETWEEN '20261001' AND '20261030'` 的值必须逐字相等。
- 解析失败：`parse_ok=false`、四要素空集，不抛异常。

**比对**：与 `case['fixed_sql']` 的 `extract_elements()` 逐项比；每项给 `pass`（该类别对应的集合/多重集相等）、`missing`、`extra`；`score` = 通过的项数 0~4；`key_elements_pass` = 四项全中。`grade['key_elements']` 记这些明细与 `parse_ok`，`grade['schema']=3`。

**为什么这样够严**：`COUNT(DISTINCT did)` → `COUNT(*)` 使聚合项不中；按「IP 和场景」分组使分组项不中；删日期窗口或国家省份过滤使过滤项不中；多表 / 换表使表项不中。同时不要求两条 SQL 完全等价（别名、条件顺序、表达写法差异被归一化吸收）。

**汇总与对照**：`summary` 每档追加 `key_elements_pass`（四项全中条数）与 `key_elements_score`（0~4 分总和）；`compare.py` 输出两组逐 case × config 的得分、四项命中数与差值，让「实验组是否明显更好」直接可读。

---

## 7. 错误处理与测试

**错误处理**：YAML 缺字段 / 空字段 → 跳过而不是崩；规则文件缺失 → 空规则集并在 README 说明；最终 SQL 解析失败 → 判不过而非异常；`--context rich` 但元数据加载失败 → CLI 以退出码 1 报错且不落任何产物；rich 上下文超端点长度 → 录制时明确报错，不静默截断。

**测试**（全离线、不联网、不碰真实 LLM）：

- `metadata` 加载完整性（真实 170 model / 20 规则 / 富字段计数）、只读性与确定性；夹具小语义层覆盖缺字段。
- rich 渲染：只含选中 model、富字段齐全、顺序稳定（换输入顺序 / 重复 model 结果不变）、names 模式与旧实现逐字节一致。
- 四要素：31 条 `fixed_sql` 自比满分；反例覆盖换聚合、加/删分组列、删日期窗口、改过滤值、换表/加表、AND 重排与 `!=`↔`<>` 等价、解析失败不崩。
- `grade_case` 新增字段后 `t1` / `t2` / `t4` / `targeted_ok` 数值不变；`compare.py` 用真实历史 trace 跑通；CLI replay 回归（用 `official-2026-12-08-unified` 磁带确认默认路径产物不变）；`pytest` 全量 157+ 通过。

**完成标志（本轮）**：`pytest` 全绿；`--context names` 旧磁带可回放且产物不变；`--context rich` 用注入式假回答能跑完整条 record/replay 链路；`compare.py` 能对两个真实 run 目录产出对照表；README 写明两组对照的录制/回放命令（待用户确认录制后执行）。

---

## 8. 第二步的预留接口（本轮不实现）

`MetadataIndex` 的 model 说明 / 列说明就是后续「按问题挑表」的字面匹配与向量相似度语料；`layer.relationships` 已提供直连边，可据此做桥接表补全；`render_rich_context()` 的追加段可按「选中的 model + 选中的列」收窄。第二步的召回率口径直接用 `case['models']` 作标准答案。本轮不做任何检索、裁剪或桥接逻辑。

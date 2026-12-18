# 迭代 2 正式评测集 case（A/B/C 装置可运行版）设计

> 日期：2026-12-05
> 状态：待用户审阅
> 来源：[s2gs.md](../../../s2gs.md)（2026-12-05，40 例 golden set 与验证协议）、
> [迭代 2 实施计划](../../plans/2026-12-05-sql-repair-loop-iteration2.md)（§9 与 s2gs.md 的关系、§10 待用户完成的「正式评测集 case 内容」）、
> [repair_lab/README.md](../../../repair_lab/README.md)、[repair_lab/cases.py](../../../repair_lab/cases.py)、[repair_lab/loop.py](../../../repair_lab/loop.py)。

## 1. 目标与非目标

**目标**：把 [s2gs.md](../../../s2gs.md) §4 中 A–F 共 31 例阳性案例，转成 [repair_lab](../../../repair_lab/README.md) 的 `load_cases()` 可直接加载的正式评测集，并用测试把「JSON ↔ s2gs.md ↔ 编译器实测产物」三者锁成逐字一致。

**非目标**：

- 不实现 s2gs.md 的四臂 A0/A1/A2/A3 协议、T1–T4 自动判分、指标阈值与 3 次重复。
- 不改 `repair_lab/`、`sql_compiler/`、`semantic_schema/`、`prompts/`；不调用真实 LLM、不连数据库、不执行 SQL。
- 不把 G/H/I 负向对照与 S2-35 / S2-36 两个 `semantic_min` 夹具放进运行集。
- 不改动 [cases/example.json](../../../cases/example.json) 与 [cassettes/demo.jsonl](../../../cassettes/demo.jsonl)：demo 磁带 key 由 prompt 与 case 内容算出，改了会让 `--run-id demo` 回放抛 `CassetteMiss`。

## 2. 已确认的决策

| # | 议题 | 结论 |
| --- | --- | --- |
| D1 | 目标协议 | 现有 A/B/C 装置（`generate → compile_sql → 失败按反馈修复`），s2gs.md 只作内容来源 |
| D2 | 入集范围 | 31 例 A–F 阳性（A4 / B12 / C5 / D4 / E3 / F3） |
| D3 | 字段厚度 | 附录 E 全部锚点 + `compile_sql()` 现场生成的 `expected_physical_sql` |
| D4 | 交付物 | 新增 [cases/s2gs_official.json](../../../cases/s2gs_official.json) 与 [tests/test_s2gs_official.py](../../../tests/test_s2gs_official.py)，另加本设计文档 |
| D5 | 生成方式 | 方案 A：一次性结构化解析 + 文档一致性测试；不落盘生成器文件 |

用户确认原文：「现有 A/B/C 装置 (推荐)」「31 例 A–F 阳性 (推荐)」「完整锚点 + physical SQL (推荐)」「新文件 + 校验测试 (推荐)」「方案A」。

## 3. 可行性实测（2026-12-05，只读探查）

- [s2gs.md](../../../s2gs.md) §4 共 40 个 `### S2-xx` 标题；A–F 恰为 `S2-01..S2-31`，其余 9 例为 G/H/I。
- 40 例中所有 ```json 块均可 `json.loads`。
- 31 条「期望修复 SQL」用 `load_layer('semantic_schema', dialect='hive')` + `Options(dialect='hive', emit='catalog')` 编译，全部 `ok:true`，并都产出 `physical_sql`。
- 用 sqlglot 从 31 条 `fixed_sql` 提取 `exp.Table` 的裸表名，全部命中真实层 170 个 model，无未知名。
- E 组三条多轮链的 SQL/JSON 块数分别为 3/2（S2-26）、4/3（S2-27）、3/2（S2-28），即 2 / 3 / 2 轮。
- 难度分布（31 例）：易 8 / 中 13 / 难 10；`layer` 全部 `real`。

## 4. 数据契约

[cases/s2gs_official.json](../../../cases/s2gs_official.json) 顶层是 JSON 数组，**31 个对象**，顺序 `S2-01..S2-31`。编码 UTF-8、`ensure_ascii=False`、`indent=2`、固定 key 顺序、LF 结尾。

### 4.1 字段表

| 字段 | 类型 | 来源 / 取值 |
| --- | --- | --- |
| `id` | str | `S2-01..S2-31`，稳定主键 |
| `question` | str | §4 每例 `**源问题**：` 后文本，逐字保留（harness 必需） |
| `models` | list[str] | 从该例 `fixed_sql` 的 sqlglot AST 收集 `exp.Table` 裸名，去重排序（harness 必需） |
| `q` | str | §3 索引的源 Q 号，如 `Q192` |
| `group` | str | `A..F` |
| `difficulty` | str | 易 / 中 / 难 |
| `layer` | str | 恒为 `real` |
| `role` | str | 锚点表 `role` 行原文（`阳性（计入定向修复率）`），描述性字段，A/B/C 不据此计分 |
| `remark` | str / null | §4 该例 `> 备注：` 原文；仅 S2-01 / S2-02 / S2-25 有，其余 null |
| `broken_sql` | str | §4 第一个 ```sql 块（E 组为第 1 轮输入），逐字 |
| `feedback_json` | dict / list | 单轮为 §4 ```json 块解析后的 dict；E 组为 §4.2 定义的按轮次数组 |
| `fixed_sql` | str | §4 最后一个 ```sql 块（期望修复 SQL），逐字 |
| `round_count` | int | 单轮 1；S2-26 / S2-27 / S2-28 为 2 / 3 / 2 |
| `repair_zone` | str | 锚点表 `repair_zone` / `minimal_patch` 行完整文本 |
| `hint_targets` | str | 锚点表 `hint_targets` / `hint_consumption` 行完整文本 |
| `invariants` | str | 锚点表 `invariants` 行完整文本 |
| `distractor` | str / null | 锚点表 `distractor` 行文本；仅 S2-29 / S2-30 / S2-31 有，其余 null |
| `grade` | str | 锚点表 `grade` 行文本 |
| `trap` | str | 锚点表 `trap` 行文本 |
| `expected_physical_sql` | str | `compile_sql(fixed_sql, real_layer, Options(dialect='hive', emit='catalog'))['physical_sql']`；只写入 trace 供人工对照，不参与自动判定（D5） |

**锚点表键名约定**：表中行标签含 `/`（`repair_zone` / `minimal_patch`、`hint_targets` / `hint_consumption`）。JSON 统一取首个名称作 key，值保留该行完整文本，因此 `minimal_patch` / `hint_consumption` 的语义已在值里，不另设重复字段。单元格里的反引号与 `\|` 转义竖线按原文保留；解析时只按未转义的 `|` 切列。

**不设 `distractor_sql`**：s2gs.md 的 `distractor` 单元格只给近义题 Q 号与描述，未给完整 SQL。Q10 等的 SQL 需从 200 题清单解析并归一化，属于 T3 判分接入时的工作；本次不伪造、不从其它案例拼接。

### 4.2 E 组 `feedback_json` 结构

S2-26 / S2-27 / S2-28 用数组，每项对应文档里一个 `#### S2-xx · 第 k 轮`：

```json
{
  "round": 1,
  "broken_sql": "<当轮输入 SQL 代码块原文>",
  "feedback_json": {"ok": false, "phase": "...", "error": "...", "message": "...", "hints": {}},
  "expected_output_sql": "<下一轮 broken_sql；最后一轮为 fixed_sql>",
  "note": "<文档中「期望本轮输出：…」原文>"
}
```

数组长度必须等于 `round_count`，`feedback_json` 必须是该轮编译器实测 dict 原样（不重排 key、不改写 ANSI 转义）。非 E 组一律是单个 dict，不是数组。

## 5. 生成流程

一次性解析脚本在会话内以 Python heredoc 执行，**不新增生成器文件**；[tests/test_s2gs_official.py](../../../tests/test_s2gs_official.py) 承担「可复现」的职责（从文档重解析并逐例比对）。

1. 读 [s2gs.md](../../../s2gs.md)，按 `(?m)^### (S2-\d{2}) · …` 切分 §4，得到 40 个 chunk；按 §3 索引表解析 `q` / `group` / `difficulty` / `layer`。
2. 每个 chunk 提取 `**源问题**：`、`> 备注：`、全部 ```sql / ```json 代码块、「定向判分锚点」表格单元格。
3. 只保留 `group ∈ {A..F}` 的 31 例；断言 2 个 ```sql + 1 个 ```json（单轮），或 E 组 3/2、4/3、3/2 的块数。
4. `fixed_sql` = 最后一个 ```sql；用 sqlglot 收集 `exp.Table` 裸名 → `models`；断言全部在 `loaded.layer.models`。
5. 用 `load_layer('semantic_schema', dialect='hive')` + `Options(dialect='hive', emit='catalog')` 编译 `fixed_sql`；断言 `ok is True`，取 `physical_sql` 填 `expected_physical_sql`。
6. 全部断言通过后一次性写目标文件；任何断言失败立即中止、不写半成品。
7. 运行 [tests/test_s2gs_official.py](../../../tests/test_s2gs_official.py)，再跑全量回归。

**约束**：`semantic_schema/` 全程只读；不读 [readme.md](../../../readme.md) 里的凭据，不写环境变量、时间戳、随机数到产物。

## 6. 校验测试契约

[tests/test_s2gs_official.py](../../../tests/test_s2gs_official.py) 用真实语义层与离线编译器，不碰 LLM / 网络 / 磁带。断言：

1. `load_cases('cases/s2gs_official.json')` 返回 31 例，`id` 恰为 `S2-01..S2-31` 且无重复；`expected_physical_sql` 均非 null。
2. 分组分布 A4 / B12 / C5 / D4 / E3 / F3；难度 易8 / 中13 / 难10；`layer` 全为 `real`。
3. 每例 `question` / `q` / `group` / `difficulty` / `remark` 与文档逐字一致；`broken_sql` / `fixed_sql` 与代码块逐字一致。
4. `feedback_json` 可 `json.loads`；单轮的 `(phase,error)` 与 §2.1 覆盖矩阵一致；E 组每轮的 `(phase,error)` 与 §3 索引列出的轮次序列一致。
5. E 组 `round_count` 与数组长度 2 / 3 / 2；每轮 `broken_sql` / `feedback_json` 与文档一致，`expected_output_sql` 等于下一轮输入（末轮等于 `fixed_sql`）。
6. `models` 等于从 `fixed_sql` 重新提取的排序去重集合，且全部在真实层；对每例调用 `render_context(layer, models)` 不抛 `unknown model`。
7. 每例 `compile_sql(fixed_sql, layer, Options())['ok'] is True`，且 `physical_sql == expected_physical_sql`。
8. 锚点字段与文档表格单元格逐字一致；`distractor` 仅 F 组 3 例非 null。
9. 运行集不含 `S2-32..S2-40`（含 2 个 min 夹具）。

## 7. 边界与判分口径（必须写进后续结论）

- [repair_lab/loop.py](../../../repair_lab/loop.py) 的 `run_case()` 从 generate prompt 起步，**不读** `broken_sql`；`final_ok` 只由 `compile_sql()['ok']` 决定；`expected_physical_sql` 只进 trace 供人工对照。
- 因此 `broken_sql` / `feedback_json` / `fixed_sql` / 全部判分锚点在本装置里都是**元数据**。这 31 例衡量的是「从题干生成 + 按 A/B/C 反馈修复后的编译成功率」，**不是** s2gs.md 定义的 T1–T4 定向修复率；G/H/I 负向对照、四臂阈值、A0/A1/A2/A3、`temperature=0.2` 均不适用。
- `feedback_json` 与 sqlglot 29.0.1 绑定（尤其 `parse_error.hints.message` 的 ANSI 转义）；升级后测试第 4 / 7 条会失败，提示重新生成并复核，不得手工改 JSON 绕过。
- 使用方式：CLI 的 `--cases cases/s2gs_official.json`。当前没有这 31 例的磁带，`--mode replay` 会抛 `CassetteMiss`；`--mode record` 需单独确认后才可执行。

## 8. 改动清单与复现命令

**新增**：[cases/s2gs_official.json](../../../cases/s2gs_official.json)、[tests/test_s2gs_official.py](../../../tests/test_s2gs_official.py)、本设计文档。
**不改**：`repair_lab/`、`sql_compiler/`、`semantic_schema/`、`prompts/`、`cases/example.json`、`cassettes/demo.jsonl`、`traces/demo/`。当前目录不是 git 仓库，沿用迭代 1 约定不提交。

```bash
# 只跑新增测试（可设 PYTHONIOENCODING 让中文断言可读）
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m pytest tests/test_s2gs_official.py -v --tb=short

# 全量回归（不要设 PYTHONIOENCODING，见迭代 2 计划「前置约定」）
.venv/Scripts/python.exe -m pytest tests -q --tb=short
```

## 9. 自检

- 占位符扫描：无 TBD / TODO / 待定字段；`distractor_sql` 明确不设并给出理由。
- 内部一致性：字段表、E 组结构、生成流程、测试断言四方使用同一组字段名与同样的 `Options()`；「只新增 2 个运行文件」与「另加设计文档」分别在第 8 节列明。
- 范围检查：单份 JSON + 单份测试，一次实现可完成；不含协议切换、不含 T3 自动判分。
- 歧义检查：锚点表复合键名、E 组数组结构、不计分边界均已显式约定；无两种可读解释。

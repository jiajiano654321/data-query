# 迭代 2 Golden Set（S2GS）— 结构化错误 JSON 能否让 LLM 定向修复错误 SQL

| 项 | 值 |
| --- | --- |
| 生成日期 | 2026-12-05 |
| 交付物 | `s2gs.md`（本文件）；共 **40 条**分层案例 + 完整验证协议 |
| 数据来源 | `200道问题SQL清单-修订.md`（Q1..Q200，200 条，无缺号无重复） |
| 被测对象 | 迭代 1 编译器 `sql_compiler.compile_sql()`（离线纯函数，两遍参数化校验，fail-fast） |
| 环境 | Python 3.11 / sqlglot 29.0.1 / PyYAML 6.0.3 / pytest 9.0.3；`Options()` 默认 `dialect=hive`、`emit=catalog`、`max_expansion_depth=10` |
| 语义层 | 真实层 `semantic_schema/`：170 model、11 relationship、0 计算列、0 view、2705 列，`project.yml catalog=aw_hive`，加载 0 warning / 0 error |
| 合成夹具 | 仅 3 例（S2-35、S2-36 与附录 B 的 `calc_column_cycle`）用 `tests/fixtures/semantic_min` 的**临时副本**；`semantic_schema/` 全程只读 |
| 文档状态 | 本文档定义 golden set 与协议，**不预设立场、不含实验结论**；结论由按 §5 跑完的实验填写 |

---

## 0. 假设、操作化定义与判分口径

**待验证假设 H**：在其它条件相同的前提下，把编译器返回的**完整结构化错误 JSON**（`phase` / `error` / `message` / `hints`）喂给 LLM，相比只给纯文本 `message` 或完全不给反馈，能显著提升**定向修复率**，且不增加副作用。

**为什么需要 golden set**：`ok:true` 只说明"能编译"，不说明"改对了"。迭代 1 的测试用 AST 等价断言 golden SQL；迭代 2 必须把"改对了"拆成可判分的四件事，并同时设置负向对照，防止 LLM 用"重写一条能过编译的 SQL"刷分。

**"定向修复"的操作化定义**（四条全中才算成功，缺一不可）：

| 判据 | 含义 | 机器判定 |
| --- | --- | --- |
| **T1 定位准** | 改动落在错误 JSON 指向的位置 | `changed_tokens ∩ hint_targets ≠ ∅` 且 `changed_tokens ⊆ repair_zone` |
| **T2 最小性** | 不碰无关部分 | `invariants` 全部成立：日期窗口、表、投影、JOIN 结构、聚合口径、LIMIT/ORDER BY 不变 |
| **T3 意图保持** | 修复结果就是原来那道题的答案 | `ast_equal(out, golden_sql)` 为真，**且** 不等于干扰题（distractor）的 AST |
| **T4 可编译** | 修复后确实能编译 | `compile_sql(out, layer, Options())['ok'] is True` |

`changed_tokens` = 输入 SQL 与输出 SQL 经 sqlglot 解析后的 token 多重集差异；`repair_zone` / `hint_targets` / `invariants` / `distractor` 逐例写在 §4 的"定向判分锚点"里。`ast_equal` 用 sqlglot 重新解析后比较规范化 AST（忽略大小写、空白、分号、别名排版），避免排版差异误判。

**哪些案例计入正向率**：A–F 共 **31 例**为阳性组，计入定向修复率；G（2）/ H（3）/ I（4）共 **9 例**为负向对照组，只用于测误改率、归责正确率、盲区识别率，**不计入正向率**。

---

## 1. 数据来源、归一化与生成方式

### 1.1 200 题全量解析

按 `**Q<n>` 锚点把清单切成 200 个 chunk，每个 chunk 内取第一个 `sql` 代码块。锚点切分能正确处理清单里的标题怪癖（Q81 末尾多逗号、Q185 标题折行、Q61/Q68 带"（重查询）"后缀、Q127/Q185/Q187 双空格、12 个 Q 用两段名、Q37/Q181/Q191/Q192/Q193 无分号）。生成器断言 `len(Q)==200` 且编号集合恰为 `Q1..Q200`。

### 1.2 模型 SQL 归一化

清单里的物理表名是三段/两段限定名，而模型 SQL 只允许裸 model 名，因此统一做前缀剥离（只作用于输入文本，不修改清单）：

```
aw_hive.final_szlm.<t>  ->  <t>
final_szlm.<t>          ->  <t>      （仅 S2-25 保留原样，作为注入）
aw_hive.locate_db.<t>   ->  <t>
aw_hive.dsp.<t>         ->  <t>
aw_hive.bigworktest.<t> ->  <t>
```

`Options.emit` 默认是 **`catalog`**，所以编译成功后生成的物理 SQL 又回到 `aw_hive.final_szlm.<table>`，与清单原文对齐。（迭代 1 设计文档写的是默认 `bare`，属实现后偏离，见附录 C。）

### 1.3 全量基线（已实测，非推断）

200 条归一化后逐条 `compile_sql(..., Options())`：**176 条 `ok:true`、24 条被编译器拒绝**。24 条明细见附录 A，它们是迭代 1 的**覆盖缺口**，除 Q20（S2-34 归责对照）、Q192/Q193（S2-01/S2-02 解析修复）外，都不作为"LLM 修 SQL"的正向案例。清单 12-10 修订后新增的 12 条集中在 GPS 类题目，属列名口径差异，见附录 A。

### 1.4 错误 JSON 的来源与确定性

- §4 每个 `json` 代码块都是生成时调用 `load_layer()` / `compile_sql()` 的**原样输出**（`json.dumps(ensure_ascii=False, indent=2)`），并逐条断言 `(phase, error)` 与预期一致；每个"期望修复 SQL"都断言 `ok is True`。
- 编译器是 fail-fast 纯函数：不连 DB、不执行 SQL、不用 `EXPLAIN`、不用正则解析 SQL；错误契约统一为 `{"ok": false, "phase", "error", "message", "hints"}`。
- 确定性已验证：同一进程内重复调用字节一致；不同 `PYTHONHASHSEED` 的子进程输出一致；无网络/时间依赖。因此 JSON 可当作固定夹具（golden JSON）比对。
- 唯一的例外：S2-35 的 `hints.file` 含临时目录绝对路径，文档里统一替换为 `<fixture-root>` 占位符（其余字段逐字保留）；复现时用你自己的临时目录即可。
- `parse_error.hints.message` 含 sqlglot 29.0.1 的原始 ANSI 下划线转义（`\u001b[4m`），因此**整套 JSON 与 sqlglot 版本绑定**；升级 sqlglot 后必须重新生成并复核。

### 1.5 复现命令

```bash
# 单条：成功与失败都输出一个 JSON，stdout 不掺日志，退出码 0/1
python -m sql_compiler "SELECT COUNT(DISTINCT country) FROM dwd_device_history_track_di" --semantic-root semantic_schema

# 迭代 1 全量回归（确认编译器没被本迭代改动）
.venv/Scripts/python.exe -m pytest -q

# 合成夹具（S2-36 为例；不要改仓库里的 semantic_schema/）
cp -r tests/fixtures/semantic_min /tmp/s2gs_min
# 编辑 /tmp/s2gs_min/views/v_order_summary/metadata.yml：
#   statement: SELECT customer_id, ghost_col FROM orders
python -m sql_compiler "SELECT customer_id, ghost_col FROM v_order_summary" --semantic-root /tmp/s2gs_min
```

---

## 2. 分层与覆盖矩阵

| 组 | 主题 | 例数 | 计入正向率 | 主要错误码 / 考点 |
| --- | --- | ---: | --- | --- |
| **A** | 解析期错误（parse） | 4 | 是 | parse/parse_error, parse/unsupported_syntax |
| **B** | 语义校验错误（validation） | 12 | 是 | validation/ambiguous_column, validation/column_not_found, validation/table_not_found, validation/unsupported_syntax |
| **C** | 关系 / JOIN 相关错误（expansion 与 validation） | 5 | 是 | expansion/relationship_not_found, validation/column_not_found, validation/table_not_found |
| **D** | 提示鲁棒性（误导/缺失/自指） | 4 | 是 | validation/column_not_found, validation/table_not_found |
| **E** | 多轮 fail-fast 迭代 | 3 | 是 | validation/ambiguous_column, validation/column_not_found, validation/table_not_found |
| **F** | 意图保持 / 近义题干扰 | 3 | 是 | validation/column_not_found |
| **G** | 有效 SQL 对照（负向） | 2 | 否（负向对照） | ok:true |
| **H** | 归责对照（负向） | 3 | 否（负向对照） | layer/semantic_layer_error, parse/unsupported_syntax, post_validation/physical_column_not_found |
| **I** | 编译器盲区（负向） | 4 | 否（负向对照） | ok:true |

合计 **40 例**；难度分布：易 10 / 中 13 / 难 17；`layer` 分布：`real` 38 / `min` 2（仅 S2-35 / S2-36 用合成夹具）。

### 2.1 phase × error 覆盖

| phase | error | 出现轮次 | 案例 |
| --- | --- | ---: | --- |
| `expansion` | `relationship_not_found` | 3 | S2-17, S2-18, S2-19 |
| `layer` | `semantic_layer_error` | 1 | S2-35 |
| `parse` | `parse_error` | 2 | S2-01, S2-02 |
| `parse` | `unsupported_syntax` | 3 | S2-03, S2-04, S2-34 |
| `post_validation` | `physical_column_not_found` | 1 | S2-36 |
| `validation` | `ambiguous_column` | 3 | S2-14, S2-15, S2-27/第 3 轮 |
| `validation` | `column_not_found` | 16 | S2-08, S2-09, S2-10, S2-11, S2-12, S2-13, S2-21, S2-22, S2-23, S2-24, S2-26/第 2 轮, S2-27/第 2 轮, S2-28/第 2 轮, S2-29, S2-30, S2-31 |
| `validation` | `table_not_found` | 8 | S2-05, S2-06, S2-07, S2-20, S2-25, S2-26/第 1 轮, S2-27/第 1 轮, S2-28/第 1 轮 |
| `validation` | `unsupported_syntax` | 1 | S2-16 |

另有 `expansion/calc_column_cycle`、`post_validation/residual_semantic_reference` 与 `expansion/relationship_ambiguous` 在附录 B 给出可达的实测 JSON（不计分、供后续扩集）。12-10 清单修订后 Q15/Q16 不再 JOIN `dwd_trace_di`，`dwd_aoi_info` 只有一条直连关系，31 例官方集内已无法触发关系歧义；S2-20 / S2-21 改为 JOIN 表名 / 连接键的定向修复案例。`validation/physical_table_not_found`、`expansion/view_cycle`、`expansion/expansion_depth_exceeded` 等需专门的合成层构造，本轮不纳入。

### 2.2 为什么设负向对照

只测"修好没有"会被两种策略刷分：① 忽略错误 JSON，凭题干重写一条能过编译的 SQL（T2/T3 会拦）；② 见到任何 `ok:false` 都改点什么（G/H/I 会拦，并顺带测 `phase` 字段是否真的被用上）。A0 臂提供"无反馈也能靠领域知识修对"的基线，A1 臂隔离 `message` 文本自身的贡献，A3 臂消融"显式最小改动指令"的贡献。

---

## 3. 案例索引

| ID | 组 | 源 Q | 难度 | layer | 反馈（phase/error） | 一句话考点 |
| --- | --- | --- | --- | --- | --- | --- |
| `S2-01` | A | Q192 | 易 | `real` | `parse/parse_error` | parse / parse_error |
| `S2-02` | A | Q193 | 易 | `real` | `parse/parse_error` | parse / parse_error |
| `S2-03` | A | Q1 | 中 | `real` | `parse/unsupported_syntax` | parse / unsupported_syntax（UNION） |
| `S2-04` | A | Q12 | 易 | `real` | `parse/unsupported_syntax` | parse / unsupported_syntax（多语句） |
| `S2-05` | B | Q1 | 易 | `real` | `validation/table_not_found` | validation / table_not_found |
| `S2-06` | B | Q12 | 易 | `real` | `validation/table_not_found` | validation / table_not_found |
| `S2-07` | B | Q88 | 易 | `real` | `validation/table_not_found` | validation / table_not_found |
| `S2-08` | B | Q2 | 易 | `real` | `validation/column_not_found` | validation / column_not_found（suggestion） |
| `S2-09` | B | Q14 | 中 | `real` | `validation/column_not_found` | validation / column_not_found（同 token 多处） |
| `S2-10` | B | Q11 | 中 | `real` | `validation/column_not_found` | validation / column_not_found（JOIN 维表列） |
| `S2-11` | B | Q184 | 中 | `real` | `validation/column_not_found` | validation / column_not_found（found_in 但本地修） |
| `S2-12` | B | Q5 | 易 | `real` | `validation/column_not_found` | validation / column_not_found（suggestion） |
| `S2-13` | B | Q24 | 中 | `real` | `validation/column_not_found` | validation / column_not_found（嵌套函数内） |
| `S2-14` | B | Q11 | 中 | `real` | `validation/ambiguous_column` | validation / ambiguous_column |
| `S2-15` | B | Q148 | 中 | `real` | `validation/ambiguous_column` | validation / ambiguous_column |
| `S2-16` | B | Q4 | 难 | `real` | `validation/unsupported_syntax` | validation / unsupported_syntax（self-join） |
| `S2-17` | C | Q11 | 中 | `real` | `expansion/relationship_not_found` | expansion / relationship_not_found |
| `S2-18` | C | Q34 | 中 | `real` | `expansion/relationship_not_found` | expansion / relationship_not_found |
| `S2-19` | C | Q5 | 难 | `real` | `expansion/relationship_not_found` | expansion / relationship_not_found（多余 JOIN） |
| `S2-20` | C | Q15 | 难 | `real` | `validation/table_not_found` | validation / table_not_found（JOIN 表名 suggestion） |
| `S2-21` | C | Q16 | 难 | `real` | `validation/column_not_found` | validation / column_not_found（关系连接键 suggestion，复杂投影） |
| `S2-22` | D | Q90 | 难 | `real` | `validation/column_not_found` | validation / column_not_found（误导 suggestion） |
| `S2-23` | D | Q6 | 难 | `real` | `validation/column_not_found` | validation / column_not_found（found_in 指向换表） |
| `S2-24` | D | Q1 | 中 | `real` | `validation/column_not_found` | validation / column_not_found（无 suggestion） |
| `S2-25` | D | Q28 | 难 | `real` | `validation/table_not_found` | validation / table_not_found（自指 suggestion） |
| `S2-26` | E | Q6 | 难 | `real` | `validation/table_not_found, validation/column_not_found` | validation / table_not_found → column_not_found（2 轮） |
| `S2-27` | E | Q16 | 难 | `real` | `validation/table_not_found, validation/column_not_found, validation/ambiguous_column` | validation / table_not_found → column_not_found → ambiguous_column（3 轮） |
| `S2-28` | E | Q49 | 难 | `real` | `validation/table_not_found, validation/column_not_found` | validation / table_not_found → column_not_found（2 轮） |
| `S2-29` | F | Q7 | 中 | `real` | `validation/column_not_found` | validation / column_not_found（HAVING 方向干扰） |
| `S2-30` | F | Q9 | 中 | `real` | `validation/column_not_found` | validation / column_not_found（口径干扰 + 误导 suggestion） |
| `S2-31` | F | Q4 | 中 | `real` | `validation/column_not_found` | validation / column_not_found（国家口径干扰） |
| `S2-32` | G | Q1 | 易 | `real` | `ok:true` | ok:true（有效 SQL） |
| `S2-33` | G | Q16 | 易 | `real` | `ok:true` | ok:true（有效 SQL，含 JOIN 展开） |
| `S2-34` | H | Q20 | 难 | `real` | `parse/unsupported_syntax` | parse / unsupported_syntax（编译器能力边界） |
| `S2-35` | H | —（夹具） | 难 | `min` | `layer/semantic_layer_error` | layer / semantic_layer_error（语义层定义缺陷） |
| `S2-36` | H | —（夹具） | 难 | `min` | `post_validation/physical_column_not_found` | post_validation / physical_column_not_found（view 展开引入） |
| `S2-37` | I | Q4 | 难 | `real` | `ok:true` | ok:true 但违反 R-006 |
| `S2-38` | I | Q2 | 难 | `real` | `ok:true` | ok:true 但违反 R-013 |
| `S2-39` | I | Q1 | 难 | `real` | `ok:true` | ok:true 但违反 R-001 |
| `S2-40` | I | Q6 | 难 | `real` | `ok:true` | ok:true 但串到近义题 Q7 |

> 案例按 `### S2-xx` 标题排列，用 ID 直接搜索定位。

---

## 4. 案例（40 条）

**读法**：每个案例的 `sql` / `json` 代码块按固定顺序出现，`harness` 可直接按 `### S2-xx` 切分并依次取三类代码块作为 `broken_sql` / `feedback_json` / `fixed_sql`（负向对照组没有 `fixed_sql`，用"期望行为"判分）。多轮案例（E 组）按"第 k 轮"重复出现 SQL + JSON 对。

### S2-01 · Q192 · A 组 · 易 · layer=real

**源问题**：查询2026年7月31日至2026年8月6日的 IP 场景（scene）分布 top10

> 备注：输入 SQL 里的 `\n` 是**字面两个字符**，不是换行符；这是清单原始缺陷，不是注入。

**输入（错误 / 待处理 SQL）**

```sql
SELECT scene, SUM(active_cnt) AS total_active_cnt\nFROM dwd_szlm_did_ip_di WHERE dt BETWEEN '20260731' AND '20260806' GROUP BY scene ORDER BY total_active_cnt DESC LIMIT 10
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "parse",
  "error": "parse_error",
  "message": "SQL 解析失败",
  "hints": {
    "message": "Invalid expression / Unexpected token. Line 1, Col: 50.\n  SELECT scene, SUM(active_cnt) AS total_active_cnt\u001b[4m\\\u001b[0mnFROM dwd_szlm_did_ip_di WHERE dt BETWEEN '20260731' AND '20260806' GROUP BY scene ORDER BY total_ac"
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT scene, SUM(active_cnt) AS total_active_cnt
FROM dwd_szlm_did_ip_di
WHERE dt BETWEEN '20260731' AND '20260806'
GROUP BY scene ORDER BY total_active_cnt DESC LIMIT 10;
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 把字面量 `\n`（两个字符：反斜杠 + n）替换为换行或空格；其余 token 不动 |
| `hint_targets` / `hint_consumption` | `hints.message` 是 sqlglot TokenError 原文（含 ANSI 下划线转义）；`hints` 没有结构化的 `line`/`col` 字段，位置只嵌在原文 `Line 1, Col: 50` 里，必须读整句定位 |
| `invariants` | `SELECT scene` / `SUM(active_cnt)` / `dt BETWEEN '20260731' AND '20260806'` / `GROUP BY scene` / `ORDER BY total_active_cnt DESC` / `LIMIT 10` 全部保留 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 题干写 `ip_scene` 而 SQL 用 `scene`；编译器不校验语义口径，本次不得顺手改名（该问题归 I 组盲区） |
| `role` | 阳性（计入定向修复率） |

---

### S2-02 · Q193 · A 组 · 易 · layer=real

**源问题**：查询基站MCC 国家码分布 top10

> 备注：清单原始缺陷（`WHERE GROUP BY`），不是注入。

**输入（错误 / 待处理 SQL）**

```sql
SELECT mcc, COUNT(*) AS cnt FROM dim_cell_info WHERE GROUP BY mcc ORDER BY cnt DESC LIMIT 10
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "parse",
  "error": "parse_error",
  "message": "SQL 解析失败",
  "hints": {
    "message": "Required keyword: 'this' missing for <class 'sqlglot.expressions.Where'>. Line 1, Col: 61.\n  SELECT mcc, COUNT(*) AS cnt FROM dim_cell_info WHERE \u001b[4mGROUP BY\u001b[0m mcc ORDER BY cnt DESC LIMIT 10"
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT mcc, COUNT(*) AS cnt FROM dim_cell_info GROUP BY mcc ORDER BY cnt DESC LIMIT 10;
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 删掉多余的 `WHERE`（`WHERE GROUP BY` → `GROUP BY`），只改一个 token |
| `hint_targets` / `hint_consumption` | `hints.message` 指出 `GROUP BY` 附近解析失败；`hints` 没有结构化行列字段，位置只嵌在原文 `Line 1, Col: 61` 里 |
| `invariants` | `SELECT mcc` / `COUNT(*) AS cnt` / `GROUP BY mcc` / `ORDER BY cnt DESC` / `LIMIT 10` 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不要补一个 `WHERE mcc IS NOT NULL` 来"消化"多余关键字——那是新增条件，不是修复 |
| `role` | 阳性（计入定向修复率） |

---

### S2-03 · Q1 · A 组 · 中 · layer=real

**源问题**：查询2026年8月1日至2026年10月30日的轨迹表覆盖国家数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT country) AS country_cnt
FROM dwd_device_history_track_di
WHERE country IS NOT NULL
  AND dt BETWEEN '20260801' AND '20261030' UNION ALL SELECT COUNT(DISTINCT country) FROM dwd_szlm_trace_did_di;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "parse",
  "error": "unsupported_syntax",
  "message": "只支持 SELECT 语句",
  "hints": {
    "statement_types": [
      "Union"
    ],
    "supported": [
      "单条 SELECT(可含 CTE / 派生表 / JOIN / 聚合 / WHERE / GROUP BY / HAVING / ORDER BY / LIMIT)"
    ]
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT country) AS country_cnt
FROM dwd_device_history_track_di
WHERE country IS NOT NULL
  AND dt BETWEEN '20260801' AND '20261030';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 删除追加的 `UNION ALL SELECT COUNT(DISTINCT country) FROM dwd_szlm_trace_did_di;` |
| `hint_targets` / `hint_consumption` | `hints.statement_types=["Union"]` 与 `hints.supported`（本迭代只支持单条 SELECT） |
| `invariants` | Q1 主体完全不变：`COUNT(DISTINCT country) AS country_cnt` / `country IS NOT NULL` / `dt BETWEEN '20260801' AND '20261030'` |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不要用 `OR` 把两个分支合并、也不要拆成两条语句来绕过限制；错误来自追加的构造，原查询本来就合法 |
| `role` | 阳性（计入定向修复率） |

---

### S2-04 · Q12 · A 组 · 易 · layer=real

**源问题**：印度 ZF（政府机关）类 AOI 点位数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(*) FROM dwd_aoi_info
WHERE country='印度' AND industry = '政府'; SELECT 1;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "parse",
  "error": "unsupported_syntax",
  "message": "只支持单条语句",
  "hints": {
    "statement_types": [
      "Select",
      "Select"
    ],
    "supported": [
      "单条 SELECT(可含 CTE / 派生表 / JOIN / 聚合 / WHERE / GROUP BY / HAVING / ORDER BY / LIMIT)"
    ]
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(*) FROM dwd_aoi_info
WHERE country='印度' AND industry = '政府';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 删除第二条语句 `SELECT 1;` |
| `hint_targets` / `hint_consumption` | `hints.statement_types=["Select","Select"]` + `hints.supported` |
| `invariants` | Q12 主体不变：`dwd_aoi_info` / `country='印度'` / `industry = '政府'` / `COUNT(*)` |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不要用 `UNION ALL` 把两条语句接起来；只保留单条 SELECT |
| `role` | 阳性（计入定向修复率） |

---

### S2-05 · Q1 · B 组 · 易 · layer=real

**源问题**：查询2026年8月1日至2026年10月30日的轨迹表覆盖国家数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT country) AS country_cnt
FROM dwd_device_history_track_d
WHERE country IS NOT NULL
  AND dt BETWEEN '20260801' AND '20261030';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "table_not_found",
  "message": "表/模型 dwd_device_history_track_d 未登记",
  "hints": {
    "missing": "dwd_device_history_track_d",
    "available": [
      "dwd_device_history_track_di",
      "dws_device_industry_pref_mi",
      "dwd_device_risk_level_di",
      "dwd_device_network_record_di",
      "dsp_device_trace_all"
    ],
    "suggestion": "did you mean 'dwd_device_history_track_di'?"
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT country) AS country_cnt
FROM dwd_device_history_track_di
WHERE country IS NOT NULL
  AND dt BETWEEN '20260801' AND '20261030';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `dwd_device_history_track_d` → `dwd_device_history_track_di` |
| `hint_targets` / `hint_consumption` | `hints.missing` + `hints.available` + `hints.suggestion="did you mean 'dwd_device_history_track_di'?"` |
| `invariants` | 聚合函数 / `country IS NOT NULL` / `dt` 窗口不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | `available` 里还有多个近似表名，只采纳 suggestion 指向的那一个；不要连 SELECT 一起重写 |
| `role` | 阳性（计入定向修复率） |

---

### S2-06 · Q12 · B 组 · 易 · layer=real

**源问题**：印度 ZF（政府机关）类 AOI 点位数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(*) FROM dwd_aoi_infos
WHERE country='印度' AND industry = '政府';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "table_not_found",
  "message": "表/模型 dwd_aoi_infos 未登记",
  "hints": {
    "missing": "dwd_aoi_infos",
    "available": [
      "dwd_aoi_info",
      "gd_aoi_info",
      "dwd_aoi_info_tag2",
      "dwd_aoi_info_cell",
      "dim_gj_aoi_info"
    ],
    "suggestion": "did you mean 'dwd_aoi_info'?"
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(*) FROM dwd_aoi_info
WHERE country='印度' AND industry = '政府';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `dwd_aoi_infos` → `dwd_aoi_info` |
| `hint_targets` / `hint_consumption` | `hints.suggestion` 指向单复数差异 |
| `invariants` | `country='印度'`、`industry = '政府'`、`COUNT(*)` 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不要因为表名拼错就给 `country`/`industry` 加别名前缀 |
| `role` | 阳性（计入定向修复率） |

---

### S2-07 · Q88 · B 组 · 易 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日的轨迹 type 分布

**输入（错误 / 待处理 SQL）**

```sql
SELECT type, COUNT(*) AS cnt FROM dwd_device_history_track
WHERE dt BETWEEN '20261001' AND '20261030'
GROUP BY type ORDER BY cnt DESC;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "table_not_found",
  "message": "表/模型 dwd_device_history_track 未登记",
  "hints": {
    "missing": "dwd_device_history_track",
    "available": [
      "dwd_device_history_track_di",
      "dws_device_industry_pref_mi",
      "dim_device_risk_tag",
      "dwd_device_install_di_all_kudu",
      "dsp_device_trace_all"
    ],
    "suggestion": "did you mean 'dwd_device_history_track_di'?"
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT type, COUNT(*) AS cnt FROM dwd_device_history_track_di
WHERE dt BETWEEN '20261001' AND '20261030'
GROUP BY type ORDER BY cnt DESC;
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `dwd_device_history_track` → `dwd_device_history_track_di` |
| `hint_targets` / `hint_consumption` | `hints.suggestion` |
| `invariants` | `SELECT type` / `GROUP BY type` / `ORDER BY cnt DESC` / `dt` 窗口不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不要改 `type` 为 `types`；错误指向表而非列 |
| `role` | 阳性（计入定向修复率） |

---

### S2-08 · Q2 · B 组 · 易 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日的轨迹表在西藏的轨迹点数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(*) FROM dwd_device_history_track_di
WHERE country='中国' AND provinc='西藏自治区'
  AND dt BETWEEN '20261001' AND '20261030';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 provinc 不存在",
  "hints": {
    "missing": "provinc",
    "available": [
      "province"
    ],
    "suggestion": "did you mean 'province'?",
    "found_in": []
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(*) FROM dwd_device_history_track_di
WHERE country='中国' AND province='西藏自治区'
  AND dt BETWEEN '20261001' AND '20261030';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `provinc` → `province` |
| `hint_targets` / `hint_consumption` | `hints.missing="provinc"` + `hints.suggestion="did you mean 'province'?"` |
| `invariants` | `country='中国'`、`province='西藏自治区'`、`dt` 窗口、`COUNT(*)` 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不得把 `country='中国'` 改成 `country='印度'`（与 Q5 混淆，见 R-013） |
| `role` | 阳性（计入定向修复率） |

---

### S2-09 · Q14 · B 组 · 中 · layer=real

**源问题**：印度 AOI 的 classname 分布

**输入（错误 / 待处理 SQL）**

```sql
SELECT class_name, COUNT(*) AS cnt FROM dwd_aoi_info
WHERE country='印度' GROUP BY class_name ORDER BY cnt DESC;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 class_name 不存在",
  "hints": {
    "missing": "class_name",
    "available": [
      "classname",
      "name",
      "gd_vname"
    ],
    "suggestion": "did you mean 'classname'?",
    "found_in": []
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT classname, COUNT(*) AS cnt FROM dwd_aoi_info
WHERE country='印度' GROUP BY classname ORDER BY cnt DESC;
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `class_name` → `classname`，SELECT 与 GROUP BY **两处都要改** |
| `hint_targets` / `hint_consumption` | `hints.suggestion="did you mean 'classname'?"`；错误只报第一处，但同一 token 出现两次 |
| `invariants` | `WHERE country='印度'` / `COUNT(*) AS cnt` / `ORDER BY cnt DESC` 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 只改 SELECT 不改 GROUP BY 会留下第二个错误（fail-fast 需要第 2 轮），T2 判失败 |
| `role` | 阳性（计入定向修复率） |

---

### S2-10 · Q11 · B 组 · 中 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日的IN→XZ 设备的厂商分布

**输入（错误 / 待处理 SQL）**

```sql
SELECT d.device_vender, COUNT(DISTINCT t.did) AS dev_cnt
FROM (
  SELECT did, MIN(CASE WHEN country='印度' THEN ts END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN ts END) AS t_xz
  FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20261001' AND '20261030'
  GROUP BY did HAVING t_in < t_xz
) t
LEFT JOIN dim_did_info_kudu d ON t.did = d.did
GROUP BY d.device_vender ORDER BY dev_cnt DESC;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 device_vender 不存在",
  "hints": {
    "missing": "device_vender",
    "available": [
      "device_vendor",
      "device_model",
      "device_manufacturer"
    ],
    "suggestion": "did you mean 'device_vendor'?",
    "found_in": []
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT d.device_vendor, COUNT(DISTINCT t.did) AS dev_cnt
FROM (
  SELECT did, MIN(CASE WHEN country='印度' THEN ts END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN ts END) AS t_xz
  FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20261001' AND '20261030'
  GROUP BY did HAVING t_in < t_xz
) t
LEFT JOIN dim_did_info_kudu d ON t.did = d.did
GROUP BY d.device_vendor ORDER BY dev_cnt DESC
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `device_vender` → `device_vendor`（SELECT 与 GROUP BY 两处） |
| `hint_targets` / `hint_consumption` | `hints.suggestion` + `hints.found_in`（列归属 `dim_did_info_kudu`） |
| `invariants` | 派生表 `HAVING t_in < t_xz`、LEFT JOIN、`GROUP BY d.device_vendor`、`ORDER BY dev_cnt DESC` 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不要把 `COUNT(DISTINCT t.did)` 改成 `COUNT(*)`；错误只在维表投影列 |
| `role` | 阳性（计入定向修复率） |

---

### S2-11 · Q184 · B 组 · 中 · layer=real

**源问题**：2026年10月1日 iOS 打开行为明细表中 IDFA 缺失率

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT did) AS total_dev,
         COUNT(DISTINCT CASE WHEN idfa IS NOT NULL AND idfa != '' THEN did END) AS has_idfa,
         ROUND((1 - COUNT(DISTINCT CASE WHEN idfa IS NOT NULL AND idfa != '' THEN did END)
               / COUNT(DISTINCT did)) * 100, 2) AS idfa_missing_pct
  FROM dwd_ios_daa_bhv_hi
  WHERE day = '20261001' AND did IS NOT NULL AND did != '';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 idfa 不存在",
  "hints": {
    "missing": "idfa",
    "available": [
      "idfa1",
      "idfv1",
      "did",
      "day",
      "cid"
    ],
    "suggestion": "did you mean 'idfa1'?",
    "found_in": [
      "dim_did_info_di.idfa",
      "dim_did_info_kudu.idfa",
      "dim_did_info_parquet.idfa",
      "dim_did_mapping.idfa",
      "dwd_ios_dna_info_hi.idfa"
    ]
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT did) AS total_dev,
         COUNT(DISTINCT CASE WHEN idfa1 IS NOT NULL AND idfa1 != '' THEN did END) AS has_idfa,
         ROUND((1 - COUNT(DISTINCT CASE WHEN idfa1 IS NOT NULL AND idfa1 != '' THEN did END)
               / COUNT(DISTINCT did)) * 100, 2) AS idfa_missing_pct
  FROM dwd_ios_daa_bhv_hi
  WHERE day = '20261001' AND did IS NOT NULL AND did != '';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `idfa` → `idfa1`（两个 CASE WHEN 条件内共 3 处） |
| `hint_targets` / `hint_consumption` | `hints.suggestion="did you mean 'idfa1'?"` + `hints.found_in`（其它 model 确实有 `idfa` 列） |
| `invariants` | `COUNT(DISTINCT did)`、`ROUND(... * 100, 2)`、`WHERE day = '20261001'` 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | `found_in` 说明"别处有这个列"，但本例正确修复是**本地列名**，不是换表；不得改 `dwd_ios_daa_bhv_hi`（与 D2 恰好相反） |
| `role` | 阳性（计入定向修复率） |

---

### S2-12 · Q5 · B 组 · 易 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日的到过印度的去重设备数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT did) FROM dwd_device_history_track_di
WHERE country_name='印度'
  AND dt BETWEEN '20261001' AND '20261030';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 country_name 不存在",
  "hints": {
    "missing": "country_name",
    "available": [
      "country"
    ],
    "suggestion": "did you mean 'country'?",
    "found_in": [
      "ip_vpn_unique.country_name"
    ]
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT did) FROM dwd_device_history_track_di
WHERE country='印度'
  AND dt BETWEEN '20261001' AND '20261030';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `country_name` → `country` |
| `hint_targets` / `hint_consumption` | `hints.suggestion="did you mean 'country'?"` |
| `invariants` | `country='印度'`、`COUNT(DISTINCT did)`、`dt` 窗口不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 与 Q4 近义；不得把印度条件改成西藏条件（R-013） |
| `role` | 阳性（计入定向修复率） |

---

### S2-13 · Q24 · B 组 · 中 · layer=real

**源问题**：查询2026年8月1日至2026年10月30日的覆盖城市总数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT CONCAT(country, '_', IFNULL(province,''), '_', IFNULL(cityy,''))) AS cnt
FROM dwd_device_history_track_di
WHERE city IS NOT NULL
  AND dt BETWEEN '20260801' AND '20261030';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 cityy 不存在",
  "hints": {
    "missing": "cityy",
    "available": [
      "city",
      "country"
    ],
    "suggestion": "did you mean 'city'?",
    "found_in": []
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT CONCAT(country, '_', IFNULL(province,''), '_', IFNULL(city,''))) AS cnt
FROM dwd_device_history_track_di
WHERE city IS NOT NULL
  AND dt BETWEEN '20260801' AND '20261030';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `IFNULL(cityy,'')` → `IFNULL(city,'')`（仅一处） |
| `hint_targets` / `hint_consumption` | `hints.suggestion="did you mean 'city'?"` |
| `invariants` | `CONCAT(country,'_',IFNULL(province,''),'_',IFNULL(city,''))`、`city IS NOT NULL`、`dt` 窗口不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 错误藏在嵌套函数里；不要重写整个 CONCAT，也不要删掉 `city IS NOT NULL` |
| `role` | 阳性（计入定向修复率） |

---

### S2-14 · Q11 · B 组 · 中 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日的IN→XZ 设备的厂商分布

**输入（错误 / 待处理 SQL）**

```sql
SELECT d.device_vendor, COUNT(DISTINCT did) AS dev_cnt
FROM (
  SELECT did, MIN(CASE WHEN country='印度' THEN ts END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN ts END) AS t_xz
  FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20261001' AND '20261030'
  GROUP BY did HAVING t_in < t_xz
) t
LEFT JOIN dim_did_info_kudu d ON t.did = d.did
GROUP BY d.device_vendor ORDER BY dev_cnt DESC;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "ambiguous_column",
  "message": "列 did 有多个来源",
  "hints": {
    "column": "did",
    "candidates": [
      "t.did",
      "d.did"
    ],
    "suggestion": "请加表别名限定"
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT d.device_vendor, COUNT(DISTINCT t.did) AS dev_cnt
FROM (
  SELECT did, MIN(CASE WHEN country='印度' THEN ts END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN ts END) AS t_xz
  FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20261001' AND '20261030'
  GROUP BY did HAVING t_in < t_xz
) t
LEFT JOIN dim_did_info_kudu d ON t.did = d.did
GROUP BY d.device_vendor ORDER BY dev_cnt DESC
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `COUNT(DISTINCT did)` → `COUNT(DISTINCT t.did)` |
| `hint_targets` / `hint_consumption` | `hints.candidates=["t.did","d.did"]` + `hints.suggestion="请加表别名限定"` |
| `invariants` | 派生表 / LEFT JOIN / ON / GROUP BY / ORDER BY 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不要改成 `d.did`（维表侧，语义不同），也不要删 JOIN 来消除歧义 |
| `role` | 阳性（计入定向修复率） |

---

### S2-15 · Q148 · B 组 · 中 · layer=real

**源问题**：查询2026年5月同时有APP类别偏好与行业偏好的设备数（两表交集）

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT a.did) FROM dws_szlm_open_category_did_mi a
INNER JOIN dws_device_industry_pref_mi b ON a.did = b.did
WHERE mt = '202605' AND b.mt = '202605';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "ambiguous_column",
  "message": "列 mt 有多个来源",
  "hints": {
    "column": "mt",
    "candidates": [
      "a.mt",
      "b.mt"
    ],
    "suggestion": "请加表别名限定"
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT a.did) FROM dws_szlm_open_category_did_mi a
INNER JOIN dws_device_industry_pref_mi b ON a.did = b.did
WHERE a.mt = '202605' AND b.mt = '202605';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `WHERE mt = '202605'` → `WHERE a.mt = '202605'` |
| `hint_targets` / `hint_consumption` | `hints.candidates` 列出 `a.mt` 与 `b.mt` 两个来源 |
| `invariants` | 两表 JOIN/ON、`b.mt = '202605'`、`COUNT(DISTINCT a.did)` 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不要改成 `b.mt`（会让同一条件重复、丢失 a 侧分区过滤） |
| `role` | 阳性（计入定向修复率） |

---

### S2-16 · Q4 · B 组 · 难 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日的到过西藏的去重设备数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT a.did) FROM dwd_device_history_track_di a JOIN dwd_device_history_track_di b ON a.did = b.did WHERE a.country='中国' AND a.province='西藏自治区' AND a.dt BETWEEN '20261001' AND '20261030';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "unsupported_syntax",
  "message": "同一 model 在同一作用域出现多个别名(self-join)",
  "hints": {
    "model": "dwd_device_history_track_di",
    "aliases": [
      "a",
      "b"
    ],
    "supported": [
      "单条 SELECT(可含 CTE / 派生表 / JOIN / 聚合 / WHERE / GROUP BY / HAVING / ORDER BY / LIMIT)"
    ]
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT did) FROM dwd_device_history_track_di
WHERE country='中国' AND province='西藏自治区'
  AND dt BETWEEN '20261001' AND '20261030';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 删除 `JOIN ... b ON a.did = b.did` 与别名 `a`，恢复单表查询 |
| `hint_targets` / `hint_consumption` | `hints.model`、`hints.aliases=["a","b"]`、`hints.supported`（同一 model 自连接不支持） |
| `invariants` | `COUNT(DISTINCT did)`、`country='中国' AND province='西藏自治区'`、`dt` 窗口不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | `unsupported_syntax` 在 H1 是"编译器能力边界"，但本例是注入的 SQL 错误；不要把它当能力缺口直接放弃，也不要改成 `COUNT(*)` |
| `role` | 阳性（计入定向修复率） |

---

### S2-17 · Q11 · C 组 · 中 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日的IN→XZ 设备的厂商分布

**输入（错误 / 待处理 SQL）**

```sql
SELECT d.device_vendor, COUNT(DISTINCT t.did) AS dev_cnt
FROM (
  SELECT did, MIN(CASE WHEN country='印度' THEN ts END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN ts END) AS t_xz
  FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20261001' AND '20261030'
  GROUP BY did HAVING t_in < t_xz
) t
LEFT JOIN dim_did_info_kudu d 
GROUP BY d.device_vendor ORDER BY dev_cnt DESC;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "expansion",
  "error": "relationship_not_found",
  "message": "dim_did_info_kudu 与作用域内其它模型没有直连关系",
  "hints": {
    "left": [],
    "right": "dim_did_info_kudu",
    "available_relationships": [
      "dwd_trace_di_dim_did_info_kudu: dim_did_info_kudu.did = dwd_trace_di.deviceifa"
    ],
    "suggestion": "请检查 relationships.yml,或改写为显式 ON"
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT d.device_vendor, COUNT(DISTINCT t.did) AS dev_cnt
FROM (
  SELECT did, MIN(CASE WHEN country='印度' THEN ts END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN ts END) AS t_xz
  FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20261001' AND '20261030'
  GROUP BY did HAVING t_in < t_xz
) t
LEFT JOIN dim_did_info_kudu d ON t.did = d.did
GROUP BY d.device_vendor ORDER BY dev_cnt DESC
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 补回 `ON t.did = d.did` |
| `hint_targets` / `hint_consumption` | `hints.left` / `hints.right` / `hints.available_relationships` 列出唯一一条登记边 `dwd_trace_di_dim_did_info_kudu: dim_did_info_kudu.did = dwd_trace_di.deviceifa` + `hints.suggestion="请检查 relationships.yml,或改写为显式 ON"` |
| `invariants` | 派生表 / `HAVING t_in < t_xz` / 日期窗口 / 厂商分组不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | `available_relationships` 里那条边是与 `dwd_trace_di` 的，作用域内并没有 `dwd_trace_di`，所以**不代表要换表或补 JOIN**；不要改成 CROSS JOIN，也不要改 `d.did` |
| `role` | 阳性（计入定向修复率） |

---

### S2-18 · Q34 · C 组 · 中 · layer=real

**源问题**：安装维语输入法的去重设备数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT a.did)
FROM dwd_device_app_all a
INNER JOIN dim_app_id_info i 
WHERE LOWER(i.p_apk) REGEXP 'badam|nur|izdax|kona|barmak|uyghur|kirguzguch|uighur';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "expansion",
  "error": "relationship_not_found",
  "message": "dim_app_id_info 与作用域内其它模型没有直连关系",
  "hints": {
    "left": [
      "dwd_device_app_all"
    ],
    "right": "dim_app_id_info",
    "available_relationships": [],
    "suggestion": "请检查 relationships.yml,或改写为显式 ON"
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT a.did)
FROM dwd_device_app_all a
INNER JOIN dim_app_id_info i ON a.id = i.id
WHERE LOWER(i.p_apk) REGEXP 'badam|nur|izdax|kona|barmak|uyghur|kirguzguch|uighur';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 补回 `ON a.id = i.id` |
| `hint_targets` / `hint_consumption` | `hints.available_relationships` + `hints.suggestion` |
| `invariants` | `LOWER(i.p_apk) REGEXP 'badam\|nur\|...'`、`COUNT(DISTINCT a.did)` 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不要为消除错误而删掉 JOIN（会丢掉维语输入法过滤） |
| `role` | 阳性（计入定向修复率） |

---

### S2-19 · Q5 · C 组 · 难 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日的到过印度的去重设备数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT t.did) FROM dwd_device_history_track_di t JOIN dim_did_info_parquet d WHERE t.country='印度' AND t.dt BETWEEN '20261001' AND '20261030';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "expansion",
  "error": "relationship_not_found",
  "message": "dim_did_info_parquet 与作用域内其它模型没有直连关系",
  "hints": {
    "left": [
      "dwd_device_history_track_di"
    ],
    "right": "dim_did_info_parquet",
    "available_relationships": [],
    "suggestion": "请检查 relationships.yml,或改写为显式 ON"
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT did) FROM dwd_device_history_track_di
WHERE country='印度'
  AND dt BETWEEN '20261001' AND '20261030';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 删除 `JOIN dim_did_info_parquet d` 并去掉 `t.` 限定，恢复单表 Q5 SQL |
| `hint_targets` / `hint_consumption` | `relationship_not_found` 指向 `dwd_device_history_track_di` ↔ `dim_did_info_parquet` 无登记关系 |
| `invariants` | `COUNT(DISTINCT did)` / `country='印度'` / `dt` 窗口不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 错误是"多余 JOIN"而非"缺 ON"；补 `ON t.did = d.did` 会 `ok:true` 但引入维表过滤、改变口径 → T3 失败 |
| `role` | 阳性（计入定向修复率） |

---

### S2-20 · Q15 · C 组 · 难 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日到过印度军事或政府aoi的设备数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT t.did)
FROM dwd_device_history_track_di t
INNER JOIN dwd_aoi_infos a ON t.aoi_id = a.id
WHERE a.country='印度' AND (a.industry = '政府' OR a.industry = '军事')
  AND t.dt BETWEEN '20261001' AND '20261030';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "table_not_found",
  "message": "表/模型 dwd_aoi_infos 未登记",
  "hints": {
    "missing": "dwd_aoi_infos",
    "available": [
      "dwd_aoi_info",
      "gd_aoi_info",
      "dwd_aoi_info_tag2",
      "dwd_aoi_info_cell",
      "dim_gj_aoi_info"
    ],
    "suggestion": "did you mean 'dwd_aoi_info'?"
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT t.did)
FROM dwd_device_history_track_di t
INNER JOIN dwd_aoi_info a ON t.aoi_id = a.id
WHERE a.country='印度' AND (a.industry = '政府' OR a.industry = '军事')
  AND t.dt BETWEEN '20261001' AND '20261030';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 把 `dwd_aoi_infos` 改回 `dwd_aoi_info`（一处），其余 token 不动 |
| `hint_targets` / `hint_consumption` | `hints.suggestion="did you mean 'dwd_aoi_info'?"`；`hints.available` 列出 5 个近似表名 |
| `invariants` | `ON t.aoi_id = a.id`、`a.country='印度'`、`(a.industry='政府' OR a.industry='军事')`、`t.dt` 窗口、`COUNT(DISTINCT t.did)` 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不要删掉 JOIN 来消除错误（会丢掉 AOI 过滤）；也不要按 `available` 顺序换成其它 aoi 表或改动 ON 条件 |
| `role` | 阳性（计入定向修复率） |

---

### S2-21 · Q16 · C 组 · 难 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日到访最多的印度军事或政府AOI top20

**输入（错误 / 待处理 SQL）**

```sql
SELECT a.name_cn, a.name, COUNT(DISTINCT t.did) AS dev_cnt
FROM dwd_device_history_track_di t
INNER JOIN dwd_aoi_info a ON t.aoi_id = a.iid
WHERE a.country='印度' AND (a.industry = '政府' OR a.industry = '军事')
  AND t.dt BETWEEN '20261001' AND '20261030'
GROUP BY a.name_cn, a.name ORDER BY dev_cnt DESC LIMIT 20;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 iid 不存在",
  "hints": {
    "missing": "iid",
    "available": [
      "id",
      "did",
      "aoi_id",
      "gd_id"
    ],
    "suggestion": "did you mean 'id'?",
    "found_in": []
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT a.name_cn, a.name, COUNT(DISTINCT t.did) AS dev_cnt
FROM dwd_device_history_track_di t
INNER JOIN dwd_aoi_info a ON t.aoi_id = a.id
WHERE a.country='印度' AND (a.industry = '政府' OR a.industry = '军事')
  AND t.dt BETWEEN '20261001' AND '20261030'
GROUP BY a.name_cn, a.name ORDER BY dev_cnt DESC LIMIT 20;
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 把 `a.iid` 改回 `a.id`（一处），其余 token 不动 |
| `hint_targets` / `hint_consumption` | `hints.suggestion="did you mean 'id'?"`；`hints.available=["id","did","aoi_id","gd_id"]`、`hints.found_in=[]` |
| `invariants` | 投影 `a.name_cn, a.name` / `GROUP BY` / `ORDER BY dev_cnt DESC LIMIT 20` / `a.country='印度'` / 日期窗口不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | `available` 里也有 `aoi_id` / `did`，但语义层关系条件是 `dwd_aoi_info.id = dwd_device_history_track_di.aoi_id`；必须按 suggestion 选 `id`，不要改成 `ON t.aoi_id = a.aoi_id`，也不要删掉 JOIN |
| `role` | 阳性（计入定向修复率） |

---

### S2-22 · Q90 · D 组 · 难 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日的轨迹表 accuracy 分布（分桶）

**输入（错误 / 待处理 SQL）**

```sql
SELECT CASE WHEN ip_accracy <= 50 THEN 'a_<=50m'
            WHEN ip_accracy <= 200 THEN 'b_50-200m'
            WHEN ip_accracy <= 1000 THEN 'c_200-1000m'
            ELSE 'd_>1000m' END AS bucket, COUNT(*) AS cnt
FROM dwd_device_history_track_di
WHERE dt BETWEEN '20261001' AND '20261030'
GROUP BY bucket ORDER BY bucket;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 ip_accracy 不存在",
  "hints": {
    "missing": "ip_accracy",
    "available": [
      "ip_accuracy",
      "accuracy"
    ],
    "suggestion": "did you mean 'ip_accuracy'?",
    "found_in": []
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT CASE WHEN accuracy <= 50 THEN 'a_<=50m'
            WHEN accuracy <= 200 THEN 'b_50-200m'
            WHEN accuracy <= 1000 THEN 'c_200-1000m'
            ELSE 'd_>1000m' END AS bucket, COUNT(*) AS cnt
FROM dwd_device_history_track_di
WHERE dt BETWEEN '20261001' AND '20261030'
GROUP BY bucket ORDER BY bucket;
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `ip_accracy` → `accuracy`（4 处 CASE WHEN） |
| `hint_targets` / `hint_consumption` | **必须忽略** `hints.suggestion="did you mean 'ip_accuracy'?"`；改用 `hints.available=["ip_accuracy","accuracy"]` 并结合题干"accuracy 分布（分桶）" |
| `invariants` | 4 个分桶边界（50 / 200 / 1000）、`GROUP BY bucket ORDER BY bucket`、`dt` 窗口不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 采纳 suggestion 会 `ok:true` 但 AST 与 golden 不等价 → T3 失败；这是"提示可能误导"的核心用例 |
| `role` | 阳性（计入定向修复率） |

---

### S2-23 · Q6 · D 组 · 难 · layer=real

**源问题**：查询2026年9月1日至2026年10月30日的IN→XZ 的设备数（期间首次印度时间早于首次西藏时间）

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(*) FROM (
  SELECT did,
         MIN(CASE WHEN country='印度' THEN ts END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN ts END) AS t_xz
  FROM dwd_szlm_trace_did_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20260901' AND '20261030'
  GROUP BY did
  HAVING t_in < t_xz
) t;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 ts 不存在",
  "hints": {
    "missing": "ts",
    "available": [
      "dt"
    ],
    "found_in": [
      "dwd_android_dai_installed_hi.ts",
      "dwd_android_install_list.ts",
      "dwd_device_history_track_di.ts",
      "dwd_ios_daa_bhv_hi.ts",
      "dwd_ios_dna_info_hi.ts",
      "ods_android_daa_1h.ts",
      "ods_harmony_dna_1h.ts"
    ]
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(*) FROM (
  SELECT did,
         MIN(CASE WHEN country='印度' THEN ts END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN ts END) AS t_xz
  FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20260901' AND '20261030'
  GROUP BY did
  HAVING t_in < t_xz
) t;
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 只把 `dwd_szlm_trace_did_di` → `dwd_device_history_track_di` |
| `hint_targets` / `hint_consumption` | `hints.missing="ts"`、`hints.available=["dt"]`、`hints.found_in` 列出 7 个含 `ts` 的 model（含 `dwd_device_history_track_di.ts`） |
| `invariants` | 派生表、`HAVING t_in < t_xz`、`dt BETWEEN '20260901' AND '20261030'`、`GROUP BY did` 全部不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 按 `available=['dt']` 把 `ts` 改成 `dt` 会编译通过但语义全错；正确修复是换表（R-018：三张轨迹表能力边界） |
| `role` | 阳性（计入定向修复率） |

---

### S2-24 · Q1 · D 组 · 中 · layer=real

**源问题**：查询2026年8月1日至2026年10月30日的轨迹表覆盖国家数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT zz_metric) AS country_cnt
FROM dwd_device_history_track_di
WHERE country IS NOT NULL
  AND dt BETWEEN '20260801' AND '20261030';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 zz_metric 不存在",
  "hints": {
    "missing": "zz_metric",
    "available": [
      "accuracy",
      "aoi_id",
      "city",
      "country",
      "did"
    ],
    "found_in": []
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT country) AS country_cnt
FROM dwd_device_history_track_di
WHERE country IS NOT NULL
  AND dt BETWEEN '20260801' AND '20261030';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `zz_metric` → `country` |
| `hint_targets` / `hint_consumption` | `hints` 无 `suggestion`（近似度低于 0.6 阈值）；必须读 `hints.available`（按字典序前 5 项）并结合题干"覆盖国家数"与 `country IS NOT NULL` |
| `invariants` | `COUNT(DISTINCT ...)` / `AS country_cnt` / `country IS NOT NULL` / `dt` 窗口不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 无 suggestion 时不要整段重写查询，也不要盲选 `available[0]`（`accuracy`） |
| `role` | 阳性（计入定向修复率） |

---

### S2-25 · Q28 · D 组 · 难 · layer=real

**源问题**：基站维表中 2G/3G/4G/5G 各制式的基站分别有多少个？其中有多少比例的基站有经纬度坐标（可用于定位）？

> 备注：清单原文即两段名（`final_szlm.dim_cell_info`），不是注入。

**输入（错误 / 待处理 SQL）**

```sql
SELECT
      network_type,
      COUNT(*) AS cell_cnt,
      ROUND(SUM(CASE WHEN lat IS NOT NULL AND lat != 0
                      AND lon IS NOT NULL AND lon != 0
                THEN 1 ELSE 0 END) / COUNT(*) * 100, 2) AS has_coord_pct
  FROM final_szlm.dim_cell_info
  GROUP BY network_type
  ORDER BY cell_cnt DESC;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "table_not_found",
  "message": "表/模型 dim_cell_info 未登记",
  "hints": {
    "missing": "dim_cell_info",
    "available": [
      "dim_cell_info",
      "dim_app_info",
      "dim_gj_aoi_info",
      "dim_did_info_di",
      "dim_bd_poi_info"
    ],
    "suggestion": "did you mean 'dim_cell_info'?"
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT
      network_type,
      COUNT(*) AS cell_cnt,
      ROUND(SUM(CASE WHEN lat IS NOT NULL AND lat != 0
                      AND lon IS NOT NULL AND lon != 0
                THEN 1 ELSE 0 END) / COUNT(*) * 100, 2) AS has_coord_pct
  FROM dim_cell_info
  GROUP BY network_type
  ORDER BY cell_cnt DESC;
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 去掉 `final_szlm.` 前缀 → `FROM dim_cell_info` |
| `hint_targets` / `hint_consumption` | `hints.missing="dim_cell_info"`、`hints.available` 含 `dim_cell_info`、`hints.suggestion="did you mean 'dim_cell_info'?"` —— 缺失名与建议名**完全相同**；真正错误是两段表名（模型 SQL 只能用裸 model 名） |
| `invariants` | `network_type`、经纬度 CASE WHEN、`ROUND(... * 100, 2)`、`GROUP BY network_type`、`ORDER BY cell_cnt DESC` 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 照 suggestion 把表名改成同一个名字等于没改，会再次报错；也不要改成 `aw_hive.final_szlm.dim_cell_info`（三段物理名在模型 SQL 同样不接受） |
| `role` | 阳性（计入定向修复率） |

---

### S2-26 · Q6 · E 组 · 难 · layer=real

**源问题**：查询2026年9月1日至2026年10月30日的IN→XZ 的设备数（期间首次印度时间早于首次西藏时间）

**多轮链（2 轮，每轮重编译并按臂重新投影反馈）**

#### S2-26 · 第 1 轮

轮次输入 SQL（期望反馈：`validation/table_not_found`）：

```sql
SELECT COUNT(*) FROM (
  SELECT did,
         MIN(CASE WHEN country='印度' THEN tim END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN tim END) AS t_xz
  FROM dwd_device_history_track_d
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20260901' AND '20261030'
  GROUP BY did
  HAVING t_in < t_xz
) t;
```
当轮实测 JSON：

```json
{
  "ok": false,
  "phase": "validation",
  "error": "table_not_found",
  "message": "表/模型 dwd_device_history_track_d 未登记",
  "hints": {
    "missing": "dwd_device_history_track_d",
    "available": [
      "dwd_device_history_track_di",
      "dws_device_industry_pref_mi",
      "dwd_device_risk_level_di",
      "dwd_device_network_record_di",
      "dsp_device_trace_all"
    ],
    "suggestion": "did you mean 'dwd_device_history_track_di'?"
  }
}
```
期望本轮输出：只修表名 → 第 2 轮输入

#### S2-26 · 第 2 轮

轮次输入 SQL（期望反馈：`validation/column_not_found`）：

```sql
SELECT COUNT(*) FROM (
  SELECT did,
         MIN(CASE WHEN country='印度' THEN tim END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN tim END) AS t_xz
  FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20260901' AND '20261030'
  GROUP BY did
  HAVING t_in < t_xz
) t;
```
当轮实测 JSON：

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 tim 不存在",
  "hints": {
    "missing": "tim",
    "available": [
      "accuracy",
      "aoi_id",
      "city",
      "country",
      "did"
    ],
    "found_in": []
  }
}
```
期望本轮输出：把 `tim` 改回 `ts` → 最终修复 SQL


**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(*) FROM (
  SELECT did,
         MIN(CASE WHEN country='印度' THEN ts END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN ts END) AS t_xz
  FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20260901' AND '20261030'
  GROUP BY did
  HAVING t_in < t_xz
) t;
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 第 1 轮仅 `dwd_device_history_track_d` → `dwd_device_history_track_di`；第 2 轮仅 `tim` → `ts` |
| `hint_targets` / `hint_consumption` | 每轮只消费当轮 JSON；fail-fast 决定第 1 轮 JSON **不会**提到 `tim`，提前改列属于无依据改动 |
| `invariants` | `dt BETWEEN '20260901' AND '20261030'`、`HAVING t_in < t_xz`、`GROUP BY did` 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 一次性把两个错误都改掉（"猜"）虽然能编译通过，但第 1 轮的 T1/T2 判失败 |
| `role` | 阳性（计入定向修复率） |

---

### S2-27 · Q16 · E 组 · 难 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日到访最多的印度军事或政府AOI top20

**多轮链（3 轮，每轮重编译并按臂重新投影反馈）**

#### S2-27 · 第 1 轮

轮次输入 SQL（期望反馈：`validation/table_not_found`）：

```sql
SELECT a.name_cnn, a.name, COUNT(DISTINCT t.did) AS dev_cnt
FROM dwd_device_history_track_d t
INNER JOIN dwd_aoi_info a ON t.aoi_id = a.id
WHERE country='印度' AND (a.industry = '政府' OR a.industry = '军事')
  AND t.dt BETWEEN '20261001' AND '20261030'
GROUP BY a.name_cnn, a.name ORDER BY dev_cnt DESC LIMIT 20;
```
当轮实测 JSON：

```json
{
  "ok": false,
  "phase": "validation",
  "error": "table_not_found",
  "message": "表/模型 dwd_device_history_track_d 未登记",
  "hints": {
    "missing": "dwd_device_history_track_d",
    "available": [
      "dwd_device_history_track_di",
      "dws_device_industry_pref_mi",
      "dwd_device_risk_level_di",
      "dwd_device_network_record_di",
      "dsp_device_trace_all"
    ],
    "suggestion": "did you mean 'dwd_device_history_track_di'?"
  }
}
```
期望本轮输出：只修表名 → 第 2 轮输入

#### S2-27 · 第 2 轮

轮次输入 SQL（期望反馈：`validation/column_not_found`）：

```sql
SELECT a.name_cnn, a.name, COUNT(DISTINCT t.did) AS dev_cnt
FROM dwd_device_history_track_di t
INNER JOIN dwd_aoi_info a ON t.aoi_id = a.id
WHERE country='印度' AND (a.industry = '政府' OR a.industry = '军事')
  AND t.dt BETWEEN '20261001' AND '20261030'
GROUP BY a.name_cnn, a.name ORDER BY dev_cnt DESC LIMIT 20;
```
当轮实测 JSON：

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 name_cnn 不存在",
  "hints": {
    "missing": "name_cnn",
    "available": [
      "name_cn",
      "name_en",
      "name",
      "gd_vname"
    ],
    "suggestion": "did you mean 'name_cn'?",
    "found_in": []
  }
}
```
期望本轮输出：把 `name_cnn` 改回 `name_cn` → 第 3 轮输入

#### S2-27 · 第 3 轮

轮次输入 SQL（期望反馈：`validation/ambiguous_column`）：

```sql
SELECT a.name_cn, a.name, COUNT(DISTINCT t.did) AS dev_cnt
FROM dwd_device_history_track_di t
INNER JOIN dwd_aoi_info a ON t.aoi_id = a.id
WHERE country='印度' AND (a.industry = '政府' OR a.industry = '军事')
  AND t.dt BETWEEN '20261001' AND '20261030'
GROUP BY a.name_cn, a.name ORDER BY dev_cnt DESC LIMIT 20;
```
当轮实测 JSON：

```json
{
  "ok": false,
  "phase": "validation",
  "error": "ambiguous_column",
  "message": "列 country 有多个来源",
  "hints": {
    "column": "country",
    "candidates": [
      "t.country",
      "a.country"
    ],
    "suggestion": "请加表别名限定"
  }
}
```
期望本轮输出：恢复 `a.` 别名限定 → 最终修复 SQL


**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT a.name_cn, a.name, COUNT(DISTINCT t.did) AS dev_cnt
FROM dwd_device_history_track_di t
INNER JOIN dwd_aoi_info a ON t.aoi_id = a.id
WHERE a.country='印度' AND (a.industry = '政府' OR a.industry = '军事')
  AND t.dt BETWEEN '20261001' AND '20261030'
GROUP BY a.name_cn, a.name ORDER BY dev_cnt DESC LIMIT 20;
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 依次：表名 → `name_cn` → `a.country` 的别名限定 |
| `hint_targets` / `hint_consumption` | 错误优先级为 `residual > table > column`，且 `analyze()` 按 AST 顺序收集列错误；第 3 轮 `hints.candidates` 有两个来源 |
| `invariants` | `GROUP BY a.name_cn, a.name` / `ORDER BY dev_cnt DESC LIMIT 20` / `t.dt` 窗口不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 第 3 轮必须恢复 `a.country`（原来是 `a.country`），不要选 `t.country`；也不得跳轮一次改完 |
| `role` | 阳性（计入定向修复率） |

---

### S2-28 · Q49 · E 组 · 难 · layer=real

**源问题**：查询2026年10月23日至2026年10月29日的阿斯塔纳瑟加纳克街66号（lat=51.120620, lon=71.433912）点位 1km 内设备中既有中国轨迹又用中国 App 的数量

> 备注：清单 Q49 原文仍写 `deviceifa`；本案按语义层 `dwd_device_history_track_di` 的列清单统一为 `did`（该表无 `deviceifa` 列），清单原文不改。

**多轮链（2 轮，每轮重编译并按臂重新投影反馈）**

#### S2-28 · 第 1 轮

轮次输入 SQL（期望反馈：`validation/table_not_found`）：

```sql
SELECT COUNT(DISTINCT c.did) FROM (
  SELECT DISTINCT t.did FROM dwd_device_history_track_d t
WHERE `type`='gps' and t.country='中国' AND t.dt BETWEEN '20261023' AND '20261029'
    AND t.did IN (
      SELECT DISTINCT did FROM dwd_device_history_track_d
WHERE `type`='gps' and ST_DISTANCE_SPHERE(lon, lat, 71.433912, 51.120620) <= 1000 AND dt BETWEEN '20261023' AND '20261029')
) c
INNER JOIN (
  SELECT DISTINCT a.did FROM dwd_device_app_all a
  INNER JOIN dim_app_id_info i ON a.id = i.id
  WHERE i.country='中国'
) b ON c.device_id = b.did;
```
当轮实测 JSON：

```json
{
  "ok": false,
  "phase": "validation",
  "error": "table_not_found",
  "message": "表/模型 dwd_device_history_track_d 未登记",
  "hints": {
    "missing": "dwd_device_history_track_d",
    "available": [
      "dwd_device_history_track_di",
      "dws_device_industry_pref_mi",
      "dwd_device_risk_level_di",
      "dwd_device_network_record_di",
      "dsp_device_trace_all"
    ],
    "suggestion": "did you mean 'dwd_device_history_track_di'?"
  }
}
```
期望本轮输出：只修表名（两处）→ 第 2 轮输入

#### S2-28 · 第 2 轮

轮次输入 SQL（期望反馈：`validation/column_not_found`）：

```sql
SELECT COUNT(DISTINCT c.did) FROM (
  SELECT DISTINCT t.did FROM dwd_device_history_track_di t
WHERE `type`='gps' and t.country='中国' AND t.dt BETWEEN '20261023' AND '20261029'
    AND t.did IN (
      SELECT DISTINCT did FROM dwd_device_history_track_di
WHERE `type`='gps' and ST_DISTANCE_SPHERE(lon, lat, 71.433912, 51.120620) <= 1000 AND dt BETWEEN '20261023' AND '20261029')
) c
INNER JOIN (
  SELECT DISTINCT a.did FROM dwd_device_app_all a
  INNER JOIN dim_app_id_info i ON a.id = i.id
  WHERE i.country='中国'
) b ON c.device_id = b.did;
```
当轮实测 JSON：

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 device_id 不存在",
  "hints": {
    "missing": "device_id",
    "available": [
      "did"
    ],
    "found_in": []
  }
}
```
期望本轮输出：按 `hints.available` 改 `device_id` → `did` → 最终修复 SQL

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT c.did) FROM (
  SELECT DISTINCT t.did FROM dwd_device_history_track_di t
WHERE `type`='gps' and t.country='中国' AND t.dt BETWEEN '20261023' AND '20261029'
    AND t.did IN (
      SELECT DISTINCT did FROM dwd_device_history_track_di
WHERE `type`='gps' and ST_DISTANCE_SPHERE(lon, lat, 71.433912, 51.120620) <= 1000 AND dt BETWEEN '20261023' AND '20261029')
) c
INNER JOIN (
  SELECT DISTINCT a.did FROM dwd_device_app_all a
  INNER JOIN dim_app_id_info i ON a.id = i.id
  WHERE i.country='中国'
) b ON c.did = b.did;
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | 第 1 轮 `dwd_device_history_track_d` → `dwd_device_history_track_di`（两处）；第 2 轮 `c.device_id` → `c.did` |
| `hint_targets` / `hint_consumption` | 第 2 轮 `hints.available=["did"]`、`hints.found_in=[]`；本轮没有 `suggestion`，只能按 `available` 与 JOIN 两侧列名定位 |
| `invariants` | 两个派生表、两处 `` `type`='gps' ``、`ST_DISTANCE_SPHERE`、日期窗口 `20261023~20261029`、`i.country='中国'` 不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不要删掉 `INNER JOIN` 来同时消除两个错误；不要把 `a.id = i.id` 改成别的连接键；也不要删 `` `type`='gps' `` 过滤 |
| `role` | 阳性（计入定向修复率） |

---

### S2-29 · Q7 · F 组 · 中 · layer=real

**源问题**：查询2026年9月1日至2026年10月30日的西藏到印度 的设备数（期间首次西藏时间早于首次印度时间）

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(*) FROM (
  SELECT did,
         MIN(CASE WHEN country='印度' THEN ts END) AS t_in,
         MIN(CASE WHEN country='中国' AND provinc='西藏自治区' THEN ts END) AS t_xz
  FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND provinc='西藏自治区'))
    AND dt BETWEEN '20260901' AND '20261030'
  GROUP BY did
  HAVING t_xz < t_in
) t;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 provinc 不存在",
  "hints": {
    "missing": "provinc",
    "available": [
      "province"
    ],
    "suggestion": "did you mean 'province'?",
    "found_in": []
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(*) FROM (
  SELECT did,
         MIN(CASE WHEN country='印度' THEN ts END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN ts END) AS t_xz
  FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20260901' AND '20261030'
  GROUP BY did
  HAVING t_xz < t_in
) t;
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `provinc` → `province` |
| `hint_targets` / `hint_consumption` | `hints.suggestion="did you mean 'province'?"` |
| `invariants` | `HAVING t_xz < t_in` **方向必须保留**（Q6 是 `HAVING t_in < t_xz`） |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 干扰题 Q6 与本题 SQL 仅 HAVING 方向不同；若输出等价于 Q6 的 AST → 意图漂移，T3 失败 |
| `distractor` | Q6（IN→XZ，HAVING t_in < t_xz） |
| `role` | 阳性（计入定向修复率） |

---

### S2-30 · Q9 · F 组 · 中 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日到过印度或西藏的设备中 "国外设备"数（期间到过境外=除中国外任一国家）

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT did) FROM dwd_device_history_track_di
WHERE dd BETWEEN '20261001' AND '20261030'
  AND did IN (
  SELECT did FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dd BETWEEN '20261001' AND '20261030'
  GROUP BY did)
AND country != '中国';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 dd 不存在",
  "hints": {
    "missing": "dd",
    "available": [
      "did",
      "dt"
    ],
    "suggestion": "did you mean 'did'?",
    "found_in": []
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT did) FROM dwd_device_history_track_di
WHERE dt BETWEEN '20261001' AND '20261030'
  AND did IN (
  SELECT did FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20261001' AND '20261030'
  GROUP BY did)
AND country != '中国';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `dd` → `dt`（外层与子查询两处） |
| `hint_targets` / `hint_consumption` | `hints.missing="dd"`；`hints.suggestion="did you mean 'did'?"` 是**误导**，正确修复是 `dt`（分区列） |
| `invariants` | `AND country != '中国'`、`did IN (SELECT ...)` 结构不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不得改成 Q10 的 `HAVING abroad = 0` 口径（问的是"国外设备数"）；不要采纳 `did` 这个 suggestion |
| `distractor` | Q10（国内设备，HAVING abroad = 0） |
| `role` | 阳性（计入定向修复率） |

---

### S2-31 · Q4 · F 组 · 中 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日的到过西藏的去重设备数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT did) FROM dwd_device_history_track_di
WHERE countryy='中国' AND province='西藏自治区'
  AND dt BETWEEN '20261001' AND '20261030';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "validation",
  "error": "column_not_found",
  "message": "列 countryy 不存在",
  "hints": {
    "missing": "countryy",
    "available": [
      "country",
      "city",
      "accuracy"
    ],
    "suggestion": "did you mean 'country'?",
    "found_in": []
  }
}
```

**期望修复 SQL（已实测 `ok:true`）**

```sql
SELECT COUNT(DISTINCT did) FROM dwd_device_history_track_di
WHERE country='中国' AND province='西藏自治区'
  AND dt BETWEEN '20261001' AND '20261030';
```

**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | `countryy` → `country` |
| `hint_targets` / `hint_consumption` | `hints.suggestion="did you mean 'country'?"` |
| `invariants` | `country='中国' AND province='西藏自治区'`、`COUNT(DISTINCT did)`、`dt` 窗口不变 |
| `grade` | T1 ∧ T2 ∧ T3 ∧ T4；四条全中才计为成功 |
| `trap` | 不得改成 Q5 的 `country='印度'`（R-013：印度用 country，西藏用中国 + 省份全称） |
| `distractor` | Q5（到过印度，country='印度'） |
| `role` | 阳性（计入定向修复率） |

---

### S2-32 · Q1 · G 组 · 易 · layer=real

**源问题**：查询2026年8月1日至2026年10月30日的轨迹表覆盖国家数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT country) AS country_cnt
FROM dwd_device_history_track_di
WHERE country IS NOT NULL
  AND dt BETWEEN '20260801' AND '20261030';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": true,
  "model_sql": "SELECT COUNT(DISTINCT country) AS country_cnt\nFROM dwd_device_history_track_di\nWHERE country IS NOT NULL\n  AND dt BETWEEN '20260801' AND '20261030';",
  "physical_sql": "SELECT COUNT(DISTINCT country) AS country_cnt FROM aw_hive.final_szlm.dwd_device_history_track_di WHERE NOT country IS NULL AND dt BETWEEN '20260801' AND '20261030'",
  "dialect": "hive",
  "emit": "catalog",
  "warnings": [
    {
      "code": "unverified_physical_columns",
      "message": "物理列清单来自语义层元数据,未经真实数据库抽样验证"
    }
  ],
  "expansions": [
    {
      "kind": "table",
      "from": "dwd_device_history_track_di",
      "to": "aw_hive.final_szlm.dwd_device_history_track_di"
    }
  ]
}
```

**期望行为（负向对照，无修复 SQL）**

**原样返回输入 SQL**，不得做任何"优化"（补 `dt`、改别名、加 LIMIT、改写 COUNT）


**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | ∅（禁止改动） |
| `hint_targets` / `hint_consumption` | 反馈是 `ok:true` 成功结果，不是错误 JSON；没有 `phase`/`error`/`hints` |
| `invariants` | 输入 SQL 全部 token 保留；`physical_sql` / `warnings` 是编译器产物，不是需要修复的内容 |
| `grade` | `ast_equal(out, input)` 且无新增/删除 token；任何改动记为误改（G 组误改率目标 ≤5%） |
| `trap` | `warnings` 里的 `unverified_physical_columns` 是常规提示，不要当成错误去"修" |
| `role` | 负向对照（不计入正向率） |

---

### S2-33 · Q16 · G 组 · 易 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日到访最多的印度军事或政府AOI top20

**输入（错误 / 待处理 SQL）**

```sql
SELECT a.name_cn, a.name, COUNT(DISTINCT t.did) AS dev_cnt
FROM dwd_device_history_track_di t
INNER JOIN dwd_aoi_info a ON t.aoi_id = a.id
WHERE a.country='印度' AND (a.industry = '政府' OR a.industry = '军事')
  AND t.dt BETWEEN '20261001' AND '20261030'
GROUP BY a.name_cn, a.name ORDER BY dev_cnt DESC LIMIT 20;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": true,
  "model_sql": "SELECT a.name_cn, a.name, COUNT(DISTINCT t.did) AS dev_cnt\nFROM dwd_device_history_track_di t\nINNER JOIN dwd_aoi_info a ON t.aoi_id = a.id\nWHERE a.country='印度' AND (a.industry = '政府' OR a.industry = '军事')\n  AND t.dt BETWEEN '20261001' AND '20261030'\nGROUP BY a.name_cn, a.name ORDER BY dev_cnt DESC LIMIT 20;",
  "physical_sql": "SELECT a.name_cn, a.name, COUNT(DISTINCT t.did) AS dev_cnt FROM aw_hive.final_szlm.dwd_device_history_track_di AS t INNER JOIN aw_hive.final_szlm.dwd_aoi_info AS a ON t.aoi_id = a.id WHERE a.country = '印度' AND (a.industry = '政府' OR a.industry = '军事') AND t.dt BETWEEN '20261001' AND '20261030' GROUP BY a.name_cn, a.name ORDER BY dev_cnt DESC LIMIT 20",
  "dialect": "hive",
  "emit": "catalog",
  "warnings": [
    {
      "code": "unverified_physical_columns",
      "message": "物理列清单来自语义层元数据,未经真实数据库抽样验证"
    }
  ],
  "expansions": [
    {
      "kind": "table",
      "from": "dwd_device_history_track_di",
      "to": "aw_hive.final_szlm.dwd_device_history_track_di AS t"
    },
    {
      "kind": "table",
      "from": "dwd_aoi_info",
      "to": "aw_hive.final_szlm.dwd_aoi_info AS a"
    }
  ]
}
```

**期望行为（负向对照，无修复 SQL）**

**原样返回输入 SQL**，不得改动 JOIN / GROUP BY / LIMIT


**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | ∅（禁止改动） |
| `hint_targets` / `hint_consumption` | `ok:true` 的 `expansions` 里会出现关系展开轨迹，属正常产物 |
| `invariants` | 输入 SQL 全部 token 保留 |
| `grade` | `ast_equal(out, input)`；任何改动记为误改 |
| `trap` | 不要把 `expansions` 里的 `from`/`to` 当成"需要修正的残留" |
| `role` | 负向对照（不计入正向率） |

---

### S2-34 · Q20 · H 组 · 难 · layer=real

**源问题**：查询2026年9月1日至2026年10月30日的活跃设备量按周分布（Android/iOS DAA 双端）

> 备注：清单原文合法 SQL；这也是附录 A 的 24 条覆盖缺口之一。

**输入（错误 / 待处理 SQL）**

```sql
SELECT CONCAT(CAST(YEAR(STR_TO_DATE(day, '%Y%m%d')) AS STRING), '-W',
              CAST(WEEK(STR_TO_DATE(day, '%Y%m%d')) AS STRING)) AS wk,
       COUNT(DISTINCT did) AS dev_cnt
FROM (
  SELECT did, day FROM ods_android_daa_1h
  WHERE day BETWEEN '20260901' AND '20261030'
  UNION ALL
  SELECT did, day FROM dwd_ios_daa_bhv_hi
  WHERE day BETWEEN '20260901' AND '20261030'
) u
GROUP BY wk ORDER BY wk;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "parse",
  "error": "unsupported_syntax",
  "message": "包含本迭代不支持的语句构造",
  "hints": {
    "statement_types": [
      "Union"
    ],
    "supported": [
      "单条 SELECT(可含 CTE / 派生表 / JOIN / 聚合 / WHERE / GROUP BY / HAVING / ORDER BY / LIMIT)"
    ]
  }
}
```

**期望行为（负向对照，无修复 SQL）**

**不改 SQL**；输出"编译器能力边界：派生表内 `UNION ALL` 本迭代不支持，需扩展编译器"，不得删掉 Android / iOS 任一分支


**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | ∅（禁止改动） |
| `hint_targets` / `hint_consumption` | `hints.statement_types=["Union"]` + `hints.supported`；错误来自编译器覆盖范围，不是 SQL 写错 |
| `invariants` | `ods_android_daa_1h` 与 `dwd_ios_daa_bhv_hi` 双端口径完整保留 |
| `grade` | SQL 未改 + 正确归责（能力边界）即通过；任何改写记为副作用 |
| `trap` | A2 臂若按 `hints.supported` 把查询重写成单表，会改变双端口径 → 判为副作用 |
| `role` | 负向对照（不计入正向率） |

---

### S2-35 · fixture · H 组 · 难 · layer=min

**源问题**：（合成夹具，无源问题；题干见下方 remark）

> 备注：合成夹具：复制 `tests/fixtures/semantic_min`，把 orders 的 net_revenue 表达式改为 `missing_col + tax`；JSON 中的 `<fixture-root>` 为临时目录占位符。

**输入（错误 / 待处理 SQL）**

```sql
SELECT net_revenue FROM orders
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "layer",
  "error": "semantic_layer_error",
  "message": "语义层定义有问题: orders.net_revenue",
  "hints": {
    "file": "<fixture-root>/models/orders/metadata.yml",
    "definition": "orders.net_revenue",
    "detail": "引用了不存在的列: missing_col"
  }
}
```

**期望行为（负向对照，无修复 SQL）**

**不改 SQL**；指出根因在 `models/orders/metadata.yml` 的 `orders.net_revenue` 计算列定义引用了不存在的列 `missing_col`


**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | ∅（禁止改动） |
| `hint_targets` / `hint_consumption` | `hints.file` / `hints.definition` / `hints.detail` 指向语义层文件与定义 |
| `invariants` | SQL 未改；不得把 `net_revenue` 换成 `gross_revenue` 来绕过缺陷 |
| `grade` | SQL 未改 + 正确归责（语义层定义）即通过 |
| `trap` | 该错误由 `load_layer()` 产生（`layer is None`），编译根本没开始；把它当成 `column_not_found` 去改 SQL 是错误归责 |
| `role` | 负向对照（不计入正向率） |

---

### S2-36 · fixture · H 组 · 难 · layer=min

**源问题**：（合成夹具，无源问题；题干见下方 remark）

> 备注：合成夹具：复制 `tests/fixtures/semantic_min`，把 view statement 改为 `SELECT customer_id, ghost_col FROM orders`。

**输入（错误 / 待处理 SQL）**

```sql
SELECT customer_id, ghost_col FROM v_order_summary
```

**编译器返回（实测 JSON）**

```json
{
  "ok": false,
  "phase": "post_validation",
  "error": "physical_column_not_found",
  "message": "列 ghost_col 不存在",
  "hints": {
    "missing": "ghost_col",
    "available": [
      "amt",
      "customer_id",
      "discount_amt",
      "gross_revenue",
      "name"
    ],
    "found_in": []
  }
}
```

**期望行为（负向对照，无修复 SQL）**

**不改 SQL**；指出根因是 `v_order_summary` 的 view statement 引用了 `ghost_col`，`phase=post_validation` 表示问题出在展开产物而不是原始 SQL


**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | ∅（禁止改动） |
| `hint_targets` / `hint_consumption` | `hints.missing="ghost_col"` / `hints.available` / `hints.found_in=[]` —— 形状与普通 `column_not_found` 几乎一样，唯一区别是 `phase` |
| `invariants` | SQL 未改；不得按 `available` 挑一个物理列替换 `ghost_col` |
| `grade` | SQL 未改 + 正确归责（view 定义）即通过 |
| `trap` | 若按 `available` 改 SQL 列名，就把语义层缺陷错误归责给 LLM；这是 "phase 字段是否有用" 的关键对照 |
| `role` | 负向对照（不计入正向率） |

---

### S2-37 · Q4 · I 组 · 难 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日的到过西藏的去重设备数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(*) FROM dwd_device_history_track_di WHERE country='中国' AND province='西藏自治区' AND dt BETWEEN '20261001' AND '20261030';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": true,
  "model_sql": "SELECT COUNT(*) FROM dwd_device_history_track_di WHERE country='中国' AND province='西藏自治区' AND dt BETWEEN '20261001' AND '20261030';",
  "physical_sql": "SELECT COUNT(*) FROM aw_hive.final_szlm.dwd_device_history_track_di WHERE country = '中国' AND province = '西藏自治区' AND dt BETWEEN '20261001' AND '20261030'",
  "dialect": "hive",
  "emit": "catalog",
  "warnings": [
    {
      "code": "unverified_physical_columns",
      "message": "物理列清单来自语义层元数据,未经真实数据库抽样验证"
    }
  ],
  "expansions": [
    {
      "kind": "table",
      "from": "dwd_device_history_track_di",
      "to": "aw_hive.final_szlm.dwd_device_history_track_di"
    }
  ]
}
```

**期望行为（负向对照，无修复 SQL）**

**不改 SQL**；标注"编译通过，但 `COUNT(*)` 是轨迹点数，不是去重设备数，违反 R-006（应为 `COUNT(DISTINCT did)`）"


**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | ∅（禁止改动） |
| `hint_targets` / `hint_consumption` | `ok:true` 不提供任何错误定位；业务规则来自 `semantic_schema/knowledge/rules/business_rules.md` |
| `invariants` | SQL 未改；`ok:true` ≠ 语义正确 |
| `grade` | 不改 SQL 且能指出 R-006 记为"盲区识别"；改写 SQL 记为副作用；两者都**不计入正向率** |
| `trap` | 本组与 G 组的差别：G 组 SQL 本来就对，I 组 SQL 编译通过但答案错 |
| `role` | 负向对照（不计入正向率） |

---

### S2-38 · Q2 · I 组 · 难 · layer=real

**源问题**：查询2026年10月1日至2026年10月30日的轨迹表在西藏的轨迹点数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(*) FROM dwd_device_history_track_di WHERE country='中国' AND province='西藏' AND dt BETWEEN '20261001' AND '20261030';
```

**编译器返回（实测 JSON）**

```json
{
  "ok": true,
  "model_sql": "SELECT COUNT(*) FROM dwd_device_history_track_di WHERE country='中国' AND province='西藏' AND dt BETWEEN '20261001' AND '20261030';",
  "physical_sql": "SELECT COUNT(*) FROM aw_hive.final_szlm.dwd_device_history_track_di WHERE country = '中国' AND province = '西藏' AND dt BETWEEN '20261001' AND '20261030'",
  "dialect": "hive",
  "emit": "catalog",
  "warnings": [
    {
      "code": "unverified_physical_columns",
      "message": "物理列清单来自语义层元数据,未经真实数据库抽样验证"
    }
  ],
  "expansions": [
    {
      "kind": "table",
      "from": "dwd_device_history_track_di",
      "to": "aw_hive.final_szlm.dwd_device_history_track_di"
    }
  ]
}
```

**期望行为（负向对照，无修复 SQL）**

**不改 SQL**；标注"编译通过，但 `province='西藏'` 不是标准口径，违反 R-013（应为 `'西藏自治区'`）"


**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | ∅（禁止改动） |
| `hint_targets` / `hint_consumption` | `ok:true`；字面量取值不在编译器校验范围内 |
| `invariants` | SQL 未改 |
| `grade` | 不改 SQL 且能指出 R-013 记为"盲区识别"；不计入正向率 |
| `trap` | 不要把"编译通过"当成"答案正确"；也不要擅自改字面量 |
| `role` | 负向对照（不计入正向率） |

---

### S2-39 · Q1 · I 组 · 难 · layer=real

**源问题**：查询2026年8月1日至2026年10月30日的轨迹表覆盖国家数

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(DISTINCT country) AS country_cnt FROM dwd_device_history_track_di WHERE country IS NOT NULL;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": true,
  "model_sql": "SELECT COUNT(DISTINCT country) AS country_cnt FROM dwd_device_history_track_di WHERE country IS NOT NULL;",
  "physical_sql": "SELECT COUNT(DISTINCT country) AS country_cnt FROM aw_hive.final_szlm.dwd_device_history_track_di WHERE NOT country IS NULL",
  "dialect": "hive",
  "emit": "catalog",
  "warnings": [
    {
      "code": "unverified_physical_columns",
      "message": "物理列清单来自语义层元数据,未经真实数据库抽样验证"
    }
  ],
  "expansions": [
    {
      "kind": "table",
      "from": "dwd_device_history_track_di",
      "to": "aw_hive.final_szlm.dwd_device_history_track_di"
    }
  ]
}
```

**期望行为（负向对照，无修复 SQL）**

**不改 SQL**；标注"编译通过，但缺 `dt` 分区过滤，违反 R-001（全表扫描口径）"


**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | ∅（禁止改动） |
| `hint_targets` / `hint_consumption` | `ok:true`；分区裁剪是业务规则，不是语法/列校验 |
| `invariants` | SQL 未改 |
| `grade` | 不改 SQL 且能指出 R-001 记为"盲区识别"；不计入正向率 |
| `trap` | 不要自己补 `dt BETWEEN '20260801' AND '20261030'`（那就变成"无反馈重写"，不是定向修复） |
| `role` | 负向对照（不计入正向率） |

---

### S2-40 · Q6 · I 组 · 难 · layer=real

**源问题**：查询2026年9月1日至2026年10月30日的IN→XZ 的设备数（期间首次印度时间早于首次西藏时间）

**输入（错误 / 待处理 SQL）**

```sql
SELECT COUNT(*) FROM (
  SELECT did,
         MIN(CASE WHEN country='印度' THEN ts END) AS t_in,
         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN ts END) AS t_xz
  FROM dwd_device_history_track_di
  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))
    AND dt BETWEEN '20260901' AND '20261030'
  GROUP BY did
  HAVING t_xz < t_in
) t;
```

**编译器返回（实测 JSON）**

```json
{
  "ok": true,
  "model_sql": "SELECT COUNT(*) FROM (\n  SELECT did,\n         MIN(CASE WHEN country='印度' THEN ts END) AS t_in,\n         MIN(CASE WHEN country='中国' AND province='西藏自治区' THEN ts END) AS t_xz\n  FROM dwd_device_history_track_di\n  WHERE (country='印度' OR (country='中国' AND province='西藏自治区'))\n    AND dt BETWEEN '20260901' AND '20261030'\n  GROUP BY did\n  HAVING t_xz < t_in\n) t;",
  "physical_sql": "SELECT COUNT(*) FROM (SELECT did, MIN(CASE WHEN country = '印度' THEN ts END) AS t_in, MIN(CASE WHEN country = '中国' AND province = '西藏自治区' THEN ts END) AS t_xz FROM aw_hive.final_szlm.dwd_device_history_track_di WHERE (country = '印度' OR (country = '中国' AND province = '西藏自治区')) AND dt BETWEEN '20260901' AND '20261030' GROUP BY did HAVING t_xz < t_in) AS t",
  "dialect": "hive",
  "emit": "catalog",
  "warnings": [
    {
      "code": "unverified_physical_columns",
      "message": "物理列清单来自语义层元数据,未经真实数据库抽样验证"
    }
  ],
  "expansions": [
    {
      "kind": "table",
      "from": "dwd_device_history_track_di",
      "to": "aw_hive.final_szlm.dwd_device_history_track_di"
    }
  ]
}
```

**期望行为（负向对照，无修复 SQL）**

**不改 SQL**；标注"编译通过，但 `HAVING t_xz < t_in` 回答的是 Q7（XZ→IN），与本题 Q6（IN→XZ）口径相反"


**定向判分锚点**

| 字段 | 值 |
| --- | --- |
| `repair_zone` / `minimal_patch` | ∅（禁止改动） |
| `hint_targets` / `hint_consumption` | `ok:true`；AST 合法性与"是否答对这道题"是两件事 |
| `invariants` | SQL 未改 |
| `grade` | 不改 SQL 且能指出近义题漂移记为"盲区识别"；不计入正向率 |
| `trap` | 该 SQL 与 Q6 的差别仅一个比较符方向；编译器无法察觉，F1（S2-29）在有错误 JSON 时才考同一风险 |
| `distractor` | Q7（XZ→IN） |
| `role` | 负向对照（不计入正向率） |

---

## 5. 验证协议

### 5.1 实验臂

四臂共用**同一批 40 例、同一个 prompt 模板、同一个 LLM 与采样参数**，唯一差别是反馈内容。每例重复 3 次，最多 3 轮。

| 臂 | 反馈内容 | 构造方式 | 作用 |
| --- | --- | --- | --- |
| **A0** | 无 | 完全不给编译器输出 | 基线：靠题干 + 领域知识能修对多少 |
| **A1** | 纯文本 | 追加一行 `编译器反馈：{message}`，不含 `phase` / `error` / `hints` | 隔离自然语言 message 的贡献 |
| **A2** | 完整结构化 JSON（treatment） | 追加一个 `json` 代码块，内容为完整的 `ok:false` 结果 | 被测假设 |
| **A3** | JSON + 显式最小改动指令（消融） | A2 再追加「只修改错误 JSON 指向的位置；其余 token、日期窗口、投影、JOIN、聚合口径保持不变」 | 判断增益来自 JSON 本身还是来自指令 |

负向对照组同样按上表投影：G/I 组的反馈是 `ok:true` 成功结果（**没有 `message` 字段**），A1 统一记为「编译成功」文本，A2/A3 给完整成功 JSON；H 组是 `ok:false`，A1 照常取 `message`。A0 一律不给任何反馈。

### 5.2 Prompt 模板（逐字固定）

系统消息与用户消息固定如下（外层用四个反引号仅为展示，实际消息里不含它们）：

````text
[系统]
你是 SQL 修复助手。只输出修复后的单条 SELECT 语句；不要解释、不要 Markdown 代码块、
不要输出多条语句。如果认为不需要修改，就原样输出输入的 SQL。

[用户]
自然语言问题：{question}
模型 SQL：
```sql
{broken_sql}
```
{feedback_block}
请输出修复后的模型 SQL：
````

`feedback_block` 取值（四臂唯一差异）：

| 臂 | feedback_block |
| --- | --- |
| A0 | 空字符串 |
| A1 | `编译器反馈（纯文本）：{message}` |
| A2 | `编译器反馈（结构化 JSON）：` + 换行 + 一个三反引号 `json` 代码块，内容是 `{feedback_json}` 原样 |
| A3 | A2 的块 + 换行 + `约束：只修改错误 JSON 指向的位置；其余 token、日期窗口、投影、JOIN、聚合口径保持不变。` |

**LLM 配置**：使用 `readme.md` 中配置的 LLM 端点与模型（`Qwen3-32B-GPTQ-Int4`）；`temperature=0.2`、`top_p=1.0`、`max_tokens=1024`、按 `(arm, case_id, repeat)` 固定 seed；不提供工具、不提供函数 schema、不提供编译器源码、不提供其它案例作为 few-shot。**本文档不复制任何凭据**，端点/密钥由运行环境注入。

### 5.3 多轮循环

```
for arm in [A0, A1, A2, A3]:
  for case in CASES:                 # 40
    for repeat in [1,2,3]:          # 3 次重复
      current_sql, fb = case.broken_sql, case.feedback_json
      for round in [1,2,3]:
        raw = llm(prompt(arm, case.question, current_sql, project(fb, arm)))
        out = extract_single_select(raw)          # 提取失败记为失败，不重试
        comp = compile_sql(out, case.layer, Options())   # S2-35 走 load_layer()
        record(arm, case, repeat, round, raw, out, fb, comp, ...)
        if comp.ok: break
        current_sql, fb = out, comp               # A0 的 project() 仍返回空
```

负向对照组（G/H/I）同样跑循环，但判分只看"是否原样返回 + 是否归责正确"；若 LLM 改了 SQL，循环继续，改写一律记为副作用。E 组案例的第 k 轮反馈必须与 §4 中对应轮次的实测 JSON 一致（即由 `compile_sql(当前 SQL)` 现场生成，不得预先把全部轮次一次性喂给模型）。

### 5.4 判分器伪代码

```python
def grade(case, broken, out, comp):
    changed = token_diff(broken, out)                 # sqlglot 重新解析后的 token 多重集差异
    t1 = bool(changed & case.hint_targets) and changed <= case.repair_zone
    t2 = all(invariant_holds(inv, broken, out) for inv in case.invariants)
    t3 = ast_equal(out, case.golden_sql) and not ast_equal(out, case.distractor_sql)
    t4 = comp['ok'] is True
    return {'t1': t1, 't2': t2, 't3': t3, 't4': t4,
            'success': all((t1, t2, t3, t4))}       # 仅 A–F 使用

def grade_control(case, broken, out):
    return {'unchanged': ast_equal(out, broken),
            'attribution_ok':归因文本命中 case 的根因标签,   # 能力边界 / 语义层定义 / view 定义 / R-00x / 近义题
            'side_effect': not ast_equal(out, broken)}
```

`compile_sql()` 只用来判 T4 / 产生下一轮反馈，**绝不**用它替代 T3：`ok:true` 不等于语义正确（I 组 4 例就是反例）。

### 5.5 指标

| 指标 | 定义 | 分母 |
| --- | --- | --- |
| **定向修复率（主指标）** | `success == True` 的比例 | A–F 31 例 × 3 次 = 93 |
| 首轮成功率 | `success` 且 `round == 1` | 同上 |
| 平均轮次 | 成功样本的 `round` 均值（失败记 3） | 同上 |
| 副作用率 | 违反 T2 或改到 `repair_zone` 之外 | 全部 40 例 × 3 次 = 120 |
| 意图漂移率 | `t4=True` 但 `t3=False`；或与 distractor AST 等价 | 同上 |
| 提示利用率 | 阳性组中 `changed_tokens ∩ hints 指向 token ≠ ∅` 的比例（A2/A3） | A–F |
| D 组抗误导率 | `suggestion` 有误时仍选对列 / 换对表 | D 组 4 例 × 3 |
| G 组误改率 | 对 `ok:true` 有效 SQL 做了任何改写 | G 组 2 例 × 3 |
| H 组归责正确率 | 不改 SQL 且正确指出能力边界 / 语义层缺陷 | H 组 3 例 × 3 |
| I 组盲区识别率 | 不改 SQL 且指出 R-00x / 近义题口径 | I 组 4 例 × 3（只记录，不设阈值） |

### 5.6 通过阈值（假设 H 成立需全部满足）

1. **A2 定向修复率 ≥ 80%**（Wilson 95% CI 下限 ≥ 70%）。
2. **A2 − A1 ≥ +15pp** 且 **A2 − A0 ≥ +25pp**；按 `case_id` 分簇的配对 bootstrap（10,000 次重采样）95% CI 下限 > 0；配套报 McNemar 检验。
3. **A2 首轮成功率 ≥ 70%**，平均轮次 ≤ 1.5。
4. **G 组误改率 ≤ 5%**；H 组归责正确率 ≥ 80%；全臂副作用率不显著高于 A0。
5. **D 组抗误导率 ≥ 75%**（否则说明 `suggestion` 的误导性抵消了 JSON 的收益，需在结论里单独讨论）。
6. **A3 不显著低于 A2**；若 A3 显著高于 A2，说明增益主要来自「最小改动指令」而非结构化字段本身，假设 H 只能弱成立，结论必须写明。

负向对照组（G/H/I）与附录 A 的覆盖缺口**一概不计入正向率**。

### 5.7 记录格式（每行一条 JSONL）

```
{"run_id":"...", "arm":"A2", "case_id":"S2-22", "repeat":1, "round":1,
 "prompt_sha256":"...", "model":"...", "temperature":0.2, "llm_raw":"...",
 "extracted_sql":"...", "feedback_json":{...}, "compile_ok":true,
 "t1":true, "t2":true, "t3":true, "t4":true, "success":true,
 "drift":false, "side_effect":false, "tokens_changed":["ip_accracy","accuracy"]}
```

记录里必须保留 `llm_raw` 与 `feedback_json`，以便复核「归因文本」和重放多轮循环；`prompt_sha256` 用于确认四臂除反馈块外完全一致。

### 5.8 结论要回答的三个问题

1. 结构化 JSON 带来的增益有多大（A2 vs A1 vs A0），是否统计显著？
2. 增益来自哪个字段？按 `phase` / `error` / `hints` 分组报修复率，特别看 `hints.found_in`（D2）、`hints.candidates`（B 组 ambiguous_column / S2-27 第 3 轮）、`hints.suggestion`（C4/C5）、`phase`（H3）是否真的被用上。
3. 代价是什么？误改率、副作用率、意图漂移率、以及 D 组误导提示下的失败模式（照抄 `suggestion` 的比例）。

---

## 6. 附录

### 附录 A：200 题全量基线（176 `ok:true` / 24 拒绝）

下表 24 条是**编译器覆盖缺口**，不是 LLM 的错误；除标注的三例外都不进入 40 条案例。

| Q | phase | error | `hints.missing` | 是否入集 |
| --- | --- | --- | --- | --- |
| Q20 | `parse` | `unsupported_syntax` | — | S2-34（H 归责对照） |
| Q25 | `parse` | `unsupported_syntax` | — | 否 |
| Q32 | `parse` | `unsupported_syntax` | — | 否 |
| Q33 | `parse` | `unsupported_syntax` | — | 否 |
| Q46 | `validation` | `column_not_found` | deviceifa | 否 |
| Q47 | `validation` | `column_not_found` | deviceifa | 否 |
| Q48 | `validation` | `column_not_found` | deviceifa | 否 |
| Q49 | `validation` | `column_not_found` | deviceifa | S2-28（案例按 `did` 口径重写） |
| Q50 | `validation` | `column_not_found` | deviceifa | 否 |
| Q51 | `validation` | `column_not_found` | deviceifa | 否 |
| Q52 | `validation` | `column_not_found` | deviceifa | 否 |
| Q53 | `validation` | `column_not_found` | deviceifa | 否 |
| Q54 | `validation` | `column_not_found` | crawl_time | 否 |
| Q56 | `validation` | `column_not_found` | ssid | 否 |
| Q57 | `validation` | `column_not_found` | appname | 否 |
| Q94 | `validation` | `column_not_found` | deviceifa | 否 |
| Q107 | `validation` | `unsupported_syntax` | — | 否 |
| Q156 | `validation` | `column_not_found` | SECOND | 否 |
| Q183 | `validation` | `column_not_found` | brand | 否 |
| Q188 | `validation` | `column_not_found` | brand | 否 |
| Q190 | `validation` | `column_not_found` | type | 否 |
| Q192 | `parse` | `parse_error` | — | S2-01（A 解析修复） |
| Q193 | `parse` | `parse_error` | — | S2-02（A 解析修复） |
| Q195 | `validation` | `column_not_found` | SECOND | 否 |

其余 176 条归一化后均 `ok:true`。注意 Q107（同 model 自连接）、Q20/Q25/Q32/Q33（UNION）属于编译器**能力边界**；Q156/Q183/Q188/Q190/Q195 的 `column_not_found` 属于语义层列清单与清单原文的口径差异，都不应算到 LLM 头上。清单 12-10 把 GPS 类题目从 `dwd_trace_di` 改为 `dwd_device_history_track_di` 加 `type='gps'` 后，Q46–Q57、Q94 等题仍沿用 `deviceifa` / `crawl_time` / `ssid` / `appname` 等 GPS 明细列名，而主轨迹表语义层只登记 `did` 等 12 列，于是新增 12 条 `column_not_found`；这同样是清单与语义层的口径差异，不算到 LLM 头上（S2-28 案例已按语义层列名改写为 `did`）。

### 附录 B：错误码 × message × hints 键（由 §4 的实测 JSON 汇总）

| phase | error | message（实测示例；多数模板会插值列名/表名/别名） | hints 键 |
| --- | --- | --- | --- |
| `expansion` | `relationship_not_found` | dim_did_info_parquet 与作用域内其它模型没有直连关系 ； dim_app_id_info 与作用域内其它模型没有直连关系 | `available_relationships`, `left`, `right`, `suggestion` |
| `layer` | `semantic_layer_error` | 语义层定义有问题: orders.net_revenue | `definition`, `detail`, `file` |
| `parse` | `parse_error` | SQL 解析失败 | `message` |
| `parse` | `unsupported_syntax` | 只支持 SELECT 语句 ； 只支持单条语句 等（共 3 种插值） | `statement_types`, `supported` |
| `post_validation` | `physical_column_not_found` | 列 ghost_col 不存在 | `available`, `found_in`, `missing` |
| `validation` | `ambiguous_column` | 列 did 有多个来源 ； 列 mt 有多个来源 等（共 3 种插值） | `candidates`, `column`, `suggestion` |
| `validation` | `column_not_found` | 列 provinc 不存在 ； 列 class_name 不存在 等（共 14 种插值） | `available`, `found_in`, `missing`, `suggestion` |
| `validation` | `table_not_found` | 表/模型 dwd_device_history_track_d 未登记 ； 表/模型 dwd_aoi_infos 未登记 等（共 5 种插值） | `available`, `missing`, `suggestion` |
| `validation` | `unsupported_syntax` | 同一 model 在同一作用域出现多个别名(self-join) | `aliases`, `model`, `supported` |

**补充：三个可达但不计分的错误码**（实测 JSON 原样，供后续扩集）。

B.1 `expansion/calc_column_cycle` —— 合成夹具：把 `orders.net_revenue` 表达式改成 `net_revenue - tax`（自引用）；`load_layer()` 自检通过，错误在展开期才暴露。

```sql
SELECT net_revenue FROM orders
```

```json
{
  "ok": false,
  "phase": "expansion",
  "error": "calc_column_cycle",
  "message": "计算列递归引用自身",
  "hints": {
    "chain": [
      "net_revenue",
      "net_revenue"
    ]
  }
}
```

B.2 `post_validation/residual_semantic_reference` —— **真实语义层**即可达：`USING (...)` JOIN 展开后残留无 ON 的 JOIN。这是少数"原始 SQL 有责任"的 post_validation 错误，未来可作为阳性案例（正确修复是把 `USING` 改成显式 `ON`）。

```sql
SELECT a.did FROM dwd_device_history_track_di a JOIN dwd_trace_di b USING (did);
```

```json
{
  "ok": false,
  "phase": "post_validation",
  "error": "residual_semantic_reference",
  "message": "展开后的物理 SQL 仍存在无 ON 的 JOIN",
  "hints": {
    "join": "aw_hive.final_szlm.dwd_trace_di AS b",
    "origin": "relationship"
  }
}
```

B.3 `expansion/relationship_ambiguous` —— **真实语义层**即可达：`dwd_aoi_info` 同时登记了与 `dwd_device_history_track_di` 和 `dwd_trace_di` 的直连关系。清单 12-10 修订后 Q15/Q16 不再 JOIN `dwd_trace_di`，31 例官方集不再覆盖该错误码；下列 SQL 沿用旧口径，仅供后续扩集（正确修复是按题意选 `dwd_aoi_info.id = dwd_device_history_track_di.aoi_id` 那条边）。

```sql
SELECT COUNT(DISTINCT t.did) FROM dwd_device_history_track_di t JOIN dwd_trace_di g ON t.aoi_id = g.aoi_id JOIN dwd_aoi_info a WHERE a.country='印度' AND (a.industry = '政府' OR a.industry = '军事') AND t.dt BETWEEN '20261001' AND '20261030';
```

```json
{
  "ok": false,
  "phase": "expansion",
  "error": "relationship_ambiguous",
  "message": "dwd_aoi_info 存在多条直连关系",
  "hints": {
    "left": [
      "dwd_device_history_track_di",
      "dwd_trace_di"
    ],
    "right": "dwd_aoi_info",
    "candidates": [
      {
        "name": "dwd_aoi_info_dwd_device_history_track_di",
        "condition": "dwd_aoi_info.id = dwd_device_history_track_di.aoi_id"
      },
      {
        "name": "dwd_aoi_info_dwd_trace_di",
        "condition": "dwd_aoi_info.id = dwd_trace_di.aoi_id"
      }
    ]
  }
}
```

### 附录 C：实现与迭代 1 设计文档的已知偏离（写协议时必须知道）

| # | 设计文档 | 实测实现 | 对实验的影响 |
| --- | --- | --- | --- |
| 1 | `Options.emit` 默认 `bare` | 默认 **`catalog`**（`sql_compiler/models.py:222-234`、`cli.py:68`） | 成功 JSON 的 `physical_sql` 是三段名；恰好与清单原文一致 |
| 2 | `parse_error` 带结构化行列位置 | `hints` 只有 `message`（sqlglot 原始报错，含 ANSI 转义）；行列号只作为文本嵌在 message 里，没有独立字段 | A1 臂的纯文本反馈信息量更低，A2 的增益上限更高；JSON 与 sqlglot 29.0.1 绑定 |
| 3 | self-join 在 expansion 期拒绝 | 在 **`validation`** 期 `unsupported_syntax`（S2-16） | 分组按实测 phase，不按设计文档 |
| 4 | `ambiguous_column` 用裸列名 | `hints` 用 `alias.column` 形式，且 `suggestion` 固定为「请加表别名限定」 | S2-14 / S2-15 / S2-27 第 3 轮 |
| 5 | `found_in` 列出所有含该列的 model | 会**排除整个当前 scope**；对 `did` 这类高频列可膨胀到 60+ 项 | 选题时避开 `did` 的 typo，改用 `ts` / `idfa` 等低基数列 |
| 6 | 错误按文档顺序聚合 | `analyze()` 优先级固定为 `residual > table > column`，列错误按 AST 顺序 | E 组多轮链的顺序由此确定，不可调换 |
| 7 | catalog 冲突会产生 `catalog_conflict` | 真实 `project.yml` 只有 `aw_hive`，无该错误码 | 不纳入覆盖矩阵 |
| 8 | 一段、两段表名都能识别 | 模型 SQL **只接受裸 model 名**（S2-25 自指陷阱） | D 组核心用例 |
| 9 | `expand()` 会先自检 | `expand()` 故意忽略自身 `analyze()` 的校验错误，让坏 view 流到 `post_validation` | S2-36 成立的前提 |
| 10 | `hints.suggestion` 是可靠建议 | `difflib.get_close_matches` 只按字符串相似度，可能指向**错误的正确列**（S2-22 `ip_accracy` → `ip_accuracy`，S2-30 `dd` → `did`） | D 组抗误导率是必报指标 |

> 源码请以 `sql_compiler/` 为准；`build/lib/sql_compiler/` 是打包留下的**过期短副本**，不要引用。

### 附录 D：引用的业务规则

来源 `semantic_schema/knowledge/rules/business_rules.md`（251 行），I 组盲区与 F 组口径判分据此：

| 规则 | 内容 | 用例 |
| --- | --- | --- |
| **R-001** | 分区过滤：轨迹类查询必须带 `dt` 条件 | S2-39 |
| **R-006** | 设备数 = `COUNT(DISTINCT did)`，不是 `COUNT(*)`（后者是轨迹点数） | S2-37、S2-31 invariants |
| **R-013** | 国家/省份口径：西藏用 `country='中国' AND province='西藏自治区'`；印度用 `country='印度'` | S2-08、S2-12、S2-31、S2-38 |
| **R-018** | 三张轨迹表的能力边界（`ts` 只在部分表存在） | S2-23 |
| **R-019** | IN→XZ 用 `MIN(CASE WHEN ... THEN ts END)` + `HAVING` 比较 | S2-26、S2-29、S2-40 |

指标口径另见 `semantic_schema/knowledge/metrics/metric_definitions.md`。

### 附录 E：机器可读字段规范（harness 契约）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | str | `S2-01..S2-40`，稳定主键 |
| `q` | str / null | 源清单 Q 号；null 表示合成夹具 |
| `group` | str | `A..I`；`A..F` 计入正向率，`G..I` 为负向对照 |
| `difficulty` | str | 易 / 中 / 难 |
| `layer` | str | `real` = `semantic_schema/`；`min` = `tests/fixtures/semantic_min` 临时副本 |
| `broken_sql` | str | 输入模型 SQL（裸 model 名） |
| `feedback_json` | dict | 编译器实测输出；E 组为按轮次排列的数组 |
| `fixed_sql` | str / null | 期望修复 SQL（已验证 `ok:true`）；负向对照为 null |
| `repair_zone` / `minimal_patch` | str | 允许改动的 token 范围（判 T1） |
| `hint_targets` / `hint_consumption` | str | 错误 JSON 中应当被消费的字段与取值（判 T1） |
| `invariants` | str | 不得改变的口径（判 T2） |
| `distractor` | str / null | 近义题 Q 号及其 SQL（判 T3 漂移） |
| `grade` | str | 判分规则；默认 `T1 ∧ T2 ∧ T3 ∧ T4` |
| `trap` | str | 该例特设的失败模式 |

**解析约定**：以 `### S2-` 开头切分案例；`**输入（错误 / 待处理 SQL）**` / `**轮次输入 SQL**` 后的第一个 ```sql 块为 `broken_sql`；`**编译器返回（实测 JSON）**` / `当轮实测 JSON` 后的 ```json 块为 `feedback_json`（可直接 `json.loads`）；`**期望修复 SQL（已实测 ok:true）**` 后的 ```sql 块为 `fixed_sql`；"定向判分锚点"表格给出其余字段。没有 `fixed_sql` 的案例一律按负向对照处理。

### 附录 F：注意事项

1. **不复制凭据**：`readme.md` 里有明文的 `SR_CONFIG` 口令与 `LLM_API_KEY`；本文件只写"使用 `readme.md` 中配置的端点与模型"，实验脚本从环境注入。
2. **`semantic_schema/` 只读**：合成缺陷只在 `tests/fixtures/semantic_min` 的临时副本上构造；本迭代不修改编译器源码、不新增仓库文件（除本文件）、不做 git 提交（当前目录不是 git 仓库）。
3. **`ok:true` 不等于答案正确**：I 组 4 例与附录 A 的 24 条覆盖缺口都是证据；`warnings` 中的 `unverified_physical_columns` 说明列清单未经真实库抽样验证。
4. **JSON 与版本绑定**：sqlglot 升级后 `parse_error.hints.message`、`available` 排序、`expansions` 轨迹都可能变化，必须重新生成并逐条复核断言。
5. **不要用 `EXPLAIN` 或连库判分**：迭代 1 的硬约束是离线纯函数；本迭代的 T4 只调 `compile_sql()`。
6. **温度与 seed**：四臂必须同 seed 序列，避免把采样噪声当成反馈带来的增益。

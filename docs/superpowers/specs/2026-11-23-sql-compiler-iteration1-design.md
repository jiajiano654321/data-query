# SQL 编译器 · 迭代 1 设计文档

- 日期:2026-11-23
- 状态:设计已确认,待写实现计划
- 范围:Agent-first nl2sql 工具的**第一个迭代**:模型 SQL → 物理 SQL 的离线编译器

---

## 0. 决策记录

| # | 议题 | 选定 | 关键理由 |
|---|---|---|---|
| 1 | 计算列 / 视图 / 表名映射在现有语义层没有实例,怎么办 | **机制 + 合成夹具**:实现通用展开逻辑,用测试专用语义层(临时加定义)验证;线上 170 个 model 今天等价于恒等映射 | 迭代 2 往语义层补定义即可生效,不返工 |
| 2 | 语言 / 解析器 | **Python 3.11 + sqlglot** | typed AST、scope/qualify 列归属、AST 改写、Hive dialect;与现有 PyYAML 工具链契合 |
| 3 | 物理表名怎么拼 | **内部归一 `PhysicalTable` + 可配置 `emit`**(`bare` 默认 / `schema` / `catalog`),catalog 冲突只记 warning | catalog 未确认,不能现在拍板 |
| 4 | relationship 展开范围 | **仅单跳直连 + 明确歧义错误**,多跳路径留后续迭代 | 首迭代先把错误语义做硬 |
| 5 | 交付形态 | **Python 库 + CLI**,核心 API `compile_sql()` | 无服务依赖,便于单测与任意 Agent 框架集成 |
| 6 | 主架构 | **方案 A:单遍 AST 改写 + 参数化双重校验** | 唯一同时满足"结构优先"与"展开后再校验"的最小方案;自定义 Query IR 留到将来 |

被明确排除的实现方式:正则/字符串文本替换做解析(用户硬约束)、`EXPLAIN` 代替解析、执行 SQL 来校验、cube measure 当列展开、多跳 JOIN 自动规划。

---

## 1. 背景:语义层现状(2026-11-23 实测)

目录 `semantic_schema/`,Wren MDL 风格 YAML:

| 事实 | 值 |
|---|---|
| model | 170 个,`models/<name>/metadata.yml`,全部有 `table_reference` |
| cube | 170 个,`cubes/<name>/metadata.yml`,`base_object` 均指向已存在 model |
| relationship | 11 条,`relationships.yml`,全部 `MANY_TO_ONE`,`condition` 均为单个 `a.col = b.col` |
| view | **0 个**,无 `views/` 目录 |
| 计算列 | **0 个**,全部 model 的 `columns[].is_calculated` 均为 false;表达式只出现在 cube 的 measure/dimension(`SUM`/`AVG`/`COUNT`) |
| 物理名 | 170 个 model 的 `table_reference.catalog`/`schema` 均为空串,`table` 与 model 名完全相同(= 恒等映射) |
| 补充物理名 | `properties.full_name`:161 个三段(155 个 `aw_hive.final_szlm.*`,另有 `aw_hive.locate_db` / `aw_hive.dsp` / `aw_hive.bigworktest`),9 个两段(`final_szlm` / `dsp` / `platform`);三段末段与 model 名 100% 一致 |
| project.yml | `catalog: hf_bigdata`(标注待确认)、`schema: final_szlm`、`data_source: hive` |
| 关系引用完整性 | 11 条 condition 引用的 model/列 100% 存在 |

**冲突与文档漂移(记录,不在本迭代修复)**:
- `full_name` 的 catalog `aw_hive` 与 `project.yml` 的 `hf_bigdata` 冲突,README 也标注 catalog 未确认。
- README 声称 165 model / 165 cube / 无 relationship,布局章节又写 77 model / 11 view / 58 cube / 61 relationship;与实物(170 / 170 / 0 view / 11 relationship)不一致。knowledge 文档中引用的 `view_*` 对象均不存在。
- README 注明:元数据系统只提供字段清单,**无法抽样验证字段真实分布**,所有主键判定为人为硬编码。

工程现状:仓库根除 `semantic_schema/` 外没有任何代码,无 `pyproject.toml` / `package.json`,**不是 git 仓库**。Python 3.11.9 + PyYAML 6.0.3 已装,`sqlglot` 未装。

---

## 2. 目标与非目标

**目标**:离线、纯函数的「模型 SQL → 物理 SQL」编译器。输入 Agent 写的单条 SELECT(语义层 model 名、语义列、无 `ON` 的 relationship JOIN),输出二选一:

- `ok: true` + 一条可在 Hive/Spark 上执行的物理 SQL + warnings + 展开轨迹;
- `ok: false` + 结构化错误 JSON(`phase` / `error` / `hints`),供 Agent 自我纠正。

**硬约束**(全程):不连数据库、不执行 SQL、不用 `EXPLAIN`、不用正则或字符串替换做解析;所有中间产物是 sqlglot AST 或 dataclass。

**本迭代纳入**:单条 SELECT;表/列别名;WHERE / GROUP BY / HAVING / ORDER BY / LIMIT;聚合函数;CTE 与派生表(靠 sqlglot scope 递归);ON-less `JOIN` 的单跳关系展开;计算列与视图的通用展开机制。

**本迭代不做**(遇到即返回 `unsupported_syntax`,不悄悄放过):多语句、DML/DDL、`UNION`/`EXCEPT`、`CROSS JOIN`、同一 model 在作用域内出现多个别名(self-join)、cube measure 当列使用、多跳 JOIN 路径规划。

**非目标**:NL→SQL 生成、执行与权限、行级过滤、知识/规则/术语注入、真实 DB schema 校验。

---

## 3. 架构与数据流

### 3.1 模块边界

包位于仓库根 `sql_compiler/`,每个模块单一职责:

| 模块 | 做什么 | 对外的东西 | 依赖 |
|---|---|---|---|
| `layer.py` | 加载 `project.yml` / `models/` / `views/`(缺目录视为空)/ `relationships.yml`;归一出 `SemanticCatalog` 与 `PhysicalCatalog`;加载期自检 | `load_layer(root) -> LoadResult(layer, warnings, errors)` | PyYAML |
| `models.py` | `SemanticLayer` / `PhysicalTable` / `Model` / `CalculatedColumn` / `View` / `RelationshipEdge` / `Options` / `LoadResult` dataclass | 稳定数据结构 | 标准库 |
| `parse.py` | `parse_one(read=dialect)` + 语句形态检查 | AST 或 `parse_error` / `unsupported_syntax` | sqlglot |
| `validate.py` | **参数化校验器**:AST + catalog + policy → binding 或错误。两次运行的唯一差别是 catalog 与 policy | `ValidationResult(bindings, errors)` | sqlglot scope |
| `expand.py` | 按 binding 做 AST 节点替换,产出新 AST + 展开轨迹 | `ExpansionResult(ast, trace, errors)` | AST |
| `emit.py` | AST → SQL 字符串(`write=dialect`,`emit` 策略) | `str` | sqlglot |
| `errors.py` | 统一错误对象 → dict/JSON;difflib 模糊建议、候选枚举 | `CompileError.to_dict()` | 标准库 |
| `compiler.py` | 编排四步 | `compile_sql(model_sql, layer, options) -> dict` | 以上全部 |
| `cli.py` / `__main__.py` | argparse CLI,打印 JSON | 退出码 0/1 | compiler |

`layer.py` **不读 `cubes/`**:本迭代用不到 cube,避免无谓依赖。

### 3.2 数据流

```
model_sql (str)
  → parse(AST)                                  失败: phase=parse
  → validate(semantic catalog, policy=lenient)  失败: phase=validation → 立即返回
  → expand(AST)                                 失败: phase=expansion → 立即返回
  → emit → physical_sql (str)
  → parse(physical_sql)                          ★ 从生成的字符串重新解析,不是复用改写后的 AST
  → validate(physical catalog, policy=strict)   失败: phase=post_validation → 立即返回
  → {ok:true, physical_sql, warnings, expansions}
```

★ 是"再校验一次"的关键:只有重新解析生成出来的字符串,才能捕获 emitter 引入的引号/方言/残留语义引用问题。

### 3.3 公开 API 与选项

```python
load_layer(root: Path) -> LoadResult
compile_sql(model_sql: str, layer: SemanticLayer, options: Options) -> dict

@dataclass(frozen=True)
class Options:
    dialect: str = "hive"          # read/write dialect
    emit: str = "bare"             # bare | schema | catalog
    max_expansion_depth: int = 10  # 计算列/视图递归上限
```

`LoadResult.errors` 非空时,编译不启动,CLI 直接输出 `phase: "layer"` 的错误 JSON。

---

## 4. 语义层映射规则

### 4.1 加载与物理名归一

- model 名、列清单来自 `models/<name>/metadata.yml`;计算列 = `is_calculated: true` 且带 `expression` 的列;**非计算列**构成该表的物理列。
- `PhysicalTable(catalog, schema, table, source)`:
  - `table` 以 `table_reference.table` 为权威;
  - `catalog`/`schema` 优先取 `table_reference` 的非空值,为空时从 `properties.full_name` 反推:三段 → `(p0, p1, p2)`,两段 → `(None, p0, p1)`;
  - `full_name` 的 catalog 与 `project.yml.catalog` 不一致 → 汇总成**一条** `catalog_conflict` warning,不静默选边;
  - 同一 model 内计算列与物理列同名、或 view 名与 model 名冲突 → `semantic_layer_error`。
- `emit` 生成表名:`bare` → `table`;`schema` → `schema.table`;`catalog` → `catalog.schema.table`。`emit=catalog` 且 catalog 缺失时,输出降级为 `schema.table` 并加 `catalog_unresolved` warning,**不**拿 `project.yml` 的 `hf_bigdata` 兜底(该值本身标注待确认)。默认 `bare`:执行连接使用自己的默认库。
- 成功结果固定带一条 `unverified_physical_columns` warning:语义层列清单来自元数据 API、未经 DB 抽样验证,"物理列存在"的判定上限就是语义层本身。

### 4.2 加载期自检(语义层自己的错,不怪 Agent)

以下全部用 sqlglot 解析,不用正则:

- 计算列 `expression` 可解析成表达式 AST,且其中引用的列在同一 model 内存在(物理列或计算列);
- view 的 `statement` 可解析成 SELECT;
- relationship 的 `condition` 可解析成 `exp.EQ(Column, Column)`,两端 model 在 `models` 中、两端列在对应 model 中存在;
- `properties.full_name` 段数为 2 或 3、末段与 model 名一致。

任何缺陷 → `phase: "layer"`, `error: "semantic_layer_error"`, `hints: {file, definition, detail}`。

### 4.3 展开规则(全部 AST 节点替换)

1. **表名**:`exp.Table` → 按 `emit` 生成的物理名;别名保持不变。
2. **计算列**:引用它的 `exp.Column` 替换为 `expression` 的 AST 子树副本,加括号保证运算优先级;递归展开其中对其它计算列的引用。环 → `calc_column_cycle`(`hints.chain`),超过 `max_expansion_depth` → `expansion_depth_exceeded`。
3. **视图**:`views/<name>/metadata.yml` 的 `statement` 展开为派生表 `(<statement>) AS <alias>`;递归处理其中的 model / 计算列 / 嵌套视图。环 → `view_cycle`。当前无 view,靠合成夹具验证。
4. **relationship**:condition 解析结果存成无向直连边 `(model_a, col_a, model_b, col_b)`。对 ON-less `JOIN`:在当前 scope 的可见 model 中查与右侧 model 的直连边:
   - 恰好 1 条 → 生成 `ON alias_a.col_a = alias_b.col_b`,condition 里的 model 限定名改写成 SQL 里的实际别名;
   - 0 条 → `relationship_not_found`,`hints.available_relationships` 列出右侧 model 的所有直连边;
   - 多条 → `relationship_ambiguous`,`hints.candidates` 列出全部候选(name + condition)。
   - 显式 `ON` 原样保留,只做两侧列的引用校验,不检查是否符合已声明关系。
   - 多跳路径不规划。

### 4.4 列归属判定(第一次校验的核心)

借 sqlglot scope 逐层遍历(CTE / 派生表各自一个 scope),按 AST 文档顺序:

- 有表限定名的列 → 限定名必须解析到已知别名/model,且该列在该 model 中存在;
- 无表限定名的列 → 在当前 scope 所有来源 model 中查找:恰好 1 个命中 → 通过;多个 → `ambiguous_column`;0 个 → `column_not_found`;
- `exp.Star`(`SELECT *`、`COUNT(*)`)不参与列校验,原样保留;
- 同一 model 在同一 scope 出现多个别名 → `unsupported_syntax`(第 2 节的 self-join 限制在这里落地)。

这直接回答"某列是本表字段 / 别的表字段 / 根本不存在":后两者用 `hints.found_in`(其它 model 中的同名列)与空 `found_in` 区分。

### 4.5 第二次校验(strict policy)

输入是重新解析出来的物理 SQL AST,catalog 换成 `PhysicalCatalog`,额外禁止:

- 任何 `Join` 缺少 `ON` → `residual_semantic_reference`;
- 表/列名若是已知语义层专有构造(计算列名、view 名)却出现在物理 SQL 里 → `residual_semantic_reference`,`hints` 带触发它的展开来源;
- 其余表/列必须能在物理 catalog 中解析,否则 → `physical_table_not_found` / `physical_column_not_found`;
- 语句形态检查重跑一次:若展开生成了多语句、UNION 等不允许的形态 → `phase: "post_validation"` 的 `residual_semantic_reference`(归因为展开引入,而不是 Agent 写错)。

---

## 5. 错误契约

**统一外壳**(fail-fast:遇到第一个错误立即返回,不攒一批):

```json
{
  "ok": false,
  "phase": "parse | layer | validation | expansion | post_validation",
  "error": "column_not_found",
  "message": "人类可读一句",
  "hints": {
    "missing": "amount",
    "available": ["amt", "total_amt", "discount_amt"],
    "found_in": [],
    "suggestion": "did you mean 'amt'?"
  }
}
```

`hints` 保留用户给出的 `missing` / `available` / `suggestion` 三字段,额外增加 `found_in` 用于回答"是不是别的表里的字段"。

**成功**:

```json
{
  "ok": true,
  "model_sql": "...",
  "physical_sql": "...",
  "dialect": "hive",
  "emit": "bare",
  "warnings": [{"code": "unverified_physical_columns", "message": "..."}],
  "expansions": [{"kind": "relationship", "from": "JOIN customers", "to": "ON o.customer_id = c.id"}]
}
```

| phase | error | hints 要点 |
|---|---|---|
| parse | `parse_error` | sqlglot 原始信息 + 位置 |
| parse | `unsupported_syntax` | 实际语句类型 + 本迭代支持清单 |
| layer | `semantic_layer_error` | `file` / `definition` / `detail` |
| validation | `table_not_found` | `missing` / 相近 model 名 `available` / `suggestion` |
| validation | `column_not_found` | `missing` / 作用域内相近列 `available` / 其它 model 同名列 `found_in` / `suggestion` |
| validation | `ambiguous_column` | `candidates: [model.column]` / `suggestion`:加别名限定 |
| expansion | `relationship_not_found` | `left` / `right` / `available_relationships` / `suggestion` |
| expansion | `relationship_ambiguous` | `left` / `right` / `candidates` |
| expansion | `calc_column_cycle` / `view_cycle` / `expansion_depth_exceeded` | `chain: [...]` |
| post_validation | `physical_table_not_found` / `physical_column_not_found` / `residual_semantic_reference` | 缺失对象 + 触发它的展开来源 |

**确定性规则**(消除歧义):

- `available`:用 `difflib.get_close_matches(name, candidates, n=5, cutoff=0.5)` 计算,candidates 为**当前作用域**的列名(表名错误时为全部 model 名),同分按字典序;若无任何匹配,退化为 candidates 按字典序前 5 个,保证 Agent 总能拿到候选。
- `suggestion`:仅当最佳匹配得分 ≥ 0.6 时生成 `"did you mean '<name>'?"`,否则不出现该字段。
- `found_in`:字符串数组 `["<model>.<column>", ...]`,列出**全部 model**(排除当前 scope 已命中的)中的同名列,按字典序;无则 `[]`。
- 错误按 AST 文档顺序取第一个;同一条 SQL 重复调用必须返回完全相同的 dict(可 `json.dumps`)。所有错误对象都是纯数据,不含异常对象。

---

## 6. 测试策略

pytest,全程离线:测试中断言不发生任何 socket / DB 调用。

**夹具**

1. `tests/fixtures/semantic_min/` —— 合成语义层,照用户例子构造:
   - `orders` → 物理表 `t_order_info_2024`,列 `amt` / `total_amt` / `discount_amt` / `gross_revenue` / `tax` / `customer_id`,计算列 `net_revenue = gross_revenue - tax`;`amount` 故意不存在;
   - `customers` → `dim_customer`(`id`, `name`);
   - relationship `orders.customer_id = customers.id`;
   - 一个嵌套 view;另一张 model 中存在名为 `amount` 的列(用于测 `found_in`);
   - 缺陷夹具(分目录,避免互相污染):计算列环、view 环、多候选关系、引用不存在列的坏表达式。
2. **真实语义层冒烟**:加载 `semantic_schema/` 170 model + 11 relationship,断言 0 个 `semantic_layer_error`、warning 含 `catalog_conflict`;跑几条真实 SQL(含一条真实 ON-less JOIN)。

**用例矩阵**

| 步骤 | 关键 case |
|---|---|
| parse | 合法 SELECT;语法错 → `parse_error`;UNION / 多语句 / DML / CROSS JOIN / self-join → `unsupported_syntax` |
| validation | `SELECT amount FROM orders` → 第 5 节那份 JSON 形状(断言 `missing` / `available` / `suggestion` / `found_in`);同名列在别的表 → `found_in` 非空;歧义列 → `candidates`;计算列 / view 引用被接受 |
| expansion | `emit` 三档;`net_revenue` 在 SELECT / WHERE / GROUP BY 中展开且括号优先级正确;嵌套计算列;环 / 深度上限;view → 派生表;`FROM orders o JOIN customers c` → `ON o.customer_id = c.id`;0 / 多关系错误;显式 `ON` 不被改写 |
| post_validation | 坏计算表达式引用不存在物理列 → `phase: "post_validation"` 的 `physical_column_not_found`;残留 ON-less JOIN / 残留计算列名 → `residual_semantic_reference`;生成 SQL 能被指定 dialect 重新解析 |
| 全局 | 同一 SQL 两次结果完全一致;结果可 `json.dumps`;CLI 输出 JSON,`ok=false` 退出码 1、`ok=true` 退出码 0 |

golden SQL 断言采用**重新解析后比较 AST**(外加物理表名/ON 片段的字符串断言),不比对 sqlglot 的排版细节,避免脆弱测试。

---

## 7. 工程布局与依赖

```
data-query/
├── semantic_schema/                 # 只读,本迭代不改
├── sql_compiler/
│   ├── __init__.py  __main__.py  cli.py
│   ├── models.py  layer.py  parse.py  validate.py
│   ├── expand.py  emit.py  errors.py  compiler.py
├── tests/
│   ├── fixtures/semantic_min/...
│   ├── test_layer.py  test_parse.py  test_validate.py  test_expand.py
│   ├── test_post_validate.py  test_errors.py  test_cli.py  test_real_layer.py
├── pyproject.toml                   # sqlglot / PyYAML / pytest;Python 3.11;CLI 用 argparse
└── docs/superpowers/specs/2026-11-23-sql-compiler-iteration1-design.md
```

`sqlglot` 的具体版本:实现第一步 spike 安装后锁定到 `pyproject.toml`,不在此猜测。

## 8. 验收标准

1. `compile_sql("SELECT amount FROM orders", min_layer, Options())` 返回第 5 节示例形状的错误 JSON。
2. 修正后的 SQL(如 `SELECT net_revenue FROM orders o JOIN customers c`)在三种 `emit` 下都产出含 `t_order_info_2024`、`(gross_revenue - tax)`、`ON o.customer_id = c.id` 的物理 SQL,且第二次校验通过。
3. `pytest` 全绿,含真实语义层冒烟(0 个 `semantic_layer_error`)。
4. 全程无数据库连接、无 SQL 执行、无 `EXPLAIN`;CLI 输出可解析 JSON 且退出码符合约定。
5. `semantic_schema/` 目录内容与实现前逐字节一致。

---

## 9. 风险与开放问题

1. **sqlglot 可行性 spike(实现第一步)**:环境未安装,且"无 `ON` 的 `JOIN`"是否被接受需实测。若解析失败,备选是把 Agent 语法改为 `JOIN customers ON RELATIONSHIP` 显式标记(仍走 AST、不用正则),**必须回来找用户确认**,不擅自改需求。
2. **catalog 冲突**:`aw_hive`(full_name) vs `hf_bigdata`(project.yml),README 标"待确认"。本迭代只 warning + 可配置 `emit`,不拍板;部署方确认后再切 `emit`。
3. **语义层文档漂移**:README 数字与 11 个不存在的 view。本迭代不改 README,仅在此记录;是否修正是独立任务。
4. **第二次校验的能力上限**:恒等表名 + 未经 DB 验证的列清单,意味着它只能保证"不引入新的语义层内不一致",不能保证"真实库里真有这列"。成功结果里明确 warning。
5. **非 git 仓库**:流程要求 commit 设计文档,但当前目录不是 git 仓库。本迭代只写文件,不执行 `git init` / commit,除非用户另行要求。

## 10. 后续迭代候选(明确不在本迭代)

- 往语义层补真实计算列 / view 定义,让通用展开机制产生实际价值;
- 多跳 relationship 路径规划(BFS + 中间表别名 + 环路处理);
- cube measure/dimension 的度量选择语法与展开;
- UNION / 窗口函数 / 更广语法覆盖;
- 真实 DB schema 抽样校验(需只读查询权限);
- 接 Agent 框架、把结构化错误喂回 LLM 做自纠正闭环。

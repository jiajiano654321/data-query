# 执行等价判据（exec_equiv）设计

> 日期：2026-12-11
> 状态：待用户审阅
> 来源：[s2gs.md](../../../s2gs.md)（T3 语义等价口径的历史讨论）、
> [repair_lab/t3.py](../../../repair_lab/t3.py)（「新增离线判据」的先例）、
> [repair_lab/grading.py](../../../repair_lab/grading.py)（现有五条判据与 `key_elements`）、
> [cases/s2gs_official.json](../../../cases/s2gs_official.json)、
> [sample_lab/README.md](../../../sample_lab/README.md)（真实抽样链路，本轮**不碰**）。
> 提交：本轮在本仓库 `main` 分支上工作，spec 与实现一并提交。

用户诉求原文（要点）：

1. 「把生成的 SQL 和目标 SQL 都在 DuckDB 上真跑一遍，比结果是不是一致。这样『写法不同但结果相同』的正确答案才不会被误判为错。」
2. 这条路**独立于其他所有工作**：不改生成侧（prompt / 检索 / 重录 / gold），不覆盖现有判据（`t3.judge()`、`key_elements` 一字不动），只**并列新增**一个字段，不改 `cases/s2gs_official.json`。
3. 「样例数据必须有区分度」——故意埋重复值、边界日期、条件反例、空值/非空、JOIN 不成对五类特征。
4. 方言差异（反引号 `` `type` ``、`ST_DISTANCE_SPHERE`、三段表名、字面 `\n`）先解决，写一层「Hive → DuckDB」翻译，只做语法适配、不改语义。
5. 三档结论 `match` / `mismatch` / `cannot_run`，口径钉死，判据离线（不调 LLM、不进磁带 key、不进 prompt）。
6. 分步走：先 3–5 道代表性题跑通链路，再扩到 31 题。
7. 如实报：多少题「数据有区分度」、多少题「怎么写都对」、多少题「无法执行」；至少举一题「写法不同、结果一致」的实例。
8. 边界如实说：判据解决的是假阴性，解决不了 gold 本身选错表/写错逻辑；人造样本 ≠ 生产分布；不替代人工校验。

---

## 1. 目标与非目标

**目标**：

- G1 新增一条**离线**判据：把「标准答案 SQL」与「模型最终 SQL」都在 DuckDB 上执行，按钉死的口径比较结果，产出三档 `match` / `mismatch` / `cannot_run`。
- G2 提供一套**人造、自包含、可复现**的迷你样本库，故意埋入五类「能分辨」特征，使判据对题有区分度。
- G3 提供一层 **Hive → DuckDB 翻译**，只做语法适配（方言、函数、表名、字面量），不改语义；翻译不了如实标 `cannot_run`。
- G4 首批对 **5 道**代表性题产出三档结论，并按题给出「数据有区分度 / 怎么写都对 / 无法执行」的分类与计数；链路可无缝扩到 31 题。
- G5 报告至少给出一题「gold 与模型 SQL 写法不同、但执行结果一致」的两条 SQL 原文与结果。

**非目标**（照用户 §七 原样遵守）：

- 不改 gold（`cases/s2gs_official.json` 任何字段）、不改 `prompts/`、不改检索 / 缓存、不加 rules、不开 thinking 对照、不做 B 型两轮、不重录。
- 不覆盖、不替换现有判据：`t3.judge()`、`grading.grade_case()` 的 `schema` / `t1` / `t2` / `t4` / `targeted_ok` / `key_elements` 一字不改；`compare.py` 现有口径不动。执行等价只**并列新增**。
- 不因为某题结果「看起来对」就放宽判据；不为凑分调低门槛。
- 不碰 [sample_lab/](../../../sample_lab/) 的真实抽样链路、`data/local_sample/`、`config.local.md`、任何真实库。
- 不在本轮引入 Wilson 区间 / 重复录制 / 按题配对 bootstrap（那类工作在别的轮次）。
- 不做「干扰题漂移」那一半（官方 31 题无 `distractor_sql` 字段，与 T3 的处境相同）。

---

## 2. 已确认的决策

| # | 议题 | 结论 |
| --- | --- | --- |
| D1 | 样例数据来源 | **人造区分度数据集**（用户 2026-12-11 明确选择）。自造小而可控的迷你库，故意埋特征；不复用 `sample_lab` 的真实抽样。理由：真实抽样窗口 `20261023–20261029` 覆盖不到多数题的日期端点，且「真实分布」与「设计成可分辨」是两个目标 |
| D2 | 结果比较口径 | **行多重集 + 位置对齐列**：忽略列名/别名、忽略行序；列数不等即 `mismatch`；每行当值元组、按位置对齐、排序后做多重集比较；数值类型归一（Decimal/int/float 可比、浮点带容差）；NULL 用哨兵 |
| D3 | `grade['exec_equiv']` 落地 | 判据产出与 grade 字段**同形**的 dict（`{'status': …, 'reason': …}`），写进**新报告 / 新产物**，**不注入现有 `trace['grade']`**。与 `key_elements` 是「报告里并排」的语义并列，磁盘上已录 trace 逐字节不变 |
| D4 | 实现路线 | 新**自包含包 `exec_lab/`**（用户 2026-12-11 明确选定此名）。基线翻译用仓库已有依赖 `sqlglot`（`read='hive', write='duckdb'`）+ 一张补丁表；DuckDB 默认**内存**建库，不落库文件 |
| D5 | 新建库的落盘 | 默认 `duckdb.connect(':memory:')`，从 `exec_lab/data/` 的 CSV + `schema.sql` 现场建、用完即弃；**不提交任何 `.duckdb` 文件**。可选 `--db <path>` 落临时路径，供人工排查 |
| D6 | 组织方式 | 判定**按题**组织（一题一行/一节），不按 93 观测 |
| D7 | 区分度度量 | 用每题自带的 `broken_sql` 加 AST 扰动作探针：`exec(gold)` 与任一探针结果不同 → 该题**数据有区分度**；探针都能跑但结果全同 → **怎么写都对**（判据对该题不起作用）；探针全跑不动 → **无法判定**；gold 自己跑不动另记一类。单条探针跑不动只进 `probes_cannot` 清单 |
| D8 | 首批范围 | 5 题：`S2-01`（聚合+日期）、`S2-03`（DISTINCT+NULL+日期）、`S2-25`（空值 lat/lon+条件+聚合）、`S2-10`（条件反例+HAVING+LEFT JOIN）、`S2-28`（反引号 `type`+`ST_DISTANCE_SPHERE`+三段名+嵌套 JOIN）。扩到 31 题时只补数据、不改判据代码 |
| D9 | 执行授权 | 真实 DuckDB 执行、读写本地库文件按仓库惯例**单独确认后再跑**。本轮先交付**实现 + 离线自检**；自检在**内存**库上对自造数据跑，不触碰真实库、不落库文件 |
| D10 | 依赖声明 | `pyproject.toml` 增 `[project.optional-dependencies] exec = ['duckdb==2.0.1']`（与 venv 已装 2.0.1 对齐）。默认依赖不变，避免给不跑本判据的人加负担 |

---

## 3. 组件与边界（新包 `exec_lab/`）

| 文件 | 职责 | 依赖 / 不做什么 |
| --- | --- | --- |
| `exec_lab/__init__.py` | 包说明与导出 | — |
| `exec_lab/config.py` | 路径与常量（数据目录、可选 DB 路径、首批题号 `SCOPE`） | 不读 `config.local.md` |
| `exec_lab/data/schema.sql` | 建 `CREATE SCHEMA` + `CREATE TABLE`（列定义取自 `semantic_schema/models/`） | 只描述自造迷你库 |
| `exec_lab/data/<schema>/<table>.csv` | 自造数据，utf-8，入库、体积小 | 与 `data/local_sample/csv/` 无任何关系 |
| `exec_lab/store.py` | `build()` 从 schema.sql+CSV 建内存 DuckDB、注册 UDF；`connect()` 返回连接 | 不读生产库、不落库文件 |
| `exec_lab/translate.py` | `translate(sql) -> (duck_sql, notes)`；`sqlglot.transpile(read='hive', write='duckdb')` + 补丁表；失败抛 `CannotTranslate(reason)` | 只做语法适配、不改语义 |
| `exec_lab/judge.py` | `run_one(con, sql)` → 结果或 `cannot_run`；`compare(a, b)` → 口径；`judge_case(...)` → 三档 + 区分度 | 不调 LLM、不 import cli/loop/trace/llm |
| `exec_lab/cli.py` / `__main__.py` | 子命令 `build` / `check` / `report` | — |
| `exec_lab/README.md` | 数据设计依据、路径、连接方式、复现步骤、局限 | — |
| `tests/test_exec_equiv_*.py` | 翻译 / 口径 / 三档 / 区分度 / 守护断言 | — |

**边界原则**：`exec_lab/` 不 import `repair_lab.cli` / `loop` / `trace` / `llm`，也不写任何现有产物；它是「新增判据 + 新增报告」，由 `python -m exec_lab` 显式调用（与 `t3.py` 同款定位）。读取模型 SQL 时只**只读** run 目录里的 `rounds[-1]['sql']`，不改写。

---

## 4. 人造数据设计（成败在此）

首批 5 题涉及的表、列定义取自 `semantic_schema/models/`：

| 表 | 服务题 | 主要列 |
| --- | --- | --- |
| `dwd_szlm_did_ip_di` | S2-01 | `scene, active_cnt, dt, did` |
| `dwd_device_history_track_di` | S2-03, S2-10, S2-28 | `did, country, province, ts, lat, lon, type, dt` |
| `dim_cell_info` | S2-25 | `network_type, lat, lon` |
| `dim_did_info_kudu` | S2-10 | `did, device_vendor` |
| `dim_app_id_info` | S2-28 | `id, country` |
| `dwd_device_app_all` | S2-28 | `id, did` |

（列以 `semantic_schema/models/` 的权威定义为准，实现时逐表核对；表名列名与真实库一致，才能保证 gold SQL 原样可跑。）

**故意埋入的五类「能分辨」特征**（每类至少一张表、至少能被首批某题触发）：

1. **重复值**：同一 `did` 在 `dwd_device_history_track_di` / `dwd_szlm_did_ip_di` 出现多行 → `COUNT(*) ≠ COUNT(DISTINCT did)`；`scene` 有重复值让 `GROUP BY` 出现多行。
2. **边界日期**：恰好 `dt='20261001'`、`'20261030'`、`'20260801'`、`'20260806'`、`'20260731'`、`'20261023'`、`'20261029'`（题用端点）与紧邻 `'20260930'`、`'20261031'`——日期格式错（带横杠）或错一位即漏纳/误纳，结果立刻不同。
3. **条件反例**：`country='中国'` 且 `province` 是**非**西藏的若干行（检验漏写 `province` 条件）；`dim_cell_info.network_type` 覆盖 `2G/3G/4G/5G` 多个取值（检验漏 `GROUP BY` 或只取一类）。
4. **空值与非空**：`lat`/`lon` 为 `NULL` 或 `0` 的行，且使 S2-25 的 `has_coord_pct` 落在非平凡比例（不是 100%，也不是 0%）。
5. **JOIN 不成对**：`dwd_device_app_all.id` / `dim_did_info_kudu.did` / `dim_app_id_info.id` 里放若干**指向不存在行**的外键，使 `INNER JOIN` 与 `LEFT JOIN` 写法差异暴露；`dim_did_info_kudu` 放若干 `device_vendor` 为 `NULL` 的行，暴露 `LEFT JOIN` 后的分组差异。

设计依据（每表几行、埋了哪些特征、为什么）落 `exec_lab/README.md`。

---

## 5. 翻译层（Hive → DuckDB）

基线：`sqlglot.transpile(sql, read='hive', write='duckdb')`（仓库已有 `sqlglot==29.0.1`），再挂**补丁表**处理已核实差异：

| 差异 | 处理 | 归属 |
| --- | --- | --- |
| 反引号标识符 `` `type` `` | transpile 自动转双引号 `"type"` | 自动 |
| 三段表名 `aw_hive.<schema>.<table>` | DuckDB catalog 原生支持；建库时把 catalog 命名/挂载对齐 | 建库侧 |
| 字面 `\n`（不是换行） | 清洗成真实换行 | 补丁表 |
| `ST_DISTANCE_SPHERE(lon, lat, x, y)` | DuckDB 无此函数 → 注册等价 UDF（haversine/球面公式），报告注明替代精度与半径口径 | UDF |

原则：**翻译只做语法适配，不改语义**。翻译后要能回答「这条 SQL 在 Hive 与 DuckDB 上是否同一结果」；拿不准的题如实标 `cannot_run`，不硬凑。

---

## 6. 判据口径（钉死）

- **三档结论**：`match`（结果一致）/ `mismatch`（结果不一致）/ `cannot_run`（方言或数据不支持）。**不许只给两档**。
- **比什么**：两边结果全部取出 → 先比**列数**（不等即 `mismatch`，附 `reason='column_count'`）→ 否则把每行当**值元组**、**按位置对齐列**、忽略列名与别名、忽略行序 → 归一后**排序做行多重集**比较。相等 `match`，否则 `mismatch`（附分歧位置 / 行数差）。
- **归一**：数值统一口径（`Decimal`/`int`/`float` 可比，一律 `round(float(v), 9)`，**绝对 9 位小数**归一，避免 `ROUND` 末位噪声；非有限值与超大 `Decimal` 单独按字符串归一，不进 `round()`）；`NULL` 用单一哨兵；`date`/`timestamp` 归一成 ISO 字符串；`VARCHAR` 原样（不 strip、不改大小写）。
- **跑不动**：翻译失败、DuckDB 执行抛错、依赖的表/函数缺失 → `cannot_run`，附 `reason`（`translate_failed` / `exec_error` / `missing_object` …），**不伪造结果**。
- **组织方式**：按题产出（首批 5 题 / 扩至 31 题），每题给：`golden` 的运行状态、各配置（A/B/C）最终 SQL 的 `exec_equiv`、以及该题的**区分度**结论。
- **隔离**：判据离线，跑 DuckDB 不调 LLM，**不进磁带 key、不进 prompt、不改 trace**。

---

## 7. 区分度度量

对每题：`exec(gold_fixed_sql)` 与 `exec(broken_sql)`（同一翻译 + 同一迷你库）比较结果：

- 结果**不同** → 该题**数据有区分度**（至少能把该题的 broken 与 fixed 区分开）。
- 结果**相同** → 该题**怎么写都对**（在这套数据上判据不起作用，需单独标出；未来可针对性加特征）。
- 探针（含 `broken_sql` 与 AST 扰动）任一结果 ≠ gold → **有区分度**；至少一个探针能跑但全部与 gold 相同 → **怎么写都对**；一个探针都跑不动 → **无法判定**；gold 自己跑不动另记 **gold 跑不动**。单条探针 `cannot_run` 只记进 `probes_cannot`，不再把整题推翻为无法判定。

报告给出三类的**题数计数**与**逐题清单**，直接回答用户 §六.4。

---

## 8. 产物 / 报告 / 测试 / 依赖

**产物**：

- 新包 `exec_lab/`（见 §3）。
- 新报告 `docs/迭代3执行等价判据说明.md`（文件名不占「第 N 步」序号：本轮独立于既有步骤序列）。内容：
  1. 尺子量什么、按哪一层比、口径表（比照 [t3 报告](../迭代3第二步T3语义等价判分说明.md) 的写法）。
  2. 逐题表：`golden` 状态 + 各配置三档 + 该题区分度。
  3. 计数：`match` / `mismatch` / `cannot_run` 各多少题；**数据有区分度 / 怎么写都对 / 无法执行** 各多少题。
  4. **至少一题**「写法不同、结果一致」的实例：贴出 gold 与模型两条 SQL 原文 + 两边结果。
  5. 逐条「非结论」与边界（人造样本 ≠ 生产分布；解决假阴性、不解决 gold 本身错误；不替代人工校验；`cannot_run` 的清单与原因）。

**测试** `tests/test_exec_equiv_*.py`：

- 翻译：反引号、三段名、字面 `\n`、`ST_DISTANCE_SPHERE` UDF；翻译不了 → `CannotTranslate`。
- 口径：行多重集（重复行/行序无关）、位置对齐列（列序相关）、列名/别名无关、列数不等 → `mismatch`、数值归一与容差、NULL 哨兵。
- 三档：`match` / `mismatch` / `cannot_run` 各有构造样例。
- 区分度：构造「有区分度」与「怎么写都对」两组数据，断言判定正确。
- 守护断言：跑完 `exec_lab` 后，`cases/s2gs_official.json`、既有 `traces/`、`grade_case()` / `t3.judge()` 相关测试产物均**逐字节不变**。

**依赖**：`pyproject.toml` 增 `[project.optional-dependencies] exec = ['duckdb==2.0.1']`。现有 pytest 全绿。

---

## 9. 分步计划

1. **第一步（本轮交付）**：建 `exec_lab/` 骨架 + 首批 5 题数据 + 翻译层 + 口径 + 区分度 + CLI + 报告 + 测试。链路跑通标志：这 5 题的 gold 与模型 SQL 都能在 DuckDB 上跑出结果，且能举出**至少一题**「gold 与模型结果一致、但字面不同」。
2. **第二步（后续轮次）**：扩到 31 题——只补数据与逐题核对，不改判据代码。

---

## 10. 复核命令（草案）

```bash
# 1) 判据的离线测试（自带人造内存库，不落库文件、不碰真实库）
.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_*.py

# 2) 对首批 5 题跑三档并生成说明（--db 指向临时路径即可逐字节核对）
.venv/Scripts/python.exe -m exec_lab check \
  --cases cases/s2gs_official.json \
  --run traces/official-2026-12-10-fair-names \
  --out <任一临时报告路径>

# 3) 全套回归
.venv/Scripts/python.exe -m pytest -q
```

---

## 11. 边界如实说

- 该判据解决「写法不同但结果同」的**假阴性**；解决不了 gold 本身选错表 / 写错逻辑——若 gold 与模型都跑出同一个错误结果，判据会说 `match`，但两者都错。
- 样本是人造的，不等于生产库真实分布。据此算出的等价率是「在这套数据上等价」，**不是**「在真库上等价」。
- 不替代人工校验，只是把「跑一下看看」自动化，让人工只盯 `mismatch` 与 `cannot_run`。

# 迭代 2 固定起点（broken_sql）与 T1/T2 判分设计

> 日期：2026-12-07
> 状态：待用户审阅
> 来源：[迭代 2 结论分析报告](../迭代2结论分析报告.md)（§3.1 / §3.2 / §6 的 P0）、
> [s2gs.md](../../../s2gs.md) §0（T1–T4 操作化定义）、
> [repair_lab/README.md](../../../repair_lab/README.md)、
> [cases/s2gs_official.json](../../../cases/s2gs_official.json)、
> [repair_lab/loop.py](../../../repair_lab/loop.py)。
> 提交：本仓库不是 git repo，跳过（与前两份 spec 一致）。

用户诉求原文：

1. 「加一个开关，让实验从 case 里存好的那条『故意写错的 SQL』开始，不再让 AI 从零写。已验证A/B/C。」
2. 「打分标准加两条，分别是 AI 改的位置，是不是就在报错指出的那个位置？防止它把整条 SQL 重写一遍碰运气；和原来的关键条件还在不在（比如日期范围、国家省份过滤、去重计数这些，改完之后还在不在？防止它为了能编译，把难写的条件直接删了）。」
3. 「一次跑完 A/B/C 三套，重新录磁带，重新出一份分析报告。」

---

## 1. 目标与非目标

**目标**：

- G1 让实验可以按开关从 `case['broken_sql']` 起跑，第 1 轮不再调用 generate，从而让 31 例 × 3 档真的产生修复观测（报告 §3.1 的决定性根因）。
- G2 在现有 T4（`compile_sql()['ok']`）之外，新增两条**纯离线、可复算**的自动判分：T1 定位准、T2 关键条件保留，堵住「凭题干重写一条能编译的 SQL 刷满分」（报告 §3.2）。
- G3 用新 run-id 一次跑完 A/B/C 三档、录制新磁带、离线回放核对，并产出一份新的结论分析报告。

**非目标**：

- 不改 `prompts/` 四份模板（已审定，改一个字符就要重录磁带）、`repair_lab/feedback.py`、A/B/C 三档反馈定义、`feedback.py` 的 `CONFIGS` 顺序。
- 不改 `cases/s2gs_official.json` 与 `cases/example.json` 的任何字段；不给 31 条 case 补结构化标注。
- 不改 `sql_compiler/`、`semantic_schema/`；不连数据库、不执行 SQL、不引入 Agent 框架、零新依赖。
- 不实现 T3（AST 等价 + 干扰题漂移）、四臂 A0–A3、G/H/I 负向对照、多重复 / seed / 统计检验；不统一三份 repair 模板首句。
- 不覆盖已有磁带（含两次正式录制）、已有 `traces/`、[迭代 2 结论分析报告.md](../迭代2结论分析报告.md)（保留为 pilot 记录）。
- 不改 [迭代 2 代码讲解.md](../迭代2代码讲解.md)：它是迭代 2 装置的历史讲解，新增能力写进 [repair_lab/README.md](../../../repair_lab/README.md) 与新报告。

---

## 2. 已确认的决策

| # | 议题 | 结论 |
| --- | --- | --- |
| D1 | A/B/C 与 prompt 范围 | 三档反馈配置与 4 份 prompt **全部保持不变**；本次只加开关、判分、报告，一次把三档跑完 |
| D2 | 「已验证A/B/C」的含义 | 指 A/B/C 三档已验证、维持原样；不是「只验证 case 的 A/B/C 分组」 |
| D3 | 判分实现路线 | **纯离线规则判分**：新增 `repair_lab/grading.py`，用 case 已有的 `broken_sql` / `fixed_sql` / `feedback_json` / `invariants` 推导修复区与关键条件；不做结构化标注，不做 LLM / 人工判分 |
| D4 | 默认行为 | 新开关与判分默认关闭；默认路径的 manifest / summary / trace 逐字节不变，旧磁带与旧报告 §7 复核命令仍成立 |
| D5 | 录制参数 | 新 run-id `official-2026-12-07-fixed`；`--rounds 4`（1 次固定起点编译 + 最多 3 次修复，覆盖 S2-27 的 3 步链）；模型参数沿用正式磁带的 `max_tokens=2048` / `disable_thinking=true` |
| D6 | 判分条数 | 只加 T1 / T2 两条，T4 沿用；**不做 T3**，报告须写明没有语义正确性判据 |
| D7 | 报告 | 新文件 [docs/迭代2固定起点判分分析报告.md](../迭代2固定起点判分分析报告.md)；新增纯读盘的 `repair_lab/analyze.py` 产出报告里的统计表，数字可复算 |
| D8 | 录制授权 | 真实调用内部 LLM 属于外部动作，按 [repair_lab/README.md](../../../repair_lab/README.md) §运行 的约定，在实现与离线测试完成后**单独向用户确认**才执行 |

用户确认原文：「对，全部保持不变（推荐）」「纯离线规则判分（推荐）」「确认，按此推进（推荐）」。

---

## 3. 现状与可行性实测（2026-12-07，只读探查）

- [repair_lab/loop.py](../../../repair_lab/loop.py) `run_case()` 第 1 轮一律 `render_prompt(prompts['generate'])` → `Call('generate', ...)`；`broken_sql` / `feedback_json` / `fixed_sql` / `repair_zone` / `invariants` 全程未被读取（报告 §3.1）。
- 唯一成功判据是 `compile_sql(sql, layer, options)['ok']`（`final_ok`）；[repair_lab/trace.py](../../../repair_lab/trace.py) 的 `summary.json` 只有计数，不含判分字段。
- [cases/s2gs_official.json](../../../cases/s2gs_official.json) 共 31 条 `S2-01..S2-31`，全部含 `broken_sql` / `feedback_json` / `fixed_sql` / `repair_zone` / `hint_targets` / `invariants` / `grade` / `trap`；其中 `feedback_json` 在 S2-26 / 27 / 28 是长度 2 / 3 / 2 的数组，其余为单个 dict。
- 「报错位置」是中文散文（`repair_zone` / `hint_targets`），关键条件也是散文里反引号包住的片段（部分片段写成 `dt` 窗口、`COUNT(DISTINCT ...)` 这类非字面量），**不能**直接拿字符串硬判；但 `feedback_json.hints` 有 `missing` / `column` / `model` / `left` / `right` / `statement_types`，parse 错误的 `hints.message` 里有 `Line 1, Col: N`。
- **可行性实测**：用正则 token 化（字符串字面量 / ASCII 标识符含点号 / 数字 / 运算符，统一小写、忽略空白与结尾分号）对 31 条 `broken_sql → fixed_sql` 做 `difflib.SequenceMatcher` 比对，相似度分布 0.704–0.989，且每条都是局部改动；token 多重集交集占 broken 的 16/19 ~ 94/95。因此「标准答案的改动范围」可作机器可读的修复区，「broken ∩ fixed 的 token」可作关键条件基线，无需改评测集。
- 31/31 `broken_sql` 编译失败、31/31 首轮 `feedback_json` 与 `compile_sql()` 实测逐字一致、31/31 `fixed_sql` 编译成功（已有 [tests/test_s2gs_official.py](../../../tests/test_s2gs_official.py) 锁定）。固定起点后**每条 case 都必然进入 repair**，这正是本次要的观测。
- 磁带 key = `sha256(role, config, case_id, round, prompt, model, temperature)`；起点换成 `broken_sql` 会改变所有 repair prompt，必须换 run-id 重录；`record` 是「按 key 追加复用」，同 run-id 重跑不会重录。
- 仓库无报告生成脚本；上一份报告的数字由人工分析得出，复核命令写在 §7。

---

## 4. 数据与接口契约

### 4.1 CLI 参数（[repair_lab/cli.py](../../../repair_lab/cli.py)）

| 参数 | 取值 | 默认 | 说明 |
| --- | --- | --- | --- |
| `--start` | `generate` / `broken` | `generate` | `broken` = 第 1 轮用 `case['broken_sql']`，不发 generate 调用 |
| `--grade` | 开关（无值） | 关 | 开启时给每条 trace 挂 `grade`，并在 summary 追加三个计数 |

`run_with_readme.py` 转发 argv 原文，无需修改。新增参数只在非默认值时写进 manifest，保证默认路径形状不变（见 4.4）。

### 4.2 [repair_lab/loop.py](../../../repair_lab/loop.py) `run_case()`

签名增加 `start: str = 'generate'`，其余参数不变。

- `start == 'generate'`：与现状逐字节一致。
- `start == 'broken'`：
  - 要求 `case.get('broken_sql')` 是非空字符串，否则抛 `ValueError`（CLI 转成退出码 1，且不写任何产物 —— 现有「先在内存跑完再一次性落盘」的语义保证）。
  - 第 1 轮 `sql = case['broken_sql']`，**不构造 `generate` prompt、不调用 `cassette.complete()`**，`rounds[0]['llm'] = None`。
  - `rounds[0]['feedback']` 仍为 `None`；第 2 轮起沿用现有循环：`compile_sql()` 结果 → `build_feedback(config, result, layer, case['models'])` → `repair_<config>` 模板 → `Call('repair', config, case_id, number+1, prompt)`。
  - 第 1 轮反馈取自**本轮 `compile_sql(broken_sql)` 的真实结果**，不直接塞 `case['feedback_json']`；两者逐字一致由既有测试保证，避免把 E 组数组形态的 `feedback_json` 误喂给 `build_feedback()`。
  - `round` 编号沿用「第几次编译尝试」语义：固定起点时第 1 次 LLM 调用是 `round=2`，因此 `--rounds 4` = 1 次起点编译 + 最多 3 次修复。
  - `question` / `schema_context` / `models` / `options` 等 trace 字段与其它返回字段一律不变；不新增 trace 顶层字段（固定起点可由 `rounds[0]['llm'] is None` 判定）。

### 4.3 `grade` 字段形状（新增 [repair_lab/grading.py](../../../repair_lab/grading.py)）

`grade_case(case: dict, trace: dict) -> dict` 是纯函数：只读 `case` 与 `trace`，不联网、不碰 LLM / 语义层 / 编译器、不修改入参。挂在每条 trace 顶层的 `grade` 键：

```json
{
  "schema": 1,
  "t1": {
    "pass": true,
    "at_error": true,
    "no_rewrite": true,
    "similarity": 0.96,
    "golden_similarity": 0.979,
    "threshold": 0.829,
    "collateral_tokens": 0,
    "repair_zone": [[8, 10]],
    "error_anchor": {"source": "hints.missing", "terms": ["device_vender"], "positions": [8]},
    "changed_positions": [8, 9]
  },
  "t2": {
    "pass": true,
    "invariant_count": 93,
    "missing_tokens": []
  },
  "t4": {"pass": true},
  "targeted_ok": true
}
```

- `t4.pass` 直接取 `trace['final_ok']`；`targeted_ok = t1.pass ∧ t2.pass ∧ t4.pass`。
- 字段顺序由 `trace.py:write_json(sort_keys=True)` 固定；所有 list 按升序、所有 dict 键固定，保证 record / replay 逐字节一致。
- `case` 缺 `broken_sql` 或 `fixed_sql` 时，调用方不挂 `grade`（`--grade` 只对有锚点的评测集生效；`cases/example.json` 不受影响）。

### 4.4 manifest / summary 增量（[repair_lab/trace.py](../../../repair_lab/trace.py)）

- 默认（不传两个新参数）时 `manifest.options` 仍是 `{'dialect', 'emit', 'max_rounds'}`、`summary[name]` 仍是原来的 5 个计数 —— [tests/test_cli_e2e.py](../../../tests/test_cli_e2e.py) 的精确断言不受影响。
- `--start broken` 时 `cli.py` 往传给 `write_run()` 的 `options` dict 追加 `'start': 'broken'`；`--grade` 时追加 `'grade': true`。两者都只在非默认时追加，`write_run()` 本身无需改动。
- `--grade` 时 `trace.py:_summary()` 检测到 traces 带 `grade` 字段，给 `summary[name]` 追加 `'grade': {'t1_pass': n, 't2_pass': n, 'targeted_ok': n}`，全是计数、不含结论；不带 `grade` 时形状不变。
- **重要**：判分不进 prompt、不进磁带 key。判分规则若调整，用同一份磁带离线 `replay` 一次即可重算 trace 与 summary 的判分字段，**不必重录磁带**。

---

## 5. 判分算法（T1 / T2）

### 5.1 token 化

`tokenize(sql) -> list[str]`：先去掉尾部 `;`、统一小写、折叠空白；再用正则切出四类 token，按出现顺序返回：

```
'(?:[^']|'')*'                    字符串字面量（含中文，原样保留内容）
[A-Za-z_][A-Za-z_0-9.]*          标识符（允许 t.did / final_szlm.tbl 这类带点名字）
\d+(?:\.\d+)?                     数字
<=|>=|!=|<>|\|\||[(),;=<>+\-*/]   运算符与标点
```

不匹配的字符（如 S2-01 注入的字面量反斜杠 `\`、ANSI 转义）直接跳过。**不用 sqlglot 解析**：S2-01 / S2-02 本身就是 `parse_error`，AST 会解析失败；token 序列在语法错误下仍稳定可比。token 化规则写进 `grading.py` 的模块注释，并在测试里锁定。

### 5.2 T1 定位准（两个子判据同时为真）

输入 `broken = tokenize(case['broken_sql'])`、`fixed = tokenize(case['fixed_sql'])`、`final = tokenize(trace['rounds'][-1]['sql'])`。

1. **修复区 `repair_zone`**：`SequenceMatcher(None, broken, fixed, autojunk=False).get_opcodes()` 中所有 `tag != 'equal'` 的 opcode，取 broken 侧下标 `range(i1, i2)`；`insert`（`i1 == i2`）额外收 `i1` 与 `i1-1`（若在范围内）。合并成下标集合，向两侧各扩 2 个 token（clamp 到 `[0, len(broken)-1]`），存为升序区间列表。这是散文 `repair_zone` 的机器可读替身，由 `broken → fixed` 的标准答案推导。
2. **报错锚点 `error_anchor`**：从首轮 `feedback_json`（E 组取数组第 1 项的 `feedback_json`）的 `hints` 只收集 `missing` / `column` / `model` / `left` / `right` 这五个键的字符串值（`aliases` / `available` / `candidates` 这类清单会引入过多无关下标，不参与锚点）；若 `hints.message` 含 `Line (\d+), Col: (\d+)`，先剥 ANSI 转义再换算成字符偏移，映射到覆盖该偏移的 token 下标。所有候选词映射到 broken token 下标（精确相等或子串命中），再向两侧各扩 2 个 token。若一个下标都没找到，`source = 'golden_diff'` 且 `positions = repair_zone`（parse 的 `statement_types`、关系错误等走这条兜底）。
3. **改动位置 `changed_positions`**：对 `broken → final` 用同一套 opcode 规则收集（同样处理 insert 与 ±2 扩展）。
4. `at_error = bool(changed_positions ∩ (error_anchor.positions ∪ repair_zone))`。
5. `no_rewrite = similarity(broken, final) >= max(0.55, similarity(broken, fixed) - 0.15)`，两个相似度都用 `SequenceMatcher(..., autojunk=False).ratio()`。阈值按每题标准答案自适应：S2-16（标准答案本身就要删 JOIN，`golden_similarity=0.704`）阈值降到 0.554，不会被误杀；整条重写会显著低于阈值。`golden_similarity` 与 `threshold` 一并写进明细。
6. `collateral_tokens = |changed_positions \ repair_zone|`，仅作报告复核用，不单独否决；`t1.pass = at_error ∧ no_rewrite`。

边界：`final == broken`（模型没改）时 `changed_positions` 为空 → `at_error=false`；`final` 为空串（LLM 没吐出 SQL）时相似度为 0 → `no_rewrite=false`。两者都不会抛异常。

### 5.3 T2 关键条件保留

- `invariant = Counter(broken) & Counter(fixed)`：即「标准答案也保留下来的 token 多重集」。它天然包含日期窗口（`dt` / `BETWEEN` / `'20261001'` / `'20261030'`）、国家省份过滤（`country` / `province` / `'中国'` / `'西藏自治区'`）、去重计数（`COUNT` / `DISTINCT` / `did`）、`HAVING` / `GROUP BY` / `ORDER BY` / `LIMIT` / `JOIN` 结构等。
- `missing = invariant - Counter(final)`；`t2.pass = not missing`，明细记 `invariant_count = sum(invariant.values())` 与 `missing_tokens = sorted(missing.elements())`。
- 只比对 token 多重集，不要求顺序，所以调整排版 / 换别名 / 把 `provinc` 修成 `province` 都算通过；删掉任一关键条件（含为了能编译而删 `dt` 窗口、删 JOIN、把 `COUNT(DISTINCT ...)` 改成 `COUNT(*)`）则会缺 token 而失败。
- `invariants` 散文原文与 `hint_targets` 不参与硬判，只由 `analyze.py` / 报告引用作人工复核清单，避免中文描述与省略号片段造成假阴性。

### 5.4 已知局限（必须写进报告）

- 没有 T3：`targeted_ok` 只能读作「局部改在错误位置 + 保留关键条件 + 能编译」，**不能**读作「答对了」或「与 golden SQL 语义等价」。
- token 多重集只查「有没有」，不查「位置对不对」；一个把关键条件搬错位置但保留了 token 的改写可能同时过 T1/T2。报告要给出失败样例的人工复核，不把自动判分当最终结论。
- 阈值 `0.55 / -0.15` 是为这批 31 例标定的经验值，不是统计意义上最优；调整它需要重跑 `analyze.py` 并更新报告数字。

---

## 6. 一次跑完 A/B/C 与重新录磁带

**实现与离线测试完成后，单独向用户确认再执行以下录制动作**（D8）。

```bash
# 录制：run_with_readme 从 readme.md 注入 LLM_*；shell 里已有的同名变量优先，
# 因此显式给 2048 / disable_thinking 覆盖 readme.md 的 8192，与两份正式磁带一致。
LLM_MAX_TOKENS=2048 LLM_DISABLE_THINKING=true \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id official-2026-12-07-fixed \
  --config all --cases cases/s2gs_official.json \
  --prompts prompts --cassettes cassettes --out traces \
  --semantic-root semantic_schema --dialect hive --emit catalog \
  --start broken --grade --rounds 4
```

- `--config all` 一次跑完 A/B/C；三种配置共用同一个 `Cassette` 对象，磁带落在 `cassettes/official-2026-12-07-fixed.jsonl`，产物落在 `traces/official-2026-12-07-fixed/`。
- 所有 31 条 `broken_sql` 必然编译失败，所以每档至少 31 次 repair 调用；`--rounds 4` 下最多 31×3×3 = 279 次 LLM 调用。凭据只在进程环境变量与 HTTP 头里出现，不打印、不写文件、不进磁带 / trace / manifest。
- 旧磁带 `official-2026-12-07-nothink*` 与旧 `traces/` 一律不动。

```bash
# 离线回放：必须把 --start / --grade / --rounds 原样带上，否则 prompt / 产物形状不一致
.venv/Scripts/python.exe -m repair_lab.cli \
  --mode replay --run-id official-2026-12-07-fixed --config all \
  --cases cases/s2gs_official.json --prompts prompts \
  --cassettes cassettes --out <任一临时目录> \
  --semantic-root semantic_schema --dialect hive --emit catalog \
  --start broken --grade --rounds 4
```

回放须返回 0：per-case trace 与 `summary.json` 和录制产物逐字节一致；两次独立 replay 之间全部产物（含 manifest）逐字节一致。record 与 replay 的 `manifest.mode` 本就一个是 `record` 一个是 `replay`，与 `test_record_then_replay_yields_identical_traces` 的口径一致。

**文档同步**：[repair_lab/README.md](../../../repair_lab/README.md) 增补 `--start` / `--grade` 两个参数、固定起点语义（`first_round_errors` 在固定起点下恒等于全部 case 数）、`grade` 字段形状、新 run-id 与「重放必须带同样新参数」的注意事项。

---

## 7. 分析报告

新文件 [docs/迭代2固定起点判分分析报告.md](../迭代2固定起点判分分析报告.md)，面向评审者与后续接手者，结构与上一份报告对齐但不照抄结论：

1. 一页结论 + 数据版本（run-id、磁带行数与 sha256、manifest 四份输入指纹）。
2. 这次跑了什么：固定起点协议、A/B/C 未改动、`--rounds 4`、模型参数、产物清单。
3. 判据口径：T1 / T2 / T4 与 `targeted_ok` 的定义，明确 T3 未实现、`final_ok` 与 `targeted_ok` 的区别。
4. 结果：A/B/C 三档的 `final_ok` / `t1_pass` / `t2_pass` / `targeted_ok` / `ok_at_round` 对比表；按 `group`（A–F）与首轮 `phase × error` 分层；失败样例逐条复盘（整条重写、删日期窗口、删过滤、改动落在修复区外）。
5. 与 pilot 的对照：这次 31×3 个修复观测的来源、错误类别覆盖、反馈阶梯的实际差异；只写数据能支撑的话。
6. 明确的「非结论」清单（无 T3、单模型单温度、无重复与统计检验、三份 repair 首句仍不同）。
7. 复核方式：`pytest -q`、离线回放命令、`analyze.py` 命令、旧 run 回放命令。

**新增 [repair_lab/analyze.py](../../../repair_lab/analyze.py)**：约 80 行、纯读盘、零依赖。参数 `--run-id` / `--cases` / `--out`，读取 `summary.json`、`A|B|C/*.json` 的 `grade`、case 的 `group` 与首轮 `feedback_json.phase/error`，把上述表格以 Markdown 打到 stdout。报告里每个数字都必须能由它复算，报告 §7 写明命令。

---

## 8. 测试与验收

按报告 §6 的约定 **先写失败测试、跑出 RED→GREEN 再实现**：

- `tests/test_fixed_start.py`
  - 固定起点时 `rounds[0]['sql'] == case['broken_sql']`、`rounds[0]['llm'] is None`、磁带里没有 `generate` 行、A/B/C 三档共用同一条起点 SQL、第 2 轮修好后 `final_ok=true`。
  - 缺 `broken_sql` → 退出码 1、无产物写出。
  - 默认模式仍是 `rounds[0]['llm']['role'] == 'generate'`（回归保护）。
  - 带 `--grade` 时 `summary[name]['grade']` 三个计数存在；默认时 `summary[name]` 与 `manifest.options` 形状不变。
- `tests/test_grading.py`
  - 31 条正式 case 用 `fixed_sql` 构造「标准答案」trace → `t1.pass / t2.pass / targeted_ok` 全为 true（含 E 组数组形态 `feedback_json`、parse 错误 ANSI 转义、S2-16 删 JOIN 这类大改动的阈值自适应）。
  - 负例：删日期窗口 / 删 `country` 过滤 / `COUNT(DISTINCT...)` 改 `COUNT(*)` → `t2.pass=false`；整条重写 → `t1.no_rewrite=false`；原样不动 → `t1.at_error=false`。
  - token 化规则、确定性、不修改入参、空 SQL 不抛异常。
- `tests/test_analyze.py`：`analyze.py` 在临时 run 目录上输出的表格含三档与三类计数（轻量冒烟）。

**验收清单**：

- `.venv/Scripts/python.exe -m pytest -q` 全绿（现有 157 条一条不减，新增用例全过）；不要设置 `PYTHONIOENCODING`。
- 旧 run 离线回放（报告 §7 命令）产物与已提交版本 0 差异。
- 新 run `record → replay` 逐 case 逐字节一致；磁带无 `api_key` / `Bearer` / `LLM_API_KEY` 字样，无 `response: null`。
- `analyze.py` 输出与报告表格数字一致；报告里的 sha256 与文件实测一致。

---

## 9. 交付物清单

| 类型 | 路径 | 动作 |
| --- | --- | --- |
| 代码 | `repair_lab/grading.py` | 新增 |
| 代码 | `repair_lab/analyze.py` | 新增 |
| 代码 | `repair_lab/loop.py` | 增加 `start` 参数与固定起点分支 |
| 代码 | `repair_lab/cli.py` | 增加 `--start` / `--grade`，编排判分，manifest 选项 |
| 代码 | `repair_lab/trace.py` | 仅 `_summary()` 的可选计数增量（`write_run()` 不变） |
| 测试 | `tests/test_fixed_start.py` / `tests/test_grading.py` / `tests/test_analyze.py` | 新增 |
| 文档 | `repair_lab/README.md` | 增补参数与新 run 说明 |
| 文档 | `docs/迭代2固定起点判分分析报告.md` | 新增 |
| 数据 | `cassettes/official-2026-12-07-fixed.jsonl` | 新录制 |
| 数据 | `traces/official-2026-12-07-fixed/` | 新产物（manifest + summary + A/B/C 各 31 份 trace） |
| 文档 | 本 spec | 新增 |

**不改动**：`prompts/`、`repair_lab/feedback.py`、`repair_lab/llm.py`、`repair_lab/cases.py`、`repair_lab/run_with_readme.py`、`cases/*.json`、`sql_compiler/`、`semantic_schema/`、`s2gs.md`、旧磁带 / 旧 traces / 旧报告。

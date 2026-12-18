# 结构化错误 JSON 定向修复实验装置(迭代 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 `data-query/` 下建一套纯 Python、可录制可离线回放的闭环实验装置,用 `generate → compile → 失败则把错误喂回 LLM → 再 compile`(最多 3 次编译尝试)验证「编译器返回的结构化错误 JSON 能否让 LLM 定向修复错误 SQL」,并让同一批 case 在 A/B/C 三种反馈配置下产出可对比的 trace。

**Architecture:** Cassette-first。所有 LLM 调用收敛到 `complete(prompt) -> str` 这一个缝;record 模式把每次调用写成 JSONL 磁带,replay 模式只查磁带、不联网、不需要凭据。A/B/C 共用同一份 generate 调用(key 不含 config),只有 repair prompt 与 `{feedback}` 内容不同;`compile_sql()['ok']` 是唯一成功判据。

**Tech Stack:** Python 3.11 / 标准库 `urllib.request`、`hashlib`、`json`、`argparse` / 复用 `sql_compiler`(sqlglot 29.0.1 + PyYAML 6.0.3)/ pytest 9.0.3。**零新增依赖**。

**Status:** 2026-12-05 已按本计划实现完毕,复选框与实测输出记录了落地状态。全量 `145 passed`,`sql_compiler/` 与 `semantic_schema/` 前后哈希差 0。尚未调用过真实 LLM 端点。

---

## 前置约定(所有 Task 都适用)

- 仓库根:`E:/trae_projects/data-query`,以下路径均相对该根。
- 测试命令统一用 `.venv/Scripts/python.exe -m pytest ... -v`。
- **Commit 步骤约定**:当前工作区不是 git 仓库,沿用迭代 1 的约定——不 `git init`、不提交。每个 Task 的 Step 5 标为 `skipped (no git repo)`。
- **不要设 `PYTHONIOENCODING=utf-8` 跑全量测试**:迭代 1 的 `tests/test_cli.py` 用子进程捕获 stdout 并按 gbk 解码,设了会导致 4 个 `UnicodeDecodeError`(表现为 `r.stdout is None`)。只跑本迭代新增的测试时设它可让中文断言信息可读,全量回归必须去掉。
- `sql_compiler/` 与 `semantic_schema/` **全程只读**,动手前与收尾后各做一次哈希基线(写到仓库外的 `C:/Users/admin/AppData/Local/Temp/repair_lab_baseline.json`)。

**硬约束(用户原文)**

```
- 不改 sql_compiler/ 和 semantic_schema/。
- 不引入 Agent 框架、不连数据库、不执行 SQL。
- 新依赖先问我。
- 代码量控制在能看懂的范围，不要过度抽象。
```

**用户自留工作(用户原文)**

```
- 评测集的 case 内容
- A/B/C 三套 repair prompt 的具体措辞（这块你写完后由我来审定内容）
- 实验结论的分析
```

**流程约束(用户原文)**:`计划我确认后再实现，每完成一个模块跑一下测试给我看。`

---

## 1. 动手前的三件事:阅读结论

### 1.1 `sql_compiler.compile_sql()` 的返回结构

`sql_compiler/compiler.py:47` 的 `compile_sql(model_sql, layer, options) -> dict` 是纯函数、离线、fail-fast、确定性、不修改 `layer`;成功与失败都返回可直接 `json.dumps` 的 dict,编译失败不抛异常。六步流水线:`parse → validate_semantic → expand → emit_sql → 重新 parse 物理 SQL → validate_physical`。

```json
// 失败 (sql_compiler/errors.py:44 CompileError.to_dict)
{"ok": false, "phase": "validation", "error": "column_not_found",
 "message": "列 amount 不存在",
 "hints": {"missing": "amount", "available": ["amt"],
           "suggestion": "did you mean 'amt'?", "found_in": ["other.amount"]}}

// 成功 (sql_compiler/compiler.py:131)
{"ok": true, "model_sql": "...", "physical_sql": "...", "dialect": "hive",
 "emit": "catalog", "warnings": [...], "expansions": [...]}
```

- `phase`: `parse` / `validation` / `expansion` / `post_validation` / `layer`。
- 错误码:`parse_error`、`unsupported_syntax`、`table_not_found`、`column_not_found`、`ambiguous_column`、`relationship_not_found`、`relationship_ambiguous`、`view_cycle`、`calc_column_cycle`、`expansion_depth_exceeded`、`physical_table_not_found`、`physical_column_not_found`、`residual_semantic_reference`、`semantic_layer_error`。
- `hints` 常见键:`missing`、`available`、`suggestion`、`found_in`、`candidates`、`chain`、`left`、`right`、`available_relationships`、`origin`、`source`、`aliases`、`definition`、`detail`。
- `errors.candidate_hints()` 先对候选池排序去重,`available` 最多 5 个,只有最相近项相似度 `>= 0.6` 才给 `suggestion`;因此错误 dict 逐字节稳定,适合直接当反馈喂给 LLM。
- `Options(dialect='hive', emit='catalog', max_expansion_depth=10)`。**实测默认 `emit` 是 `catalog`**,不是迭代 1 设计文档里写的 `bare`;测试夹具用 `Options(emit='bare')`。
- `load_layer(root, dialect='hive') -> LoadResult(layer, warnings, errors)`;`errors` 非空时 `layer is None`。

### 1.2 `semantic_schema/` 有哪些对象

Wren MDL 风格 YAML:`project.yml`、`models/<name>/metadata.yml`、`cubes/<name>/metadata.yml`、`relationships.yml`、`README.md`、`knowledge/`。

- 实测加载结果:**170 个 model、2705 列、11 条 relationship、0 个 view、0 个计算列**;`cubes/` 有 170 个目录但 `sql_compiler/layer.py` 明确**不读取** `cubes/`,不能把 cube 的 measure/dimension 当可用列。
- `SemanticLayer`(`sql_compiler/models.py:164`)提供 `models` / `views` / `relationships` / `project_catalog` / `project_schema` / `warnings`,以及 `semantic_columns()` / `physical_columns(emit)` / `calculated_names()`。
- `Model.columns` 含物理列 + 计算列,`Model.physical_columns` 只含物理列,`Model.calculated` 是 `{列名: CalculatedColumn(expression, ast)}`;`View` 有 `statement` / `ast` / `output_columns`;`RelationshipEdge` 有 `model_a/column_a/model_b/column_b/condition`。
- 注意:`build/lib/sql_compiler/` 是打包残留的过期短副本,不要引用。

### 1.3 `tests/fixtures/semantic_min/` 长什么样

3 个 model(`orders` 含计算列 `net_revenue = gross_revenue - tax`、`customers`、`other` 含 `amount`)、1 个 view(`v_order_summary`)、2 条 relationship(`orders_customers`、`other_customers`)。`tests/conftest.py` 提供 `min_layer`、`opts = Options(emit='bare')`、`layer_builder`、`edit`、`expand_to_sql`。

本迭代的**确定性离线修复样例**:

```python
compile_sql('SELECT amount FROM orders', min_layer, Options(emit='bare'))
# -> {"ok": false, "phase": "validation", "error": "column_not_found",
#     "message": "列 amount 不存在",
#     "hints": {"missing": "amount", "available": ["amt"],
#               "suggestion": "did you mean 'amt'?", "found_in": ["other.amount"]}}
```

修成 `SELECT amt FROM orders` 即 `ok: true`。全部单测都基于这个夹具,不需要真实 LLM。

---

## 2. 设计决策(已由用户确认)

| 编号 | 议题 | 结论 |
| --- | --- | --- |
| D1 | A/B/C 的反馈阶梯 | A = 只说「编译失败,请重写」,无错误细节;B = `json.dumps(error, ensure_ascii=False, indent=2, sort_keys=True)` 原始错误 JSON;C = B 的 JSON + 按 `hints` 从 `SemanticLayer` 反查的相关模型列清单 / `found_in` / 关系。generate prompt 三份共用;只有 repair prompt + 反馈载荷不同。 |
| D2 | LLM 接入 | **零新依赖**:标准库 `urllib.request` POST 到 OpenAI 兼容 `<base_url>/chat/completions`,`Authorization: Bearer <api_key>` 只进 HTTP 头。配置从环境变量读,凭据绝不落盘。真实录制需另行确认。 |
| D3 | 三份配置如何起步 | generate 调用的磁带 key **不含 `config`**,A/B/C 必然从同一条 SQL 起步;case 里不设 `initial_sql`;磁带是纯 JSONL,可人工审阅/改写。 |
| D4 | 「最多 3 轮」的含义 | **用户指定采用推荐解释**:3 次 `compile_sql()` 尝试 = 1 次生成 + 最多 2 次修复(最多 2 次 repair LLM 调用)。 |
| D5 | 成功判据 | 只由 `compile_sql()['ok']` 决定;`expected_physical_sql` 仅记录进 trace 供人工对照,不做 AST 等价自动判定,结论由用户分析。 |
| D6 | 回放严格性 | 严格 prompt hash:改 prompt / case / model / temperature → key 变化 → 回放抛 `CassetteMiss` 并退出码 1,必须重新录制,不悄悄复用旧答案。 |
| D7 | 上下文与语义层 | case 带 `models` 子集;`render_context()` 只渲染被选中的 model 列(含计算列)、引用它们的 view、两端都被选中的 relationship。CLI 默认 `--semantic-root semantic_schema`,单测用 `semantic_min`。 |
| D8 | 包与产物布局 | 新包 `repair_lab/`;产物 `traces/<run_id>/{manifest.json, summary.json, A/*.json, B/*.json, C/*.json}`;`run_id` 由 CLI 显式指定以保证回放落到同一目录。 |

用户确认原文:`D1、D2、D3、D5、D6、D7、D8没问题，D4用推荐的`。

---

## 3. 文件结构(先锁定边界)

| 文件 | 唯一职责 |
| --- | --- |
| `repair_lab/__init__.py` | 只有说明性 docstring,不导入任何子模块 |
| `repair_lab/cases.py` | `load_cases()` 校验并保留 case 原字段;`render_context(layer, models)` 生成确定性 schema 上下文 |
| `repair_lab/feedback.py` | `CONFIGS`、`build_feedback()`、`targeted_context()`;A/B/C 唯一差别所在 |
| `repair_lab/llm.py` | `Call` / `LLMConfig` / `Cassette` / `CassetteMiss` / `CassetteConflict` / `http_complete()` / `config_from_cassette()` |
| `repair_lab/loop.py` | `load_prompts()` / `render_prompt()` / `extract_sql()` / `run_case()` 闭环 |
| `repair_lab/trace.py` | `sha256_tree()` / `write_json()` / `write_run()` / 纯计数 summary |
| `repair_lab/cli.py` | argparse 入口 `main(argv=None, *, live=None, llm_config=None)`;record / replay 两种模式 |
| `repair_lab/README.md` | 用法、环境变量、磁带格式、复现性说明 |
| `prompts/generate.txt` | 生成模板(草稿,待用户审定) |
| `prompts/repair_A.txt` / `repair_B.txt` / `repair_C.txt` | 三套修复模板(草稿,待用户审定) |
| `cases/example.json` | 1 条基于真实 `semantic_schema` 的冒烟 case |
| `cassettes/demo.jsonl` | 合成演示磁带(`model='demo-scripted'`,**非真实 LLM 输出**) |
| `traces/demo/` | 该磁带的一次离线回放产物 |
| `tests/test_cases_context.py` | case 校验与上下文渲染 |
| `tests/test_feedback.py` | A/B/C 反馈内容 |
| `tests/test_llm_cassette.py` | 录制 / 回放 / 冲突 / 凭据隔离 / HTTP 适配器 |
| `tests/test_loop.py` | 闭环轮次、共享 generate、反馈差异、回放一致性 |
| `tests/test_cli_e2e.py` | record→replay 端到端、manifest/summary、失败路径 |

> 本计划不重复粘贴全部源码(避免与已落地文件产生两份真相);每个 Task 的 Step 3 给出该模块的契约级实现片段,完整实现以对应文件为准。

---

## 4. 数据契约

```json
// cases/*.json —— 数组;只有 id/question/models 必需,其余字段原样保留
{"id": "q_device_did", "question": "查询设备历史轨迹表中的设备唯一标识",
 "models": ["dwd_device_history_track_di"], "expected_physical_sql": null}
```

```json
// cassettes/<run_id>.jsonl —— 每行一条;不含凭据、端点、时间戳
{"key": "<sha256>",
 "call": {"role": "generate|repair", "config": null|"A"|"B"|"C",
          "case_id": "q_device_did", "round": 1, "model": "demo-scripted",
          "temperature": 0.0, "top_p": 1.0, "max_tokens": 1024,
          "prompt_sha256": "<sha256>", "prompt": "..."},
 "response": "SELECT ..."}
```

`key = sha256(canonical_json({role, config, case_id, round, prompt, model, temperature}))`,其中 `role == 'generate'` 时 `config` 强制为 `None`;canonical JSON 用 `sort_keys=True, separators=(',', ':'), ensure_ascii=False`。

```json
// traces/<run_id>/B/<case_id>.json
{"run_id": "demo", "case_id": "q_device_did", "config": "B",
 "question": "...", "models": ["..."], "expected_physical_sql": null,
 "options": {"dialect": "hive", "emit": "catalog", "max_expansion_depth": 10, "max_rounds": 3},
 "model": "demo-scripted", "temperature": 0.0,
 "rounds": [{"round": 1, "sql": "...",
             "llm": {"role": "generate", "config": null, "round": 1, "key": "...", "prompt": "...", "response": "..."},
             "feedback": null, "compile": {"ok": false, "...": "..."}}],
 "final_ok": true, "rounds_used": 2, "stop_reason": "ok"}
```

```json
// manifest.json —— 无时间戳、无结论
{"run_id": "demo", "mode": "replay", "configs": ["A", "B", "C"],
 "case_ids": ["q_device_did"], "model": "demo-scripted", "temperature": 0.0,
 "options": {"dialect": "hive", "emit": "catalog", "max_rounds": 3},
 "semantic_root_sha256": "...", "cases_sha256": "...",
 "prompts_sha256": "...", "cassette_sha256": "..."}

// summary.json —— 每个配置只有计数
{"A": {"cases": 1, "final_ok": 1, "ok_at_round": {"1": 0, "2": 1, "3": 0},
       "first_round_errors": 1, "failed_cases": []}, "B": {...}, "C": {...}}
```

`stop_reason` 取 `ok | max_rounds`。`final_ok` 等于最后一轮 `compile` 的 `ok`。

---

## 5. 三个契约级实现片段

```python
# repair_lab/feedback.py —— A/B/C 唯一的差别
def build_feedback(config: str, error: dict, layer, models) -> str:
    if config not in CONFIGS:
        raise ValueError(f'unknown config: {config}')
    if config == 'A':
        return _NO_DETAILS
    raw = json.dumps(error, ensure_ascii=False, indent=2, sort_keys=True)
    if config == 'B':
        return raw
    return raw + '\n\n' + targeted_context(error, layer, models)
```

```python
# repair_lab/llm.py —— 严格 key
def key(self, call: Call) -> str:
    payload = {
        'role': call.role,
        'config': None if call.role == 'generate' else call.config,
        'case_id': call.case_id, 'round': call.round, 'prompt': call.prompt,
        'model': self.config.model, 'temperature': self.config.temperature,
    }
    return hashlib.sha256(_canonical(payload).encode('utf-8')).hexdigest()
```

```python
# repair_lab/loop.py —— 1 次生成 + 最多 (max_rounds - 1) 次修复
for number in range(1, max_rounds + 1):
    result = compile_sql(sql, layer, options)
    rounds.append({'round': number, 'sql': sql, 'llm': llm_record,
                   'feedback': feedback, 'compile': result})
    if result['ok']:
        stop_reason = 'ok'
        break
    if number == max_rounds:
        break
    feedback = build_feedback(config, result, layer, case['models'])
    prompt = render_prompt(prompts[f'repair_{config}'], sql=sql,
                           feedback=feedback, round=number + 1, **common)
    call = Call('repair', config, case['id'], number + 1, prompt)
    response = cassette.complete(call)
    llm_record = _record(call, cassette, response)
    sql = extract_sql(response)
```

---

## 6. 执行顺序与测试门禁

> 本计划是**已执行完毕**的记录:每个 Step 3 只给契约级片段,完整实现以 §3 列出的文件为准(不在计划里复制第二份源码)。任务顺序就是实际落地顺序,每个模块跑完测试给用户看过输出后再进入下一个模块。

### Task 0: 基线 + 迭代 1 回归

**Files:** 无(只读哈希写到仓库外 temp)

- [x] **Step 1: 记录 `sql_compiler/` 与 `semantic_schema/` 的 SHA-256 基线**

```bash
.venv/Scripts/python.exe -c "
import hashlib, json, pathlib
root = pathlib.Path('.')
out = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
       for base in ('sql_compiler', 'semantic_schema')
       for p in sorted((root / base).rglob('*'))
       if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc'}
pathlib.Path('C:/Users/admin/AppData/Local/Temp/repair_lab_baseline.json').write_text(
    json.dumps(out, indent=2, sort_keys=True), encoding='utf-8')
print('baseline files:', len(out))
"
```

实测:`baseline files: 358`。

- [x] **Step 2: 确认迭代 1 全绿**

Run: `.venv/Scripts/python.exe -m pytest tests -q`
实测:`95 passed in 5.49s`。

- [x] **Step 3: Commit** — `skipped (no git repo)`。

---

### Task 1: `repair_lab/cases.py`

**Files:**
- Create: `repair_lab/__init__.py`、`repair_lab/cases.py`
- Test: `tests/test_cases_context.py`

- [x] **Step 1: 写失败测试** — 9 条用例:case 原字段保留 / 重复 id / 空 models / 只列选中 model / 计算列 / 引用选中 model 的 view / 两端都选中才有 relationship / 顺序与去重无关 / 未知 model 报错。

- [x] **Step 2: 跑测试确认红**

Run: `.venv/Scripts/python.exe -m pytest tests/test_cases_context.py -q --tb=line`
实测:`ModuleNotFoundError: No module named 'repair_lab'`,`1 error in 0.36s`。

- [x] **Step 3: 实现最小代码**

```python
def load_cases(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(data, list) or not data:
        raise ValueError('cases 必须是非空数组')
    cases, seen = [], set()
    for index, raw in enumerate(data):
        _check(raw, index, seen)
        case = dict(raw)
        case.setdefault('expected_physical_sql', None)
        cases.append(case)
        seen.add(case['id'])
    return cases

def render_context(layer, models):
    names = sorted(set(models))
    for name in names:
        if name not in layer.models:
            raise ValueError(f'unknown model: {name}')
    lines = ['可用语义对象(SQL 里表名必须写语义名,列名必须来自下面的清单):']
    for name in names:
        model = layer.models[name]
        lines.append(f'- model {name}')
        lines.append('  columns: ' + ', '.join(sorted(model.columns)))
        for calc_name in sorted(model.calculated):
            lines.append(f'  calculated {calc_name} = {model.calculated[calc_name].expression}')
    for view_name in sorted(layer.views):
        view = layer.views[view_name]
        tables = {t.name for t in view.ast.find_all(exp.Table)} if view.ast is not None else set()
        if not tables.intersection(names):
            continue
        lines.append(f'- view {view_name}')
        lines.append('  columns: ' + ', '.join(sorted(view.output_columns)))
        lines.append('  statement: ' + ' '.join(view.statement.split()))
    for rel in sorted(layer.relationships, key=lambda r: r.name):
        if rel.model_a in names and rel.model_b in names:
            lines.append(f'- relationship {rel.name}: {rel.condition}')
    return '\n'.join(lines)
```

`_check()` 校验 `id` / `question` / `models` 必需且类型正确、id 不重复、`expected_physical_sql` 为 `str | None`,完整实现见 `repair_lab/cases.py`。

- [x] **Step 4: 跑测试确认绿**

Run: `.venv/Scripts/python.exe -m pytest tests/test_cases_context.py -v`
实测:`9 passed in 0.10s`。

- [x] **Step 5: Commit** — `skipped (no git repo)`。

---

### Task 2: `repair_lab/feedback.py`

**Files:**
- Create: `repair_lab/feedback.py`
- Test: `tests/test_feedback.py`

- [x] **Step 1: 写失败测试** — 7 条用例,锚点是真实的 `SELECT amount FROM orders` 错误 dict:A 不含 `column_not_found` / `amount` / `amt`;B `json.loads(text) == error` 且等于原始 `json.dumps`;C 以原始 JSON 开头并含 `other.amount` / `amt` / `- model other`;C 的上下文不越出 case 的 model 子集;无可用 hints 的错误不崩;未知 config 报错。

- [x] **Step 2: 跑测试确认红**

Run: `.venv/Scripts/python.exe -m pytest tests/test_feedback.py -q --tb=line`
实测:`ModuleNotFoundError: No module named 'repair_lab.feedback'`。

- [x] **Step 3: 实现最小代码** — 见 §5 的 `build_feedback()`;`targeted_context()` 从 `hints` 的 `missing/found_in/available/candidates/available_relationships/chain/left/right` 收集词,按 `词首段` 反查选中 model,再输出该 model 的列清单与两端都被牵连的 relationship。

- [x] **Step 4: 跑测试确认绿**

Run: `.venv/Scripts/python.exe -m pytest tests/test_feedback.py -v --tb=short`
首轮 `1 failed`:用例原以为 `SELECT FROM orders` 会编译失败,实测 sqlglot 判为 `ok: true`(等价于 `SELECT *`)。改用真实的 `SELECT amt FROM orders WHERE`(`parse_error`,`hints` 只有 `message`)。
实测:`7 passed in 0.08s`。

- [x] **Step 5: Commit** — `skipped (no git repo)`。

---

### Task 3: `repair_lab/llm.py`

**Files:**
- Create: `repair_lab/llm.py`
- Test: `tests/test_llm_cassette.py`

- [x] **Step 1: 写失败测试** — 11 条用例:record→replay 一致;相同 key 不产生第二次 LLM 调用;generate key 不受 config 影响;改 prompt 抛 `CassetteMiss`;replay 不碰 `urlopen`;磁带不含 API key / 端点;同 key 不同 response 抛 `CassetteConflict`;`config_from_cassette()` 无凭据;`LLMConfig.from_env()` 与缺变量报错;`http_complete()` 的请求体与 `Authorization` 头。

- [x] **Step 2: 跑测试确认红**

Run: `.venv/Scripts/python.exe -m pytest tests/test_llm_cassette.py -q --tb=line`
实测:`ModuleNotFoundError: No module named 'repair_lab.llm'`。

- [x] **Step 3: 实现最小代码** — `Call` / `LLMConfig` / `Cassette` 见 §5;`http_complete()` 用 `urllib.request.Request` POST 到 `base_url.rstrip('/') + '/chat/completions'`,`model/messages/temperature/top_p/max_tokens/stream` 载荷,读 `choices[0].message.content`;replay 的 model/temperature 由 `config_from_cassette()` 从磁带恢复。`_append()` 写 `ensure_ascii=False, sort_keys=True` 的 JSONL(`newline='\n'`),只写 `call`/`key`/`response`,不写凭据。

- [x] **Step 4: 跑测试确认绿**

Run: `.venv/Scripts/python.exe -m pytest tests/test_llm_cassette.py -v`
实测:`11 passed in 0.09s`。

- [x] **Step 5: Commit** — `skipped (no git repo)`。

---

### Task 4: `repair_lab/loop.py` + 4 份 prompt 草稿

**Files:**
- Create: `prompts/generate.txt`、`prompts/repair_A.txt`、`prompts/repair_B.txt`、`prompts/repair_C.txt`(配置文件,TDD 例外)
- Create: `repair_lab/loop.py`
- Test: `tests/test_loop.py`

- [x] **Step 1: 写失败测试** — 13 条用例:缺模板报错;`extract_sql` 处理纯文本 / ` ```sql ` / 无语言围栏 / 夹带说明;占位符全替换;坏 SQL 第 2 轮修好;最多 3 次 compile、2 次 repair、3 条磁带记录;`--rounds 1` 无 repair;A/B/C 恰好共用 1 次 generate;三份 repair prompt 的上下文相同、反馈不同;record/replay trace 逐字节一致;未知 config 报错。

- [x] **Step 2: 跑测试确认红**

Run: `.venv/Scripts/python.exe -m pytest tests/test_loop.py -q --tb=line`
实测:`ModuleNotFoundError: No module named 'repair_lab.loop'`。

- [x] **Step 3: 实现最小代码** — `load_prompts()` 校验四个文件与占位符 `question/schema_context/sql/feedback/round`;`run_case()` 骨架见 §5;trace 里 `final_ok` 只取 `compile_sql()['ok']`。

- [x] **Step 4: 跑测试确认绿**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m pytest tests/test_loop.py -v --tb=short`
首轮 `1 failed`:三份 prompt 都含同一份 `schema_context`,所以 B 里本来就有 `- model other`。改用 C 独有的 `与错误相关的语义对象` 与 `- found_in: other.amount` 做区分。
实测:`13 passed in 0.18s`。

- [x] **Step 5: Commit** — `skipped (no git repo)`。

---

### Task 5: `repair_lab/trace.py` + `repair_lab/cli.py`

**Files:**
- Create: `repair_lab/trace.py`、`repair_lab/cli.py`
- Test: `tests/test_cli_e2e.py`

- [x] **Step 1: 写失败测试** — 10 条用例:`write_json` 逐字节稳定且 LF;`sha256_tree` 稳定且能检出改动;record→replay 的 per-case trace 一致、两次 replay 全产物一致;清空三个 LLM 环境变量 + 禁用 `urlopen` 后 replay 仍成功;改 prompt 后回放退出码 1 且报「回放失败」;`--config all` 写出 A/B/C 三个目录与 manifest/summary;`--config A` 只写 A;产物不含凭据;非法 case id / run_id 在写文件前被拒。

- [x] **Step 2: 跑测试确认红**

Run: `.venv/Scripts/python.exe -m pytest tests/test_cli_e2e.py -q --tb=line`
实测:`ModuleNotFoundError: No module named 'repair_lab.cli'`。

- [x] **Step 3: 实现最小代码** — `write_run()` 先校验所有 case id,再一次写 `manifest.json` / `summary.json` / 各配置目录;`summary` 只统计 `cases/final_ok/ok_at_round/first_round_errors/failed_cases`。CLI `main(argv, *, live=None, llm_config=None)` 支持 `--mode`、`--run-id`、`--config`、`--cases`、`--prompts`、`--cassettes`、`--out`、`--semantic-root`、`--dialect`、`--emit`、`--rounds`;record 用 `LLMConfig.from_env()`(或注入 `live`/`llm_config`),replay 用 `config_from_cassette()`;所有 trace 先在内存跑完再落盘,回放失败不留半个 run。

- [x] **Step 4: 跑测试确认绿**

Run: `PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m pytest tests/test_cli_e2e.py -v --tb=short`
实测:`10 passed in 0.55s`。

- [x] **Step 5: Commit** — `skipped (no git repo)`。

---

### Task 6: 补齐示例 + 全量回归 + 基线复核

**Files:**
- Create: `cases/example.json`、`cassettes/demo.jsonl`、`traces/demo/**`、`repair_lab/README.md`

- [x] **Step 1: 冒烟 case 用真实语义层**

`q_device_did` 指向 `dwd_device_history_track_di`;坏 SQL `SELECT device_id FROM ...` → `column_not_found`(`available: ['aoi_id','did']`),修成 `SELECT did FROM ...` → `ok: true`。

- [x] **Step 2: 用脚本化 live 录制合成磁带,再离线回放**

```bash
.venv/Scripts/python.exe -m repair_lab.cli --mode replay --run-id demo
```

实测:`cassettes/demo.jsonl` 共 4 行(1 generate + 3 repair);`traces/demo/summary.json` 三个配置都是 `final_ok: 1`、`ok_at_round: {"1":0,"2":1,"3":0}`。

- [x] **Step 3: 全量回归(不要设 PYTHONIOENCODING)**

Run: `.venv/Scripts/python.exe -m pytest tests -q --tb=short`
实测:`145 passed in 5.89s`(迭代 1 的 95 + 新增 50)。
曾误设 `PYTHONIOENCODING=utf-8`,导致 `tests/test_cli.py` 4 个 `UnicodeDecodeError`(`r.stdout is None`);去掉后全绿,已写入「前置约定」。

- [x] **Step 4: 基线复核**

Run: 与 Task 0 Step 1 相同的哈希脚本,与 `repair_lab_baseline.json` 比对。
实测:`baseline files: 358 current files: 358 diff count: 0`,`sql_compiler + semantic_schema unchanged: True`。

- [x] **Step 5: 凭据扫描与无环境变量回放**

清空 `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` 后重跑 replay,`traces/demo` 汇总哈希前后一致 `e77ad0d1…eb19`;19 个产物文件无明文口令、无 `api_key` 字段,`Bearer ` 只出现在 `repair_lab/llm.py` 的请求构造代码中。

- [x] **Step 6: Commit** — `skipped (no git repo)`。

---

## 7. 复现性与安全

- 环境变量:`LLM_BASE_URL`(OpenAI 兼容端点,脚本拼 `/chat/completions`)、`LLM_API_KEY`、`LLM_MODEL`,可选 `LLM_TEMPERATURE`(默认 `0.0`)。`top_p=1.0`、`max_tokens=1024` 为固定默认值。
- replay 的 model / temperature 从磁带恢复,**不读环境变量、不打开网络**;`Cassette` 在 replay 模式下不会构造 `http_complete()`。
- 凭据只出现在 `Authorization` 头里;磁带、trace、manifest、日志都不写 key、端点、时间戳。
- `readme.md` 里有明文 `SR_CONFIG` 口令与 `LLM_API_KEY`。本计划与装置只写「从环境注入」,不复制任何凭据;DB 配置完全不用。
- 改 prompt 措辞、case 内容、模型或温度 → 磁带 key 变化 → `CassetteMiss` → 退出码 1,必须重新录制。
- 已知边界:`--emit` / `--dialect` / `--rounds` 不参与磁带 key。改变它们会让 trace 内容变化但回放仍成功,对比实验必须固定这些参数;[README](../../../repair_lab/README.md) 已注明。

## 8. 使用方式

```bash
# 离线回放(零环境变量、零网络)
.venv/Scripts/python.exe -m repair_lab.cli --mode replay --run-id demo

# 指定 case / 语义层 / 输出目录
.venv/Scripts/python.exe -m repair_lab.cli \
  --mode replay --run-id my-run --config all \
  --cases cases/my_cases.json --prompts prompts \
  --cassettes cassettes --out traces \
  --semantic-root semantic_schema --emit catalog --rounds 3

# 真实录制(需单独确认后执行)
export LLM_BASE_URL=...; export LLM_API_KEY=...; export LLM_MODEL=...
.venv/Scripts/python.exe -m repair_lab.cli --mode record --run-id my-run --config all
```

## 9. 与 `s2gs.md` 的关系

[s2gs.md](../../../s2gs.md)(2026-12-05)定义的是另一套 golden set 与验证协议:四臂 `A0/A1/A2/A3`、40 例 × 3 重复、固定 `broken_sql` 起步、T1–T4 自动判分与指标阈值、`temperature=0.2`、以及「不新增仓库文件(除本文件)」。它与本计划已确认的 A/B/C 方案冲突,**未并入本装置**;本迭代按用户确认的 D1–D8 实现,只把 `s2gs.md` 当作评测集内容来源参考。

`load_cases()` 会原样保留 case 里的额外字段(`group`、`fixed_sql`、`repair_zone`、`hint_targets` 等),便于以后接入 golden set。若后续要按四臂协议运行,应另起一份计划,而不是改写本装置。

## 10. 待用户完成 / 未决项

- **审定 4 份 prompt 的具体措辞**。目前 `prompts/repair_*.txt` 除首句说明外其余完全相同;首句措辞差异本身也是一个变量,若要严格单变量对照可改成三份完全一致、只靠 `{feedback}` 区分。定稿后必须重新录制磁带。
- **提供正式评测集 case 内容**,替换 `cases/example.json`。
- **分析实验结论**。`summary.json` 只给计数,装置不做 AST 等价判定、不自动出结论。
- **确认是否调用真实内部 LLM 端点录制**。截至本计划落盘,只跑过 `model='demo-scripted'` 的合成磁带,没有发起过真实 LLM 请求。
- `expected_physical_sql` 只记录不判分;若以后要引入 T3 意图保持 / AST 等价自动判定,需要新计划。

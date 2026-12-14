# ES2 官方全集（198 题）全量评测 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 `200道问题SQL清单-修订.md` 变成唯一的评测真值源，用现役 select 档口径跑完 198 题 × A/B/C 的全新录制，产出三组数字、198 行人工对照表和改动/指纹清单。

**Architecture:** 新增三个纯离线模块：`es2_cases.py` 从清单生成 cases 并做真值编译诊断；`es2_metrics.py` 只读 cases + traces 现场重算指标并写报告；`es2_review.py` 只读 cases + traces 写 xlsx 人工对照表。评测本身不改现役代码：用 `repair_lab.run_with_readme` 的 `--mode index` 建新缓存、`--mode record` 新 run-id 全量录制。所有新产物另起路径，旧 31 题集/旧缓存/旧磁带一律不动。

**Tech Stack:** Python 3.11（`.venv/Scripts/python.exe`）、sql_compiler、sqlglot（经 `repair_lab.grading.extract_elements`）、openpyxl、pytest、现有 `repair_lab.cli` / `trace` / `recall` / `retrieval_index`。

---

## 前置事实（探索结果，写计划时已核实）

- `repair_lab/recall.py:78` `parse_question_sql_list(path, layer)` → `list[dict]`，每项 `{'id':'Q1', 'question':..., 'gold': tuple[str,...], 'sql':...}`；它用 `_TABLE` 正则取 FROM/JOIN 物理表短名映射语义 model，并把字面 `\n` 换成真换行（`:87-88`）。清单解析出 **198** 项（Q1–Q200，缺 Q56/Q57）。
- `repair_lab/cases.py:21` `load_cases(path)` 只校验 `id`（非空唯一字符串）、`question`（非空字符串）、`models`（非空字符串数组）；其余字段原样保留；`expected_physical_sql` 允许 null。`repair_lab/trace.py:83` 另按 `_SAFE_NAME` 把 id 当文件名，故 `E2-01` 这类 id 安全。
- `repair_lab/grading.py:188` `extract_elements(sql)['tables']` → 小写裸表名的排序 list（已排除 CTE 别名），解析失败时 `{'parse_ok': False, 'tables': []}`。
- 清单 SQL 直接编译：198/198 拒，其中 194 `validation/table_not_found`（三段全名）、4 `parse/unsupported_syntax`。归一化（FROM/JOIN 只留短名 + 字面 `\n`→换行）后 **7/198** 拒：
  - Q20/Q25/Q32/Q33 `parse/unsupported_syntax`（顶层 `Union`）
  - Q107 `validation/unsupported_syntax`（同 model 自连接 `['a','b']`）
  - Q156/Q195 `validation/column_not_found`（`TIMESTAMPDIFF(SECOND, ...)` 的 `SECOND` 被当列名）
  三类都是编译器能力边界，不是清单笔误、不是语义层缺列 → 按规格 §4.4 标注豁免并保留在分母里，单独列出说明。
- `repair_lab/cli.py`：`--config all` = `('A','B','C')`；generate 的磁带 key 里 `config=None`，所以三档首轮 SQL 逐题相同。run-id → `cassettes/<run-id>.jsonl` 与 `traces/<run-id>/{A,B,C}/<case_id>.json`；`manifest.json` 由 `repair_lab/trace.py:87` 写出，含 `configs / case_ids / cases_sha256 / cassette_sha256 / semantic_root_sha256 / prompts_sha256 / options / model / temperature`，无时间戳。`record` 模式的磁带是追加续录（新 run-id ⇒ 空磁带），trace 是内存里全部跑完后一次性 `write_text` 覆盖写。
- `llm.py:212-220` 磁带 key = `role, config, case_id, round, prompt, model, temperature`；`disable_thinking` **不进 key**，只在 `call` 里，所以关 thinking 必须显式设 `LLM_DISABLE_THINKING=1` 且换新 run-id。
- `repair_lab/retrieval_index.py:409` 缓存以**题干字符串**为键；`collect_questions()` 合并 `--cases` 的 `question` 与 `--questions` 解析结果。新 cases 的题干与清单同源 ⇒ 新缓存应有 198 个 question 键（旧缓存是 200 个：31 旧题 + 198 清单去重）。
- 现役 select 档口径（抄自 `traces/official-2026-12-11-nothink-select-r1/manifest.json`）：`context=select`、`fair_context=true`、`value_domain_columns=true`、`max_rounds=4`、`dialect=hive`、`emit=catalog`、`temperature=0.0`、`model=Qwen3-32B-GPTQ-Int4`、`--start generate`、不加 `--grade`、`prior_weight=1.0`（默认，先验与评测集同源）。
- `repair_lab/run_with_readme.py:55` `inject()` 读 `config.local.md` 注入 `LLM_*` 环境变量；已有环境变量优先。Windows 下从仓库根目录执行 `.venv/Scripts/python.exe -m repair_lab.run_with_readme ...`（相对默认路径依赖 cwd）。
- 基线：`pytest -q` 当前 **7 failed / 409 passed**（`test_fair_context` 2、`test_holdout` 1、`test_recall` 2、`test_retrieval_index` 1、`test_thinking_ab` 1）。这些是规格 §9 提到的既有红灯（Q56/Q57 删除、R-018 收口后的旧指纹断言），本轮不改它们、不改语义层、不做无关重构，最终如实交代。

## 文件结构

| 文件 | 职责 |
|---|---|
| Create: `repair_lab/es2_cases.py` | 清单 → cases；SQL 归一化；全量编译诊断 + 真值质量报告 |
| Create: `cases/es2_official.json` | 198 题新评测集（产物） |
| Create: `docs/es2_official_真值质量.md` | 拒绝清单逐条性质与归一化规则（产物） |
| Create: `repair_lab/es2_metrics.py` | 三组数字现场重算 + 指标报告 + 指纹清单 |
| Create: `repair_lab/es2_review.py` | 198 行人工对照表 xlsx |
| Create: `tests/test_es2.py` | 三个模块的纯函数测试（含合成 trace 夹具） |
| Create: `retrieval/es2-index.json` | 新检索缓存（联网产物，不覆盖 `retrieval/index.json`） |
| Create: `cassettes/official-2026-12-14-es2-nothink-select-r1.jsonl`、`traces/official-2026-12-14-es2-nothink-select-r1/` | 新录制磁带与 trace |
| Create: `docs/es2_official_全量评测报告.md`、`docs/es2_official_人工对照表.xlsx` | 交付物 |

**不修改：** `semantic_schema/`、`cases/s2gs_official.json`、`cases/archive/`、`retrieval/index.json`、`repair_lab/cli.py` 及任何现役模块、既有测试。

---

### Task 1: `repair_lab/es2_cases.py`（真值转换 + 编译诊断）

**Files:**
- Create: `repair_lab/es2_cases.py`
- Test: `tests/test_es2.py`（本任务只写前 3 个测试）

- [x] **Step 1: 写失败测试**

```python
# tests/test_es2.py
import json
from pathlib import Path

import pytest
from sql_compiler import load_layer, Options

from repair_lab.cases import load_cases
from repair_lab.es2_cases import build_cases, check_truth, normalize_sql
from repair_lab.recall import parse_question_sql_list

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = ROOT / '200道问题SQL清单-修订.md'
SEMANTIC = ROOT / 'semantic_schema'


@pytest.fixture(scope='module')
def layer():
    return load_layer(str(SEMANTIC), dialect='hive').layer


def test_normalize_sql_shortens_three_part_names_and_fixes_literal_newline():
    raw = ("SELECT scene, SUM(active_cnt) AS c\\nFROM aw_hive.final_szlm.dwd_szlm_did_ip_di "
           "JOIN aw_hive.final_szlm.dim_cell_info d ON 1=1")
    out = normalize_sql(raw)
    assert '\\n' not in out and '\n' in out
    assert 'FROM dwd_szlm_did_ip_di' in out
    assert 'JOIN dim_cell_info' in out
    assert 'aw_hive' not in out


def test_build_cases_shape_matches_load_cases(tmp_path, layer):
    cases = build_cases(QUESTIONS, layer)
    gold = {item['id']: item for item in parse_question_sql_list(QUESTIONS, layer)}
    assert len(cases) == len(gold) >= 190
    assert [c['id'] for c in cases] == [f'E2-{i:02d}' for i in range(1, len(cases) + 1)]
    assert {c['q'] for c in cases} == set(gold)
    forbidden = {'broken_sql', 'feedback_json', 'repair_zone', 'hint_targets', 'invariants',
                 'trap', 'distractor', 'grade', 'round_count', 'group', 'difficulty',
                 'layer', 'role'}
    for c in cases:
        assert not (forbidden & set(c))
        assert c['question'] == gold[c['q']]['question']
        assert c['models'] == list(gold[c['q']]['gold'])
        assert c['fixed_sql'] == normalize_sql(gold[c['q']]['sql'])
        assert c['expected_physical_sql'] == gold[c['q']]['sql']
    path = tmp_path / 'cases.json'
    path.write_text(json.dumps(cases, ensure_ascii=False, indent=2), encoding='utf-8')
    assert len(load_cases(path)) == len(cases)


def test_compile_check_reports_only_boundary_rejections(layer):
    cases = build_cases(QUESTIONS, layer)
    rejects = check_truth(cases, layer, Options(dialect='hive', emit='catalog'))
    allowed = {('parse', 'unsupported_syntax'),
               ('validation', 'unsupported_syntax'),
               ('validation', 'column_not_found')}
    assert len(rejects) < len(cases) / 10
    assert all((r['phase'], r['error']) in allowed for r in rejects)
    assert {r['q'] for r in rejects} == {'Q20', 'Q25', 'Q32', 'Q33', 'Q107', 'Q156', 'Q195'}
    assert all(set(r) >= {'q', 'id', 'phase', 'error', 'hints'} for r in rejects)
```

- [x] **Step 2: 跑测试确认红**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_es2.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'repair_lab.es2_cases'`

- [x] **Step 3: 实现模块**

```python
# repair_lab/es2_cases.py
# ---------------------------------------------------------------------------
# ES2 官方全集:从「200道问题SQL清单-修订.md」生成 cases,并做真值编译诊断。
# 纯离线:只用 sql_compiler 的已加载语义层与 compile_sql,不联网、不改清单、
# 不改语义层。cases 的 fixed_sql 是「清单 SQL 的可编译化形式」(FROM/JOIN 短名
# + 字面 \n 还原),清单原文保留在 expected_physical_sql 供人工对照。
# ---------------------------------------------------------------------------
import argparse
import json
import re
from collections import Counter
from pathlib import Path

from sql_compiler import Options, compile_sql, load_layer

from repair_lab.recall import parse_question_sql_list

_REF = re.compile(r'\b(FROM|JOIN)\s+([A-Za-z_][\w.]*)', re.IGNORECASE)
_BOUNDARY = {
    ('parse', 'unsupported_syntax'): '顶层 UNION / 集合运算:编译器只放行单条只读 SELECT',
    ('validation', 'unsupported_syntax'): '同 model 自连接:编译器不支持同一语义对象出现两个别名',
    ('validation', 'column_not_found'): 'TIMESTAMPDIFF(SECOND, ...) 的 SECOND 被校验器当列名',
}


def normalize_sql(sql: str) -> str:
    """清单 SQL 的可编译化:字面 \\n 还原换行,FROM/JOIN 的三段全名取短名。"""
    return _REF.sub(
        lambda m: f'{m.group(1)} {m.group(2).split(".")[-1]}',
        sql.replace('\\n', '\n'),
    )


def build_cases(questions: Path | str, layer) -> list[dict]:
    """清单解析顺序即 E2 题号顺序;q 保留原 Q 号(缺 Q56/Q57)。"""
    items = parse_question_sql_list(questions, layer)
    return [
        {
            'id': f'E2-{i:02d}',
            'q': item['id'],
            'question': item['question'],
            'models': list(item['gold']),
            'fixed_sql': normalize_sql(item['sql']),
            'expected_physical_sql': item['sql'],
        }
        for i, item in enumerate(items, 1)
    ]


def check_truth(cases: list[dict], layer, options: Options) -> list[dict]:
    """逐题编译 fixed_sql,返回拒绝项(题号 + phase + error + hints)。"""
    rejects = []
    for case in cases:
        r = compile_sql(case['fixed_sql'], layer, options)
        if not r.get('ok'):
            rejects.append({'id': case['id'], 'q': case['q'],
                            'phase': r.get('phase'), 'error': r.get('error'),
                            'hints': r.get('hints') or {}})
    return rejects


def truth_report(cases: list[dict], layer, options: Options,
                 questions: Path | str, rejects: list[dict]) -> str:
    """把修前/修后拒绝清单、逐条性质与处理规则原样写清楚。"""
    from repair_lab.trace import sha256_tree

    raw = parse_question_sql_list(questions, layer)
    before = []
    for item in raw:
        r = compile_sql(item['sql'].replace('\\n', '\n'), layer, options)
        if not r.get('ok'):
            before.append((item['id'], r.get('phase'), r.get('error'), r.get('hints') or {}))
    counts_before = Counter((p, e) for _, p, e, _ in before)
    counts_after = Counter((r['phase'], r['error']) for r in rejects)
    lines = [
        '# ES2 官方全集真值质量:清单 SQL 全量编译诊断',
        '',
        '> 纯离线复核;清单原文、语义层、旧缓存均未改动。',
        '',
        '## 1. 归一化规则(只在生成 cases 时做,清单 .md 不动)',
        '',
        '1. 字面 `\\n` 还原成真实换行(清单 Q192 一处)。',
        '2. FROM/JOIN 的表引用只留末段短名:`aw_hive.final_szlm.xxx` → `xxx`。',
        '   物理全名原文保留在 `expected_physical_sql`,人工对照可看。',
        '',
        f'指纹:清单 `{questions}` sha256 = `{sha256_tree(questions)}`',
        '',
        '## 2. 修前:清单 SQL 直接编译',
        '',
        f'拒绝 {len(before)} / {len(raw)} 题。按 (phase, error) 计数:',
        '',
    ]
    for (phase, error), n in sorted(counts_before.items(), key=lambda x: (-x[1], x[0])):
        lines.append(f'- `{phase}` / `{error}`: {n}')
    lines += [
        '',
        '<details><summary>修前拒绝清单(题号 + phase + error + hints.missing)</summary>',
        '',
        '```',
    ]
    for q, phase, error, hints in before:
        lines.append(f'{q:>6} {phase:<12} {error:<26} missing={hints.get("missing")}')
    lines += ['```', '', '</details>', '',
              '## 3. 修后:cases 的 fixed_sql 编译',
              '',
              f'拒绝 {len(rejects)} / {len(cases)} 题。按 (phase, error) 计数:',
              '']
    for (phase, error), n in sorted(counts_after.items(), key=lambda x: (-x[1], x[0])):
        lines.append(f'- `{phase}` / `{error}`: {n}  —— {_BOUNDARY.get((phase, error), "未归类")}')
    lines += ['', '| 清单Q | E2 题号 | phase | error | hints(原样) | 性质与处理 |',
              '|---|---|---|---|---|---|']
    for r in rejects:
        hints = json.dumps(r['hints'], ensure_ascii=False, sort_keys=True).replace('|', '\\|')
        lines.append(f'| {r["q"]} | {r["id"]} | `{r["phase"]}` | `{r["error"]}` | '
                     f'`{hints}` | {_BOUNDARY.get((r["phase"], r["error"]), "未归类")};标注豁免 |')
    lines += [
        '',
        f'修掉 {len(before) - len(rejects)} 题的编译拒绝;剩 {len(rejects)} 题,全部是编译器能力边界,'
        '不是清单笔误、不是语义层缺列,故按规格「标注豁免」而非改语义层或改清单语义。',
        '',
        '## 4. 这 7 题在指标里怎么算',
        '',
        '全部 198 题进分母,不剔除、不调分母。理由:`final_ok` 与首轮通过率看的是'
        '**模型新生成 SQL** 能否编译,与标准答案 SQL 是否可编译无关;表集合命中的 gold '
        '来自清单 SQL 的 FROM/JOIN 表映射,这 7 题同样可提取。报告另把这 7 题单列一节,'
        '让影响可见。',
        '',
        '## 5. 未做的事',
        '',
        '- 未改 `semantic_schema/`(语义层改动会改变 `semantic_root_sha256`,混进来无法归因)。',
        '- 未改 `200道问题SQL清单-修订.md` 原文。',
        '- 未为凑可编译而改写 UNION / 自连接 / TIMESTAMPDIFF 的语义。',
        '',
    ]
    return '\n'.join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='ES2 真值转换与编译诊断')
    p.add_argument('--questions', default='200道问题SQL清单-修订.md')
    p.add_argument('--semantic-root', default='semantic_schema')
    p.add_argument('--cases-out', default='cases/es2_official.json')
    p.add_argument('--truth-out', default='docs/es2_official_真值质量.md')
    a = p.parse_args(argv)
    layer = load_layer(a.semantic_root, dialect='hive').layer
    options = Options(dialect='hive', emit='catalog')
    cases = build_cases(a.questions, layer)
    rejects = check_truth(cases, layer, options)
    Path(a.cases_out).write_text(
        json.dumps(cases, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    Path(a.truth_out).write_text(
        truth_report(cases, layer, options, a.questions, rejects), encoding='utf-8')
    print(f'cases: {len(cases)} -> {a.cases_out}')
    print(f'编译拒绝(归一化后): {len(rejects)} / {len(cases)}')
    print(f'真值质量报告 -> {a.truth_out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
```

- [x] **Step 4: 跑测试确认绿**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_es2.py`
Expected: `3 passed`（中文输出在 Windows 控制台可能乱码，用 `PYTHONIOENCODING=utf-8` 无效时看断言即可）

- [x] **Step 5: 提交**

```bash
git add repair_lab/es2_cases.py tests/test_es2.py
git commit -m "feat(es2): 198 题真值转换与清单 SQL 编译诊断"
```

---

### Task 2: 生成 `cases/es2_official.json` 与真值质量报告

**Files:**
- Create: `cases/es2_official.json`、`docs/es2_official_真值质量.md`

- [x] **Step 1: 生成**

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m repair_lab.es2_cases
```
Expected: `cases: 198`；`编译拒绝(归一化后): 7 / 198`

- [x] **Step 2: 核对**

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -c "
from repair_lab.cases import load_cases
from repair_lab.trace import sha256_tree
from repair_lab.recall import parse_question_sql_list
from sql_compiler import load_layer
import json
c=load_cases('cases/es2_official.json')
print('count',len(c),'ids',c[0]['id'],c[-1]['id'])
print('qs tail',[x['q'] for x in c[-3:]])
print('missing',sorted({int(x['q'][1:]) for x in c}^(set(range(1,201))))[:5])
print('cases_sha256',sha256_tree('cases/es2_official.json'))
print('semantic_root_sha256',sha256_tree('semantic_schema'))
"
```
Expected: `count 198`, `E2-01`/`E2-198`, 缺号集合首尾 `{56, 57}`，两个指纹各 64 位十六进制。`semantic_root_sha256` 必须等于 `ea41b75c4c239feee1157e5a9f0a13c875b33641d9f7b54ab86ba97bf5e4df7f`（未改语义层的机器证据）。

- [x] **Step 3: 提交产物**

```bash
git add cases/es2_official.json docs/es2_official_真值质量.md
git commit -m "data(es2): 生成 198 题官方全集与真值质量诊断"
```

---

### Task 3: `repair_lab/es2_metrics.py`（三组数字 + 报告 + 指纹清单）

**Files:**
- Create: `repair_lab/es2_metrics.py`
- Modify: `tests/test_es2.py`（追加本任务测试）

- [x] **Step 1: 写失败测试**（追加到 `tests/test_es2.py`）

```python
def _trace(case_id, config, first_ok, final_ok, tables, sql=None, llm=True):
    """合成 trace,字段与 loop.py:262-287 一致(只留本模块要读的)。"""
    return {
        'case_id': case_id, 'config': config, 'final_ok': final_ok, 'rounds_used': 1,
        'rounds': [
            {'round': 1, 'sql': sql or f'SELECT 1 FROM {tables[0]}',
             'llm': {'response': 'select 1'} if llm else None,
             'compile': {'ok': first_ok}},
            {'round': 2, 'sql': sql or f'SELECT 1 FROM {tables[0]}',
             'llm': {'response': 'select 1'} if llm else None,
             'compile': {'ok': final_ok}},
        ],
    }


def test_compute_reports_three_groups_and_broken_cases():
    from repair_lab.es2_metrics import compute
    cases = [
        {'id': 'E2-01', 'q': 'Q1', 'question': 'a', 'models': ['t1'], 'fixed_sql': 'SELECT 1 FROM t1'},
        {'id': 'E2-02', 'q': 'Q2', 'question': 'b', 'models': ['t1'], 'fixed_sql': 'SELECT 1 FROM t1'},
        {'id': 'E2-03', 'q': 'Q3', 'question': 'c', 'models': ['t2'], 'fixed_sql': 'SELECT 1 FROM t2'},
    ]
    arm = [
        _trace('E2-01', 'A', True, True, ['t1'], 'SELECT 1 FROM t1'),
        _trace('E2-02', 'A', True, False, ['t9'], 'SELECT 1 FROM t9'),
        _trace('E2-03', 'A', False, True, ['t1', 't2'], 'SELECT 1 FROM t1 JOIN t2 ON 1=1'),
    ]
    traces = {'A': {t['case_id']: t for t in arm}}
    m = compute(cases, traces)['A']
    assert m['n'] == 3
    assert m['first_ok'] == 2 and m['final_ok'] == 2 and m['net'] == 0
    assert m['broken'] == ['E2-02']
    assert m['strict'] == 1 and m['loose'] == 2
    assert m['first_identical'] is None  # 单档无从比对


def test_exempt_questions_stay_in_denominator():
    from repair_lab.es2_metrics import compute
    cases = [{'id': 'E2-01', 'q': 'Q20', 'question': 'a', 'models': ['t1'],
              'fixed_sql': 'SELECT 1 FROM t1 UNION ALL SELECT 1 FROM t1'}]
    traces = {'C': {'E2-01': _trace('E2-01', 'C', False, False, ['t1'], 'SELECT 1 FROM t1')}}
    m = compute(cases, traces, exempt_q={'Q20'})['C']
    assert m['n'] == 1 and m['final_ok'] == 0 and m['strict'] == 1
    assert m['exempt'] == {'final_ok': 0, 'strict': 1, 'loose': 1, 'n': 1}
```

- [x] **Step 2: 跑测试确认红**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_es2.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'repair_lab.es2_metrics'`

- [x] **Step 3: 实现模块**

```python
# repair_lab/es2_metrics.py
# ---------------------------------------------------------------------------
# ES2 全量评测指标:只读 cases + traces/<run>/{A,B,C}/<id>.json,现场重算,
# 不联网、不判分、不做统计检验、不与旧批次比涨跌。
# ---------------------------------------------------------------------------
import argparse
import json
from pathlib import Path

from repair_lab.grading import extract_elements
from repair_lab.trace import sha256_tree

CONFIGS = ('A', 'B', 'C')


def load_traces(run_dir: Path | str) -> dict[str, dict[str, dict]]:
    root = Path(run_dir)
    out = {}
    for cfg in CONFIGS:
        out[cfg] = {
            p.stem: json.loads(p.read_text(encoding='utf-8'))
            for p in sorted((root / cfg).glob('*.json'))
        }
    return out


def _last_tables(trace: dict) -> set[str]:
    sql = trace['rounds'][-1]['sql']
    return set(extract_elements(sql)['tables'])


def compute(cases: list[dict], traces: dict[str, dict[str, dict]],
            exempt_q: set[str] | None = None) -> dict:
    """三组数字按题算,分母恒为 len(cases);exempt_q 只用于额外单列,不剔分母。"""
    exempt_q = exempt_q or set()
    by_q = {c['q']: c for c in cases}
    result = {}
    for cfg, arm in traces.items():
        first_ok = final_ok = strict = loose = 0
        broken, exempt = [], {'n': 0, 'final_ok': 0, 'strict': 0, 'loose': 0}
        for case in cases:
            tr = arm.get(case['id'])
            if tr is None:
                continue
            f = bool(tr['rounds'][0]['compile']['ok'])
            l = bool(tr['final_ok'])
            tables = _last_tables(tr)
            gold = set(case['models'])
            s = tables == gold
            lo = gold <= tables
            first_ok += f
            final_ok += l
            strict += s
            loose += lo
            if f and not l:
                broken.append(case['id'])
            if case['q'] in exempt_q:
                exempt['n'] += 1
                exempt['final_ok'] += l
                exempt['strict'] += s
                exempt['loose'] += lo
        first_sqls = {
            cfg2: [arm2[c['id']]['rounds'][0]['sql'] for c in cases if c['id'] in arm2]
            for cfg2, arm2 in traces.items()
        }
        result[cfg] = {
            'n': len(cases), 'first_ok': first_ok, 'final_ok': final_ok,
            'net': final_ok - first_ok, 'broken': broken,
            'strict': strict, 'loose': loose, 'exempt': exempt,
            'first_identical': (len(set(map(tuple, first_sqls.values()))) == 1
                                if len(first_sqls) > 1 else None),
        }
    return result


def _rate(n: int, d: int) -> str:
    return f'{n}/{d}（{n / d:.1%}）' if d else 'n/a'


def build_report(cases, run_dir, metrics, *, cases_path, index_path,
                 questions_path, truth_path, run_id) -> str:
    manifest = json.loads((Path(run_dir) / 'manifest.json').read_text(encoding='utf-8'))
    n = len(cases)
    lines = [
        '# ES2 官方全集全量评测报告（198 题 × A/B/C）',
        '',
        f'- run-id: `{run_id}`',
        f'- 题量: {n} 题(清单 Q1–Q200,缺 Q56/Q57);E2 题号连续编号,首轮 A/B/C 逐题相同。',
        '- 口径: 现役 select 档(`--context select --fair-context --value-domain-columns '
        '--rounds 4 --start generate`, `temperature=0.0`, `dialect=hive/emit=catalog`, '
        '未加 `--grade`)。',
        '',
        '## 0. 结论与边界',
        '',
        '本报告只给这把**新尺子**的第一次读数:三组数字 + 被修坏的题 + 表集合命中。',
        '`final_ok` 只证明「语法与语义层能对上」,不证明结果对;这个指标天然偏高。',
        '丢掉 T1–T4 判分锚点后,本轮测不出「修得对不对」,只能测「修到能编译」。',
        '',
        '## 1. 主指标:final_ok(题级,分母 198)',
        '',
        '| 档 | final_ok | 说明 |',
        '|---|---|---|',
    ]
    for cfg in CONFIGS:
        m = metrics[cfg]
        lines.append(f'| {cfg} | {_rate(m["final_ok"], m["n"])} | '
                     + ('主表口径(信息最全、最接近生产)' if cfg == 'C' else '对照') + ' |')
    lines += [
        '',
        '## 2. 首轮 vs 末轮(修复净收益)',
        '',
        '| 档 | 首轮通过 | 末轮通过 | 净收益 | 被修坏的题(首轮 ok、末轮不 ok) |',
        '|---|---|---|---|---|',
    ]
    for cfg in CONFIGS:
        m = metrics[cfg]
        lines.append(f'| {cfg} | {_rate(m["first_ok"], m["n"])} | {_rate(m["final_ok"], m["n"])} '
                     f'| {m["net"]:+d} 题 | '
                     f'{", ".join(m["broken"]) or "(无)"} |')
    lines += [
        '',
        '净收益 = 末轮 − 首轮(题数差)。「被修坏」逐题列出,不能只看净差值。',
        f'三档首轮 SQL 逐题相同:{"是" if metrics["C"]["first_identical"] else "否(异常,见备注)"}'
        '——generate 的磁带 key 不含 config,A/B/C 共一条 generate 记录,不能当 3 倍独立结果。',
        '',
        '## 3. 表集合命中(末轮 SQL vs gold,分母 198)',
        '',
        'gold 来自 `repair_lab.recall.parse_question_sql_list()`;解表用 '
        '`repair_lab.grading.extract_elements(sql)["tables"]`。严格 = 表集合完全相等;'
        '宽松 = gold ⊆ 末轮表集合。',
        '',
        '| 档 | 严格 | 宽松 |',
        '|---|---|---|',
    ]
    for cfg in CONFIGS:
        m = metrics[cfg]
        lines.append(f'| {cfg} | {_rate(m["strict"], m["n"])} | {_rate(m["loose"], m["n"])} |')
    lines += [
        '',
        '## 4. 与真值质量的交叉',
        '',
        '清单 SQL 归一化后仍有 7 题编译不过(编译器能力边界,详见 '
        f'`{truth_path}`)。本轮**全部 198 题进分母**,一题不剔;这 7 题单列如下,'
        '影响可见。',
        '',
        '| 档 | 7 题里 final_ok | 7 题里严格命中 | 7 题里宽松命中 |',
        '|---|---|---|---|',
    ]
    for cfg in CONFIGS:
        e = metrics[cfg]['exempt']
        lines.append(f'| {cfg} | {e["final_ok"]}/{e["n"]} | {e["strict"]}/{e["n"]} | {e["loose"]}/{e["n"]} |')
    lines += [
        '',
        '## 5. 先验与评测集同源(知情声明)',
        '',
        '`--prior-weight` 保持默认 1.0。200 题先验就是用这 198 题的 gold 算的,与评测集同源'
        '(`recall.py` 注释原话:「200 题复核与先验同源,不拿它扫档判定」)。分数只能看趋势,'
        '不能当门槛。这是知情后的选择,如实记录。',
        '',
        '## 6. 为什么新旧分数不可比',
        '',
        '这次同时动了四个变量:①题量 31 → 198;②题目内容(题干 + 部分 gold SQL 都改过);'
        '③检索缓存(重建);④判据口径(T1–T4 → final_ok + 表集合)。不是单变量对照,'
        '旧批次的 TDA / 四项全中数字对新集一个都不适用。本报告不写「涨了/跌了」、'
        '不做统计显著性检验、不出加权总分。',
        '',
        '## 7. 改动与指纹清单',
        '',
        '- 清单真值修复:未改 `.md` 原文;cases 生成时归一化(字面 `\\n` 1 处 + '
        'FROM/JOIN 三段全名短名化),修掉 191 题的编译拒绝,剩 7 题标注豁免。',
        '- 语义层未改(指纹与现役批次一致)。',
        f'- `cases_sha256`: `{sha256_tree(cases_path)}`',
        f'- manifest.cases_sha256: `{manifest["cases_sha256"]}`'
        + ('（一致）' if manifest['cases_sha256'] == sha256_tree(cases_path) else '（不一致！）'),
        f'- `cassette_sha256`: `{manifest["cassette_sha256"]}`',
        f'- `semantic_root_sha256`: `{manifest["semantic_root_sha256"]}`',
        f'- `prompts_sha256`: `{manifest["prompts_sha256"]}`',
        f'- `{index_path}` sha256: `{sha256_tree(index_path)}`',
        f'- `{questions_path}` sha256: `{sha256_tree(questions_path)}`',
        f'- 新 run-id: `{run_id}`;新缓存 `retrieval/es2-index.json`;'
        '旧 31 题集 `cases/s2gs_official.json` 已归档保留不删。',
        '',
        '## 8. 既有红灯(与本轮无关)',
        '',
        '执行前基线 `pytest -q` 为 7 failed / 409 passed,均为规格 §9 提到的旧指纹/旧题量'
        '断言(Q56/Q57 删除、R-018 收口后的旧标准答案)。本轮未改语义层、未改既有测试、'
        '未做无关重构,这些红灯原样保留。',
        '',
    ]
    return '\n'.join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='ES2 全量评测指标报告')
    p.add_argument('--cases', default='cases/es2_official.json')
    p.add_argument('--run', required=True, help='traces/<run-id> 目录')
    p.add_argument('--run-id', default=None)
    p.add_argument('--index', default='retrieval/es2-index.json')
    p.add_argument('--questions', default='200道问题SQL清单-修订.md')
    p.add_argument('--truth-report', default='docs/es2_official_真值质量.md')
    p.add_argument('--out', default='docs/es2_official_全量评测报告.md')
    a = p.parse_args(argv)
    cases = json.loads(Path(a.cases).read_text(encoding='utf-8'))
    run_dir = Path(a.run)
    run_id = a.run_id or run_dir.name
    truth = Path(a.truth_report).read_text(encoding='utf-8')
    exempt_q = {line.split('|')[1].strip() for line in truth.splitlines()
                if line.startswith('| Q') and '标注豁免' in line}
    metrics = compute(cases, load_traces(run_dir), exempt_q)
    text = build_report(cases, run_dir, metrics, cases_path=a.cases, index_path=a.index,
                        questions_path=a.questions, truth_path=a.truth_report, run_id=run_id)
    Path(a.out).write_text(text, encoding='utf-8')
    print(json.dumps({k: {x: m[x] for x in ('n', 'first_ok', 'final_ok', 'net', 'strict', 'loose')}
                      for k, m in metrics.items()}, ensure_ascii=False, indent=1))
    print('saved', a.out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
```

- [x] **Step 4: 跑测试确认绿**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_es2.py`
Expected: `5 passed`

- [x] **Step 5: 提交**

```bash
git add repair_lab/es2_metrics.py tests/test_es2.py
git commit -m "feat(es2): 三组数字现场重算与指标报告"
```

---

### Task 4: `repair_lab/es2_review.py`（198 行人工对照表）

**Files:**
- Create: `repair_lab/es2_review.py`
- Modify: `tests/test_es2.py`（追加本任务测试）

- [x] **Step 1: 写失败测试**（追加到 `tests/test_es2.py`）

```python
def test_review_workbook_is_fact_only_and_collapses_identical_arms(tmp_path):
    from openpyxl import load_workbook
    from repair_lab.es2_review import HEADERS, build_workbook
    cases = [{'id': 'E2-01', 'q': 'Q1', 'question': '题干', 'models': ['t1'],
              'fixed_sql': 'SELECT 1 FROM t1'},
             {'id': 'E2-02', 'q': 'Q2', 'question': '题干2', 'models': ['t1'],
              'fixed_sql': 'SELECT 1 FROM t1'}]

    def arm(cfg):
        return {t['case_id']: t for t in [
            _trace('E2-01', cfg, True, True, ['t1'], 'SELECT 1 FROM t1'),
            _trace('E2-02', cfg, False, False, ['t9'], 'SELECT 1 FROM t9'),
        ]}

    traces = {cfg: arm(cfg) for cfg in ('A', 'B', 'C')}
    out = tmp_path / 'review.xlsx'
    build_workbook(cases, traces, out, run_id='test-run', manifest={})
    wb = load_workbook(out)
    ws = wb['对照表']
    assert [c.value for c in ws[1]] == HEADERS
    assert ws.max_row == 1 + len(cases)
    assert ws.cell(2, 1).value == 'E2-01' and ws.cell(2, 2).value == 'Q1'
    assert ws.cell(2, 5).value == 'SELECT 1 FROM t1'
    assert ws.cell(2, 6).value == '同首轮'
    assert ws.cell(2, 11).value in (None, '')   # 人工判断列留白
    assert 'gold' in (ws.cell(3, 10).value or '').lower() or '无差异' in (ws.cell(3, 10).value or '')
    assert '说明' in wb.sheetnames
```

- [x] **Step 2: 跑测试确认红**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_es2.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'repair_lab.es2_review'`

- [x] **Step 3: 实现模块**（用 openpyxl，列顺序严格按规格 §6.2；只摆事实，不打勾叉、不写「等价/不等价」；末轮与首轮相同写「同首轮」；A/B/C 一致时折叠成单值、不一致时按档分行）

```python
# repair_lab/es2_review.py
# ---------------------------------------------------------------------------
# ES2 人工对照表:按题组织 198 行,只摆事实,判断留给人。
# 只读 cases + traces + manifest + 磁带(取 disable_thinking 分布),不联网、不判分。
# ---------------------------------------------------------------------------
import argparse
import collections
import json
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from repair_lab.grading import extract_elements

HEADERS = ['题号(E2)', '清单Q', '题干', '标准答案 SQL', '首轮 SQL', '末轮 SQL',
           '轮数', '首轮ok', '末轮ok', '表集合差异', '人工判断', '备注']
CONFIGS = ('A', 'B', 'C')


def collapse(values: dict) -> str:
    vals = [str(values[c]) for c in CONFIGS]
    return vals[0] if vals[0] == vals[1] == vals[2] else '\n'.join(
        f'{c}: {values[c]}' for c in CONFIGS)


def table_diff(gold: set[str], final: set[str]) -> str:
    """只写差异事实,不写判分/等价结论。"""
    only_gold, only_final = sorted(gold - final), sorted(final - gold)
    if not only_gold and not only_final:
        return '无差异'
    return '; '.join(filter(None, [
        f'gold 独有: {", ".join(only_gold)}' if only_gold else '',
        f'末轮独有: {", ".join(only_final)}' if only_final else '',
    ]))


def anomalies(case_id: str, arms: dict[str, dict]) -> list[str]:
    out = []
    for cfg in CONFIGS:
        tr = arms[cfg].get(case_id)
        if tr is None:
            out.append(f'{cfg} 缺 trace')
            continue
        for r in tr['rounds']:
            if r.get('llm') is None:
                out.append(f'{cfg} 第{r["round"]}轮无 LLM 记录')
            elif not (r.get('sql') or '').strip():
                out.append(f'{cfg} 第{r["round"]}轮输出未解析出 SELECT')
            elif 'select' not in str(r['llm'].get('response', '')).lower():
                out.append(f'{cfg} 第{r["round"]}轮原始回答里不含 select(疑异常/截断)')
    first = {c: arms[c][case_id]['rounds'][0]['sql'] for c in CONFIGS if case_id in arms[c]}
    if len(first) == 3 and len(set(first.values())) != 1:
        out.append('首轮 SQL 在 A/B/C 间不一致(异常)')
    return list(dict.fromkeys(out))


def build_workbook(cases: list[dict], traces: dict[str, dict[str, dict]],
                   out: Path | str, *, run_id: str, manifest: dict,
                   cassette: Path | str | None = None) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = '对照表'
    thin = Side(style='thin', color='BBBBBB')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ws.append(HEADERS)
    for j in range(1, len(HEADERS) + 1):
        c = ws.cell(1, j)
        c.fill = PatternFill('solid', fgColor='DDEBF7')
        c.font = Font(bold=True)
        c.border = border
        c.alignment = Alignment(wrap_text=True, vertical='center', horizontal='center')
    for case in cases:
        cid = case['id']
        arms = {c: traces.get(c, {}) for c in CONFIGS}
        present = {c: arms[c][cid] for c in CONFIGS if cid in arms[c]}
        if not present:
            ws.append([cid, case.get('q'), case['question'], case.get('fixed_sql') or '',
                       '', '', '', '', '', '', '', '缺 trace'])
            continue
        ref = present['A'] if 'A' in present else next(iter(present.values()))
        first_sql = ref['rounds'][0]['sql']
        last = {c: ('同首轮' if tr['rounds'][-1]['sql'] == first_sql else tr['rounds'][-1]['sql'])
                for c, tr in present.items()}
        used = {c: str(tr['rounds_used']) for c, tr in present.items()}
        fok = {c: '通过' if tr['rounds'][0]['compile']['ok'] else '未通过'
               for c, tr in present.items()}
        lok = {c: '通过' if tr['final_ok'] else '未通过' for c, tr in present.items()}
        gold = set(case['models'])
        diffs = {}
        for c, tr in present.items():
            final = set(extract_elements(tr['rounds'][-1]['sql'])['tables'])
            diffs[c] = table_diff(gold, final)
        fill = lambda d, key='': {c: (d.get(c) if c in d else key) for c in CONFIGS}
        ws.append([cid, case.get('q'), case['question'], case.get('fixed_sql') or '',
                   first_sql, collapse(fill(last)), collapse(fill(used)),
                   collapse(fill(fok)), collapse(fill(lok)), collapse(fill(diffs)),
                   '', '; '.join(anomalies(cid, arms))])
    for row in ws.iter_rows(min_row=2, max_row=1 + len(cases), max_col=len(HEADERS)):
        for c in row:
            c.border = border
            c.alignment = Alignment(wrap_text=True, vertical='top')
    for j, w in enumerate([12, 9, 40, 55, 55, 55, 9, 10, 10, 30, 18, 30], 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = 'A2'
    ws.row_dimensions[1].height = 30

    info = wb.create_sheet('说明')
    dt = collections.Counter()
    n_calls = 0
    if cassette and Path(cassette).exists():
        for line in Path(cassette).read_text(encoding='utf-8').splitlines():
            if line.strip():
                dt[json.loads(line)['call'].get('disable_thinking')] += 1
                n_calls += 1
    rows = [
        ['run_id', run_id],
        ['mode', manifest.get('mode', '')],
        ['model', manifest.get('model', '')],
        ['temperature', str(manifest.get('temperature', ''))],
        ['options', json.dumps(manifest.get('options', {}), ensure_ascii=False, sort_keys=True)],
        ['cases_sha256(manifest)', manifest.get('cases_sha256', '')],
        ['磁带 disable_thinking 分布',
         json.dumps({str(k): v for k, v in dt.items()}, ensure_ascii=False) + f'(共 {n_calls} 次调用)'],
        [],
        ['一、本表是什么', f'本次单次录制的原始材料,按题组织共 {len(cases)} 行,供人工逐题阅卷。'],
        ['', '不含判分结果、汇总数字、通过率或「涨/跌」结论;「人工判断」列留白,对错一律由人判断。'],
        [],
        ['二、为什么不是 3 倍行数', 'A/B/C 共用同一条 generate 磁带记录(调用身份里 config 恒为 None),首轮 SQL 逐题相同,只陈列一次。'],
        ['', '三档只在修复轮分叉;末轮 SQL / 轮数 / ok / 表集合差异一致时写单值,不一致时按 A/B/C 分行列出。'],
        [],
        ['三、列的含义', '「首轮ok」「末轮ok」= 对应轮 compile_sql() 是否通过,不是判分、也不代表与标准答案结果相同。'],
        ['', '「表集合差异」= gold(清单 SQL 的 FROM/JOIN 表映射)与末轮 SQL 解出的表集合之差,只写差集事实。'],
        ['', '「末轮 SQL」与首轮相同写「同首轮」,不重复贴大段。'],
        [],
        ['四、参数(可复现)', 'mode=record;context=select;--fair-context;--value-domain-columns;--rounds 4;--start generate;未加 --grade。'],
        ['', '关 thinking 通过环境变量 LLM_DISABLE_THINKING=1 显式设置,取值分布见上。'],
        ['', '先验(--prior-weight 1.0)与评测集同源,分数只能看趋势,不能当门槛。'],
        [],
        ['五、异常', 'content=null / 抛错 / 截断 / 首轮三档不一致,如实记在「备注」列,不丢样本、不偷偷重试。'],
    ]
    for r in rows:
        info.append(r)
    info.column_dimensions['A'].width = 30
    info.column_dimensions['B'].width = 110
    for row in info.iter_rows(min_row=1, max_row=info.max_row, max_col=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical='top')
    wb.save(out)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='ES2 人工对照表')
    p.add_argument('--cases', default='cases/es2_official.json')
    p.add_argument('--run', required=True, help='traces/<run-id> 目录')
    p.add_argument('--run-id', default=None)
    p.add_argument('--cassette', default=None)
    p.add_argument('--out', default='docs/es2_official_人工对照表.xlsx')
    a = p.parse_args(argv)
    cases = json.loads(Path(a.cases).read_text(encoding='utf-8'))
    run_dir = Path(a.run)
    run_id = a.run_id or run_dir.name
    manifest = json.loads((run_dir / 'manifest.json').read_text(encoding='utf-8'))
    cassette = a.cassette or f'cassettes/{run_id}.jsonl'
    traces = {c: {p.stem: json.loads(p.read_text(encoding='utf-8'))
                  for p in sorted((run_dir / c).glob('*.json'))} for c in CONFIGS}
    build_workbook(cases, traces, a.out, run_id=run_id, manifest=manifest, cassette=cassette)
    print('rows', len(cases), 'saved', a.out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
```

- [x] **Step 4: 跑测试确认绿**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_es2.py`
Expected: `6 passed`

- [x] **Step 5: 提交**

```bash
git add repair_lab/es2_review.py tests/test_es2.py
git commit -m "feat(es2): 198 行人工对照表生成器"
```

---

### Task 5: 新建检索缓存（联网，规格 §5.1 已单独确认）

**Files:**
- Create: `retrieval/es2-index.json`

- [x] **Step 1: 记下旧缓存指纹（证明没被覆盖）**

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -c "
from repair_lab.trace import sha256_tree
print(sha256_tree('retrieval/index.json'))
"
```
Expected: `f6b6c1e5978fb147bd02423ca53914417cc825a00a67638d0bb8816776974d0e`

- [x] **Step 2: 建缓存**

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode index --cases cases/es2_official.json \
  --questions 200道问题SQL清单-修订.md \
  --index-out retrieval/es2-index.json \
  --semantic-root semantic_schema \
  --candidate-k 40 --column-desc-budget 800
```
Expected: `index 完成: retrieval/es2-index.json`；耗时数分钟（约 200 次 rerank + 若干 embedding 批）。

- [x] **Step 3: 核对键数与旧缓存未动**

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -c "
import json
from repair_lab.trace import sha256_tree
d=json.load(open('retrieval/es2-index.json',encoding='utf-8'))
print('question keys',len(d['questions']),'documents',len(d['documents']),'dimension',d['dimension'])
print('es2-index sha256',sha256_tree('retrieval/es2-index.json'))
print('old index sha256',sha256_tree('retrieval/index.json'))
"
```
Expected: `question keys 198`；`old index sha256` 仍是 `f6b6c1e5…`。若键数不是 198,先查 `collect_questions()` 去重结果再继续。

---

### Task 6: 全量录制 198 题 × A/B/C（联网，已单独确认）

**Files:**
- Create: `cassettes/official-2026-12-14-es2-nothink-select-r1.jsonl`
- Create: `traces/official-2026-12-14-es2-nothink-select-r1/`

- [x] **Step 1: 确认 run-id 与磁带都是全新的**

```bash
ls cassettes/official-2026-12-14-es2-nothink-select-r1.jsonl traces/official-2026-12-14-es2-nothink-select-r1 2>&1
```
Expected: 两者都不存在。

- [x] **Step 2: 后台启动录制**（`LLM_DISABLE_THINKING=1` 显式关 thinking；`run_with_readme.inject()` 不覆盖已有环境变量）

```bash
cd /e/trae_projects/data-query && LLM_DISABLE_THINKING=1 PYTHONIOENCODING=utf-8 \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id official-2026-12-14-es2-nothink-select-r1 \
  --config all --cases cases/es2_official.json --prompts prompts \
  --cassettes cassettes --out traces --semantic-root semantic_schema \
  --dialect hive --emit catalog --rounds 4 --start generate \
  --context select --retrieval-index retrieval/es2-index.json \
  --fair-context --value-domain-columns \
  --top-n 12 --rerank-weight 0.5 --prior-weight 1.0 \
  --prior-questions 200道问题SQL清单-修订.md --column-desc-budget 800 \
  > e:/tmp/es2-record.log 2>&1
```
用 `Bash(run_in_background=true)` 跑，日志落 `e:/tmp/es2-record.log`。录制是内存里全跑完才 `write_run`,途中只有磁带在增长,用磁带行数看进度:

```bash
wc -l cassettes/official-2026-12-14-es2-nothink-select-r1.jsonl
```
不要并发启动第二个录制进程（同一磁带追加会 `CassetteConflict`）。若中途失败,磁带已录的行保留,修完原因后用**同一 run-id** 续录即可（key 命中不重调 LLM）；但若改动了 `disable_thinking`/`max_tokens`/prompt/context,必须换新 run-id + 空磁带。

- [x] **Step 3: 跑完核对**

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -c "
import json, collections
from pathlib import Path
from repair_lab.trace import sha256_tree
run='official-2026-12-14-es2-nothink-select-r1'
d=f'traces/{run}'
m=json.load(open(d+'/manifest.json',encoding='utf-8'))
print('configs',m['configs'],'case_ids',len(m['case_ids']))
print('cases_sha256 match',m['cases_sha256']==sha256_tree('cases/es2_official.json'))
print('options',json.dumps(m['options'],ensure_ascii=False,sort_keys=True))
print('model',m['model'],'temperature',m['temperature'],'mode',m['mode'])
for c in ('A','B','C'): print(c,'traces',len(list(Path(d,c).glob('*.json'))))
dt=collections.Counter(json.loads(l)['call'].get('disable_thinking') for l in open(f'cassettes/{run}.jsonl',encoding='utf-8') if l.strip())
print('disable_thinking',dict(dt))
print('summary',json.load(open(d+'/summary.json',encoding='utf-8'))['C'])
"
```
Expected: `configs ['A','B','C']`、`case_ids 198`、每档 198 个 trace、`cases_sha256 match True`、`disable_thinking {True: N}`（全为 True）、`mode record`、`temperature 0.0`、`options` 中 `retrieval_index_sha256` 等于 Task 5 的新缓存指纹。

---

### Task 7: 生成三样交付物并逐条自检完成标准

- [x] **Step 1: 生成报告与对照表**

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m repair_lab.es2_metrics \
  --cases cases/es2_official.json \
  --run traces/official-2026-12-14-es2-nothink-select-r1 \
  --index retrieval/es2-index.json --out docs/es2_official_全量评测报告.md
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m repair_lab.es2_review \
  --cases cases/es2_official.json \
  --run traces/official-2026-12-14-es2-nothink-select-r1 \
  --out docs/es2_official_人工对照表.xlsx
```

- [x] **Step 2: 自检（规格 §8 逐条）**

1. `cases/es2_official.json` 198 题、`load_cases()` 无校验错 —— Task 2 已核。
2. 拒绝清单原样贴出 + 逐条性质 —— `docs/es2_official_真值质量.md`。
3. 新缓存走新路径、旧 `retrieval/index.json` 未覆盖 —— Task 5 已核指纹。
4. 198 × A/B/C 全有 trace、manifest 的 `cases_sha256` = 新文件指纹 —— Task 6 已核。
5. 报告含三组数字 + 被修坏的题 + 同源声明 —— 读报告核对 §1/§2/§3/§5。
6. 对照表 198 行齐全、无判分列 —— `openpyxl` 读 `max_row == 199`、`HEADERS` 中「人工判断」列全空、无「等价/不等价」字样。
7. 报告写明四变量同动、新旧分数不可比、旧 31 题集归档 —— §6/§7。

```bash
PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -c "
from openpyxl import load_workbook
wb=load_workbook('docs/es2_official_人工对照表.xlsx')
ws=wb['对照表']
print('rows',ws.max_row-1,'cols',ws.max_column)
print('judgement col filled',sum(1 for r in range(2,ws.max_row+1) if ws.cell(r,11).value))
"
```
Expected: `rows 198`、`cols 12`、`judgement col filled 0`。

- [x] **Step 3: 新测试全绿、既有红灯原样**

```bash
.venv/Scripts/python.exe -m pytest -q tests/test_es2.py
```
Expected: `6 passed`。全套 `pytest -q` 预期仍是那 7 条既有红灯、无新增红灯（全程 4~5 分钟,只在收尾跑一次）。实际收尾:执行前 7 failed / 409 passed → 收尾 7 failed / 426 passed,仍是同一 7 条;中间出现过 1 条新红(基线守护),按下文「执行偏差记录」第 2 条登记后消除。

- [x] **Step 4: 提交文档类交付物**

```bash
git add repair_lab/es2_metrics.py repair_lab/es2_review.py tests/test_r018_closure.py \
  cases/archive/es2_official.2026-12-14.json
git commit -m "fix(es2): 登记第三代基线并补齐报告口径"
git add docs/es2_official_全量评测报告.md docs/es2_official_人工对照表.xlsx \
  docs/superpowers/plans/2026-12-14-es2-official-full-eval.md
git commit -m "docs(es2): 全量评测三组数字与 198 行人工对照表"
```
大体积的 `retrieval/es2-index.json`、`cassettes/...`、`traces/...` 按仓库既有习惯不入库（`.gitignore` 已排除 cassettes/traces 一类产物时尤其如此），只在报告里留指纹。

---

## Self-Review（对照规格）

- **§1–§3 判据**：`compute()` 直接读 `trace['final_ok']`、`rounds[0]['compile']['ok']`；表集合用 `extract_elements()['tables']` 与 `case['models']`（`models` 来自 `parse_question_sql_list()` 的 gold）；严格/宽松两套；被修坏的题逐条列；分母恒为 `len(cases)`；无 `--grade`、无统计检验、无加权总分。
- **§4 真值**：198 题、`E2-01…E2-198`、保留 Q 号跳号、字段白名单、不补 `broken_sql`；归一化只在 cases 生成时做（用户已确认），清单原文不动；修前/修后拒绝清单与性质写进真值质量报告；不改语义层。
- **§5 评测**：新缓存路径、新 run-id、空磁带、`--start generate`、现役 select 档全参数、`LLM_DISABLE_THINKING=1`、先验默认 1.0 且报告声明同源。
- **§6 产出**：指标报告三组数字 + 交叉 + 声明；198 行 xlsx 十二列、只摆事实；指纹清单。
- **§7/§8**：四变量、不可比、旧集归档、完成标准逐条自检。
- **§9 别顺手做**：不改语义层/旧缓存/旧 cases/旧 run-id；不做统计检验、不写涨跌、不补 broken_sql、不调分母；既有 7 条红灯不动、如实交代。
- **占位符扫描**：无 TBD/TODO；每个改代码的步骤都给了完整代码与确切命令。
- **类型一致性**：`build_cases() -> list[dict]`、`check_truth() -> list[dict]`（含 `id/q/phase/error/hints`）、`compute(cases, traces, exempt_q) -> dict`、`load_traces() -> dict[str, dict[str, dict]]`、`build_workbook(cases, traces, out, *, run_id, manifest, cassette)`；`CONFIGS`/`HEADERS` 在三个模块间逐值一致。

---

## 执行偏差记录（收尾如实登记）

1. **测试夹具按生产形状修正**：Task 3/4 的测试最初把 traces 当 list 传，实际 `compute()` / `build_workbook()` 收的是 `load_traces()` 产出的 `{cfg: {case_id: trace}}` 字典；测试与本计划里的夹具同步改成字典。对照表测试的合成 case 少了 `models`，补上。`test_exempt_questions_stay_in_denominator` 最初断言 strict/loose 为 0/0，实测该合成 case 的末轮表集合与 gold 相等，改为 1/1（测试与本计划同步）。`es2_review.py` 说明页原写「也不代表与标准答案等价」，按规格「不写等价/不等价」改成「也不代表与标准答案结果相同」。
2. **多登记了一代基线**：新 run 的 `cases_sha256` 不在 `tests/test_r018_closure.py` 的 `SNAPSHOTS` 里，`test_every_run_records_a_known_and_archived_baseline` 因此报过 1 条新红。按该文件自身写明的机制「加一代基线 = 加一个快照文件 + 一行登记」，冻结 `cases/archive/es2_official.2026-12-14.json`（逐字节复制现役 cases，工作树 CRLF 字节）并登记第三项；纯 LF 断言只对旧两代 `R018_SNAPSHOTS` 生效，新快照改断言「逐字节等于 `cases/es2_official.json`」。旧 7 条红灯不动，报告 §7 增列快照指纹、§8 写明这次登记。
3. **编码前缀造成的假红灯**：用 `PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m pytest -q` 跑全套时多出 4 条 `test_cli.py` 失败，原因是子进程 stdout 被父进程按 GBK 解码（`UnicodeDecodeError: 'gbk' codec can't decode byte 0xaa`），随后 `json.loads(None)` 抛 TypeError；去掉该前缀单独跑 `pytest -q tests/test_cli.py` → 5 passed。属命令环境产物，不是代码回归，未改 `cli.py` 相关代码。
4. **收尾数字**：`pytest -q tests/test_es2.py` → 6 passed；`pytest -q tests/test_r018_closure.py tests/test_es2.py` → 14 passed；全套 `pytest -q`（不加编码前缀）7 failed / 426 passed，与执行前 7 failed / 409 passed 是同一 7 条旧红灯。

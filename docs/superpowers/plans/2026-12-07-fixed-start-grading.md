# 固定起点与 T1/T2 判分 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 repair_lab 支持从 `case['broken_sql']` 起跑、新增 T1/T2 离线判分，并一次跑完 A/B/C、重录磁带、产出新的结论分析报告。

**Architecture:** 新增两个纯离线模块（`grading.py` 判分、`analyze.py` 出报告用统计表），在 `loop.py` / `cli.py` / `trace.py` 上做增量改动；新行为全部由 `--start broken` / `--grade` 两个开关控制，默认路径逐字节不变，旧磁带与旧报告仍可复现。判分不进 prompt、不进磁带 key，规则调整只需离线 replay 重算。

**Tech Stack:** Python 3.11、标准库 `difflib` / `re` / `collections` / `argparse` / `hashlib` / `json`、`sql_compiler.compile_sql()`（只读）、sqlglot 29.0.1（既有依赖，本计划不直接用它解析）、pytest 9.0.3、自定义 JSONL 磁带（`repair_lab/llm.py`）。

**约定（先读）：**
- 关联 spec：[2026-12-07-fixed-start-grading-design.md](../specs/2026-12-07-fixed-start-grading-design.md)。用户已确认 A/B/C 三档与 4 份 `prompts/*.txt` 一字不改、只加 T1/T2（不做 T3）、`--rounds 4`、新 run-id `official-2026-12-07-fixed`。
- 本仓库**不是 git repo，也没有 worktree**，所有改动直接落在主工作目录。计划里每个 Task 末尾的「提交」一律跳过，与前一份计划一致。
- Python 解释器统一用仓库内 `.venv/Scripts/python.exe`；**不要设置 `PYTHONIOENCODING`**（会干扰迭代 1 的 CLI 子进程测试），需要看中文输出时用 `Path.read_text(encoding='utf-8')`。
- 按报告 §6 的约定走 RED→GREEN：先写失败测试、跑出 RED，再写实现、跑出 GREEN。
- `sql_compiler/`、`semantic_schema/`、`cases/*.json`、`prompts/*.txt`、`repair_lab/feedback.py`、`repair_lab/llm.py`、`repair_lab/cases.py`、`repair_lab/run_with_readme.py` 全程不改。
- 修改现有文件前先读一遍相关行，确认行号与内容；Windows 上写文件保持 LF（`trace.py:write_json()` 已保证）。

---

## File Structure

| 文件 | 责任 | 动作 |
| --- | --- | --- |
| `repair_lab/grading.py` | 纯离线判分：token 化、修复区 / 报错锚点 / 相似度 / 不变式，输出 `grade` dict | 新增 |
| `repair_lab/analyze.py` | 纯读盘：把一次 run 的判分结果打成 Markdown 表，供报告复核 | 新增 |
| `repair_lab/loop.py` | 单 case 闭环；新增 `start` 参数与固定起点分支 | 修改 |
| `repair_lab/cli.py` | 新增 `--start` / `--grade`、编排判分、manifest 选项 | 修改 |
| `repair_lab/trace.py` | `_summary()` 的可选判分计数 | 修改（只动这一个函数） |
| `repair_lab/README.md` | 新参数、固定起点语义、新 run-id、重放注意事项 | 修改 |
| `tests/test_grading.py` | 31 条标准答案作正例 + 五类反例 + 边界 | 新增 |
| `tests/test_fixed_start.py` | 固定起点行为、A/B/C 共用起点、缺字段、默认不变、replay 一致性 | 新增 |
| `tests/test_analyze.py` | `build_report()` 冒烟 | 新增 |
| `docs/迭代2固定起点判分分析报告.md` | 新报告 | 新增 |
| `cassettes/official-2026-12-07-fixed.jsonl` | 新录制磁带 | 新增（Task 6，需单独确认） |
| `traces/official-2026-12-07-fixed/` | 新 run 产物 | 新增（Task 6） |

---

### Task 1: `repair_lab/grading.py` 与 `tests/test_grading.py`

**Files:**
- Create: `repair_lab/grading.py`
- Create: `tests/test_grading.py`
- 说明：`repair_lab/__init__.py` 不需要改导出，用 `from repair_lab.grading import ...` 即可。

- [x] **Step 1: 写失败测试（完整文件）**

创建 `tests/test_grading.py`，内容如下：

```python
# tests/test_grading.py
# ---------------------------------------------------------------------------
# T1 定位准 / T2 关键条件保留 的纯离线判分测试。
# 正例用 31 条正式 case 自带的 fixed_sql(标准答案),反例用人工篡改 SQL,
# 全程不联网、不碰 LLM 与语义层。
# ---------------------------------------------------------------------------
import json
import re
from pathlib import Path

import pytest

from repair_lab.grading import grade_case, tokenize

ROOT = Path(__file__).parent.parent
CASES = json.loads((ROOT / 'cases' / 's2gs_official.json').read_text(encoding='utf-8'))
BY_ID = {case['id']: case for case in CASES}


def _trace(final_sql, final_ok=True):
    return {'final_ok': final_ok, 'rounds': [{'sql': final_sql}]}


def test_tokenize_is_case_insensitive_and_keeps_string_literals():
    assert tokenize("SELECT COUNT(DISTINCT did) FROM t WHERE country='中国';") == [
        'select', 'count', '(', 'distinct', 'did', ')', 'from', 't',
        'where', 'country', '=', "'中国'",
    ]


def test_tokenize_keeps_dotted_names_as_one_token():
    assert tokenize('SELECT t.did FROM t;') == ['select', 't.did', 'from', 't']


def test_all_31_standard_answers_pass_t1_t2_t4():
    for case in CASES:
        grade = grade_case(case, _trace(case['fixed_sql']))
        assert grade['t1']['pass'] is True, (case['id'], grade['t1'])
        assert grade['t2']['pass'] is True, (case['id'], grade['t2'])
        assert grade['t4']['pass'] is True, case['id']
        assert grade['targeted_ok'] is True, case['id']


def test_no_change_fails_t1_but_keeps_t2():
    case = BY_ID['S2-08']
    grade = grade_case(case, _trace(case['broken_sql'], final_ok=False))
    assert grade['t1']['at_error'] is False
    assert grade['t1']['no_rewrite'] is True
    assert grade['t1']['pass'] is False
    assert grade['t2']['pass'] is True
    assert grade['t4']['pass'] is False
    assert grade['targeted_ok'] is False


def test_dropping_date_window_fails_t2():
    case = BY_ID['S2-08']
    sql = re.sub(r"\n\s*AND dt BETWEEN[^;]*", '', case['fixed_sql'])
    grade = grade_case(case, _trace(sql))
    assert grade['t2']['pass'] is False
    assert "'20261001'" in grade['t2']['missing_tokens']
    assert 'between' in grade['t2']['missing_tokens']


def test_dropping_country_filter_fails_t2():
    case = BY_ID['S2-08']
    sql = case['fixed_sql'].replace("country='中国' AND ", '')
    grade = grade_case(case, _trace(sql))
    assert grade['t2']['pass'] is False
    assert "'中国'" in grade['t2']['missing_tokens']


def test_changing_aggregation_fails_t2():
    case = BY_ID['S2-08']
    sql = case['fixed_sql'].replace('COUNT(*)', 'COUNT(1)')
    grade = grade_case(case, _trace(sql))
    assert grade['t2']['pass'] is False
    assert '*' in grade['t2']['missing_tokens']


def test_full_rewrite_fails_t1_and_t2():
    case = BY_ID['S2-08']
    grade = grade_case(case, _trace('SELECT 1'))
    assert grade['t1']['no_rewrite'] is False
    assert grade['t1']['pass'] is False
    assert grade['t2']['pass'] is False


def test_unrelated_table_rewrite_fails_t1():
    case = BY_ID['S2-08']
    grade = grade_case(case, _trace('SELECT COUNT(*) FROM dwd_aoi_info'))
    assert grade['t1']['no_rewrite'] is False


def test_parse_error_anchor_comes_from_hints_message():
    case = BY_ID['S2-01']
    grade = grade_case(case, _trace(case['fixed_sql']))
    assert grade['t1']['error_anchor']['source'] == 'hints.message'


def test_multi_round_feedback_list_is_supported():
    case = BY_ID['S2-27']
    grade = grade_case(case, _trace(case['fixed_sql']))
    assert grade['t1']['error_anchor']['source'].startswith('hints.')


def test_missing_anchor_fields_raise_clear_error():
    with pytest.raises(ValueError, match='broken_sql'):
        grade_case({'id': 'x', 'fixed_sql': 'SELECT 1'}, _trace('SELECT 1'))
    with pytest.raises(ValueError, match='fixed_sql'):
        grade_case({'id': 'x', 'broken_sql': 'SELECT 1'}, _trace('SELECT 1'))


def test_grade_is_deterministic_and_does_not_mutate_inputs():
    case = BY_ID['S2-10']
    before_case = json.dumps(case, ensure_ascii=False, sort_keys=True)
    trace = _trace(case['fixed_sql'])
    before_trace = json.dumps(trace, ensure_ascii=False, sort_keys=True)
    first = grade_case(case, trace)
    assert grade_case(case, trace) == first
    assert json.dumps(case, ensure_ascii=False, sort_keys=True) == before_case
    assert json.dumps(trace, ensure_ascii=False, sort_keys=True) == before_trace


def test_empty_llm_output_is_scored_not_crashed():
    grade = grade_case(BY_ID['S2-08'], _trace('', final_ok=False))
    assert grade['t1']['pass'] is False
    assert grade['t2']['pass'] is False
    assert grade['targeted_ok'] is False
```

- [x] **Step 2: 跑测试确认 RED**

Run: `.venv/Scripts/python.exe -m pytest tests/test_grading.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'repair_lab.grading'`（或 `ImportError`）。若出现其它错误，先修测试文件本身，不要提前写实现。

- [x] **Step 3: 写实现（完整文件）**

创建 `repair_lab/grading.py`，内容如下：

```python
# repair_lab/grading.py
# ---------------------------------------------------------------------------
# 纯离线判分:T1 定位准 / T2 关键条件保留 / T4 可编译(沿用 trace.final_ok)。
# 只读 case 与 trace,不联网、不碰 LLM / 语义层 / 编译器、不修改入参。
# 判分不进 prompt、不进磁带 key,规则调整后用同一份磁带 replay 即可重算。
#
# 为什么不用 sqlglot 解析:S2-01 / S2-02 注入的就是 parse_error,AST 必然
# 解析失败;而 token 序列在语法错误下仍可逐例比较。
# ---------------------------------------------------------------------------
from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

# 字符串字面量 / ASCII 标识符(允许 t.did 这种带点名字) / 数字 / 运算符标点。
# 不匹配的字面量反斜杠、ANSI 下划线转义直接跳过。
_TOKEN = re.compile(
    r"'(?:[^']|'')*'"
    r"|[A-Za-z_][A-Za-z_0-9.]*"
    r"|\d+(?:\.\d+)?"
    r"|<=|>=|!=|<>|\|\||[(),;=<>+\-*/]"
)
_ANSI = re.compile(r'\x1b\[[0-9;]*m')
_LINE_COL = re.compile(r'Line\s+(\d+),\s*Col:\s*(\d+)')
# 只从这五个键取报错锚点:available / candidates / aliases 这类清单会引入
# 过多无关下标,让 at_error 形同虚设。
_ANCHOR_KEYS = ('missing', 'column', 'model', 'left', 'right')
_TOLERANCE = 2          # 修复区 / 锚点 / 改动位置向两侧的 token 容差
_SIMILARITY_FLOOR = 0.55
_SIMILARITY_MARGIN = 0.15


def tokenize(sql: str) -> list[str]:
    """把 SQL 切成可比较的 token 序列;统一小写、忽略首尾空白与结尾分号。"""
    return [token for token, _, _ in _spans(sql)]


def _spans(sql: str) -> list[tuple[str, int, int]]:
    text = sql.strip().rstrip(';').strip().lower()
    return [(m.group(0), m.start(), m.end()) for m in _TOKEN.finditer(text)]


def _ratio(left: list[str], right: list[str]) -> float:
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


def _changed_positions(broken: list[str], other: list[str]) -> set[int]:
    """broken → other 的差异落在 broken 侧的哪些下标。

    SequenceMatcher 对 insert 给出 i1 == i2,此时没有 token 被删,但「在这里
    插入了东西」仍然是改动,所以补记插入点 i1 与 i1-1。
    """
    positions: set[int] = set()
    for tag, i1, i2, _j1, _j2 in SequenceMatcher(
            None, broken, other, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        positions.update(range(i1, i2))
        if i1 == i2:
            positions.add(i1)
            if i1 > 0:
                positions.add(i1 - 1)
    return positions


def _expand(positions: set[int], size: int) -> set[int]:
    return {q for p in positions
            for q in range(p - _TOLERANCE, p + _TOLERANCE + 1)
            if 0 <= q < size}


def _ranges(positions: set[int]) -> list[list[int]]:
    """把下标集合压成升序半开区间 [[start, end), ...],便于写进 trace。"""
    out: list[list[int]] = []
    for p in sorted(positions):
        if out and p == out[-1][1]:
            out[-1][1] = p + 1
        else:
            out.append([p, p + 1])
    return out


def _first_feedback(case: dict) -> dict:
    """取首轮错误 JSON;E 组(S2-26/27/28)是带轮次的数组。"""
    feedback = case.get('feedback_json')
    if isinstance(feedback, list):
        feedback = feedback[0].get('feedback_json', {}) if feedback else {}
    return feedback if isinstance(feedback, dict) else {}


def _error_anchor(case: dict, broken_sql: str, broken: list[str],
                  repair_zone: set[int]) -> tuple[set[int], str, list[str]]:
    """把报错指出的位置映射到 broken token 下标;映射不到就退回修复区。

    返回 (扩展后的下标集合, 来源, 点名的词)。parse 错误没有结构化行列字段,
    只能从 hints.message 的 `Line 1, Col: N` 读;ANSI 下划线转义先剥掉。
    """
    hints = _first_feedback(case).get('hints') or {}
    found: set[int] = set()
    terms: set[str] = set()
    sources: list[str] = []
    for key in _ANCHOR_KEYS:
        value = hints.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        term = value.strip().lower()
        hit = {i for i, token in enumerate(broken)
               if token == term or (len(term) >= 3 and term in token)}
        if hit:
            found |= hit
            terms.add(term)
            sources.append(f'hints.{key}')
    if not found and isinstance(hints.get('message'), str):
        match = _LINE_COL.search(_ANSI.sub('', hints['message']))
        if match:
            line, col = int(match.group(1)), int(match.group(2))
            # 行列偏移按原始 SQL 文本算;spans 用的是去首尾空白后的小写文本,
            # 只在 parse 错误(基本都是 Line 1)上用到,偏差在 _TOLERANCE 内。
            lines = broken_sql.splitlines()
            if 1 <= line <= len(lines):
                offset = sum(len(text) + 1 for text in lines[:line - 1]) + col - 1
                spans = _spans(broken_sql)
                covering = [i for i, (_t, start, end) in enumerate(spans)
                            if start <= offset < end]
                if not covering and spans:
                    covering = [min(range(len(spans)),
                                    key=lambda i: abs(spans[i][1] - offset))]
                if covering:
                    found |= set(covering)
                    terms.add(f'Line {line}, Col: {col}')
                    sources = ['hints.message']
    if not found:
        return repair_zone, 'golden_diff', []
    return _expand(found, len(broken)), '+'.join(sources), sorted(terms)


def grade_case(case: dict, trace: dict) -> dict:
    """给一条 case 的 trace 打 T1 / T2 / T4,返回可直接 json.dumps 的 dict。"""
    broken_sql = case.get('broken_sql')
    fixed_sql = case.get('fixed_sql')
    if not isinstance(broken_sql, str) or not broken_sql.strip():
        raise ValueError(f"case {case.get('id')} 缺少 broken_sql,无法判分")
    if not isinstance(fixed_sql, str) or not fixed_sql.strip():
        raise ValueError(f"case {case.get('id')} 缺少 fixed_sql,无法判分")

    broken = tokenize(broken_sql)
    fixed = tokenize(fixed_sql)
    final = tokenize(trace['rounds'][-1]['sql'])
    size = len(broken)

    # T1:修复区来自标准答案 broken → fixed 的差异;改动位置来自 broken → final。
    repair_zone = _expand(_changed_positions(broken, fixed), size)
    changed = _expand(_changed_positions(broken, final), size)
    anchor, anchor_source, anchor_terms = _error_anchor(
        case, broken_sql, broken, repair_zone)
    at_error = bool(changed & (anchor | repair_zone))
    golden_similarity = _ratio(broken, fixed)
    similarity = _ratio(broken, final)
    threshold = max(_SIMILARITY_FLOOR, golden_similarity - _SIMILARITY_MARGIN)
    no_rewrite = similarity >= threshold
    collateral = len(changed - repair_zone)

    # T2:标准答案也保留下来的 token 多重集,必须在最终 SQL 里一个不少。
    invariant = Counter(broken) & Counter(fixed)
    missing = invariant - Counter(final)
    t2_pass = not missing
    t4_pass = bool(trace['final_ok'])
    t1_pass = at_error and no_rewrite

    return {
        'schema': 1,
        't1': {
            'pass': t1_pass,
            'at_error': at_error,
            'no_rewrite': no_rewrite,
            'similarity': round(similarity, 6),
            'golden_similarity': round(golden_similarity, 6),
            'threshold': round(threshold, 6),
            'collateral_tokens': collateral,
            'repair_zone': _ranges(repair_zone),
            'error_anchor': {
                'source': anchor_source,
                'terms': anchor_terms,
                'positions': sorted(anchor),
            },
            'changed_positions': sorted(changed),
        },
        't2': {
            'pass': t2_pass,
            'invariant_count': sum(invariant.values()),
            'missing_tokens': sorted(missing.elements()),
        },
        't4': {'pass': t4_pass},
        'targeted_ok': bool(t1_pass and t2_pass and t4_pass),
    }
```

- [x] **Step 4: 跑测试确认 GREEN**

Run: `.venv/Scripts/python.exe -m pytest tests/test_grading.py -q`
Expected: PASS，14 条用例全过（`14 passed`）。特别核对 `test_all_31_standard_answers_pass_t1_t2_t4` 没有 assert 失败 —— 若某条 case 挂了，先打印该 case 的 `t1` / `t2` 明细再调阈值，不要放宽断言。

- [x] **Step 5: 全套回归 + 提交**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: 全绿，`0 failed`（现有 157 条一条不减，新增 14 条）。
提交：跳过（本仓库不是 git repo）。

---

### Task 2: 固定起点开关与 `--grade`（`loop.py` / `cli.py` / `trace.py`）

**Files:**
- Create: `tests/test_fixed_start.py`
- Modify: `repair_lab/loop.py`（`run_case` 签名与第 1 轮初始化）
- Modify: `repair_lab/cli.py`（`_parser()`、`_run()`、import）
- Modify: `repair_lab/trace.py`（仅 `_summary()`）

- [x] **Step 1: 写失败测试（完整文件）**

创建 `tests/test_fixed_start.py`，内容如下：

```python
# tests/test_fixed_start.py
# ---------------------------------------------------------------------------
# 固定起点(--start broken)与判分开关(--grade)的端到端测试。
# 全程离线:record 用 scripted_live 注入回答,replay 只查磁带。
# 沿用 tests/test_cli_e2e.py 的夹具口径:小语义层 + emit=bare + rounds=3。
# ---------------------------------------------------------------------------
import json
import shutil
from pathlib import Path

import pytest

from repair_lab.cli import main
from repair_lab.llm import LLMConfig, read_entries

ROOT = Path(__file__).parent.parent
MIN = ROOT / 'tests' / 'fixtures' / 'semantic_min'
PROMPTS = ROOT / 'prompts'
BROKEN = 'SELECT amount FROM orders'
FIXED = 'SELECT amt FROM orders'
CASES = [{
    'id': 'q_amount',
    'question': '查询 orders 的金额',
    'models': ['orders', 'other'],
    'broken_sql': BROKEN,
    'fixed_sql': FIXED,
    'feedback_json': {
        'ok': False, 'phase': 'validation', 'error': 'column_not_found',
        'message': '列 amount 不存在', 'hints': {'missing': 'amount'},
    },
    'invariants': '`SELECT amt` / `FROM orders` 不变',
}]
NO_BROKEN = [{
    'id': 'q_amount', 'question': '查询 orders 的金额',
    'models': ['orders', 'other'],
}]


@pytest.fixture
def lab(tmp_path):
    cases = tmp_path / 'cases.json'
    cases.write_text(json.dumps(CASES, ensure_ascii=False), encoding='utf-8')
    prompts = tmp_path / 'prompts'
    shutil.copytree(PROMPTS, prompts)
    return {
        'cases': cases,
        'prompts': prompts,
        'cassettes': tmp_path / 'cassettes',
    }


def cli_args(lab, mode, out, *, extra=()):
    return [
        '--mode', mode, '--run-id', 'run-1', '--config', 'all',
        '--cases', str(lab['cases']), '--prompts', str(lab['prompts']),
        '--cassettes', str(lab['cassettes']), '--out', str(out),
        '--semantic-root', str(MIN), '--emit', 'bare', '--rounds', '3',
        *extra,
    ]


def scripted_live(prompt):
    # 三份 repair 模板都含「上一轮 SQL」,generate 模板不含。
    return FIXED if '上一轮 SQL' in prompt else BROKEN


def record(lab, out, *, extra=()):
    return main(cli_args(lab, 'record', out, extra=extra),
                live=scripted_live,
                llm_config=LLMConfig(model='demo-model', temperature=0.0))


def replay(lab, out, *, extra=()):
    return main(cli_args(lab, 'replay', out, extra=extra))


def trace_at(out, name):
    return json.loads((out / 'run-1' / name / 'q_amount.json').read_text(encoding='utf-8'))


def test_fixed_start_never_calls_generate(lab, tmp_path):
    out = tmp_path / 'out'
    assert record(lab, out, extra=('--start', 'broken', '--grade')) == 0
    entries = read_entries(lab['cassettes'] / 'run-1.jsonl')
    assert entries
    assert all(entry['call']['role'] == 'repair' for entry in entries)
    for name in 'ABC':
        trace = trace_at(out, name)
        assert trace['rounds'][0]['sql'] == BROKEN
        assert trace['rounds'][0]['llm'] is None
        assert trace['rounds'][0]['feedback'] is None
        assert trace['rounds'][1]['sql'] == FIXED
        assert trace['rounds'][1]['llm']['role'] == 'repair'
        assert trace['final_ok'] is True
        assert trace['grade']['targeted_ok'] is True


def test_a_b_c_share_the_same_fixed_start(lab, tmp_path):
    out = tmp_path / 'out'
    assert record(lab, out, extra=('--start', 'broken', '--grade')) == 0
    traces = {name: trace_at(out, name) for name in 'ABC'}
    assert {trace['rounds'][0]['sql'] for trace in traces.values()} == {BROKEN}
    assert len({trace['rounds'][1]['llm']['key'] for trace in traces.values()}) == 3


def test_missing_broken_sql_fails_without_writing(lab, tmp_path, capsys):
    bad = tmp_path / 'no_broken.json'
    bad.write_text(json.dumps(NO_BROKEN, ensure_ascii=False), encoding='utf-8')
    lab2 = dict(lab, cases=bad)
    out = tmp_path / 'out'
    assert record(lab2, out, extra=('--start', 'broken')) == 1
    assert 'broken_sql' in capsys.readouterr().err
    assert not (out / 'run-1').exists()


def test_default_mode_is_unchanged(lab, tmp_path):
    out = tmp_path / 'out'
    assert record(lab, out) == 0
    trace = trace_at(out, 'A')
    assert trace['rounds'][0]['llm']['role'] == 'generate'
    assert 'grade' not in trace
    manifest = json.loads((out / 'run-1' / 'manifest.json').read_text(encoding='utf-8'))
    assert manifest['options'] == {'dialect': 'hive', 'emit': 'bare', 'max_rounds': 3}
    summary = json.loads((out / 'run-1' / 'summary.json').read_text(encoding='utf-8'))
    assert 'grade' not in summary['A']


def test_grade_counts_and_manifest_options(lab, tmp_path):
    out = tmp_path / 'out'
    assert record(lab, out, extra=('--start', 'broken', '--grade')) == 0
    manifest = json.loads((out / 'run-1' / 'manifest.json').read_text(encoding='utf-8'))
    assert manifest['options']['start'] == 'broken'
    assert manifest['options']['grade'] is True
    summary = json.loads((out / 'run-1' / 'summary.json').read_text(encoding='utf-8'))
    assert summary['A']['grade'] == {'t1_pass': 1, 't2_pass': 1, 'targeted_ok': 1}


def test_replay_needs_the_same_new_flags(lab, tmp_path):
    recorded = tmp_path / 'out'
    assert record(lab, recorded, extra=('--start', 'broken', '--grade')) == 0
    replayed = tmp_path / 'replayed'
    assert replay(lab, replayed, extra=('--start', 'broken', '--grade')) == 0
    for name in 'ABC':
        assert (recorded / 'run-1' / name / 'q_amount.json').read_bytes() == \
               (replayed / 'run-1' / name / 'q_amount.json').read_bytes()
```

- [x] **Step 2: 跑测试确认 RED**

Run: `.venv/Scripts/python.exe -m pytest tests/test_fixed_start.py -q`
Expected: FAIL，`error: unrecognized arguments: --start` / `--grade`（argparse 直接报错退出 2）。若报的是别的错误，先修测试文件，不要提前改实现。

- [x] **Step 3: 改 `repair_lab/loop.py`**

把 `run_case` 的签名行：

```python
def run_case(case: dict, config: str, prompts: dict, cassette, layer, options,
             max_rounds: int = 3, run_id: str = '') -> dict:
```

改成：

```python
def run_case(case: dict, config: str, prompts: dict, cassette, layer, options,
             max_rounds: int = 3, run_id: str = '', start: str = 'generate') -> dict:
```

在 docstring 的「参数」段里补一行：

```python
        start: 'generate'(默认,LLM 凭题干生成) / 'broken'(第 1 轮直接用
               case['broken_sql'],不发 generate 调用)。
```

然后把下面这段（函数体开头到第 1 轮初始化结束）：

```python
    if config not in CONFIGS:
        raise ValueError(f'unknown config: {config}')
    if max_rounds < 1:
        raise ValueError('max_rounds 必须 >= 1')

    # question 和 schema_context 在 generate / 各轮 repair 里都一样,先算一份。
    # 这也是 A/B/C 上下文相同的保证:三份配置只有 config 和 {feedback} 不同。
    common = {'question': case['question'],
              'schema_context': render_context(layer, case['models'])}
    # 第 1 轮:生成。多传的 sql / feedback / round 会被 generate 模板忽略。
    prompt = render_prompt(prompts['generate'], sql='', feedback='', round=1, **common)
    call = Call('generate', None, case['id'], 1, prompt)
    response = cassette.complete(call)
    sql = extract_sql(response)
    llm_record = _record(call, cassette, response)
```

替换成：

```python
    if config not in CONFIGS:
        raise ValueError(f'unknown config: {config}')
    if max_rounds < 1:
        raise ValueError('max_rounds 必须 >= 1')
    if start not in ('generate', 'broken'):
        raise ValueError(f'unknown start: {start}')

    # question 和 schema_context 在 generate / 各轮 repair 里都一样,先算一份。
    # 这也是 A/B/C 上下文相同的保证:三份配置只有 config 和 {feedback} 不同。
    common = {'question': case['question'],
              'schema_context': render_context(layer, case['models'])}
    if start == 'broken':
        # 固定起点:第 1 轮的 SQL 是评测集里那条注入好缺陷的 broken_sql,
        # 不调 generate、不往磁带写 generate 记录;rounds[0]['llm'] 写 None
        # 就是「这一轮不是 LLM 写的」的标记。第 2 轮起仍是原来的 repair 流程,
        # 反馈来自本轮 compile_sql(broken_sql) 的真实结果(与 case 里存好的
        # feedback_json 逐字一致,由 test_s2gs_official.py 保证)。
        broken = case.get('broken_sql')
        if not isinstance(broken, str) or not broken.strip():
            raise ValueError(f"case {case['id']} 缺少 broken_sql,--start broken 需要它")
        sql = broken
        llm_record = None
    else:
        # 第 1 轮:生成。多传的 sql / feedback / round 会被 generate 模板忽略。
        prompt = render_prompt(prompts['generate'], sql='', feedback='', round=1, **common)
        call = Call('generate', None, case['id'], 1, prompt)
        response = cassette.complete(call)
        sql = extract_sql(response)
        llm_record = _record(call, cassette, response)
```

其余（循环体、返回 dict）**一字不改**。

- [x] **Step 4: 改 `repair_lab/cli.py`**

在 import 区 `from .cases import load_cases` 后加一行：

```python
from .grading import grade_case
```

在 `_parser()` 的 `--rounds` 那行后加两行：

```python
    parser.add_argument('--start', choices=('generate', 'broken'), default='generate',
                        help='第 1 轮起点:generate(默认,LLM 生成) / broken(case.broken_sql)')
    parser.add_argument('--grade', action='store_true',
                        help='给每条 trace 挂 T1/T2/T4 判分,并在 summary 里计数')
```

把 `_run()` 里这一段：

```python
    traces = {
        name: [run_case(case, name, prompts, cassette, loaded.layer, options,
                        max_rounds=args.rounds, run_id=args.run_id)
               for case in cases]
        for name in configs
    }
    write_run(
```

替换成：

```python
    traces = {
        name: [run_case(case, name, prompts, cassette, loaded.layer, options,
                        max_rounds=args.rounds, run_id=args.run_id, start=args.start)
               for case in cases]
        for name in configs
    }
    if args.grade:
        # 判分是纯离线计算,放在内存里跑完再落盘:不进 prompt、不进磁带 key,
        # 规则改了只需 replay 重算。没有 broken_sql / fixed_sql 的 case
        # (如 cases/example.json)不挂 grade,保持原产物形状。
        for name in configs:
            for case, trace in zip(cases, traces[name]):
                if (isinstance(case.get('broken_sql'), str)
                        and isinstance(case.get('fixed_sql'), str)):
                    trace['grade'] = grade_case(case, trace)
    run_options = {'dialect': options.dialect, 'emit': options.emit,
                   'max_rounds': args.rounds}
    if args.start != 'generate':
        run_options['start'] = args.start
    if args.grade:
        run_options['grade'] = True
    write_run(
```

并把 `write_run(` 调用里的 `options=` 那一行从：

```python
        options={'dialect': options.dialect, 'emit': options.emit, 'max_rounds': args.rounds},
```

改成：

```python
        options=run_options,
```

- [x] **Step 5: 改 `repair_lab/trace.py` 的 `_summary()`**

把：

```python
        items = traces[name]
        out[name] = {
            'cases': len(items),
            'final_ok': sum(1 for trace in items if trace['final_ok']),
            'ok_at_round': {
                str(number): sum(1 for trace in items
                                 if trace['final_ok'] and trace['rounds_used'] == number)
                for number in range(1, max_rounds + 1)
            },
            'first_round_errors': sum(1 for trace in items
                                     if not trace['rounds'][0]['compile']['ok']),
            'failed_cases': sorted(trace['case_id'] for trace in items if not trace['final_ok']),
        }
```

替换成：

```python
        items = traces[name]
        counts = {
            'cases': len(items),
            'final_ok': sum(1 for trace in items if trace['final_ok']),
            'ok_at_round': {
                str(number): sum(1 for trace in items
                                 if trace['final_ok'] and trace['rounds_used'] == number)
                for number in range(1, max_rounds + 1)
            },
            'first_round_errors': sum(1 for trace in items
                                     if not trace['rounds'][0]['compile']['ok']),
            'failed_cases': sorted(trace['case_id'] for trace in items if not trace['final_ok']),
        }
        # 只有 --grade 的 run 才追加判分计数;不带 grade 时形状与旧版本逐字节一致。
        graded = [trace['grade'] for trace in items if 'grade' in trace]
        if graded:
            counts['grade'] = {
                't1_pass': sum(1 for grade in graded if grade['t1']['pass']),
                't2_pass': sum(1 for grade in graded if grade['t2']['pass']),
                'targeted_ok': sum(1 for grade in graded if grade['targeted_ok']),
            }
        out[name] = counts
```

并把 `_summary()` docstring 里「每个配置给出」的说明补一句：

```python
      grade(可选)     --grade 时给出 t1_pass / t2_pass / targeted_ok 三个计数。
```

`write_run()` 与文件其它部分**不改**。

- [x] **Step 6: 跑测试确认 GREEN**

Run: `.venv/Scripts/python.exe -m pytest tests/test_fixed_start.py -q`
Expected: PASS，6 条用例全过（`6 passed`）。

- [x] **Step 7: 全套回归 + 提交**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: 全绿，`0 failed`（157 条旧用例 + Task 1 的 14 条 + 本任务 6 条）。重点确认 `tests/test_cli_e2e.py::test_all_configs_write_a_b_c_dirs_with_manifest_and_summary` 与 `tests/test_loop.py` 全部仍过 —— 这两处锁着默认路径的精确形状。
提交：跳过（本仓库不是 git repo）。

---

### Task 3: `repair_lab/analyze.py` 与 `tests/test_analyze.py`

**Files:**
- Create: `repair_lab/analyze.py`
- Create: `tests/test_analyze.py`

- [x] **Step 1: 写失败测试（完整文件）**

创建 `tests/test_analyze.py`，内容如下：

```python
# tests/test_analyze.py
# ---------------------------------------------------------------------------
# analyze.py 的纯读盘冒烟:造一个临时 run 目录,确认四张表与失败明细都能出来。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

from repair_lab.analyze import build_report


def _write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')


def _grade(passed, missing=None):
    return {
        'schema': 1,
        't1': {'pass': True, 'at_error': True, 'no_rewrite': True,
               'similarity': 0.9, 'threshold': 0.8, 'collateral_tokens': 0},
        't2': {'pass': not missing, 'invariant_count': 3,
               'missing_tokens': missing or []},
        't4': {'pass': True},
        'targeted_ok': passed,
    }


def test_build_report_contains_three_configs_and_failure_detail(tmp_path):
    run = tmp_path / 'traces' / 'run-1'
    _write(run / 'manifest.json', {
        'run_id': 'run-1', 'configs': ['A', 'B', 'C'],
        'options': {'dialect': 'hive', 'emit': 'catalog', 'max_rounds': 4},
    })
    summary = {}
    for name in 'ABC':
        summary[name] = {
            'cases': 1, 'final_ok': 1,
            'ok_at_round': {'1': 0, '2': 1, '3': 0, '4': 0},
            'first_round_errors': 1, 'failed_cases': [],
            'grade': {'t1_pass': 1, 't2_pass': 0 if name == 'B' else 1,
                      'targeted_ok': 0 if name == 'B' else 1},
        }
        _write(run / name / 'S2-08.json', {
            'case_id': 'S2-08', 'final_ok': True,
            'rounds': [{'sql': 'SELECT 1'}],
            'grade': _grade(name != 'B', ["'20261001'", 'between'] if name == 'B' else []),
        })
    _write(run / 'summary.json', summary)
    cases = tmp_path / 'cases.json'
    _write(cases, [{'id': 'S2-08', 'group': 'B',
                    'feedback_json': {'phase': 'validation', 'error': 'column_not_found'}}])
    cassette = tmp_path / 'cassettes' / 'run-1.jsonl'
    cassette.parent.mkdir(parents=True, exist_ok=True)
    cassette.write_text('{"key":"a"}\n{"key":"b"}\n', encoding='utf-8')

    text = build_report(run, cases, cassette)

    assert '## 1. 三档汇总' in text
    assert '## 2. 按缺陷组 group 分层' in text
    assert '## 3. 按首轮 phase × error 分层' in text
    assert '## 4. 未达 targeted_ok 的 case' in text
    assert 'run-1.jsonl' in text and '2 行' in text and 'sha256' in text
    assert 'validation/column_not_found' in text
    assert 'S2-08' in text and 't2' in text and "'20261001'" in text
    assert '| B | 1 | 1 | 1 | 0 | 0 |' in text
```

- [x] **Step 2: 跑测试确认 RED**

Run: `.venv/Scripts/python.exe -m pytest tests/test_analyze.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'repair_lab.analyze'`。

- [x] **Step 3: 写实现（完整文件）**

创建 `repair_lab/analyze.py`，内容如下：

```python
# repair_lab/analyze.py
# ---------------------------------------------------------------------------
# 纯读盘:把一次 run 的判分结果打成 Markdown 表格,供结论分析报告引用。
# 不写文件、不联网、不改产物;报告里每个数字都由这里的输出复算。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

CONFIGS = ('A', 'B', 'C')


def _read_json(path: Path):
    return json.loads(path.read_text(encoding='utf-8'))


def _first_error(case: dict) -> str:
    """取首轮 phase/error;E 组 feedback_json 是带轮次的数组。"""
    feedback = case.get('feedback_json')
    if isinstance(feedback, list):
        feedback = feedback[0].get('feedback_json', {}) if feedback else {}
    if not isinstance(feedback, dict):
        return 'unknown/unknown'
    return f"{feedback.get('phase', 'unknown')}/{feedback.get('error', 'unknown')}"


def _table(headers: list[str], rows: list[list]) -> str:
    lines = ['| ' + ' | '.join(headers) + ' |',
             '| ' + ' | '.join(['---'] * len(headers)) + ' |']
    lines.extend('| ' + ' | '.join(str(cell) for cell in row) + ' |' for row in rows)
    return '\n'.join(lines)


def _grade_of(trace: dict):
    grade = trace.get('grade')
    return grade if isinstance(grade, dict) else None


def build_report(run_dir: Path, cases_path: Path, cassette_path: Path) -> str:
    """读 summary / manifest / 逐 case trace / 评测集,返回完整 Markdown 文本。"""
    summary = _read_json(run_dir / 'summary.json')
    manifest = _read_json(run_dir / 'manifest.json')
    cases = {case['id']: case for case in _read_json(cases_path)}
    grades = {}
    for name in CONFIGS:
        folder = run_dir / name
        if folder.is_dir():
            grades[name] = {path.stem: _read_json(path)
                            for path in sorted(folder.glob('*.json'))}

    cassette_bytes = cassette_path.read_bytes() if cassette_path.exists() else b''
    lines = cassette_bytes.splitlines()
    out = [
        f'# 复核数据：{manifest["run_id"]}',
        '',
        f'- cassette：`{cassette_path.name}`，{len(lines)} 行，sha256 `{hashlib.sha256(cassette_bytes).hexdigest()}`',
        f'- manifest：configs={manifest["configs"]}，options={json.dumps(manifest["options"], ensure_ascii=False, sort_keys=True)}',
        '',
        '## 1. 三档汇总',
        '',
    ]
    rows = []
    for name in CONFIGS:
        if name not in summary:
            continue
        item = summary[name]
        counts = item.get('grade', {})
        rounds = '/'.join(str(item['ok_at_round'][key])
                          for key in sorted(item['ok_at_round'], key=int))
        rows.append([name, item['cases'], item['final_ok'],
                     counts.get('t1_pass', '未统计'),
                     counts.get('t2_pass', '未统计'),
                     counts.get('targeted_ok', '未统计'),
                     rounds, len(item['failed_cases'])])
    out.append(_table(['配置', 'cases', 'final_ok', 't1_pass', 't2_pass',
                       'targeted_ok', 'ok_at_round(1..N)', 'failed'], rows))
    out.append('')

    present = [name for name in CONFIGS if name in grades]
    for title, keyfn in (
        ('## 2. 按缺陷组 group 分层',
         lambda case: case.get('group', '?')),
        ('## 3. 按首轮 phase × error 分层', _first_error),
    ):
        buckets = defaultdict(lambda: defaultdict(int))
        for name, traces in grades.items():
            for case_id, trace in traces.items():
                label = keyfn(cases[case_id]) if case_id in cases else '?'
                grade = _grade_of(trace)
                buckets[label][f'{name}_n'] += 1
                if grade and grade['targeted_ok']:
                    buckets[label][f'{name}_ok'] += 1
        rows = [[label] + [f"{buckets[label][f'{name}_ok']}/{buckets[label][f'{name}_n']}"
                           for name in present]
                for label in sorted(buckets)]
        out += [title, '', _table(['分组'] + [f'{name} targeted_ok/n' for name in present], rows), '']

    out += ['## 4. 未达 targeted_ok 的 case', '']
    rows = []
    for name, traces in grades.items():
        for case_id, trace in sorted(traces.items()):
            grade = _grade_of(trace)
            if not grade or grade['targeted_ok']:
                continue
            failed = '/'.join(key for key in ('t1', 't2', 't4')
                              if not grade[key]['pass'])
            missing = ', '.join(grade['t2']['missing_tokens'][:8]) or '—'
            rows.append([case_id, name, failed,
                         grade['t1']['similarity'], grade['t1']['threshold'], missing])
    out.append(_table(['case', '配置', '未过判据', 'similarity', 'threshold',
                       '缺失 token(前 8)'], rows))
    out.append('')
    return '\n'.join(out) + '\n'


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='python -m repair_lab.analyze')
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--cases', default='cases/s2gs_official.json')
    parser.add_argument('--out', default='traces')
    parser.add_argument('--cassettes', default='cassettes')
    args = parser.parse_args(argv)
    print(build_report(Path(args.out) / args.run_id,
                       Path(args.cases),
                       Path(args.cassettes) / f'{args.run_id}.jsonl'), end='')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
```

- [x] **Step 4: 跑测试确认 GREEN**

Run: `.venv/Scripts/python.exe -m pytest tests/test_analyze.py -q`
Expected: PASS（`1 passed`）。

- [x] **Step 5: 全套回归 + 提交**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: 全绿，`0 failed`。
提交：跳过（本仓库不是 git repo）。

---

### Task 4: 离线回归与旧 run 复现性验证

**Files:** 无新增/修改；只读运行。

- [x] **Step 1: 全套测试**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: `0 failed`。不要设置 `PYTHONIOENCODING`。

- [x] **Step 2: 旧 run 离线回放（默认参数，产物必须与已提交版本一致）**

Run:

```bash
mkdir -p /tmp/replay-check && \
.venv/Scripts/python.exe -m repair_lab.cli --mode replay \
  --run-id official-2026-12-07-nothink --config all \
  --cases cases/s2gs_official.json --prompts prompts \
  --cassettes cassettes --out /tmp/replay-check \
  --semantic-root semantic_schema --emit catalog --dialect hive --rounds 3
```

Expected: 退出码 0，stdout `replay 完成: /tmp/replay-check\official-2026-12-07-nothink`。

- [x] **Step 3: 逐字节比对 95 份产物**

Run:

```bash
.venv/Scripts/python.exe -c "
from pathlib import Path
a = Path('traces/official-2026-12-07-nothink')
b = Path('/tmp/replay-check/official-2026-12-07-nothink')
files = sorted(p.relative_to(a).as_posix() for p in a.rglob('*.json'))
diff = [f for f in files if (a/f).read_bytes() != (b/f).read_bytes()]
print('files', len(files), 'diff', diff)
assert len(files) == 95 and not diff
"
```

Expected: `files 95 diff []`。若有任何差异，说明默认路径的形状被改动了，回到 Task 2 检查 `cli.py` 的 `run_options` 与 `trace.py:_summary()` 是否只在非默认时追加字段。

- [x] **Step 4: 提交**

提交：跳过（本仓库不是 git repo）。把 Step 1/3 的结果记下来，写进 Task 7 的报告 §7。

---

### Task 5: 更新 `repair_lab/README.md`

**Files:**
- Modify: `repair_lab/README.md`

- [x] **Step 1: 在「目录」表里补两行**

在表格里 `repair_lab/cli.py` 那一行后插入：

```markdown
| `repair_lab/grading.py` | 纯离线判分 T1 定位准 / T2 关键条件保留 / T4 可编译；不进 prompt、不进磁带 key |
| `repair_lab/analyze.py` | 纯读盘，把一次 run 的判分结果打成复核用 Markdown 表 |
```

- [x] **Step 2: 在「## 三种反馈」之前插入一节**

精确插入以下整段 Markdown（外层用四反引号围栏，内层三反引号属于待插入内容本身；写入 README 时不带外层围栏）：

````markdown
## 固定起点与判分（迭代 2 补录）

默认行为仍是 `generate → compile → repair`，下面两个开关都不开时，manifest /
summary / 逐 case trace 与旧版本逐字节一致，旧磁带与旧报告可直接回放复核。

```bash
# A/B/C 一次跑完，第 1 轮直接用 case['broken_sql']，并对每条 trace 判分
LLM_MAX_TOKENS=2048 LLM_DISABLE_THINKING=true \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id official-2026-12-07-fixed --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes \
  --out traces --semantic-root semantic_schema --dialect hive --emit catalog \
  --start broken --grade --rounds 4
```

- `--start generate|broken`：默认 `generate`。`broken` 时第 1 轮不调
  `generate`、不往磁带写 generate 记录，`rounds[0]['llm']` 为 `null`；第 2 轮起
  仍是原来的 repair 流程，反馈来自 `compile_sql(broken_sql)` 的实测结果。
  评测集必须带 `broken_sql`，否则报「运行失败」且不落任何产物。
- `--grade`：给每条带 `broken_sql` / `fixed_sql` 的 case 挂 `grade` 字段
  （`t1` / `t2` / `t4` / `targeted_ok`），并在 `summary.json` 每档追加
  `grade: {t1_pass, t2_pass, targeted_ok}` 三个计数。判分是纯离线计算，
  **不进 prompt、不进磁带 key**：规则调整后用同一份磁带 replay 即可重算，不必重录。
- 固定起点下 31 条 `broken_sql` 必然编译失败，所以 `first_round_errors` 恒等于
  case 总数；`ok_at_round` 才是有信息量的指标。`--rounds 4` = 1 次起点编译 +
  最多 3 次修复，用来覆盖 S2-27 的 3 步错误链。
- 判分口径：T1 = 改动落在标准答案的修复区（≒ 报错指出的位置）且没有整条重写；
  T2 = `broken_sql ∩ fixed_sql` 的关键 token（日期窗口、国家省份过滤、
  `COUNT(DISTINCT ...)`、`HAVING` / `LIMIT` / `ORDER BY` 等）在最终 SQL 里一个不少；
  T4 = `compile_sql()['ok']`。**没有 T3（AST 等价）**，`targeted_ok` 不能读成「答对了」。
- `prompts/` 四份模板与 A/B/C 反馈配置在本模式下**一字未改**；固定起点时
  repair 模板仍称「你上一轮写的模型 SQL」，三档一致，不影响档间比较。
- 换起点会改变所有 repair prompt → 磁带 key 全变 → 必须用新 `--run-id` 录制
  （本例 `official-2026-12-07-fixed`）。**重放必须原样带上 `--start broken
  --grade --rounds 4`**，否则 prompt / 产物形状不一致会抛 `CassetteMiss`。
- 复核表格与数字：

```bash
.venv/Scripts/python.exe -m repair_lab.analyze \
  --run-id official-2026-12-07-fixed --cases cases/s2gs_official.json
```
````

- [x] **Step 3: 在「`traces/<run_id>/` 产出」那段补一句**

在 `summary.json` 那条说明后加：

```markdown
- `grade`（`--grade` 时）：每档多 `t1_pass` / `t2_pass` / `targeted_ok` 三个计数；逐 case trace 里多一个 `grade` 对象，含每个判据的 bool 与复核明细。
```

- [x] **Step 4: 确认文档自洽 + 提交**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: 全绿（文档改动不影响代码，但按流程跑一次）。
检查：README 里新代码块的三反引号成对、没有把 `official-2026-12-07-nothink*` 说成被覆盖。
提交：跳过（本仓库不是 git repo）。

---

### Task 6: 单独确认后录制 A/B/C 新磁带

**Files:**
- Create: `cassettes/official-2026-12-07-fixed.jsonl`
- Create: `traces/official-2026-12-07-fixed/`（manifest + summary + A/B/C 各 31 份 trace）

> **硬门槛（spec D8 / README §运行）：本任务会真实调用内部 LLM 端点，必须先向用户单独确认并取得明确同意。未确认不得执行 Step 2 及之后的任何一步。**

- [x] **Step 1: 向用户单独确认**

用一句话说明：将用 `readme.md` 里注入的凭据对内部 OpenAI 兼容端点发起最多约 279 次真实调用，产生 `cassettes/official-2026-12-07-fixed.jsonl` 与 `traces/official-2026-12-07-fixed/`，不覆盖任何已有产物；问用户是否现在执行。得到明确「可以 / 执行」后才继续。

- [x] **Step 2: 执行录制（后台运行，可能超过 10 分钟）**

Run（用 Bash 后台执行，避免单次命令超时；`LLM_MAX_TOKENS` / `LLM_DISABLE_THINKING` 用 shell 环境变量覆盖 `readme.md` 的 8192，与两份正式磁带一致）：

```bash
LLM_MAX_TOKENS=2048 LLM_DISABLE_THINKING=true \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id official-2026-12-07-fixed \
  --config all --cases cases/s2gs_official.json \
  --prompts prompts --cassettes cassettes --out traces \
  --semantic-root semantic_schema --dialect hive --emit catalog \
  --start broken --grade --rounds 4
```

Expected: 先打印 `已从 readme.md 注入: ...`（只有变量名，不含值），结束后打印 `record 完成: traces\official-2026-12-07-fixed`，退出码 0。
若中途因 `content: null` / 网络中断失败：磁带会留下部分行，而 `record` 按 key 复用不会重录 —— **换一个新的 run-id 重跑**，并把失败的那份磁带按上一份报告的做法标为 `aborted`、不用于结论；在报告里如实写明。

- [x] **Step 3: 检查磁带与产物**

Run:

```bash
.venv/Scripts/python.exe -c "
import json
from pathlib import Path
p = Path('cassettes/official-2026-12-07-fixed.jsonl')
rows = [json.loads(line) for line in p.read_text(encoding='utf-8').splitlines() if line.strip()]
text = p.read_text(encoding='utf-8')
print('rows', len(rows))
print('generate', sum(r['call']['role']=='generate' for r in rows))
print('repair_by_config', {c: sum(r['call']['role']=='repair' and r['call']['config']==c for r in rows) for c in 'ABC'})
print('null_response', sum(r['response'] is None for r in rows))
print('credentials_leak', any(k in text for k in ('api_key','Bearer','LLM_API_KEY')))
traces = sorted(Path('traces/official-2026-12-07-fixed').rglob('*.json'))
print('trace_files', len(traces))
assert sum(r['call']['role']=='generate' for r in rows) == 0
assert not any(r['response'] is None for r in rows)
assert not any(k in text for k in ('api_key','Bearer','LLM_API_KEY'))
assert len(traces) == 95
"
```

Expected: `generate 0`、`null_response 0`、`credentials_leak False`、`trace_files 95`；`repair_by_config` 三档都 > 0，`rows` ≥ 93。

- [x] **Step 4: 离线回放并逐字节核对**

Run:

```bash
mkdir -p /tmp/replay-fixed && \
.venv/Scripts/python.exe -m repair_lab.cli --mode replay \
  --run-id official-2026-12-07-fixed --config all \
  --cases cases/s2gs_official.json --prompts prompts \
  --cassettes cassettes --out /tmp/replay-fixed \
  --semantic-root semantic_schema --dialect hive --emit catalog \
  --start broken --grade --rounds 4
```

Expected: 退出码 0。然后：

```bash
.venv/Scripts/python.exe -c "
from pathlib import Path
a = Path('traces/official-2026-12-07-fixed')
b = Path('/tmp/replay-fixed/official-2026-12-07-fixed')
files = sorted(p.relative_to(a).as_posix() for p in a.rglob('*.json'))
diff = [f for f in files if f != 'manifest.json' and (a/f).read_bytes() != (b/f).read_bytes()]
print('files', len(files), 'diff', diff)
assert len(files) == 95 and not diff
"
```

Expected: `files 95 diff []`（`manifest.json` 的 `mode` 在 record / replay 之间本就不同，按 `test_record_then_replay_yields_identical_traces` 的口径排除）。

- [x] **Step 5: 全套回归 + 提交**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: `0 failed`。
提交：跳过（本仓库不是 git repo）。

---

### Task 7: 产出 `docs/迭代2固定起点判分分析报告.md`

**Files:**
- Create: `docs/迭代2固定起点判分分析报告.md`

- [x] **Step 1: 取复核数据**

Run:

```bash
.venv/Scripts/python.exe -m repair_lab.analyze \
  --run-id official-2026-12-07-fixed --cases cases/s2gs_official.json
```

把 stdout 四张表（含磁带行数与 sha256、manifest options）原样保留，后面每个数字都从这份输出抄，**不写任何推测数字**。另跑下面这条拿到「与 pilot 对照」需要的量：

```bash
.venv/Scripts/python.exe -c "
import json
from pathlib import Path
from collections import Counter
rows = [json.loads(l) for l in Path('cassettes/official-2026-12-07-fixed.jsonl').read_text(encoding='utf-8').splitlines() if l.strip()]
cases = json.loads(Path('cases/s2gs_official.json').read_text(encoding='utf-8'))
errors = Counter()
for c in cases:
    fb = c['feedback_json'][0]['feedback_json'] if isinstance(c['feedback_json'], list) else c['feedback_json']
    errors[f\"{fb['phase']}/{fb['error']}\"] += 1
print('distinct_repair_prompts', len({r['call']['prompt_sha256'] for r in rows}))
print('declared_phase_error', dict(sorted(errors.items())))
print('models', {r['call']['model'] for r in rows})
print('temperature', {r['call']['temperature'] for r in rows})
print('max_tokens', {r['call']['max_tokens'] for r in rows})
print('disable_thinking', {r['call']['disable_thinking'] for r in rows})
"
```

- [x] **Step 2: 写报告（完整骨架，数字来自 Step 1）**

创建 `docs/迭代2固定起点判分分析报告.md`。下列文字逐字写入（外层用四反引号围栏，内层三反引号属于报告内容本身；写文件时不带外层围栏）；标有「粘贴」的表体必须原样粘贴 `analyze.py` 输出，不得手写或估算数字；若某项数据没有产出，写「未统计」而不是编造。

````markdown
# 迭代 2 固定起点与 T1/T2 判分结论分析报告

> 面向读者：迭代 2 的评审者与后续接手者（读过 [迭代 2 结论分析报告](迭代2结论分析报告.md) 的人）
> 数据版本：2026-12-07，run-id `official-2026-12-07-fixed`
> 数据来源：[cases/s2gs_official.json](../cases/s2gs_official.json)（31 例）、真实 `semantic_schema/`、内部 OpenAI 兼容端点
> 配套资料：[用法说明](../repair_lab/README.md)、[s2gs.md](../s2gs.md)、[设计 spec](superpowers/specs/2026-12-07-fixed-start-grading-design.md)、[实施计划](superpowers/plans/2026-12-07-fixed-start-grading.md)

**一句话结论：**（写完第 2–4 节后，用一句能被引用的话概括；只能写数据支撑得住的判断，不要写「假设被证实 / 被证伪」这类超出样本能力的说法。）

---

## 0. 一页结论

粘贴 `analyze.py` 输出的「## 1. 三档汇总」表，并在表后用三行文字分别说明：三档 `final_ok` 与 `targeted_ok` 的差距、T1 与 T2 各自拦掉了多少、这次与 pilot 相比观测数从 3 变成多少（用 Step 1 的磁带 repair 行数）。

## 1. 这次到底跑了什么

### 1.1 配置

取自 [manifest.json](../traces/official-2026-12-07-fixed/manifest.json)：粘贴 Step 1 输出里的 `manifest：...` 一行；另写明 `--start broken --grade --rounds 4 --config all`、模型参数来自 Step 1 的 `models / temperature / max_tokens / disable_thinking` 四项打印值。端点与密钥只在运行进程的环境变量与 HTTP 头里出现，从未写入任何产物。

### 1.2 产物清单

| 路径 | 内容 |
| --- | --- |
| [cassettes/official-2026-12-07-fixed.jsonl](../cassettes/official-2026-12-07-fixed.jsonl) | 本次新录的真实 LLM 调用，行数与 sha256 见 Step 1 输出 |
| [traces/official-2026-12-07-fixed/](../traces/official-2026-12-07-fixed/) | 95 份 JSON：manifest + summary + A/B/C 各 31 份逐轮 trace（含 `grade`） |
| 旧 `official-2026-12-07-nothink*` 磁带 / traces / [迭代 2 结论分析报告](迭代2结论分析报告.md) | 保留为 pilot 记录，未覆盖 |

### 1.3 判据口径（很重要）

`final_ok` 仍只等于 `compile_sql()['ok']`（T4）。本次新增两条：

- **T1 定位准** = `at_error ∧ no_rewrite`：`at_error` 要求改动落在标准答案的修复区内（修复区由 `broken_sql → fixed_sql` 的差异推导，是 `repair_zone` 的机器可读替身；报错点名的 token 另记 `error_anchor`）；`no_rewrite` 要求 `similarity(broken, final) ≥ max(0.55, similarity(broken, fixed) − 0.15)`，防止整条重写碰运气。阈值按每题标准答案自适应。
- **T2 关键条件保留** = `broken_sql ∩ fixed_sql` 的 token 多重集在最终 SQL 里一个不少：日期窗口、国家 / 省份过滤、`COUNT(DISTINCT ...)`、`HAVING` / `LIMIT` / `ORDER BY` / JOIN 结构都在其中，删掉任何一个即失败。
- `targeted_ok = T1 ∧ T2 ∧ T4`。**没有 T3（AST 等价 + 干扰题漂移）**，所以 `targeted_ok` 不能读成「答对了」或「与 golden SQL 语义等价」；也不能把 `final_ok` 读成正确率。判分阈值是这批 31 例的经验值，不是统计最优。

固定起点时 `prompts/` 四份模板与 A/B/C 反馈配置一字未改；repair 模板仍称「你上一轮写的模型 SQL」，三档一致，不影响档间比较，但与「由模型自己写错」的真实场景仍有措辞差异。

## 2. 结果

### 2.1 三档汇总

粘贴「## 1. 三档汇总」完整表。`ok_at_round` 在固定起点下读成「第几次编译尝试成功」：第 1 轮全部失败是设计使然。

### 2.2 按缺陷组与错误类别分层

粘贴「## 2. 按缺陷组 group 分层」与「## 3. 按首轮 phase × error 分层」两张表，并粘贴 Step 1 的 `declared_phase_error` 分布。写清哪些类别样本数为 0 或过少，不能据此下结论。

### 2.3 失败样例逐条复盘

粘贴「## 4. 未达 targeted_ok 的 case」表。另从 `traces/official-2026-12-07-fixed/<配置>/<case_id>.json` 里挑至少 3 条（尽量覆盖不同配置 / 不同 group），逐条写明：起始 `broken_sql`、最终 SQL、AI 实际改了什么、`missing_tokens` 里丢的是哪个关键条件、`similarity` 与 `threshold` 的关系、以及人工判断属于「整条重写」「删条件换编译」还是「改错位置」。这些是人工复核，不是自动判分的替代。

## 3. 与 pilot 的对照

| 项 | pilot `official-2026-12-07-nothink` | 本次 `official-2026-12-07-fixed` |
| --- | --- | --- |
| 第 1 轮起点 | LLM 凭题干生成 | `case['broken_sql']`（31 条全部编译失败） |
| 实际修复观测 | 3 次，且塌缩成 1 个独立错误实例 | 用 Step 1 的 `repair_by_config` 三档之和填写 |
| 触发的 `phase × error` | 仅 `validation/column_not_found` | 粘贴 Step 1 的 `declared_phase_error` 与实测分布 |
| 判据 | 只有 T4，`final_ok` 三档全 31/31 饱和 | T1 / T2 / T4 三条，见 §2.1 |

只写两张表里都存在的量；旧报告 §2 / §3 的数字可直接引用，不要重新推断。

## 4. 可以确认的结论

只列本次产物能支撑的：装置在固定起点下完整跑通、录制 / 回放逐字节一致、31 例 × 3 档产生修复观测、T1/T2 确实拦下了哪类输出。每条都要给出处（哪个 JSON 字段或哪张表）。

## 5. 明确的「非结论」

- ❌ 「结构化错误 JSON 能 / 不能提升定向修复率」——单模型、单温度、无重复、无统计检验；三档差异只能描述，不能归因。
- ❌ 「定向修复率 = targeted_ok / 31 就是正确率」——没有 T3，判的是局部性与条件保留，不是语义正确。
- ❌ 「B/C 比 A 更有效 / 更差」——三份 repair 模板首句仍不同（[旧报告 §3.4](迭代2结论分析报告.md)），不是严格单变量对照。
- ❌ 「结论可泛化到其它错误类型 / 语义层 / 模型」——按 §2.2 写清覆盖缺口。
- ❌ 「两次录制一致说明 LLM 是确定性的」——本次只有一次录制 + 一次离线回放，回放一致是磁带机制的性质。

## 6. 下一步建议

按优先级列 3–5 条，每条写清解决哪个局限与需要确认的设计决策；候选：补 T3（AST 等价 + 干扰题漂移）、统一三份 repair 首句（需使用者审定措辞并全量重录）、按 `phase × error` 补齐样本、多次重复与统计检验、C 档按 case 的 `models` 过滤 hints。不要写成已完成。

## 7. 复核方式

```bash
# 1) 全套回归（不要设置 PYTHONIOENCODING）
.venv/Scripts/python.exe -m pytest -q

# 2) 本报告全部数字
.venv/Scripts/python.exe -m repair_lab.analyze --run-id official-2026-12-07-fixed --cases cases/s2gs_official.json

# 3) 本次 run 离线回放（必须带齐新参数）
.venv/Scripts/python.exe -m repair_lab.cli --mode replay --run-id official-2026-12-07-fixed --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes --out <任一临时目录> \
  --semantic-root semantic_schema --dialect hive --emit catalog --start broken --grade --rounds 4

# 4) 旧 pilot 仍可复现（默认参数、不带新开关）
.venv/Scripts/python.exe -m repair_lab.cli --mode replay --run-id official-2026-12-07-nothink --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes --out <任一临时目录> \
  --semantic-root semantic_schema --dialect hive --emit catalog --rounds 3
```

本报告中的数字全部来自上述产物与 `cases/s2gs_official.json`，未引入任何外部数据。
逐轮 SQL、LLM 原始回答、完整 `compile_sql()` 结果、喂回去的反馈与 `grade` 明细都在
[A/S2-10.json](../traces/official-2026-12-07-fixed/A/S2-10.json) 这类 trace 里，可以直接人工复盘。
````

- [x] **Step 3: 数字自检**

Run: `.venv/Scripts/python.exe -m repair_lab.analyze --run-id official-2026-12-07-fixed --cases cases/s2gs_official.json`
逐项核对报告 §0 / §2 / §3 的每个数字与表格行，确认与输出一致；核对报告里的磁带行数、sha256 与文件实测一致。若发现对不上，改报告，不要改数据。

- [x] **Step 4: 最终验收 + 提交**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: `0 failed`。
提交：跳过（本仓库不是 git repo）。

---

## Self-Review（已完成）

**Spec coverage**：§1 目标 → Task 1/2/3/6/7；§2 决策 → 全部体现在 Task 2 的默认行为、Task 6 的确认门槛、`--rounds 4` 与新 run-id；§3 可行性 → Task 1 的 31 例正例测试；§4 契约 → Task 1/2 的代码与测试；§5 算法 → `repair_lab/grading.py` 全文；§6 录制与文档 → Task 5 / 6；§7 报告 → Task 3 / 7；§8 测试验收 → Task 1/2/3/4/6/7 的回归步骤；§9 交付物 → File Structure 表。无缺口。

**Placeholder scan**：无 TBD / TODO / 「实现后面再补」；报告表格行数依赖真实运行结果，Task 7 Step 1 给出了产出它们的确切命令，属于数据依赖而非待定内容。

**Type consistency**：`grade_case(case, trace) -> dict` 只在 `cli.py` 与测试里调用，字段名 `t1/t2/t4/targeted_ok/pass/at_error/no_rewrite/missing_tokens/similarity/threshold` 在 `grading.py`、`trace.py:_summary()`、`analyze.py`、三份测试与报告骨架中一致；`--start` / `--grade` 在 `cli.py`、`loop.py`、`trace.py`、README、录制 / 回放命令中一致；`build_report(run_dir, cases_path, cassette_path)` 与 `main()` 的参数一致。

---

## 执行补记（审查后，Task 1–7 均已验收）

- 两次 `superpowers:code-reviewer` 子任务在写出结论前挂住，未产出可采信的发现；改由主会话对三个候选点做定点复核。
- 确认并修复：`cli.py` 的 `--grade` 守卫只判断 `isinstance(..., str)`，而 `grade_case()` 拒绝空白字符串，`broken_sql: "   "` 会让整次运行失败。补 `tests/test_fixed_start.py::test_grade_skips_cases_with_blank_anchors`（RED → GREEN），守卫改为同时检查 `.strip()`，空白锚点视为「不挂 grade」。
- 该修正不进 prompt、不改磁带 key；官方 run 再回放一次，95 份产物除 `manifest.json` 外逐字节 0 差异。
- 另两个候选点：T1 的宽松度在本次 83 条通过里未出现整条重写仍放行（最大 `collateral_tokens` 11、最低 `similarity` 0.680851），已在报告 §5 写明是经验观察而非保证；`analyze.py` 分层表标签来自 case 的 `feedback_json`，本次与实测编译结果 0 差异，已在报告 §2.2 注明口径。
- 最终全套回归 `188 passed`；旧 pilot 默认参数回放 95 份产物 0 差异。

---

## 执行补记（2026-12-08 追加：判分口径修正 + 模板统一重录）

本计划 Task 1–7 已在 12-07 验收；下面是计划范围之外的两项后续需求，按顺序执行并验收。
**注意：Task 7 Step 2 的报告骨架是 12-07 当时的快照，里面 `22/30/31`、`16/28/29`、
`188 passed` 等数字属于历史态；现在的权威数字在
[迭代 2 固定起点判分分析报告](../../迭代2固定起点判分分析报告.md) 与
[迭代 2 统一模板判分分析报告](../../迭代2统一模板判分分析报告.md)。**

1. **T1 不再把「顺序调换」当成整条重写**（TDD）：`tests/test_grading.py` 增加
   `test_reordering_where_conjuncts_is_not_a_whole_rewrite` 与
   `test_sequence_similarity_is_kept_as_audit_field`，先 RED（2 failed）后 GREEN。
   `repair_lab/grading.py` 新增 `_multiset_ratio()`，`no_rewrite` 的 `similarity` /
   `golden_similarity` 改成顺序不敏感的 Dice 多重集相似度，序列值保留为
   `sequence_similarity`，`grade.schema` 升到 2；阈值口径与 31 条标准答案全通过不变。
2. **趁旧模板还在盘上重算 12-07 判分**：磁带 key 含 prompt 原文，改模板前先用
   `--start broken --grade --rounds 4` 离线 replay 一次，把 94 份 JSON（排除
   `manifest.json`，保留 `mode: "record"`）写回 `traces/official-2026-12-07-fixed/`。
   第二次独立 replay 除 `manifest.json` 外 0 差异；磁带 sha256 仍是
   `e0c61bf6…`。翻转 4 条 T1（A/S2-14/16/17/23），只有 A/S2-16 让
   `targeted_ok` 变 `true`：A `t1_pass 22→26`、`targeted_ok 16→17`，B/C 不变。
3. **封存旧模板**：四份原样复制到 `docs/archive/prompts-2026-12-07/`，
   `sha256_tree` 仍等于 manifest 里的 `d276fccd…`（相对路径算法）。
   pilot 与 12-07 run 的回放命令统一改成
   `--prompts docs/archive/prompts-2026-12-07`，两条都已实测退出码 0。
4. **统一三份 repair 模板并重录**：`repair_A/B/C.txt` 逐字相同，首句
   `你上一轮写的模型 SQL 编译失败了。请修复这条 SQL。`；`generate.txt` 与
   `repair_lab/feedback.py` 的 A/B/C 阶梯一字未改；C 旧首句的「最小改动」指令
   随统一一起删除。新增 `tests/test_unified_prompts.py` 3 条测试守着「逐字相同 /
   渲染后只差 `{feedback}` / 旧模板已封存且 generate 未变」。
5. **新 run-id `official-2026-12-08-unified`**：按 12-07 同样的模型参数
   （`2048` / `disable_thinking=true` / `temperature=0.0`）录制 95 次真实调用，
   0 条 `generate`、0 条 `response: null`、无凭据落盘；同参数离线 replay
   95 份产物除 `manifest.json` 外逐字节 0 差异。
   `targeted_ok` 20/28/28；与 12-07 重算后逐 case 比较仅 4 处变化，已在
   新报告 §3 / §5 写明「另一次独立录制，不能归因于模板统一」。
6. **全套回归 `193 passed`**；仓库仍不是 git repo，所有提交 / worktree 步骤照旧跳过。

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


def test_grade_skips_cases_with_blank_anchors(lab, tmp_path):
    # 空白 broken_sql 等同「没有判分锚点」,不该让 --grade 把整次运行打挂。
    blank = tmp_path / 'blank_anchor.json'
    blank.write_text(json.dumps([{
        'id': 'q_amount', 'question': '查询 orders 的金额',
        'models': ['orders', 'other'],
        'broken_sql': '   ', 'fixed_sql': FIXED,
    }], ensure_ascii=False), encoding='utf-8')
    lab2 = dict(lab, cases=blank)
    out = tmp_path / 'out'
    assert record(lab2, out, extra=('--grade',)) == 0
    for name in 'ABC':
        assert 'grade' not in trace_at(out, name)
    summary = json.loads((out / 'run-1' / 'summary.json').read_text(encoding='utf-8'))
    assert 'grade' not in summary['A']

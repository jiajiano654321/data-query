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

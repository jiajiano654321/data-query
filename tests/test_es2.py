import json
from pathlib import Path

import pytest
from sql_compiler import Options, load_layer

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

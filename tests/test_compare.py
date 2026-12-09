# tests/test_compare.py
# ---------------------------------------------------------------------------
# 迭代 3 第一步的「对上了多少」:两组 run 目录的纯读盘对照。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

from repair_lab.compare import build_compare_report, collect_scores

ROOT = Path(__file__).parent.parent
CASES = ROOT / 'cases' / 's2gs_official.json'


def _run(root, scores, config='A'):
    folder = root / config
    folder.mkdir(parents=True)
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    for case, sql in zip(cases[:3], scores):
        (folder / f"{case['id']}.json").write_text(
            json.dumps({'final_ok': True, 'rounds': [{'sql': sql}]}), encoding='utf-8')
    return root


def test_scores_use_trace_final_sql(tmp_path):
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    control = _run(tmp_path / 'control', [c['fixed_sql'] for c in cases[:3]])
    assert collect_scores(control, CASES)['A'] == {
        cases[0]['id']: 4, cases[1]['id']: 4, cases[2]['id']: 4}


def test_report_contains_group_totals_and_deltas(tmp_path):
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    control = _run(tmp_path / 'control', [c['fixed_sql'] for c in cases[:3]])
    experiment = _run(tmp_path / 'experiment',
                      [cases[0]['fixed_sql'], 'SELECT 1', cases[2]['fixed_sql']])
    text = build_compare_report(control, experiment, CASES)
    assert '对照组' in text and '实验组' in text
    assert 'S2-02' in text and '-4' in text


def test_real_historical_run_can_be_scored():
    run = ROOT / 'traces' / 'official-2026-12-08-unified'
    scores = collect_scores(run, CASES)
    assert set(scores) == {'A', 'B', 'C'}
    assert all(len(v) == 31 for v in scores.values())

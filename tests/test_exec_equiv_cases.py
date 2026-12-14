import json
from pathlib import Path

from exec_lab import cli


CASES = Path('cases/s2gs_official.json')


def test_check_without_runs_produces_golden_and_discrimination():
    result = cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-03',))
    case = result['cases'][0]
    assert case['case_id'] == 'S2-03'
    assert case['golden']['status'] == 'ran'
    assert case['discrimination']['discriminating'] is True


def test_check_marks_cannot_run_for_unmodeled_column():
    result = cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-03',),
                           _inject_final={'S2-03': 'SELECT no_col FROM dwd_device_history_track_di'})
    case = result['cases'][0]
    assert case['observations'][0]['exec_equiv']['status'] == 'cannot_run'


def test_report_mentions_three_tiers_and_counts():
    result = cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01', 'S2-03'))
    text = cli.render(result)
    assert 'match' in text and 'mismatch' in text and 'cannot_run' in text
    assert '有区分度' in text


def test_guard_existing_artifacts_unchanged(tmp_path):
    before = Path('cases/s2gs_official.json').read_bytes()
    cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01',))
    cli.render(cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01',)))
    assert Path('cases/s2gs_official.json').read_bytes() == before

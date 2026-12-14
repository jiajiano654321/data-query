import json
from pathlib import Path

import pytest

from exec_lab import cli


CASES = Path('cases/s2gs_official.json')
RUN = Path('traces/official-2026-12-10-fair-names')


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
    # 不能只靠 §1 的静态口径行：断言 §2 逐题行与 §3 的精确计数行
    rows = [line for line in text.splitlines() if line.startswith('| `S2-')]
    assert len(rows) == 2
    assert rows[0].startswith('| `S2-01` | ran | — | 有区分度 |')
    assert rows[1].startswith('| `S2-03` | ran | — | 有区分度 |')
    assert '## 3. 计数' in text
    s = result['summary']
    assert (f'- 三档：match {s["match"]} / mismatch {s["mismatch"]} / '
            f'cannot_run {s["cannot_run"]}（共 {s["observations"]} 观测）') in text


def test_guard_existing_artifacts_unchanged(tmp_path):
    before = Path('cases/s2gs_official.json').read_bytes()
    cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01',))
    cli.render(cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01',)))
    assert Path('cases/s2gs_official.json').read_bytes() == before


def _synthetic_result(verdicts, category='nondiscriminating', probes_cannot=()):
    return {
        'run_id': None, 'scope': ['X'], 'cases': [{
            'case_id': 'X', 'golden': {'status': 'ran'},
            'observations': [{'config': cfg, 'final_sql': '', 'exec_equiv': v}
                             for cfg, v in verdicts],
            'discrimination': {'category': category, 'probes_hit': [],
                               'probes_cannot': list(probes_cannot)},
        }],
        'summary': {'observations': len(verdicts),
                    'match': sum(v['status'] == 'match' for _, v in verdicts),
                    'mismatch': sum(v['status'] == 'mismatch' for _, v in verdicts),
                    'cannot_run': sum(v['status'] == 'cannot_run' for _, v in verdicts),
                    'discriminating': 0, 'nondiscriminating': 1, 'undetermined': 0},
    }


def test_report_counts_reflect_synthetic_result():
    result = _synthetic_result([
        ('A', {'status': 'match', 'reason': 'rows_equal'}),
        ('B', {'status': 'mismatch', 'reason': 'column_count:3!=4'}),
    ])
    text = cli.render(result)
    assert '| `X` | ran | A:match；B:mismatch | 怎么写都对 | — |' in text
    assert '- 三档：match 1 / mismatch 1 / cannot_run 0（共 2 观测）' in text
    assert '- 数据有区分度 0 题；怎么写都对 1 题；无法判定 0 题' in text


def test_example_rows_show_both_sides():
    sql = ("SELECT COUNT(DISTINCT country) AS other_name FROM dwd_device_history_track_di "
           "WHERE country IS NOT NULL AND dt BETWEEN '20260801' AND '20261030'")
    result = cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-03',),
                           _inject_final={'S2-03': sql})
    rows = result['example_rows']
    assert rows['cap'] == 10
    assert rows['gold'] == rows['model'] == ['(4,)']
    section = cli.render(result).split('## 4. ')[1].split('## 5. ')[0]
    assert 'country_cnt' in section and 'other_name' in section
    assert '`(4,)`' in section
    assert '行多重集' in section and '忽略行序' in section
    assert '截断说明' in section


def test_example_rows_truncation_note():
    sql = ("SELECT COUNT(DISTINCT country) AS other_name FROM dwd_device_history_track_di "
           "WHERE country IS NOT NULL AND dt BETWEEN '20260801' AND '20261030'")
    result = cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-03',),
                           _inject_final={'S2-03': sql})
    rows = result['example_rows']
    rows['gold'] = rows['model'] = [f'({i},)' for i in range(10)]
    rows['gold_total'] = rows['model_total'] = 15
    section = cli.render(result).split('## 4. ')[1].split('## 5. ')[0]
    assert '（已截断）' in section
    assert 'gold 10/15' in section and '模型 10/15' in section


def test_report_example_fallback_is_truthful_with_run():
    result = cli.run_check(cases_path=str(CASES), runs=[str(RUN)], scope=('S2-01',))
    text = cli.render(result)
    assert '（本轮没有命中样例；见 §2）' in text
    assert '未给 run，或本轮没有命中样例' not in text


def test_report_lists_cannot_run_reasons():
    result = cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01',),
                           _inject_final={'S2-01': 'SELECT no_col FROM dwd_device_history_track_di'})
    text = cli.render(result)
    assert '## 6. cannot_run 清单与原因' in text
    assert '- `S2-01` / `A`：' in text
    assert 'no_col' in text
    assert '\nLINE 1:' not in text


def test_report_escapes_cannot_run_reasons():
    result = _synthetic_result(
        [('A', {'status': 'cannot_run', 'reason': 'exec_error:X:line1\nLINE 2: a|b`c'})],
        probes_cannot=[('broken', 'bad\nwith|pipe')])
    text = cli.render(result)
    assert '## 6. cannot_run 清单与原因' in text
    assert "- `X` / `A`：exec_error:X:line1 LINE 2: a\\|b'c" in text
    assert '- `X` / 探针 `broken`：bad with\\|pipe' in text
    assert '\nLINE 2' not in text and '\nwith|pipe' not in text


def test_report_lists_no_cannot_run_when_clean():
    text = cli.render(_synthetic_result([('A', {'status': 'match', 'reason': 'rows_equal'})]))
    assert '（本轮无 cannot_run；gold、观测与探针全部跑通。）' in text


def test_report_no_run_fallback_names_only_gold_and_probes():
    text = cli.render(cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01',)))
    assert '（本轮无 cannot_run；未给 run，仅 gold 与探针已跑。）' in text
    assert '条目数不等于 §3 的观测计数' in text


def test_report_is_gbk_encodable():
    text = cli.render(cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01',)))
    text.encode('gbk')
    assert '«' not in text and '»' not in text


def test_check_rejects_multiple_runs():
    with pytest.raises(ValueError, match='只支持一个 --run；当前给了 2 个'):
        cli.run_check(cases_path=str(CASES), runs=[str(RUN), str(RUN)], scope=('S2-01',))


def test_check_rejects_unknown_scope():
    with pytest.raises(ValueError, match='未知题号：NO-SUCH-CASE'):
        cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01', 'NO-SUCH-CASE'))


def test_check_counts_missing_artifact_as_cannot_run(tmp_path):
    (tmp_path / 'manifest.json').write_text(json.dumps({'run_id': 'partial-run'}), encoding='utf-8')
    (tmp_path / 'A').mkdir()
    (tmp_path / 'A' / 'S2-01.json').write_text(
        json.dumps({'rounds': [{'sql': 'SELECT 1'}]}), encoding='utf-8')
    result = cli.run_check(cases_path=str(CASES), runs=[str(tmp_path)], scope=('S2-01',))
    verdicts = [o['exec_equiv'] for o in result['cases'][0]['observations']]
    assert len(verdicts) == 3
    assert [v['reason'] for v in verdicts[1:]] == ['artifact_missing:B', 'artifact_missing:C']
    assert result['summary']['observations'] == 3
    assert result['summary']['cannot_run'] == 2
    assert 'artifact_missing:B' in cli.render(result)


def test_check_degrades_on_bad_artifact(tmp_path):
    (tmp_path / 'manifest.json').write_text(json.dumps({'run_id': 'fake-run'}), encoding='utf-8')
    (tmp_path / 'A').mkdir()
    (tmp_path / 'A' / 'S2-01.json').write_text(json.dumps({'rounds': []}), encoding='utf-8')
    result = cli.run_check(cases_path=str(CASES), runs=[str(tmp_path)], scope=('S2-01',))
    verdict = result['cases'][0]['observations'][0]['exec_equiv']
    assert verdict['status'] == 'cannot_run'
    assert verdict['reason'].startswith('artifact_unreadable:IndexError')
    assert result['summary']['observations'] == 3
    assert result['summary']['cannot_run'] == 3  # A 不可读 + B/C 缺失，分母不缩水
    assert 'artifact_unreadable' in cli.render(result)

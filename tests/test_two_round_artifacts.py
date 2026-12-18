# tests/test_two_round_artifacts.py
# ---------------------------------------------------------------------------
# 两轮落地后的离线产物自检:全用 tmp_path 合成 cases / traces / manifest / 磁带,
# 不读现役批次、不连 DuckDB、不联网、不写仓库内路径。
# 核对:档集合由两臂 manifest.configs 交集驱动(单档 / 两档 / 全档),复核表按题
# 198 行 + 留白人工列 + 无自动判分;成对报告数字现场可重算;执行等价逐题表
# match/mismatch/cannot_run 与观测数随档数自洽且不改 trace;录制后自检对得上。
# ---------------------------------------------------------------------------
from __future__ import annotations

import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from repair_lab import es2_exec_review as exec_review
from repair_lab import es2_paired_review as paired
from repair_lab import two_round_selfcheck as selfcheck
from repair_lab.es2_metrics import compute

GOLD_SQL = 'SELECT * FROM orders'
OTHER_SQL = 'SELECT * FROM customers'
CONFIGS_ALL = ('A', 'B', 'C')
CONFIG_SETS = [('C',), ('A', 'C'), CONFIGS_ALL]
PARAMS = {'model': 'test-model', 'temperature': 0.0, 'top_p': 1.0,
          'max_tokens': 8192, 'disable_thinking': True}


def _cases(n):
    return [{'id': f'E2-{i:02d}', 'q': f'Q{i}', 'question': f'金额{i}',
             'models': ['orders'], 'fixed_sql': GOLD_SQL} for i in range(1, n + 1)]


CASES = _cases(4)
ACTIVE_SQL = {'E2-01': OTHER_SQL, 'E2-02': GOLD_SQL,
              'E2-03': GOLD_SQL, 'E2-04': GOLD_SQL}
CURRENT_SQL = {'E2-01': GOLD_SQL, 'E2-02': OTHER_SQL, 'E2-03': GOLD_SQL}


def _write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=1) + '\n',
                    encoding='utf-8')


def _trace(cid, sql):
    return {
        'case_id': cid, 'rounds_used': 1, 'final_ok': True,
        'context_models': ['orders', 'other'],
        'rounds': [{'round': 1, 'sql': sql, 'compile': {'ok': True},
                    'llm': {'prompt': 'prompt', 'response': sql, 'role': 'generate',
                            'key': 'k'}}],
        'table_selection': {
            'models': ['orders'], 'reasons': {'orders': '题干提到金额'},
            'status': 'ok', 'invalid': [], 'malformed': [], 'lines': 1,
            'allowed_count': 2, 'call_status': {'select': 'ok', 'generate': 'ok'},
            'llm': {'role': 'select', 'response': '- orders: 题干提到金额'},
        },
    }


def _manifest(run_id, configs, *, two_round):
    options = {'context': 'select', 'fair_context': True, 'max_rounds': 4,
               'rounds': 4, 'start': 'generate', 'dialect': 'hive',
               'value_domain_columns': True, 'emit': 'catalog'}
    if two_round:
        options['two_round'] = True
    return {'run_id': run_id, 'mode': 'record', 'configs': list(configs),
            'model': PARAMS['model'], 'temperature': PARAMS['temperature'],
            'options': options, 'case_ids': [c['id'] for c in CASES],
            'cases_sha256': 'cases-hash', 'prompts_sha256': 'prompts-hash',
            'semantic_root_sha256': 'semantic-hash',
            'cassette_sha256': run_id + '-cassette'}


def _cassette(path, cases, *, with_repair=True):
    lines = []
    for case in cases:
        for role in ('select', 'generate'):
            call = {'role': role, 'config': None, 'case_id': case['id'],
                    'round': 1, 'prompt': 'prompt', **PARAMS}
            lines.append({'key': f'k-{case["id"]}-{role}', 'call': call,
                          'response': '- orders: 题干提到金额'
                          if role == 'select' else GOLD_SQL})
    if with_repair:
        lines.append({'key': 'k-E2-01-repair',
                      'call': {'role': 'repair', 'config': 'C',
                               'case_id': cases[0]['id'], 'round': 2,
                               'prompt': 'feedback', **PARAMS},
                      'response': GOLD_SQL})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('\n'.join(json.dumps(line, ensure_ascii=False, sort_keys=True)
                              for line in lines) + '\n', encoding='utf-8')


def _runs(root, *, cases=CASES, configs_current=('C',), configs_active=CONFIGS_ALL,
          active_sqls=None, current_sqls=None, current_missing=('E2-04',),
          with_repair=True):
    """合成两臂;只在 manifest.configs 列出的档下写 trace,其余档目录不存在。"""
    active, current = root / 'active', root / 'current'
    cases_path = root / 'cases.json'
    _write_json(cases_path, cases)
    active_sqls = active_sqls or {c['id']: ACTIVE_SQL.get(c['id'], GOLD_SQL) for c in cases}
    current_sqls = current_sqls or {c['id']: CURRENT_SQL.get(c['id'], GOLD_SQL) for c in cases}
    current_sqls = {k: v for k, v in current_sqls.items() if k not in set(current_missing)}
    for run, run_id, configs, sqls, two_round in (
            (active, 'active-run', configs_active, active_sqls, False),
            (current, 'current-run', configs_current, current_sqls, True)):
        _write_json(run / 'manifest.json', _manifest(run_id, configs, two_round=two_round))
        for cfg in configs:
            for case in cases:
                if sqls.get(case['id']) is None:
                    continue
                _write_json(run / cfg / f'{case["id"]}.json',
                            _trace(case['id'], sqls[case['id']]))
    ac, cc = root / 'active.jsonl', root / 'current.jsonl'
    _cassette(ac, cases, with_repair=with_repair)
    _cassette(cc, cases, with_repair=with_repair)
    common = tuple(c for c in configs_active if c in configs_current)
    main = 'C' if 'C' in common else (common[0] if common else None)
    return {'cases': cases_path, 'cases_objs': cases,
            'active': active, 'current': current,
            'active_cassette': ac, 'current_cassette': cc,
            'active_manifest': _manifest('active-run', configs_active, two_round=False),
            'current_manifest': _manifest('current-run', configs_current, two_round=True),
            'configs': common, 'main': main,
            'active_sqls': active_sqls, 'current_sqls': current_sqls}


def _data(fx):
    return paired.collect(json.loads(fx['cases'].read_text(encoding='utf-8')),
                          fx['active'], fx['current'])


def _judge(con, golden_sql, final_sql):
    return {'status': 'match' if final_sql == golden_sql else 'mismatch',
            'reason': 'rows_equal' if final_sql == golden_sql else 'rowset_diff'}


class _NullCon:
    def close(self):
        pass


# ---------------------------------------------------------------------------
# 单档 C 的小合成产物:口径、留白、异常、凭据
# ---------------------------------------------------------------------------
def test_collect_keeps_missing_trace_in_denominator(tmp_path):
    fx = _runs(tmp_path)
    data = _data(fx)
    cases = json.loads(fx['cases'].read_text(encoding='utf-8'))
    assert (data['configs'], data['main']) == (('C',), 'C') == (fx['configs'], fx['main'])
    assert len(data['rows']) == len(cases) == 4
    assert [r['case']['id'] for r in data['rows']] == [c['id'] for c in cases]
    assert all(set(r['arms']) == {'C'} for r in data['rows'])
    last = data['rows'][-1]
    assert last['delivered'] is True
    assert last['arms']['C']['current_last'] == set()
    assert last['arms']['C']['strict_current'] is False
    assert last['arms']['C']['loose_current'] is False
    assert last['arms']['C']['strict_active'] is True
    assert '本轮 C 缺 trace' in last['notes']
    # 交集外的档目录不能产生假未命中 / 假异常。
    assert not [n for n in last['notes'] if n.endswith('A 缺 trace') or n.endswith('B 缺 trace')]
    assert not [n for n in last['notes'] if f'本轮 A ' in n or f'本轮 B ' in n]


def test_workbook_rows_and_blank_human_columns(tmp_path):
    fx = _runs(tmp_path)
    out = tmp_path / 'review.xlsx'
    paired.build_workbook(_data(fx), out,
                          active_run=fx['active'], current_run=fx['current'],
                          active_manifest=fx['active_manifest'],
                          current_manifest=fx['current_manifest'],
                          active_cassette=fx['active_cassette'],
                          current_cassette=fx['current_cassette'])
    wb = load_workbook(out, read_only=True)
    assert wb.sheetnames == ['对照表', '说明']
    ws = wb['对照表']
    assert ws.max_row == len(CASES) + 1
    headers = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
    assert headers == paired.HEADERS
    assert not any(word in ''.join(headers) for word in ('总分', '自动判', '通过率', '达标'))
    rows = list(ws.iter_rows(min_row=2, max_row=1 + len(CASES), values_only=True))
    assert [r[0] for r in rows] == [c['id'] for c in CASES]
    assert all(r[18] in (None, '') and r[19] in (None, '') for r in rows)
    assert rows[0][7].strip().startswith('orders')       # 第一轮选表
    assert '题干提到金额' in rows[0][8]                    # 第一轮理由
    assert rows[0][14] == '救回'                         # 单档时 collapse 退化为恒等
    assert rows[1][14] == '修坏'
    assert '缺 trace' in rows[3][17]
    wb.close()


def test_report_counts_recomputable_and_no_auto_verdict(tmp_path):
    fx = _runs(tmp_path)
    report = paired.build_report(_data(fx),
                                 active_run=fx['active'], current_run=fx['current'],
                                 active_manifest=fx['active_manifest'],
                                 current_manifest=fx['current_manifest'],
                                 active_cassette=fx['active_cassette'],
                                 current_cassette=fx['current_cassette'])
    rows = _data(fx)['rows']
    table = [line for line in report.splitlines()
             if line.startswith('| C |') and line.count('|') == 10]
    assert table, '§3 按档表格缺失'
    cells = [c.strip() for c in table[0].split('|')]
    strict = paired._counts(rows, 'C', key='strict')
    loose = paired._counts(rows, 'C', key='loose')
    assert cells[2] == paired._rate(strict['active'], len(CASES)) == '3/4（75.0%）'
    assert cells[3] == paired._rate(strict['current'], len(CASES)) == '2/4（50.0%）'
    assert cells[4] == paired._rate(loose['active'], len(CASES))
    assert cells[5] == paired._rate(loose['current'], len(CASES))
    assert cells[6:10] == [str(len(strict['saved'])), str(len(strict['broken'])),
                           str(strict['unchanged']), f'{strict["net"]:+d}']
    assert strict['net'] == len(strict['saved']) - len(strict['broken']) == -1
    assert 'compute()["net"]' in report and '不是同一个量' in report
    assert '差异字段：' in report and '`configs`' in report
    assert '单次成对描述性对照' in report and '不作因果结论' in report
    assert '救回' in report and '修坏' in report
    assert '单档录制' in report and '无跨档塌缩这一事实' in report
    assert 'A/B/C 三档' not in report and '六次' not in report and '3 档' not in report
    metrics = compute(json.loads(fx['cases'].read_text(encoding='utf-8')),
                      _data(fx)['active'])
    assert metrics['C']['net'] == 0 != strict['net']


def test_paired_main_writes_both_artifacts_and_rejects_missing_run(tmp_path, capsys):
    fx = _runs(tmp_path)
    out_review, out_report = tmp_path / 'docs/复核表.xlsx', tmp_path / 'docs/报告.md'
    out_review.parent.mkdir(parents=True, exist_ok=True)
    assert paired.main(['--cases', str(fx['cases']),
                        '--active-run', str(fx['active']),
                        '--current-run', str(fx['current']),
                        '--active-cassette', str(fx['active_cassette']),
                        '--current-cassette', str(fx['current_cassette']),
                        '--out-review', str(out_review),
                        '--out-report', str(out_report)]) == 0
    assert out_review.exists() and out_report.exists()
    assert load_workbook(out_review, read_only=True)['对照表'].max_row == len(CASES) + 1
    assert '两轮生成' in out_report.read_text(encoding='utf-8')
    assert json.loads(capsys.readouterr().out)['configs'] == ['C']
    with pytest.raises(SystemExit, match='缺 run 目录'):
        paired.main(['--cases', str(fx['cases']), '--active-run', str(fx['active']),
                     '--current-run', str(tmp_path / 'nope')])


def test_exec_rows_counts_and_no_trace_writes(tmp_path):
    fx = _runs(tmp_path)
    cases = json.loads(fx['cases'].read_text(encoding='utf-8'))
    before = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob('*.json')}
    rows = exec_review.collect_rows(cases, fx['active'], fx['current'], None,
                                    judge=_judge)
    text = exec_review.render(rows, active_run=fx['active'],
                              current_run=fx['current'], db_path='sample.duckdb')
    assert {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob('*.json')} == before
    assert len(rows) == len(CASES)
    assert all(row['configs'] == ('C',) for row in rows)
    assert all('grade' not in tr for run in (fx['active'], fx['current'])
               for p in run.rglob('*.json')
               for tr in [json.loads(p.read_text(encoding='utf-8'))])
    summary = exec_review._summary(rows)
    assert summary['configs'] == ['C'] and summary['n_cfg'] == 1
    assert summary['observations'] == len(CASES) * 1 * 2 == 8
    assert summary['active'] == {'match': 3, 'mismatch': 1, 'cannot_run': 0}
    assert summary['current'] == {'match': 2, 'mismatch': 1, 'cannot_run': 1}
    assert summary['all'] == {'match': 5, 'mismatch': 2, 'cannot_run': 1}
    assert sum(summary['all'].values()) == summary['observations']
    assert summary['all_arms_match'] == 1
    ids = {c['id'] for c in CASES}
    data_lines = [line for line in text.splitlines()
                  if line.startswith('|') and line.split('|')[1].strip() in ids]
    assert len(data_lines) == len(CASES)
    assert 'E2-04' in data_lines[3] and 'artifact_missing:current/C' in data_lines[3]
    assert '| 题 | 现役 C | 本轮 C |' in text and '每臂 1 档' in text
    assert '六次' not in text and '3 档' not in text
    assert 'cannot_run' in text and '不等于模型答错' in text
    assert '不写回 `trace["grade"]`' in text
    assert 'READ_ONLY ATTACH' in text and 'sample.duckdb' in text


def test_exec_verdict_cannot_run_paths():
    assert exec_review._verdict(None, CASES[0], None, arm='active', cfg='C',
                                judge=_judge)['reason'] == 'artifact_missing:active/C'
    assert exec_review._verdict(None, CASES[0], {'rounds': []}, arm='active', cfg='C',
                                judge=_judge)['reason'].startswith('artifact_unreadable:')
    assert exec_review._verdict(None, {'id': 'E2-01'}, _trace('E2-01', GOLD_SQL),
                                arm='current', cfg='A',
                                judge=_judge)['reason'] == 'golden_sql_missing:current/A'

    def boom(con, golden, final):
        raise OSError('http://endpoint-should-not-leak')

    out = exec_review._verdict(None, CASES[0], _trace('E2-01', GOLD_SQL),
                               arm='active', cfg='B', judge=boom)
    assert out == {'status': 'cannot_run', 'reason': 'judge_error:OSError:active/B'}
    assert 'http' not in out['reason']
    assert exec_review._verdict(None, CASES[0], _trace('E2-01', GOLD_SQL),
                                arm='current', cfg='C',
                                judge=lambda *a: {'status': 'weird'})['reason'] == \
        'bad_verdict:current/C'


def test_exec_main_writes_report_with_injected_judge(monkeypatch, tmp_path):
    fx = _runs(tmp_path)
    out = tmp_path / 'docs/exec.md'
    out.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(exec_review, 'judge_case', _judge)
    monkeypatch.setattr(exec_review, 'open_for_run_readonly', lambda db: _NullCon())
    assert exec_review.main(['--cases', str(fx['cases']),
                             '--active-run', str(fx['active']),
                             '--current-run', str(fx['current']),
                             '--db', 'none.duckdb', '--out', str(out)]) == 0
    text = out.read_text(encoding='utf-8')
    assert 'E2-01' in text and 'E2-04' in text and 'cannot_run' in text
    assert '## 4. cannot_run 清单与原因' in text


def test_selfcheck_two_round_artifacts_on_synthetic_run(tmp_path):
    fx = _runs(tmp_path / 'complete', current_missing=())  # 不缺 trace 的完整两轮臂
    cases = json.loads(fx['cases'].read_text(encoding='utf-8'))
    review = tmp_path / 'docs/复核表.xlsx'
    review.parent.mkdir(parents=True, exist_ok=True)
    paired.build_workbook(_data(fx), review,
                          active_run=fx['active'], current_run=fx['current'],
                          active_manifest=fx['active_manifest'],
                          current_manifest=fx['current_manifest'],
                          active_cassette=fx['active_cassette'],
                          current_cassette=fx['current_cassette'])
    rows = exec_review.collect_rows(cases, fx['active'], fx['current'], None,
                                    judge=_judge)
    exec_path = tmp_path / 'docs/exec.md'
    exec_path.write_text(exec_review.render(rows, active_run=fx['active'],
                                           current_run=fx['current'],
                                           db_path='sample.duckdb'), encoding='utf-8')
    result = selfcheck.check_two_round_artifacts(fx['cases'], fx['active'], fx['current'],
                                                  fx['current_cassette'],
                                                  review, exec_path)
    assert result['ok'] is True
    assert result['cases'] == len(cases) == 4
    assert result['configs'] == ['C'] and result['main'] == 'C' and result['n_cfg'] == 1
    assert result['trace_counts'] == {'C': 4}
    assert result['table_selection_fields'] == 4
    assert result['roles']['select'] == 4 and result['roles']['generate'] == 4
    assert result['review_rows'] == 5 and result['exec_rows'] == 4
    skipped = selfcheck.check_two_round_artifacts(fx['cases'], fx['active'], None, None)
    assert skipped['ok'] is True and skipped['skipped'] is True


def test_selfcheck_credential_scan_on_generated_artifacts(tmp_path):
    fx = _runs(tmp_path / 'scan')
    cases = json.loads(fx['cases'].read_text(encoding='utf-8'))
    rows = exec_review.collect_rows(cases, fx['active'], fx['current'], None,
                                    judge=_judge)
    doc = tmp_path / 'docs/exec.md'
    doc.parent.mkdir(parents=True, exist_ok=True)
    doc.write_text(exec_review.render(rows, active_run=fx['active'],
                                     current_run=fx['current'], db_path='sample.duckdb'),
                   encoding='utf-8')
    paths = [doc, fx['current_cassette'], fx['current']]
    clean = selfcheck.check_no_credentials(paths, fx['active_cassette'])
    assert clean['ok'] is True and clean['violations'] == 0
    doc.write_text(doc.read_text(encoding='utf-8') + '\nBearer fake-token\n',
                   encoding='utf-8')
    dirty = selfcheck.check_no_credentials(paths, fx['active_cassette'])
    assert dirty['ok'] is False and dirty['violations'] == 1


# ---------------------------------------------------------------------------
# 档集合可配置:交集 / 主档 / 198 题合成产物的全链路
# ---------------------------------------------------------------------------
@pytest.mark.parametrize('configs_active,configs_current,expected,main', [
    (CONFIGS_ALL, ('C',), ('C',), 'C'),
    (CONFIGS_ALL, ('A', 'C'), ('A', 'C'), 'C'),
    (CONFIGS_ALL, ('B', 'A'), ('A', 'B'), 'A'),
    (CONFIGS_ALL, CONFIGS_ALL, CONFIGS_ALL, 'C'),
])
def test_resolve_configs_intersection_and_main(tmp_path, configs_active,
                                               configs_current, expected, main):
    fx = _runs(tmp_path, configs_active=configs_active, configs_current=configs_current)
    assert paired.resolve_configs(fx['active'], fx['current']) == (expected, main)
    assert _data(fx)['configs'] == expected and _data(fx)['main'] == main
    assert all(set(r['arms']) == set(expected) for r in _data(fx)['rows'])


def test_resolve_configs_rejects_empty_intersection(tmp_path):
    fx = _runs(tmp_path, configs_active=('A',), configs_current=('C',))
    with pytest.raises(ValueError, match='无交集'):
        paired.resolve_configs(fx['active'], fx['current'])


def test_resolve_configs_requires_manifest_configs(tmp_path):
    fx = _runs(tmp_path)
    _write_json(fx['current'] / 'manifest.json',
                {k: v for k, v in fx['current_manifest'].items() if k != 'configs'})
    with pytest.raises(ValueError, match='manifest 缺 configs'):
        paired.resolve_configs(fx['active'], fx['current'])


@pytest.mark.parametrize('configs_current', CONFIG_SETS)
def test_configurable_artifacts_scaled_198(tmp_path, monkeypatch, configs_current):
    """单档 C / 两档 / 全档:复核表 198 行、执行表 198 行、观测计数随档数自洽。"""
    n, n_cfg = 198, len(configs_current)
    cases = _cases(n)
    active_sqls = {c['id']: (GOLD_SQL if i % 2 == 0 else OTHER_SQL)
                   for i, c in enumerate(cases, 1)}
    current_sqls = {c['id']: (OTHER_SQL if i % 3 == 0 else GOLD_SQL)
                    for i, c in enumerate(cases, 1)}
    fx = _runs(tmp_path, cases=cases, configs_current=configs_current,
               active_sqls=active_sqls, current_sqls=current_sqls, current_missing=())
    assert fx['configs'] == configs_current and fx['main'] == (
        'C' if 'C' in configs_current else configs_current[0])

    docs = tmp_path / 'docs'
    docs.mkdir(parents=True, exist_ok=True)
    review, report = docs / 'review.xlsx', docs / 'report.md'
    assert paired.main(['--cases', str(fx['cases']),
                        '--active-run', str(fx['active']),
                        '--current-run', str(fx['current']),
                        '--active-cassette', str(fx['active_cassette']),
                        '--current-cassette', str(fx['current_cassette']),
                        '--out-review', str(review), '--out-report', str(report)]) == 0
    wb = load_workbook(review, read_only=True)
    ws = wb['对照表']
    assert ws.max_row == n + 1
    rows = list(ws.iter_rows(min_row=2, max_row=n + 1, values_only=True))
    assert [r[0] for r in rows] == [c['id'] for c in cases]
    assert all(r[18] in (None, '') and r[19] in (None, '') for r in rows)
    wb.close()
    report_text = report.read_text(encoding='utf-8')
    assert f'实际档集合 `{"/".join(configs_current)}`' in report_text
    assert f'{n_cfg} 档' in report_text
    assert (f'不是 {n_cfg} 倍独立样本。' if n_cfg > 1
            else '单档录制不构成跨档独立样本。') in report_text
    assert '不作因果结论' in report_text and '唯一差异是一轮生成 vs 两轮生成' in report_text
    data = _data(fx)
    assert data['configs'] == configs_current
    assert all(set(r['arms']) == set(configs_current) for r in data['rows'])
    # 缺档空 dict 不能变成假未命中 / 假异常。
    assert not [note for r in data['rows'] for note in r['notes'] if '缺 trace' in note]
    assert not [note for r in data['rows'] for note in r['notes']
                if any(f' {cfg} ' in note for cfg in set(CONFIGS_ALL) - set(configs_current))]
    for cfg in configs_current:
        strict = paired._counts(data['rows'], cfg, key='strict')
        loose = paired._counts(data['rows'], cfg, key='loose')
        line = next(line for line in report_text.splitlines()
                    if line.startswith(f'| {cfg} |') and line.count('|') == 10)
        cells = [x.strip() for x in line.split('|')]
        assert cells[2:6] == [paired._rate(strict['active'], n),
                              paired._rate(strict['current'], n),
                              paired._rate(loose['active'], n),
                              paired._rate(loose['current'], n)]
        assert strict['net'] == len(strict['saved']) - len(strict['broken'])
    if n_cfg == 1:
        assert '单档录制' in report_text and '无跨档塌缩这一事实' in report_text
    else:
        assert '题级塌缩：两臂在' in report_text
    assert 'A/B/C 三档' not in report_text and '六次' not in report_text

    monkeypatch.setattr(exec_review, 'judge_case', _judge)
    monkeypatch.setattr(exec_review, 'open_for_run_readonly', lambda db: _NullCon())
    exec_md = docs / 'exec.md'
    assert exec_review.main(['--cases', str(fx['cases']),
                             '--active-run', str(fx['active']),
                             '--current-run', str(fx['current']),
                             '--db', 'none.duckdb', '--out', str(exec_md)]) == 0
    text = exec_md.read_text(encoding='utf-8')
    assert f'| 题 | 现役 {"/".join(configs_current)} | 本轮 {"/".join(configs_current)} |' in text
    assert f'每臂 {n_cfg} 档' in text and '六次' not in text
    ids = {c['id'] for c in cases}
    assert sum(1 for line in text.splitlines()
               if line.startswith('|') and line.split('|')[1].strip() in ids) == n
    exec_rows = exec_review.collect_rows(cases, fx['active'], fx['current'], None,
                                         judge=_judge)
    summary = exec_review._summary(exec_rows)
    a_match = n_cfg * sum(v == GOLD_SQL for v in active_sqls.values())
    a_mismatch = n_cfg * sum(v == OTHER_SQL for v in active_sqls.values())
    c_match = n_cfg * sum(v == GOLD_SQL for v in current_sqls.values())
    c_mismatch = n_cfg * sum(v == OTHER_SQL for v in current_sqls.values())
    assert summary['configs'] == list(configs_current) and summary['n_cfg'] == n_cfg
    assert summary['observations'] == n * n_cfg * 2
    assert sum(summary['all'].values()) == summary['observations']
    assert summary['active'] == {'match': a_match, 'mismatch': a_mismatch, 'cannot_run': 0}
    assert summary['current'] == {'match': c_match, 'mismatch': c_mismatch, 'cannot_run': 0}
    assert summary['all'] == {'match': a_match + c_match,
                             'mismatch': a_mismatch + c_mismatch, 'cannot_run': 0}
    assert summary['all_arms_match'] == sum(
        1 for c in cases if active_sqls[c['id']] == GOLD_SQL
        and current_sqls[c['id']] == GOLD_SQL)
    assert '（本轮无 cannot_run。）' in text

    result = selfcheck.check_two_round_artifacts(fx['cases'], fx['active'], fx['current'],
                                                  fx['current_cassette'], review, exec_md)
    assert result['ok'] is True
    assert result['cases'] == n and result['configs'] == list(configs_current)
    assert result['n_cfg'] == n_cfg and result['main'] == fx['main']
    assert result['trace_counts'] == {cfg: n for cfg in configs_current}
    assert result['table_selection_fields'] == n_cfg * n
    assert result['roles']['select'] == n and result['roles']['generate'] == n
    assert result['review_rows'] == n + 1 and result['exec_rows'] == n

# repair_lab/two_round_selfcheck.py
# ---------------------------------------------------------------------------
# 两轮生成落地后的离线自检:只读现役批次 / 语义层 / 检索缓存 / 磁带,现场重算
# 首轮 prompt 与现役指标,核对六个输入指纹、参数唯一性、默认关与历史回放。
# 不联网、不改 gold / 语义层 / 检索参数 / 缓存 / 历史磁带,不产生实验结论。
# 唯一写盘是 --replay-out 指定的项目外临时目录(回放产物),不写仓库内路径。
# 输出 JSON 只有 PASS/FAIL、计数、指纹与差异条数:不含端点、密钥或时间戳。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import collections
import contextlib
import io
import json
import os
from pathlib import Path

from sql_compiler import load_layer

from .cases import load_cases
from .cli import _parser, main as cli_main
from .es2_metrics import _last_tables, load_traces
from .llm import read_entries, sha256_text
from .loop import load_prompts, render_prompt
from .metadata import load_metadata
from .recall import gold_frequency_prior, parse_question_sql_list
from .retrieval import render_retrieved_context, select_models
from .retrieval_index import DEFAULT_DESC_BUDGET, DEFAULT_INDEX_OUT, load_index
from .trace import sha256_tree
from .two_round import (
    FINAL_INSTRUCTION, SELECT_INSTRUCTION, allowed_models, render_selected_context,
    selection_prompt,
)

ACTIVE_RUN_ID = 'official-2026-12-14-es2-20261214-list-top20-r03-nothink-select-r1'
CONFIGS = ('A', 'B', 'C')
MAIN_CONFIG = 'C'          # 现役批次人工复核表的主档(信息最全)
# 现役批次冻结的现场重算基线:主档 strict / loose / 送达 / 「送达但选错表」。
ACTIVE_BASELINE = {'strict': 145, 'loose': 151, 'delivered': 195, 'target': 44}
FORBIDDEN = ('Bearer ', 'LLM_API_KEY', 'LLM_BASE_URL', 'http://', 'https://',
             'config.local.md')


def _result(name, ok, **facts):
    return {'name': name, 'ok': bool(ok), **facts}


def _json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _active_inputs(cases_path, questions_path):
    """按现役参数现场重算一次输入(与 cli._run() 同口径,纯读盘)。"""
    loaded = load_layer('semantic_schema', dialect='hive')
    metadata = load_metadata('semantic_schema')
    index = load_index(DEFAULT_INDEX_OUT, metadata, loaded.layer, DEFAULT_DESC_BUDGET)
    prior = gold_frequency_prior(parse_question_sql_list(questions_path, loaded.layer))
    return {
        'layer': loaded.layer, 'metadata': metadata, 'index': index, 'prior': prior,
        'cases': load_cases(cases_path), 'prompts': load_prompts('prompts'),
    }


def _active_prompt(inputs, case):
    selection = select_models(case['question'], inputs['index'], inputs['layer'],
                              inputs['metadata'], prior=inputs['prior'],
                              value_domain_columns=True)
    context = render_retrieved_context(inputs['layer'], inputs['metadata'], selection)
    return render_prompt(inputs['prompts']['generate'], question=case['question'],
                         schema_context=context, sql='', feedback='', round=1)


def check_first_prompt_bytes(cases_path, questions_path, active_run):
    """198 题现场重算现役 generate prompt,核对「首轮只改末句」与白名单。"""
    inputs = _active_inputs(cases_path, questions_path)
    traces = load_traces(active_run)
    differences, fingerprints = [], set()
    for case in inputs['cases']:
        cid = case['id']
        active = traces[MAIN_CONFIG][cid]['rounds'][0]['llm']['prompt']
        recomputed = _active_prompt(inputs, case)
        first = selection_prompt(recomputed)
        allowed = allowed_models(first)
        delivered = tuple(sorted(set(traces[MAIN_CONFIG][cid]['context_models'])))
        if not (recomputed == active
                and active.endswith(FINAL_INSTRUCTION + '\n')
                and first.endswith(SELECT_INSTRUCTION + '\n')
                and first[:-len(SELECT_INSTRUCTION) - 1] == active[:-len(FINAL_INSTRUCTION) - 1]
                and allowed == delivered
                and '- 业务规则' not in first
                and not any(name in SELECT_INSTRUCTION for name in allowed)):
            differences.append(cid)
        fingerprints.add(sha256_text(first))
    return _result('check_first_prompt_bytes', not differences and len(fingerprints) == len(inputs['cases']),
                   cases=len(inputs['cases']), distinct_first_prompts=len(fingerprints),
                   differences=len(differences), difference_ids=differences[:5])


def check_fingerprints(cases_path, questions_path, active_run, active_cassette):
    """manifest 的六个输入指纹都要与盘上文件一致。"""
    manifest = _json(Path(active_run) / 'manifest.json')
    expected = {
        'cases_sha256': sha256_tree(cases_path),
        'prompts_sha256': sha256_tree('prompts'),
        'semantic_root_sha256': sha256_tree('semantic_schema'),
        'cassette_sha256': sha256_tree(active_cassette),
        'retrieval_index_sha256': sha256_tree(DEFAULT_INDEX_OUT),
        'prior_questions_sha256': sha256_tree(questions_path),
    }
    actual = {key: manifest.get(key) if key in manifest else manifest['options'].get(key)
              for key in expected}
    bad = sorted(key for key in expected if expected[key] != actual[key])
    return _result('check_fingerprints', not bad, mismatches=bad,
                   case_ids=len(manifest['case_ids']), model=manifest['model'],
                   temperature=manifest['temperature'])


def check_cassette_params(active_cassette):
    entries = read_entries(active_cassette)
    params = {key: {json.dumps(e['call'].get(key), ensure_ascii=False, sort_keys=True)
                    for e in entries}
              for key in ('model', 'temperature', 'top_p', 'max_tokens',
                          'disable_thinking')}
    roles = collections.Counter(e['call']['role'] for e in entries)
    rounds = collections.Counter(e['call']['round'] for e in entries)
    ok = all(len(values) == 1 for values in params.values())
    return _result('check_cassette_params', ok,
                   lines=len(entries), roles=dict(roles), rounds={str(k): v for k, v in rounds.items()},
                   params={key: len(value) for key, value in params.items()},
                   values={key: next(iter(value)) for key, value in params.items()})


def check_active_metrics(cases_path, active_run):
    """现役基线现场重算(_last_tables 口径,分母恒为 case 数)。"""
    cases = _json(cases_path)
    traces = load_traces(active_run)
    metrics = {}
    for cfg in CONFIGS:
        arm = traces[cfg]
        strict = loose = delivered = target = 0
        for case in cases:
            trace = arm.get(case['id'])
            if trace is None:
                continue
            gold = set(case['models'])
            tables = _last_tables(trace)
            hit = gold <= set(trace.get('context_models', ()))
            strict += tables == gold
            loose += gold <= tables
            delivered += hit
            # 「靶子」= gold 已送达但宽松仍未命中(与装置外预演同一口径)。
            target += hit and not (gold <= tables)
        metrics[cfg] = {'strict': strict, 'loose': loose,
                        'delivered': delivered, 'target': target}
    main = metrics[MAIN_CONFIG]
    bad = sorted(key for key, value in ACTIVE_BASELINE.items() if main[key] != value)
    return _result('check_active_metrics', not bad, n=len(cases),
                   main_config=MAIN_CONFIG, metrics=metrics,
                   expected_main=ACTIVE_BASELINE, mismatches=bad)


def check_default_off(active_run, replay_out, cases_path, questions_path):
    """默认关路径:现役磁带原样 replay 出来的产物与仓库产物逐字节一致。"""
    if replay_out is None:
        return _result('check_default_off', True, skipped=True)
    out = Path(replay_out) / 'default_off'
    argv = ['--mode', 'replay', '--run-id', ACTIVE_RUN_ID, '--config', 'all',
            '--cases', str(cases_path), '--prompts', 'prompts',
            '--cassettes', 'cassettes', '--out', str(out),
            '--semantic-root', 'semantic_schema', '--dialect', 'hive',
            '--emit', 'catalog', '--start', 'generate', '--rounds', '4',
            '--context', 'select', '--fair-context', '--value-domain-columns',
            '--prior-questions', str(questions_path)]
    with contextlib.redirect_stdout(io.StringIO()):
        code = cli_main(argv)
    left, right = Path(active_run), out / ACTIVE_RUN_ID
    differences = []
    files = sorted(p.relative_to(left).as_posix() for p in left.rglob('*.json'))
    if code == 0 and right.exists():
        replayed = sorted(p.relative_to(right).as_posix() for p in right.rglob('*.json'))
        if files != replayed:
            differences.append('file_set')
        for name in sorted(set(files) & set(replayed)):
            a, b = _json(left / name), _json(right / name)
            if name == 'manifest.json':
                a.pop('mode', None)
                b.pop('mode', None)
            if a != b:
                differences.append(name)
    else:
        differences.append('replay_exit')
    manifest = _json(left / 'manifest.json')
    switches = [key for key in ('two_round', 'rules_full') if key in manifest['options']]
    return _result('check_default_off', code == 0 and not differences and not switches,
                   exit_code=code, files=len(files), differences=len(differences),
                   difference_samples=differences[:5], active_options_switches=switches)


def check_historical_replay(replay_out):
    """历史对照磁带(archive 快照)仍能完整回放。"""
    if replay_out is None:
        return _result('check_historical_replay', True, skipped=True)
    argv = ['--mode', 'replay', '--run-id', 'official-2026-12-08-unified',
            '--config', 'all', '--cases', 'cases/archive/s2gs_official.r018-unclosed.json',
            '--prompts', 'prompts', '--cassettes', 'cassettes',
            '--out', str(Path(replay_out) / 'historical'),
            '--semantic-root', 'semantic_schema', '--dialect', 'hive',
            '--emit', 'catalog', '--start', 'broken', '--grade', '--rounds', '4']
    with contextlib.redirect_stdout(io.StringIO()):
        code = cli_main(argv)
    return _result('check_historical_replay', code == 0,
                   run_id='official-2026-12-08-unified', exit_code=code)


def check_rules_default_off(active_run, active_cassette):
    """两个开关默认关,现役 prompt 不含规则全文/新末句。"""
    parsed = _parser().parse_args(['--mode', 'record', '--run-id', 'x'])
    manifest = _json(Path(active_run) / 'manifest.json')
    entries = read_entries(active_cassette)
    prompts = [e['call']['prompt'] for e in entries]
    metadata = load_metadata('semantic_schema')
    layer = load_layer('semantic_schema').layer
    plain = render_selected_context(layer, metadata, [], rules_full=False)
    ruled = render_selected_context(layer, metadata, [], rules_full=True)
    rule_ids = {r.rule_id for r in metadata.rules}
    facts = {
        'switches_off': not parsed.two_round and not parsed.rules_full,
        'manifest_clean': not any(k in manifest['options'] for k in ('two_round', 'rules_full')),
        'no_rules_in_prompts': not any('- 业务规则' in p for p in prompts),
        'no_select_instruction': not any(SELECT_INSTRUCTION in p for p in prompts),
        'rule_count': len(rule_ids),
        'rules_flag_changes_context': plain != ruled and '- 业务规则' in ruled,
        'no_rule_ids_in_instruction': not any(r in SELECT_INSTRUCTION for r in rule_ids),
    }
    return _result('check_rules_default_off', all(v for k, v in facts.items() if k != 'rule_count'),
                   **facts)


def check_no_credentials(paths, active_cassette):
    """扫本轮新增产物:不含端点/密钥/URL/凭据变量名字样。"""
    needles = list(FORBIDDEN)
    for name in ('LLM_BASE_URL', 'LLM_API_KEY'):
        value = os.environ.get(name, '')
        if len(value) > 4:
            needles.append(value)
    files = [Path(active_cassette)]
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            files.extend(sorted(p for p in path.rglob('*') if p.is_file()
                                and p.suffix in ('.json', '.jsonl', '.md', '.xlsx')))
        elif path.exists():
            files.append(path)
    bad = 0
    for path in files:
        if not path.exists() or path.suffix == '.xlsx':
            continue
        text = path.read_text(encoding='utf-8', errors='replace')
        if any(needle in text for needle in needles):
            bad += 1
    return _result('check_no_credentials', bad == 0, files=len(files), violations=bad)


def check_two_round_artifacts(cases_path, active_run, current_run, current_cassette,
                              review_path=None, exec_path=None):
    """录制后核对:两轮各 198 次调用、交集档各 198 份 trace、两张表按题 198 行。"""
    if current_run is None:
        return _result('check_two_round_artifacts', True, skipped=True)
    from .es2_paired_review import resolve_configs
    configs, main = resolve_configs(active_run, current_run)
    n_cfg = len(configs)
    cases = _json(cases_path)
    n = len(cases)
    roles = collections.Counter()
    if current_cassette and Path(current_cassette).exists():
        roles = collections.Counter(e['call']['role']
                                    for e in read_entries(current_cassette))
    traces = load_traces(current_run)
    counts = {cfg: len(traces[cfg]) for cfg in configs}
    selections = sum(1 for cfg in configs for trace in traces[cfg].values()
                     if 'table_selection' in trace)
    facts = {'cases': n, 'configs': list(configs), 'main': main, 'n_cfg': n_cfg,
             'trace_counts': counts,
             'table_selection_fields': selections, 'roles': dict(roles)}
    ok = (all(count == n for count in counts.values())
          and selections == n_cfg * n
          and roles.get('select', 0) >= n and roles.get('generate', 0) >= n)
    if review_path and Path(review_path).exists():
        try:
            from openpyxl import load_workbook
            rows = load_workbook(review_path, read_only=True)['对照表'].max_row
        except Exception:  # noqa: BLE001  缺 openpyxl / 坏文件都如实记
            rows = -1
        facts['review_rows'] = rows
        ok = ok and rows == n + 1
    if exec_path and Path(exec_path).exists():
        text = Path(exec_path).read_text(encoding='utf-8')
        ids = {c['id'] for c in cases}
        rows = sum(1 for line in text.splitlines()
                   if line.startswith('|') and line.split('|')[1].strip().strip('`') in ids)
        facts['exec_rows'] = rows
        ok = ok and rows == n
    return _result('check_two_round_artifacts', ok, **facts)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='两轮生成落地离线自检')
    p.add_argument('--cases', default='cases/es2_official.20261214.json')
    p.add_argument('--questions', '--prior-questions', dest='prior_questions',
                   default='200道问题SQL清单-20261214.md')
    p.add_argument('--active-run', default=f'traces/{ACTIVE_RUN_ID}')
    p.add_argument('--active-cassette', default=f'cassettes/{ACTIVE_RUN_ID}.jsonl')
    p.add_argument('--replay-out', default=None, help='项目外临时目录,写回放产物')
    p.add_argument('--current-run', default=None)
    p.add_argument('--current-cassette', default=None)
    p.add_argument('--review', default=None)
    p.add_argument('--exec-review', default=None)
    p.add_argument('--scan', action='append', default=[], help='额外扫描凭据的路径/目录')
    a = p.parse_args(argv)
    # 录制后的新增产物也纳入凭据扫描;漏扫比多扫一个文件更糟。
    for path in (a.current_cassette, a.current_run, a.review, a.exec_review):
        if path:
            a.scan.append(path)
    checks = [
        check_fingerprints(a.cases, a.prior_questions, a.active_run, a.active_cassette),
        check_cassette_params(a.active_cassette),
        check_active_metrics(a.cases, a.active_run),
        check_first_prompt_bytes(a.cases, a.prior_questions, a.active_run),
        check_rules_default_off(a.active_run, a.active_cassette),
        check_default_off(a.active_run, a.replay_out, a.cases, a.prior_questions),
        check_historical_replay(a.replay_out),
        check_no_credentials(a.scan, a.active_cassette),
        check_two_round_artifacts(a.cases, a.active_run, a.current_run,
                                  a.current_cassette, a.review, a.exec_review),
    ]
    failed = [c['name'] for c in checks if not c['ok']]
    print(json.dumps({'ok': not failed, 'failed': failed, 'checks': checks},
                     ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if not failed else 1


if __name__ == '__main__':
    raise SystemExit(main())

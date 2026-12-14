"""命令行：build 建库自检；check 对若干题跑判据并出报告。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import config, judge, probes, store
from .report import build_report


def _load_json(path):
    return json.loads(Path(path).read_bytes())


def _final_sql_from_run(run_dir: Path, config_name: str, case_id: str):
    path = run_dir / config_name / f'{case_id}.json'
    if not path.is_file():
        return None
    return _load_json(path)['rounds'][-1]['sql']


def run_check(cases_path, runs, scope=None, _inject_final=None, db_path=None) -> dict:
    cases = {c['id']: c for c in _load_json(cases_path)}
    scope = tuple(scope) if scope else config.SCOPE
    run_list = [Path(r) for r in runs]
    run_id = _load_json(run_list[0] / 'manifest.json')['run_id'] if run_list else None

    con = store.connect(db_path)
    store.build(con)

    out_cases, observations = [], []
    example = None
    for cid in scope:
        case = cases.get(cid)
        if case is None:
            continue
        golden = judge.run_one(con, case['fixed_sql'])
        obs = []
        for cfg in config.CONFIGS:
            final_sql = None
            if _inject_final is not None:
                final_sql = _inject_final.get(cid)
            elif run_list:
                final_sql = _final_sql_from_run(run_list[0], cfg, cid)
            if final_sql is None:
                continue
            verdict = judge.judge_case(con, case['fixed_sql'], final_sql)
            obs.append({'config': cfg, 'final_sql': final_sql, 'exec_equiv': verdict})
            observations.append(verdict['status'])
            if (verdict['status'] == 'match' and example is None
                    and final_sql.strip() != case['fixed_sql'].strip()):
                example = {'case_id': cid, 'final_sql': final_sql,
                           'golden_sql': case['fixed_sql'], 'verdict': verdict}
        disc = probes.discrimination(con, case['fixed_sql'], case.get('broken_sql'))
        out_cases.append({'case_id': cid, 'golden': golden, 'observations': obs,
                          'discrimination': disc})

    disc_cats = [c['discrimination']['category'] for c in out_cases]
    summary = {
        'observations': len(observations),
        'match': observations.count('match'),
        'mismatch': observations.count('mismatch'),
        'cannot_run': observations.count('cannot_run'),
        'discriminating': disc_cats.count('discriminating'),
        'nondiscriminating': disc_cats.count('nondiscriminating'),
        'undetermined': sum(c in ('undetermined', 'golden_cannot_run') for c in disc_cats),
    }
    result = {'run_id': run_id, 'scope': list(scope), 'cases': out_cases, 'summary': summary}
    if example:
        result['example_md'] = (
            f'题目 `{example["case_id"]}`：gold 与模型最终 SQL 写法不同，执行结果一致。\n\n'
            f'gold：\n```sql\n{example["golden_sql"].strip()}\n```\n'
            f'模型：\n```sql\n{example["final_sql"].strip()}\n```\n'
            f'裁决：`{example["verdict"]["status"]}`（{example["verdict"]["reason"]}）')
    return result


def render(result: dict) -> str:
    return build_report(result)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='执行等价判据（exec_lab）')
    sub = parser.add_subparsers(dest='cmd', required=True)

    sub.add_parser('build', help='建内存库并打印每表行数')

    check = sub.add_parser('check', help='对若干题跑判据并出报告')
    check.add_argument('--cases', default=str(config.DEFAULT_CASES))
    check.add_argument('--run', action='append', default=[], help='run 目录，可重复')
    check.add_argument('--scope', nargs='*', default=None, help='题号，默认首批 5 题')
    check.add_argument('--db', default=None, help='可选：落一个临时 duckdb 文件')
    check.add_argument('--out', default=None)

    args = parser.parse_args(argv)
    if args.cmd == 'build':
        con = store.connect()
        for table, count in store.build(con).items():
            print(table, count)
        return 0

    result = run_check(args.cases, args.run, scope=args.scope, db_path=args.db)
    text = render(result)
    if args.out:
        Path(args.out).write_bytes(text.encode('utf-8'))
        print('WROTE', args.out)
    else:
        print(text)
    for key in ('observations', 'match', 'mismatch', 'cannot_run',
                'discriminating', 'nondiscriminating', 'undetermined'):
        print(key, result['summary'][key])
    return 0

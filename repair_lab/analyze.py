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

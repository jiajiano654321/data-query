# repair_lab/compare.py
# ---------------------------------------------------------------------------
# 纯读盘:对照组 vs 实验组的「关键要素对上了多少」。
# 不联网、不写文件、不改产物;历史 run(没有 key_elements 字段)也能直接算,
# 因为分数只由 trace['rounds'][-1]['sql'] 与 case['fixed_sql'] 决定。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .grading import compare_elements

CONFIGS = ('A', 'B', 'C')
ELEMENTS = ('tables', 'aggregates', 'group_by', 'filters')


def _read_json(path: Path):
    return json.loads(path.read_text(encoding='utf-8'))


def collect_scores(run_dir: Path, cases_path: Path) -> dict[str, dict[str, int]]:
    """{配置: {case_id: 0~4 分}},只取评测集里存在的 case。"""
    cases = {c['id']: c for c in _read_json(Path(cases_path))}
    out: dict[str, dict[str, int]] = {}
    for config in CONFIGS:
        folder = Path(run_dir) / config
        if not folder.is_dir():
            continue
        scores = {}
        for path in sorted(folder.glob('*.json')):
            case = cases.get(path.stem)
            if case is None or not case.get('fixed_sql'):
                continue
            trace = _read_json(path)
            sql = trace['rounds'][-1]['sql']
            scores[path.stem] = compare_elements(case['fixed_sql'], sql)['score']
        out[config] = scores
    return out


def _totals(run_dir: Path, cases_path: Path) -> dict:
    """逐项命中数与总分,供汇总表使用。"""
    scores = collect_scores(run_dir, cases_path)
    cases = {c['id']: c for c in _read_json(Path(cases_path))}
    hits = {key: 0 for key in ELEMENTS}
    total, passed, count = 0, 0, 0
    for config, by_case in scores.items():
        for case_id, score in by_case.items():
            detail = compare_elements(cases[case_id]['fixed_sql'],
                                      _read_json(Path(run_dir) / config / f'{case_id}.json')
                                      ['rounds'][-1]['sql'])['elements']
            for key in ELEMENTS:
                hits[key] += int(detail[key]['pass'])
            total += score
            passed += int(score == 4)
            count += 1
    return {'scores': scores, 'hits': hits, 'total': total, 'passed': passed, 'count': count}


def _table(headers, rows) -> str:
    lines = ['| ' + ' | '.join(headers) + ' |',
             '| ' + ' | '.join(['---'] * len(headers)) + ' |']
    lines.extend('| ' + ' | '.join(str(c) for c in row) + ' |' for row in rows)
    return '\n'.join(lines)


def build_compare_report(control_dir: Path, experiment_dir: Path, cases_path: Path) -> str:
    """输出两组汇总 + 逐 case × 配置得分与差值(Markdown)。"""
    left, right = _totals(control_dir, cases_path), _totals(experiment_dir, cases_path)
    out = ['# 迭代 3 第一步对照：富上下文 vs 只有名字', '',
           f'- 对照组：`{control_dir}`', f'- 实验组：`{experiment_dir}`', '',
           '## 1. 汇总', '']
    out.append(_table(
        ['组', '观测数', '四项全中', '总分', '满分', 'tables', 'aggregates', 'group_by', 'filters'],
        [[label, t['count'], t['passed'], t['total'], 4 * t['count']] +
         [t['hits'][key] for key in ELEMENTS]
         for label, t in (('对照组', left), ('实验组', right))]))
    out += ['', '## 2. 逐 case × 配置', '']
    rows = []
    for config in CONFIGS:
        for case_id in sorted(set(left['scores'].get(config, {})) &
                              set(right['scores'].get(config, {}))):
            a, b = left['scores'][config][case_id], right['scores'][config][case_id]
            rows.append([case_id, config, a, b, b - a])
    out.append(_table(['case', '配置', '对照组', '实验组', '差值'], rows))
    out += ['', '## 3. 差值合计', '',
            f'- 总分差：{right["total"] - left["total"]}（对照组 {left["total"]} / 实验组 {right["total"]}）',
            f'- 四项全中差：{right["passed"] - left["passed"]}', '']
    return '\n'.join(out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='python -m repair_lab.compare')
    parser.add_argument('--control', required=True, help='对照组 run 目录')
    parser.add_argument('--experiment', required=True, help='实验组 run 目录')
    parser.add_argument('--cases', default='cases/s2gs_official.json')
    args = parser.parse_args(argv)
    print(build_compare_report(Path(args.control), Path(args.experiment),
                               Path(args.cases)), end='')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

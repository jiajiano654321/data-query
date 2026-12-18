# repair_lab/es2_exec_review.py
# ---------------------------------------------------------------------------
# 两臂执行等价逐题结果:复用 exec_lab.judge.judge_case() 的既有判据,在已经建好的
# 本地抽样库上跑 gold SQL 与末轮 SQL,按 match / mismatch / cannot_run 出一份
# **并列新报告**(按题 198 行),不注入 trace['grade']、不进 prompt / 磁带 key。
# 档集合取两臂 manifest.configs 交集(与 es2_paired_review.resolve_configs() 同口径),
# 观测数 / 表头 / 计数全由实际档数推导,不写死档数。
#
# 只读连接:内存 duckdb + READ_ONLY ATTACH 库文件 + USE aw_hive + SET search_path,
# 复用 sample_lab.load._install_hive_shims() 的既有宏。方言适配只做语法
# (exec_lab.translate / sample_lab 的转译口径),不加等价归一判据、不补数据/cubes、
# 不做统计检验。库文件与敏感配置不提交进仓库。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path

from exec_lab.judge import judge_case
from exec_lab.report import _safe
from sample_lab import config as sample_config
from sample_lab.load import _install_hive_shims

from .es2_metrics import load_traces
from .es2_paired_review import resolve_configs

ARMS = ('active', 'current')
STATUSES = ('match', 'mismatch', 'cannot_run')
SEARCH_PATH = 'final_szlm,dsp,bigworktest,locate_db,platform'


def open_for_run_readonly(db_file=None):
    """内存库 + 只读挂样本库;宏建在内存 catalog,不写库文件。"""
    import duckdb
    path = Path(db_file or sample_config.DB_FILE).resolve().as_posix()
    con = duckdb.connect()
    con.execute(f"ATTACH '{path.replace(chr(39), chr(39) * 2)}' AS aw_hive (READ_ONLY)")
    _install_hive_shims(con)
    con.execute('USE aw_hive')
    con.execute(f"SET search_path='{SEARCH_PATH}'")
    return con


def _verdict(con, case, trace, *, arm, cfg, judge=judge_case):
    """一题一档一臂的裁决;读不了产物 / 抛错一律 cannot_run,不重试。"""
    if trace is None:
        return {'status': 'cannot_run', 'reason': f'artifact_missing:{arm}/{cfg}'}
    try:
        final_sql = trace['rounds'][-1]['sql']
    except (KeyError, IndexError, TypeError) as exc:
        return {'status': 'cannot_run',
                'reason': f'artifact_unreadable:{type(exc).__name__}:{arm}/{cfg}'}
    if not (case.get('fixed_sql') or '').strip():
        return {'status': 'cannot_run', 'reason': f'golden_sql_missing:{arm}/{cfg}'}
    try:
        verdict = judge(con, case['fixed_sql'], final_sql)
    except Exception as exc:  # noqa: BLE001  判据抛错也不能丢样本
        return {'status': 'cannot_run',
                'reason': f'judge_error:{type(exc).__name__}:{arm}/{cfg}'}
    if verdict.get('status') not in STATUSES:
        return {'status': 'cannot_run', 'reason': f'bad_verdict:{arm}/{cfg}'}
    return verdict


def collect_rows(cases, active_run, current_run, con, *, configs=None, judge=judge_case):
    """逐题 × 实际档集合 × 两臂跑判据;分母恒为 case 数,不剔样本。"""
    if configs is None:
        configs, _ = resolve_configs(active_run, current_run)
    configs = tuple(configs)
    active, current = load_traces(active_run), load_traces(current_run)
    rows = []
    for case in cases:
        arms = {arm: {} for arm in ARMS}
        for arm, traces in (('active', active), ('current', current)):
            for cfg in configs:
                arms[arm][cfg] = _verdict(con, case, traces[cfg].get(case['id']),
                                          arm=arm, cfg=cfg, judge=judge)
        rows.append({'case': case, 'arms': arms, 'configs': configs})
    return rows


def _counts(rows, arm=None, cfg=None):
    counter = collections.Counter()
    for row in rows:
        for a in (ARMS if arm is None else (arm,)):
            for c in (row['configs'] if cfg is None else (cfg,)):
                counter[row['arms'][a][c]['status']] += 1
    return counter


def _summary(rows):
    configs = rows[0]['configs'] if rows else ()
    n_cfg = len(configs)
    out = {'configs': list(configs), 'n_cfg': n_cfg,
           'observations': len(rows) * n_cfg * 2}
    for arm in ARMS:
        for cfg in configs:
            counter = _counts(rows, arm, cfg)
            out[f'{arm}_{cfg}'] = {s: counter[s] for s in STATUSES}
    for arm in ARMS:
        counter = _counts(rows, arm)
        out[arm] = {s: counter[s] for s in STATUSES}
    total = _counts(rows)
    out['all'] = {s: total[s] for s in STATUSES}
    out['all_arms_match'] = sum(
        1 for row in rows
        if all(row['arms'][a][c]['status'] == 'match'
               for a in ARMS for c in row['configs']))
    return out


def render(rows, *, active_run, current_run, db_path) -> str:
    summary = _summary(rows)
    n = len(rows)
    configs = rows[0]['configs'] if rows else ()
    n_cfg = len(configs)
    shown = '/'.join(configs) or '∅'
    lines = [
        '# ES2 两轮生成执行等价逐题结果', '',
        f'> 现役臂：`{Path(active_run).name}`；两轮臂：`{Path(current_run).name}`；'
        f'题数 {n}；实际档集合 `{shown}`（{n_cfg} 档，两臂 `manifest.configs` 交集）'
        f'× 两臂 = {summary["observations"]} 观测。',
        '> 纯离线跑本地 DuckDB，不调 LLM；判据结果进本新报告作为并列列，'
        '不写回 `trace["grade"]`、不进 prompt / 磁带 key，不替代既有判据。',
        '', '## 1. 口径', '',
        '复用 `exec_lab.judge.judge_case()`：列数不等即 `mismatch`；否则按位置对齐列、'
        '忽略列名/别名与行序、数值归一、NULL 用哨兵，行多重集相等才 `match`；'
        '翻译或执行失败为 `cannot_run`。方言适配只做语法（`exec_lab.translate` 与 '
        '`sample_lab` 既有转译 / Hive 宏），不新增等价归一判据。',
        f'档集合由两臂 `manifest.configs` 交集决定（`{shown}`，{n_cfg} 档）；'
        '不存在的档目录不参与读数，不当成空结果计入。', '',
        '## 2. 逐题结果', '',
        f'| 题 | 现役 {shown} | 本轮 {shown} | 现役计数 | 本轮计数 | cannot_run 原因摘要 |',
        '|---|---|---|---|---|---|',
    ]
    for row in rows:
        cells = {}
        for arm in ARMS:
            cells[arm] = '; '.join(
                f'{cfg}:{row["arms"][arm][cfg]["status"]}' for cfg in configs)
            counter = collections.Counter(
                row['arms'][arm][cfg]['status'] for cfg in configs)
            cells[arm + '_counts'] = '/'.join(str(counter[s]) for s in STATUSES)
        reasons = [
            f'{"现役" if arm == "active" else "本轮"}/{cfg}:'
            f'{_safe(row["arms"][arm][cfg].get("reason", ""))}'
            for arm in ARMS for cfg in configs
            if row['arms'][arm][cfg]['status'] == 'cannot_run']
        lines.append(f'| {row["case"]["id"]} | {cells["active"]} | {cells["current"]} '
                     f'| {cells["active_counts"]} | {cells["current_counts"]} '
                     f'| {"; ".join(reasons) or "—"} |')
    lines += ['', f'计数列顺序恒为 `match/mismatch/cannot_run`（每臂 {n_cfg} 档）。', '',
              '## 3. 计数', '',
              f'- 观测总数 {summary["observations"]}；'
              f'全档合计 match {summary["all"]["match"]} / '
              f'mismatch {summary["all"]["mismatch"]} / '
              f'cannot_run {summary["all"]["cannot_run"]}'
              f'（三者之和 = {sum(summary["all"][s] for s in STATUSES)}）。',
              f'- 两臂在实际档集合内全 match 的题：{summary["all_arms_match"]}/{n}'
              '（事实计数，不是达标线）。', '',
              '| 臂 / 档 | match | mismatch | cannot_run |', '|---|---|---|---|']
    for arm in ARMS:
        counter = _counts(rows, arm)
        lines.append(f'| {arm} 合计 | ' + ' | '.join(
            str(counter[s]) for s in STATUSES) + ' |')
        for cfg in configs:
            counter = _counts(rows, arm, cfg)
            lines.append(f'| {arm}/{cfg} | ' + ' | '.join(
                str(counter[s]) for s in STATUSES) + ' |')
    lines += ['', '## 4. cannot_run 清单与原因', '']
    cannot = []
    for row in rows:
        for arm in ARMS:
            for cfg in configs:
                verdict = row['arms'][arm][cfg]
                if verdict['status'] == 'cannot_run':
                    cannot.append(f'- `{row["case"]["id"]}` / '
                                  f'{"现役" if arm == "active" else "本轮"} / {cfg}：'
                                  f'{_safe(verdict.get("reason", ""))}')
    lines += cannot or ['（本轮无 cannot_run。）']
    lines += [
        '', '## 5. 边界', '',
        '- `cannot_run` 不等于模型答错：gold 本身跑不动、产物读不出来、'
        '翻译或执行失败都落这一档，原因逐条列在 §4。',
        '- 本地库是 `sample_lab` 建的抽样/合成数据，不代表生产库真实分布；'
        '据此的执行等价读数只在这套数据上成立。',
        '- `exec_lab` 自带的人工迷你库只有 6 表 / 42 行、只覆盖 5 道 S2 题，'
        '不能覆盖 198 题；本报告用已建好的本地抽样库，但**不新增数据 / cubes**。',
        '- 结果按题并列陈列，不注入 `trace["grade"]`、不进 prompt / 磁带 key、'
        '不替换既有判据、不新增等价归一判据或统计装置、不自动判分、不出总分。',
        '- 档集合取两臂 `manifest.configs` 交集；select / generate 的 Call 与档无关，'
        '396 次调用不随档数变化，档数只影响修复轮（repair 按档分 key）。',
        '- 连接为 READ_ONLY ATTACH + `USE aw_hive` + `SET search_path`；'
        f'库文件 `{db_path}` 与敏感配置不提交进仓库。',
        '- 与成对复核表 / 对照报告一样，这是单次成对的原始材料；不作因果结论。',
        '',
    ]
    return '\n'.join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='ES2 两轮执行等价逐题结果')
    p.add_argument('--cases', default='cases/es2_official.20261214.json')
    p.add_argument('--active-run', required=True)
    p.add_argument('--current-run', required=True)
    p.add_argument('--db', default=str(sample_config.DB_FILE))
    p.add_argument('--out', default='docs/es2_两轮执行等价逐题结果.md')
    a = p.parse_args(argv)
    cases = json.loads(Path(a.cases).read_text(encoding='utf-8'))
    con = open_for_run_readonly(a.db)
    try:
        rows = collect_rows(cases, a.active_run, a.current_run, con, judge=judge_case)
    finally:
        con.close()
    text = render(rows, active_run=a.active_run, current_run=a.current_run, db_path=a.db)
    Path(a.out).write_text(text, encoding='utf-8')
    print(json.dumps({'rows': len(rows), **_summary(rows)}, ensure_ascii=False,
                     sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

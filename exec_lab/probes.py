"""区分度探针：对 gold 做故意改语义的小扰动（探针结果理应与 gold 不同），看结果是否真的变化。

有区分度 = 至少一个探针（含 case 的 broken_sql）跑出的结果 ≠ gold；
怎么写都对 = 没有一个探针改结果，但至少一个探针能跑；
无法判定 = 一个探针都跑不动。
"""
from __future__ import annotations

import datetime
import re

import sqlglot
from sqlglot import exp

from .judge import compare, run_one

_DIGITS8 = re.compile(r'^\d{8}$')


def _shift_dates(sql: str, days: int):
    try:
        ast = sqlglot.parse_one(sql, read='hive')
    except Exception:  # noqa: BLE001
        return None
    hit = False
    for lit in ast.find_all(exp.Literal):
        value = lit.this
        if lit.is_string and isinstance(value, str) and _DIGITS8.match(value):
            try:
                d = datetime.datetime.strptime(value, '%Y%m%d') + datetime.timedelta(days=days)
            except (ValueError, OverflowError):  # 8 位串未必是合法日期（如 20260230），跳过该字面量
                continue
            lit.replace(exp.Literal.string(d.strftime('%Y%m%d')))
            hit = True
    return ast.sql(dialect='hive') if hit else None


def _drop_count_distinct(sql: str):
    try:
        ast = sqlglot.parse_one(sql, read='hive')
    except Exception:  # noqa: BLE001
        return None
    hit = False
    for count in ast.find_all(exp.Count):
        if isinstance(count.this, exp.Distinct) and count.this.expressions:
            count.set('this', count.this.expressions[0].copy())
            hit = True
    return ast.sql(dialect='hive') if hit else None


def _drop_where_conjuncts(sql: str):
    try:
        ast = sqlglot.parse_one(sql, read='hive')
    except Exception:  # noqa: BLE001
        return []
    where = list(ast.find_all(exp.Where))
    if not where:
        return []
    parts: list = []

    def flat(node):
        if isinstance(node, exp.And):
            flat(node.this)
            flat(node.expression)
        else:
            parts.append(node)

    flat(where[0].this)
    if len(parts) < 2:
        return []
    out = []
    for idx in range(len(parts)):
        keep = [p for i, p in enumerate(parts) if i != idx]
        merged = keep[0]
        for p in keep[1:]:
            merged = exp.And(this=merged, expression=p)
        clone = sqlglot.parse_one(sql, read='hive')
        target = list(clone.find_all(exp.Where))[0]
        target.set('this', merged.copy())
        out.append((f'where_drop_{idx}', clone.sql(dialect='hive')))
    return out


def _swap_join(sql: str):
    try:
        ast = sqlglot.parse_one(sql, read='hive')
    except Exception:  # noqa: BLE001
        return None
    hit = False
    for join in ast.find_all(exp.Join):
        side = join.args.get('side')
        kind = join.args.get('kind')
        if side == 'LEFT':
            join.set('side', None)
            if kind == 'OUTER':  # LEFT OUTER JOIN → 清 kind，否则剩 OUTER JOIN 不合法
                join.set('kind', None)
            hit = True
        elif side is None and kind == 'INNER':  # 显式 INNER JOIN → LEFT JOIN（不能剩 LEFT INNER）
            join.set('side', 'LEFT')
            join.set('kind', None)
            hit = True
        elif side is None and kind is None:  # 裸 JOIN → LEFT JOIN
            join.set('side', 'LEFT')
            hit = True
        # CROSS / RIGHT / FULL 等其余形态跳过：换边要么无意义要么翻语义
    return ast.sql(dialect='hive') if hit else None


def generate_probes(sql: str) -> list[tuple[str, str]]:
    """生成 (探针名, 探针 SQL) 列表；生成不了的跳过。不抛异常。"""
    out: list[tuple[str, str]] = []
    if _shift := _shift_dates(sql, 1):
        out.append(('date_plus1', _shift))
    if _shift := _shift_dates(sql, -1):
        out.append(('date_minus1', _shift))
    if _distinct := _drop_count_distinct(sql):
        out.append(('count_distinct_drop', _distinct))
    out.extend(_drop_where_conjuncts(sql))
    if _join := _swap_join(sql):
        out.append(('join_swap', _join))
    return out


def discrimination(con, golden_sql: str, broken_sql: str | None = None) -> dict:
    """跑探针，判定题目数据的区分度。"""
    gold = run_one(con, golden_sql)
    if gold['status'] != 'ran':
        return {'discriminating': False, 'category': 'golden_cannot_run',
                'probes_hit': [], 'probes_ran': 0, 'probes_cannot': [],
                'golden_reason': gold['reason']}

    probes = []
    if broken_sql:
        probes.append(('broken', broken_sql))
    probes.extend(generate_probes(golden_sql))

    hits, ran, cannot = [], 0, []
    for name, psql in probes:
        result = run_one(con, psql)
        if result['status'] != 'ran':
            cannot.append([name, result['reason']])
            continue
        ran += 1
        if compare(gold['rows'], gold['cols'], result['rows'], result['cols'])['status'] == 'mismatch':
            hits.append(name)

    if hits:
        category = 'discriminating'
    elif ran > 0:
        category = 'nondiscriminating'
    else:
        category = 'undetermined'
    return {'discriminating': bool(hits), 'category': category,
            'probes_hit': hits, 'probes_ran': ran, 'probes_cannot': cannot}

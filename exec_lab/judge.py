"""执行两条 SQL 并按钉死口径比结果。

口径：列数不等即 mismatch；否则每行当值元组、按位置对齐列、忽略列名/别名、
忽略行序、数值归一（round(float,9)）、NULL 用哨兵 → 行多重集相等才 match。
"""
from __future__ import annotations

import datetime
import decimal
import math
from collections import Counter

from .translate import CannotTranslate, translate


def _canon_cell(value):
    if value is None:
        return ('null',)
    if isinstance(value, bool):
        return ('bool', value)
    if isinstance(value, (int, float, decimal.Decimal)):
        # 非有限值不能进 round()：NaN 自不相等会把两边同样的结果判成 mismatch，
        # 超大 Decimal 转 float 变 inf 会把真实差异抹平。
        if isinstance(value, decimal.Decimal) and not value.is_finite():
            return ('dec', str(value))
        try:
            number = float(value)
        except (OverflowError, ValueError):
            return ('dec', str(value))
        if not math.isfinite(number):
            return ('dec', str(value)) if isinstance(value, decimal.Decimal) else ('num', str(number))
        return ('num', round(number, 9))
    if isinstance(value, (datetime.date, datetime.datetime)):
        return ('str', value.isoformat())
    if isinstance(value, bytes):
        return ('bytes', value)
    return ('str', str(value))


def _canon_rows(rows) -> Counter:
    return Counter(tuple(_canon_cell(c) for c in row) for row in rows)


def compare(gold_rows, gold_cols, model_rows, model_cols) -> dict:
    """两条已取出的结果做口径比较，返回 status/reason/rows/cols。"""
    if gold_cols != model_cols:
        return {'status': 'mismatch',
                'reason': f'column_count:{gold_cols}!={model_cols}',
                'rows': len(gold_rows), 'cols': gold_cols}
    gold, model = _canon_rows(gold_rows), _canon_rows(model_rows)
    if gold == model:
        return {'status': 'match', 'reason': 'rows_equal',
                'rows': len(gold_rows), 'cols': gold_cols}
    missing = sum((gold - model).values())
    extra = sum((model - gold).values())
    return {'status': 'mismatch',
            'reason': f'rowset_diff:missing={missing},extra={extra}',
            'rows': len(gold_rows), 'cols': gold_cols,
            'golden_rows': sum(gold.values()), 'model_rows': sum(model.values())}


def run_one(con, sql: str) -> dict:
    """翻译 + 执行一条 SQL。翻译/执行失败一律 cannot_run，不伪造结果。"""
    try:
        duck, notes = translate(sql)
    except CannotTranslate as exc:
        return {'status': 'cannot_run', 'reason': str(exc)}
    try:
        cur = con.execute(duck)
        rows = cur.fetchall()
        ncol = len(cur.description or ())
    except Exception as exc:  # noqa: BLE001
        return {'status': 'cannot_run',
                'reason': f'exec_error:{type(exc).__name__}:{str(exc)[:120]}'}
    return {'status': 'ran', 'rows': rows, 'cols': ncol, 'duck_sql': duck, 'notes': notes}


def judge_case(con, golden_sql: str, final_sql: str) -> dict:
    """一题一条观测的裁决：match / mismatch / cannot_run。"""
    gold = run_one(con, golden_sql)
    model = run_one(con, final_sql)
    if gold['status'] != 'ran' or model['status'] != 'ran':
        failed = 'golden' if gold['status'] != 'ran' else 'final'
        reason = (gold if gold['status'] != 'ran' else model)['reason']
        return {'status': 'cannot_run', 'reason': f'{failed}:{reason}',
                'golden_status': gold['status'], 'final_status': model['status']}
    verdict = compare(gold['rows'], gold['cols'], model['rows'], model['cols'])
    return {**verdict, 'golden_status': 'ran', 'final_status': 'ran'}

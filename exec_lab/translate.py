"""Hive → DuckDB 的语法适配。只改语法、不改语义；拿不准就抛 CannotTranslate。

- 反引号标识符：sqlglot 自动转双引号。
- 三段表名：原样保留（DuckDB 用 ATTACH 的 catalog 解析）。
- 字面 `\n`（两字符反斜杠+n，清单原始缺陷，见 S2-01 broken）：替换成真换行。
- st_distance_sphere：DuckDB 无此函数，原样透传，由 store 注册的同名 UDF 兜底。
"""
from __future__ import annotations

import re

import sqlglot
from sqlglot.errors import ErrorLevel

_LITERAL_NL = re.compile(r'\\n')       # 两字符：反斜杠 + n
_ST_DISTANCE = re.compile(r'st_distance_sphere', re.I)


class CannotTranslate(Exception):
    """方言适配失败：空 SQL、语法错误、不是单条查询等。"""


def translate(sql: str) -> tuple[str, list[str]]:
    """返回 (duckdb_sql, notes)。失败抛 CannotTranslate。"""
    if not isinstance(sql, str) or not sql.strip():
        raise CannotTranslate('empty_sql')

    notes: list[str] = []
    cleaned = sql
    if _LITERAL_NL.search(sql):
        cleaned = _LITERAL_NL.sub('\n', sql)
        notes.append('literal_newline')

    try:
        statements = sqlglot.transpile(cleaned, read='hive', write='duckdb',
                                       error_level=ErrorLevel.RAISE)
    except Exception as exc:  # noqa: BLE001
        raise CannotTranslate(f'transpile_error:{type(exc).__name__}') from exc

    if len(statements) != 1:
        raise CannotTranslate(f'statement_count:{len(statements)}')
    duck = statements[0]

    if _ST_DISTANCE.search(duck):
        notes.append('udf:st_distance_sphere')
    return duck, notes

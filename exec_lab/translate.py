"""Hive → DuckDB 的语法适配。只改语法、不改语义；拿不准就抛 CannotTranslate。

- 反引号标识符：sqlglot 自动转双引号。
- 三段表名：原样保留（DuckDB 用 ATTACH 的 catalog 解析）。
- 字面 `\n`（两字符反斜杠+n，清单原始缺陷，见 S2-01 broken）：替换成真换行。
- st_distance_sphere：DuckDB 无此函数，原样透传，由 store 注册的同名 UDF 兜底。

只放行**单条只读查询**：多语句、空语句（`;`、纯注释）与 DDL/DML（DROP/DELETE/INSERT/
UPDATE/CREATE…）一律抛 CannotTranslate。判据在同一个连接上先跑 gold、再逐档跑生成 SQL，
放行 DML 会改库、把后续观测悄悄变成假 match/mismatch。

已知粗糙处：`\n`→换行是**全语句文本替换**，不认引号。对字符串字面量里的两字符 `\n`，
sqlglot 本就按 Hive 语义转成真换行，结果一致；只有 `\\n` 这类才可能被过度替换（本语料无此情况）。
"""
from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import ErrorLevel

NOTE_LITERAL_NEWLINE = 'literal_newline'
NOTE_UDF_ST_DISTANCE = 'udf:st_distance_sphere'

_LITERAL_NL = re.compile(r'\\n')       # 两字符：反斜杠 + n
_ST_DISTANCE = re.compile(r'st_distance_sphere', re.I)
_QUERY_ROOTS = (exp.Select, exp.Union)


class CannotTranslate(Exception):
    """方言适配失败：空 SQL、语法错误、多语句、非只读查询等。"""


def translate(sql: str) -> tuple[str, list[str]]:
    """返回 (duckdb_sql, notes)。失败抛 CannotTranslate。"""
    if not isinstance(sql, str):
        raise CannotTranslate('invalid_type')
    if not sql.strip():
        raise CannotTranslate('empty_sql')

    notes: list[str] = []
    cleaned = sql
    if _LITERAL_NL.search(sql):
        cleaned = _LITERAL_NL.sub('\n', sql)
        notes.append(NOTE_LITERAL_NEWLINE)

    try:
        asts = sqlglot.parse(cleaned, read='hive', error_level=ErrorLevel.RAISE)
    except Exception as exc:  # noqa: BLE001
        raise CannotTranslate(f'transpile_error:{type(exc).__name__}') from exc

    if len(asts) != 1:
        raise CannotTranslate(f'statement_count:{len(asts)}')
    root = asts[0]
    if root is None:
        raise CannotTranslate('empty_statement')
    if not isinstance(root, _QUERY_ROOTS):
        raise CannotTranslate(f'not_a_query:{type(root).__name__}')

    duck = root.sql(dialect='duckdb')
    if _ST_DISTANCE.search(duck):
        notes.append(NOTE_UDF_ST_DISTANCE)
    return duck, notes

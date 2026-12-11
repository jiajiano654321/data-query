"""建人工迷你库并灌数：默认内存，用完即弃；不提交任何 .duckdb 文件。

名字解析：`ATTACH ':memory:' AS aw_hive` + `USE aw_hive` + `set search_path='final_szlm'`
后，一段名 `t`、两段名 `final_szlm.t`、三段名 `aw_hive.final_szlm.t` 都能解析。
"""
from __future__ import annotations

import math

import duckdb

from . import config


def _st_distance_sphere(lon, lat, x, y):
    """Hive 内置的球面距离（米）。DuckDB 无此函数，这里用 haversine 等价替代，
    地球半径取 6371000 m。精度：与 Hive 实现同为球面近似，差异在亚米级。"""
    if None in (lon, lat, x, y):
        return None
    p1, p2 = math.radians(lat), math.radians(y)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(x - lon) / 2) ** 2)
    return 6371000 * 2 * math.asin(math.sqrt(a))


def connect(db_path: str | None = None) -> duckdb.DuckDBPyConnection:
    """建连接。db_path=None → 内存（默认）；给定路径 → ATTACH 该文件（人工排查用）。"""
    source = db_path if db_path else ':memory:'
    con = duckdb.connect(':memory:')
    con.execute(f"ATTACH '{source}' AS {config.CATALOG}")
    con.execute(f"USE {config.CATALOG}")
    con.create_function('st_distance_sphere', _st_distance_sphere,
                        [duckdb.sqltypes.DOUBLE] * 4, duckdb.sqltypes.DOUBLE)
    return con


def build(con: duckdb.DuckDBPyConnection) -> dict:
    """执行 schema.sql，再把 data/final_szlm/*.csv 灌进去；返回每表行数。

    `SET search_path` 必须在 schema.sql 建出 schema 之后执行：DuckDB 会校验
    search_path 指向的 schema 是否存在，否则 connect() 阶段即报 Catalog Error。
    """
    con.execute(config.SCHEMA_SQL.read_text(encoding='utf-8'))
    con.execute(f"SET search_path='{config.SCHEMA}'")
    counts: dict[str, int] = {}
    for csv in sorted(config.CSV_DIR.glob('*.csv')):
        table = f'{config.SCHEMA}.{csv.stem}'
        posix = csv.as_posix()
        con.execute(
            f"INSERT INTO {table} SELECT * FROM read_csv('{posix}', "
            f"header=true, nullstr='{config.NULL_SENTINEL}')")
        counts[table] = con.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
    return counts

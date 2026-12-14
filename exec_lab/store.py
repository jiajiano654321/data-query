"""建人工迷你库并灌数：默认内存，用完即弃；不提交任何 .duckdb 文件。

名字解析：`ATTACH ':memory:' AS aw_hive` + `USE aw_hive` + `set search_path='final_szlm'`
后，一段名 `t`、两段名 `final_szlm.t`、三段名 `aw_hive.final_szlm.t` 都能解析。
"""
from __future__ import annotations

import csv
import math
from pathlib import Path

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
    """建连接。db_path=None → 内存（默认）；给定路径 → ATTACH 该文件（人工排查用）。

    已存在的库文件一律拒：build() 会先 DELETE 再灌数，挂在别人的文件上等于改写它。
    """
    if db_path and Path(db_path).exists():
        raise ValueError(f'--db 指向已存在的库文件，拒绝改写：{db_path}')
    source = db_path if db_path else ':memory:'
    escaped = source.replace("'", "''")  # ATTACH 不能参数化；路径里的单引号按 SQL 规则转义
    con = duckdb.connect(':memory:')
    con.execute(f"ATTACH '{escaped}' AS {config.CATALOG}")
    con.execute(f"USE {config.CATALOG}")
    con.create_function('st_distance_sphere', _st_distance_sphere,
                        [duckdb.sqltypes.DOUBLE] * 4, duckdb.sqltypes.DOUBLE)
    return con


def _check_header(con: duckdb.DuckDBPyConnection, table: str, path) -> None:
    """按列名与顺序核对 CSV 表头同建表语句一致。

    INSERT ... SELECT * 是按位置绑定的，read_csv 的列名会被忽略；表头错了不会报错，
    只会静默错列。这里挡在灌数之前，把「补数据时改错列」变成显式失败。
    """
    with path.open(encoding='utf-8', newline='') as f:
        header = next(csv.reader(f))
    columns = [row[0] for row in con.execute(f'DESCRIBE {table}').fetchall()]
    if header != columns:
        raise ValueError(
            f'{path.name} 表头与 {table} 列不一致：\n  csv: {header}\n  db : {columns}')


def build(con: duckdb.DuckDBPyConnection) -> dict:
    """执行 schema.sql，再把 data/final_szlm/*.csv 灌进去；返回每表行数。"""
    con.execute(config.SCHEMA_SQL.read_text(encoding='utf-8'))
    # schema.sql 建出 final_szlm 之后才 SET search_path：DuckDB 2.0.1 在 SET 当场就校验 schema 存在，
    # 放在 connect() 里会先于任何 build() 报 CatalogException。
    con.execute(f"SET search_path='{config.SCHEMA}'")
    counts: dict[str, int] = {}
    for path in sorted(config.CSV_DIR.glob('*.csv')):
        table = f'{config.SCHEMA}.{path.stem}'
        _check_header(con, table, path)
        con.execute(f'DELETE FROM {table}')
        posix = path.as_posix()
        con.execute(
            f"INSERT INTO {table} SELECT * FROM read_csv('{posix}', "
            f"header=true, nullstr='{config.NULL_SENTINEL}')")
        counts[table] = con.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
    return counts

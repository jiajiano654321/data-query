"""StarRocks/MySQL 类型 -> DuckDB 类型映射。

源端（StarRocks 对 Hive 外部表）DESC 出来的是归一化类型：text / varchar(N) /
double / float / datetime(6) / date / bigint / ...。这里只做保守映射：能精确
对应的精确对应，拿不准的一律降级到 VARCHAR —— 保证值能原样搬过去，不因类型
转换丢数据（尤其 `dt` 必须保持字符串，才能和 Hive 的 `dt BETWEEN '2026...'`
字符串比较语义一致）。
"""
from __future__ import annotations


def map_type(sr_type: str) -> str:
    t = (sr_type or "").strip().lower()

    # 带参数的类型先拆掉括号
    base = t.split("(", 1)[0].strip()

    simple = {
        "text": "VARCHAR",
        "string": "VARCHAR",
        "varchar": "VARCHAR",
        "char": "VARCHAR",
        "tinytext": "VARCHAR",
        "mediumtext": "VARCHAR",
        "longtext": "VARCHAR",
        "tinyint": "TINYINT",
        "smallint": "SMALLINT",
        "int": "INTEGER",
        "integer": "INTEGER",
        "mediumint": "INTEGER",
        "bigint": "BIGINT",
        "largeint": "BIGINT",
        "float": "FLOAT",
        "double": "DOUBLE",
        "boolean": "BOOLEAN",
        "bool": "BOOLEAN",
        "date": "DATE",
        "datetime": "TIMESTAMP",
        "timestamp": "TIMESTAMP",
        "json": "VARCHAR",       # 保持文本，避免依赖 json 扩展
        "bitmap": "VARCHAR",
        "hll": "VARCHAR",
        "array": "VARCHAR",
        "map": "VARCHAR",
        "struct": "VARCHAR",
    }
    if base == "decimal":
        # decimal(p,s) 原样保留；无参数则给默认
        inner = t[t.find("(") + 1: t.rfind(")")] if "(" in t else "38,9"
        return f"DECIMAL({inner})"
    return simple.get(base, "VARCHAR")


def duckdb_columns(cols) -> list[tuple[str, str]]:
    """cols: [(name, sr_type), ...] -> [(name, duck_type), ...]"""
    return [(name, map_type(sr_type)) for name, sr_type in cols]

"""建 DuckDB 并灌数：按源端 DESC 得到的列类型建表，再从 CSV 读入。

产物是一个以 `aw_hive` 命名的 DuckDB 文件；用 `ATTACH ... AS aw_hive` 打开后，
`aw_hive.<schema>.<table>` 三段名可原样查询（与编译器产物一致）。
"""
from __future__ import annotations

import re

import duckdb
import sqlglot

from . import config


def _q(s: str) -> str:
    return '"' + str(s).replace('"', '""') + '"'


def _lit(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def _csv_path(rel: str) -> str:
    return str(config.ROOT / rel).replace("\\", "/")


def open_db():
    config.OUT_DIR.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(config.DB_FILE))


def load(manifest: dict) -> dict:
    con = open_db()
    tables = manifest["tables"]
    # 只要知道列定义就建 schema —— 0 行表也会建出来（空表能查），避免"表不存在"报错
    schemas = sorted({v["schema"] for v in tables.values() if v.get("duck_columns")})
    for sch in schemas:
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {_q(sch)}")

    results: dict[str, object] = {}
    for fq, e in sorted(tables.items()):
        if not e.get("duck_columns"):     # 源端就不存在/读不了，无从建表
            results[fq] = "skip"
            continue
        tbl = f"{_q(e['schema'])}.{_q(e['table'])}"
        defs = ",".join(f"{_q(n)} {t}" for n, t in e["duck_columns"])
        try:
            con.execute(f"CREATE OR REPLACE TABLE {tbl} ({defs})")
            csv_rel = e.get("csv")
            csv_abs = (config.ROOT / csv_rel) if csv_rel else None
            if not e.get("rows") or csv_abs is None or not csv_abs.exists():
                results[fq] = 0          # 空表已建好（抽取失败/0 行的表不落 CSV）
                continue
            colmap = "{" + ",".join(f"{_lit(n)}:{_lit(t)}" for n, t in e["duck_columns"]) + "}"
            con.execute(
                f"INSERT INTO {tbl} SELECT * FROM read_csv("
                f"{_lit(_csv_path(csv_rel))}, header=true, columns={colmap}, "
                f"nullstr='', quote='\"', escape='\"', all_varchar=false, "
                f"max_line_size=200000000)"      # 容忍超长字段（如拼接列表）
            )
            results[fq] = con.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0]
        except Exception as ex:  # noqa: BLE001
            results[fq] = f"ERR {type(ex).__name__}: {str(ex)[:160]}"
    con.close()
    return results


# StarRocks/Hive 函数 → DuckDB 等价。sqlglot 能转译大部分（percentile_approx、str_to_date、
# truncate、REGEXP 等），转不出来的（如 st_distance_sphere）在这里用宏兜底。
_HIVE_MACROS = (
    ("percentile_approx(x, p)", "approx_quantile(x, p)"),
    ("str_to_date(s, f)", "CAST(strptime(s, f) AS DATE)"),
    ("datediff(a, b)", "date_diff('day', TRY_CAST(b AS DATE), TRY_CAST(a AS DATE))"),
    ("timestampdiff(u, a, b)", "date_diff(u, a, b)"),
    ("unix_timestamp(x)", "epoch(TRY_CAST(x AS TIMESTAMP))"),
    # inet_aton：点分 IPv4 → 整数（非 IPv4/含空段返回 NULL）
    ("inet_aton(s)",
     "(TRY_CAST(split_part(s, '.', 1) AS BIGINT) << 24)"
     " + (TRY_CAST(split_part(s, '.', 2) AS BIGINT) << 16)"
     " + (TRY_CAST(split_part(s, '.', 3) AS BIGINT) << 8)"
     " + TRY_CAST(split_part(s, '.', 4) AS BIGINT)"),
    ("st_distance_sphere(lon1, lat1, lon2, lat2)",
     "6371393 * 2 * asin(sqrt(sin(radians(lat2 - lat1) / 2) ^ 2"
     " + cos(radians(lat1)) * cos(radians(lat2)) * sin(radians(lon2 - lon1) / 2) ^ 2))"),
)

# Hive 里 TIMESTAMPDIFF 的单位是个关键字（SECOND/DAY…），到 DuckDB 要当字符串参数传。
_UNITS = {
    "MICROSECOND": "microsecond", "SECOND": "second", "MINUTE": "minute",
    "HOUR": "hour", "DAY": "day", "WEEK": "week", "MONTH": "month",
    "QUARTER": "quarter", "YEAR": "year",
}
_UNIT_RE = re.compile(r"\b(timestampdiff)\s*\(\s*([A-Za-z_]+)\s*,", re.I)
# Hive 宽松点：SUBSTR/SUBSTRING 首参给时间戳、字符串列与数字字面量比较，Hive 都隐式转换
_SUBSTR_RE = re.compile(r"\b(substr|substring)\s*\(\s*([A-Za-z_][\w.]*)\s*,", re.I)
_NUMCMP_RE = re.compile(r"\b([A-Za-z_][\w.]*)\s*(>=|<=|>|<)\s*(-?\d+)(?![\d.])")


def norm_hive(sql: str) -> str:
    """清掉清单 md 里的 \n 笔误 + 把 TIMESTAMPDIFF 的单位换成字符串字面量。"""
    sql = sql.replace("\\n", "\n")     # 清单笔误：字面 \n 实为换行
    def _rep(m):
        u = m.group(2).upper()
        return f"{m.group(1)}('{_UNITS[u]}'," if u in _UNITS else m.group(0)
    return _UNIT_RE.sub(_rep, sql)


def lenient(sql: str) -> str:
    """贴合 Hive 的隐式转换（DuckDB 严格，会拒）：

    - `SUBSTR(ts, …)`：首参是 TIMESTAMP 等非字符串时补 `CAST(... AS VARCHAR)`，
      时间戳转字符串格式与 Hive 一致（'YYYY-MM-DD HH:MM:SS'）；
    - `text_col >= 100`：字符串列与数字字面量比较时补 `TRY_CAST(... AS DOUBLE)`，
      非数字串转出来是 NULL，与 Hive 隐式转 double 的行为一致。

    对已有字符串/数字列是恒等变换，故对能跑通的查询无副作用。gold 与编译产物都过这一层。
    """
    sql = _SUBSTR_RE.sub(r"\1(CAST(\2 AS VARCHAR),", sql)
    sql = _NUMCMP_RE.sub(r"TRY_CAST(\1 AS DOUBLE) \2 \3", sql)
    return sql


def _install_hive_shims(con):
    for sig, body in _HIVE_MACROS:
        try:
            con.execute(f"CREATE OR REPLACE MACRO {sig} AS {body}")
        except Exception:  # noqa: BLE001  已存在/不支持就跳过
            pass


def transpile(sql: str) -> str:
    """Hive/StarRocks → DuckDB 方言转译；转不出来原样返回。"""
    try:
        out = sqlglot.transpile(sql, read="hive", write="duckdb")
        return out[0] if out else sql
    except Exception:  # noqa: BLE001
        return sql


def run_sql(con, sql: str):
    """先按 DuckDB 方言转译执行，失败再退回原始 SQL。返回 (cursor, 实际用的 SQL)。"""
    sql = lenient(norm_hive(sql))
    t = transpile(sql)
    if t != sql:
        try:
            return con.execute(t), t
        except Exception:  # noqa: BLE001  转译版跑不通就退回原文
            pass
    return con.execute(sql), sql


def open_for_run(db_file=None):
    """内存库 + 把样本文件 ATTACH 成 catalog `aw_hive`，使三段名与两段名都可查。"""
    con = duckdb.connect()
    con.execute(f"ATTACH {_lit(_csv_path(str(db_file or config.DB_FILE)))} AS aw_hive")
    con.execute("USE aw_hive")
    _install_hive_shims(con)
    return con

# tests/test_sample_lab.py
# ---------------------------------------------------------------------------
# sample_lab:类型映射 / Hive 方言预处理与转译 / DuckDB 宏兜底。全离线。
# ---------------------------------------------------------------------------
from pathlib import Path

import pytest

from sample_lab import config, typemap
from sample_lab.load import _HIVE_MACROS, lenient, norm_hive, transpile

ROOT = Path(__file__).parent.parent


# ---- 类型映射 ----
@pytest.mark.parametrize("sr,duck", [
    ("text", "VARCHAR"),            # dt 等保持字符串,才能做 dt BETWEEN '2026...'
    ("varchar(65533)", "VARCHAR"),
    ("datetime(6)", "TIMESTAMP"),
    ("double", "DOUBLE"),
    ("bigint", "BIGINT"),
])
def test_map_type(sr, duck):
    assert typemap.map_type(sr) == duck


def test_map_type_unknown_falls_back_to_varchar():
    assert typemap.map_type("weird_type") == "VARCHAR"
    assert typemap.map_type(None) == "VARCHAR"


def test_duckdb_columns_keeps_order_and_names():
    cols = [("did", "text"), ("lat", "double")]
    assert typemap.duckdb_columns(cols) == [("did", "VARCHAR"), ("lat", "DOUBLE")]


# ---- Hive 方言预处理 ----
def test_norm_hive_unescapes_literal_newline():
    assert norm_hive("SELECT 1\\nFROM t") == "SELECT 1\nFROM t"


def test_norm_hive_quotes_timestampdiff_unit():
    # TIMESTAMPDIFF 的单位是关键字,要换成字符串参数
    out = norm_hive("SELECT TIMESTAMPDIFF(SECOND, a, b) FROM t")
    assert out == "SELECT TIMESTAMPDIFF('second', a, b) FROM t"


def test_norm_hive_leaves_plain_datediff_alone():
    # 两参 datediff 的首参是列名而非单位,不能被改写
    assert norm_hive("SELECT DATEDIFF(a, b) FROM t") == "SELECT DATEDIFF(a, b) FROM t"


# ---- Hive 式隐式转换(宽松层) ----
def test_lenient_casts_substr_first_arg():
    out = lenient("SELECT SUBSTR(ts, 12, 2) FROM t")
    assert out == "SELECT SUBSTR(CAST(ts AS VARCHAR), 12, 2) FROM t"


def test_lenient_casts_string_vs_number_compare():
    out = lenient("SELECT 1 FROM t WHERE appear_days >= 100")
    assert "TRY_CAST(appear_days AS DOUBLE) >= 100" in out


def test_lenient_leaves_decimal_literal_untouched():
    out = lenient("SELECT 1 FROM t WHERE x < 0.5")
    assert ".5" in out and "TRY_CAST(x" not in out


# ---- sqlglot 转译 ----
def test_transpile_regexp_to_regexp_matches():
    out = transpile("SELECT did FROM t WHERE LOWER(p) REGEXP 'a|b'")
    assert "REGEXP_MATCHES" in out.upper()


def test_transpile_bad_sql_returns_input():
    bad = "SELECT FROM WHERE )("
    assert transpile(bad) == bad


# ---- 宏兜底 ----
def test_every_hive_macro_installs_on_duckdb():
    duckdb = pytest.importorskip("duckdb")
    con = duckdb.connect()
    for sig, body in _HIVE_MACROS:
        con.execute(f"CREATE OR REPLACE MACRO {sig} AS {body}")
    # 抽查两个:st_distance_sphere 同点距 0;inet_aton 点分转整数
    d = con.execute("SELECT st_distance_sphere(71.4, 51.1, 71.4, 51.1)").fetchone()[0]
    assert d is not None and abs(d) < 1e-6
    assert con.execute("SELECT inet_aton('1.2.3.4')").fetchone()[0] == 0x01020304


# ---- 目标表清单 ----
def test_inventory_covers_models_plus_extras():
    from sample_lab import inventory
    inv = inventory.load_inventory()
    assert len(inv) > 100                      # 语义层模型基本都在
    for t in config.EXTRA_TABLES:
        assert t in inv


# ---- 空表测试数据 ----
def test_synth_date_pool_covers_question_windows():
    from sample_lab import synth
    # 清单里有非样本窗口的题(20260501/20251023…),日期池必须覆盖到
    assert "20260501" in synth.DATES
    assert "20251023" in synth.DATES
    assert "202605" in synth.MONTHS


def test_synth_rows_respect_column_types():
    from datetime import datetime

    from sample_lab import synth
    cols = [("did", "VARCHAR"), ("dt", "VARCHAR"), ("event_time", "TIMESTAMP"),
            ("cnt", "BIGINT"), ("lat", "DOUBLE"), ("country", "VARCHAR")]
    rows = synth.synth_rows(cols, 200, synth._ctx({"dids": ["d1", "d2"]}))
    assert len(rows) == 200
    assert all(isinstance(r[3], int) for r in rows)          # 数值列给 int
    assert all(isinstance(r[4], float) for r in rows)
    for r in rows:                                          # 时间戳是 ISO,DuckDB 能解析
        datetime.strptime(r[2], "%Y-%m-%d %H:%M:%S")
    assert "中国" in {r[5] for r in rows}                    # 分类域铺开


def test_synth_fill_only_touches_empty_tables(tmp_path, monkeypatch):
    from sample_lab import synth
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "CSV_DIR", tmp_path / "csv")
    man = {"dids": ["d1"], "tables": {
        "aw_hive.final_szlm.t_empty": {"schema": "final_szlm", "table": "t_empty",
                                       "rows": 0, "duck_columns": [["did", "VARCHAR"], ["dt", "VARCHAR"]]},
        "aw_hive.final_szlm.t_full": {"schema": "final_szlm", "table": "t_full",
                                      "rows": 9, "duck_columns": [["did", "VARCHAR"]]},
    }}
    report = synth.fill(man, 10)
    assert report == {"aw_hive.final_szlm.t_empty": 10}
    assert man["tables"]["aw_hive.final_szlm.t_empty"]["synthetic"] is True
    assert (tmp_path / "csv" / "final_szlm" / "t_empty.csv").exists()


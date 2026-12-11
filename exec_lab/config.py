"""路径与常量。第一批只做 5 道代表题，扩到 31 题时只补数据、不改代码。"""
from __future__ import annotations

from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
ROOT = PKG_DIR.parent

DATA_DIR = PKG_DIR / 'data'
SCHEMA_SQL = DATA_DIR / 'schema.sql'
CSV_DIR = DATA_DIR / 'final_szlm'

CATALOG = 'aw_hive'      # ATTACH ':memory:' AS aw_hive，使三段名 aw_hive.final_szlm.t 可解析
SCHEMA = 'final_szlm'    # set search_path，使一段名 t 与两段名 final_szlm.t 也可解析
NULL_SENTINEL = '\\N'    # CSV 里 NULL 的写法（值：反斜杠 + N）；空串仍是空串

SCOPE = ('S2-01', 'S2-03', 'S2-10', 'S2-25', 'S2-28')
CONFIGS = ('A', 'B', 'C')
DEFAULT_CASES = ROOT / 'cases' / 's2gs_official.json'
DEFAULT_OUT = ROOT / 'docs' / '迭代3执行等价判据说明.md'

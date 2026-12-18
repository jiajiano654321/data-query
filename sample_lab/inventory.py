"""目标表清单：从语义层 models 解析出 (catalog, schema, table)，并加上清单里
多出的两张表。去重后即要抽的全部表。"""
from __future__ import annotations

import yaml

from . import config


def _normalize_full_name(fn: str, fallback_table: str):
    """`aw_hive.final_szlm.t` -> ('aw_hive','final_szlm','t')
       `final_szlm.t`       -> ('aw_hive','final_szlm','t')"""
    parts = fn.split(".")
    if len(parts) >= 3:
        return parts[-3], parts[-2], parts[-1]
    if len(parts) == 2:
        return "aw_hive", parts[0], parts[1]
    return "aw_hive", "final_szlm", fallback_table


def load_inventory() -> dict:
    """返回 {(catalog, schema, table): {'model': name, 'source': 'model'|'questions'}}"""
    tables: dict[tuple, dict] = {}

    for d in sorted(config.SEMANTIC_MODELS.iterdir()):
        f = d / "metadata.yml"
        if not f.is_file():
            continue
        meta = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        name = meta.get("name") or d.name
        fn = (meta.get("properties") or {}).get("full_name")
        if not fn:
            tr = meta.get("table_reference") or {}
            cat = tr.get("catalog") or "aw_hive"
            sch = tr.get("schema") or "final_szlm"
            tbl = tr.get("table") or name
        else:
            cat, sch, tbl = _normalize_full_name(fn, name)
        tables[(cat, sch, tbl)] = {"model": name, "source": "model"}

    for t in config.EXTRA_TABLES:
        tables.setdefault(t, {"model": t[2], "source": "questions"})

    return tables

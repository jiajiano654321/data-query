"""抽样 + 抽取：先定全局设备集，再两趟并发拉数，落成每表一个 CSV。

策略：
  1. 从锚表（轨迹表）取 N_DID 个 did 作为全局设备集 S；
  2. 每张表探测真实分区列：`dt` 用固定窗口裁剪，其它分区列取"最新分区"裁剪，
     无分区可裁的表退化为 LIMIT（避免全表扫卡死）；
  3. 第一趟（并发）：带设备键(did/deviceifa)的表按 S 过滤 + 分区裁剪，并采集外键取值；
  4. 第二趟（并发）：其余表优先按外键 IN(...) 补全（保证 JOIN 命中），补不上就随机取几行；
  5. 全程 utf-8 写文件，主查询失败自动重连并退化为 LIMIT-only。
"""
from __future__ import annotations

import csv
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

from . import config, inventory, typemap
from .source import Source, cell_to_text, fqn

_print_lock = threading.Lock()


def _sq(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def _in_list(values, cap):
    return ",".join(_sq(v) for v in list(values)[:cap])


# 选种分层：题目大量问"西藏/印度/中国"的设备，纯随机 500 台常一个都不含，
# 故按区域各取一批，再随机补足，保证这些口径在样本里有非空结果。
DID_SEEDS = (
    "country='中国' AND province='西藏自治区'",
    "country='印度'",
    "country='中国'",
    "",                       # 任意（补足）
)


def pick_dids(src: Source, n: int) -> list[str]:
    cat, sch, tbl = config.ANCHOR_TABLE
    w0, w1 = config.WINDOW
    base = (f"SELECT DISTINCT did FROM {fqn(cat, sch, tbl)} "
            f"WHERE dt BETWEEN {_sq(w0)} AND {_sq(w1)}")
    quota = n // len(DID_SEEDS) + 1
    out, seen = [], set()
    for seed in DID_SEEDS:
        where = base + (f" AND {seed}" if seed else "")
        got = [r[0] for r in src.stream(where + f" LIMIT {quota * 4}")]
        cnt = 0
        for d in got:
            if d and d not in seen:
                seen.add(d)
                out.append(d)
                cnt += 1
                if cnt >= quota:
                    break
        if len(out) >= n:
            break
    return out[:n]


def table_partitions(src: Source, cat, sch, tbl) -> dict:
    """{分区列: [值,...]}；非分区表/读不了返回 {}。"""
    try:
        rows = src.query(f"SHOW PARTITIONS FROM {fqn(cat, sch, tbl)}")
    except Exception:
        return {}
    cols: dict[str, list] = {}
    for row in rows:
        for kv in cell_to_text(row[0]).split("/"):
            if "=" in kv:
                k, v = kv.split("=", 1)
                cols.setdefault(k.strip(), []).append(v)
    return cols


def partition_cond(part: dict):
    """(条件SQL 或 None, 依据说明)。dt 用固定窗口；其它取最新分区。"""
    w0, w1 = config.WINDOW
    if "dt" in part:
        return f"dt BETWEEN {_sq(w0)} AND {_sq(w1)}", "dt窗口"
    if part:
        col = sorted(part)[0]
        latest = max(part[col])
        return f"`{col}` = {_sq(latest)}", f"{col}=最新({latest})"
    return None, "无分区"


def build_plan(src: Source) -> dict:
    plan: dict = {}
    for (cat, sch, tbl), meta in sorted(inventory.load_inventory().items()):
        cols = src.describe(cat, sch, tbl)
        real_cat = cat
        if cols is None and cat != "internal":
            cols = src.describe("internal", sch, tbl)
            if cols is not None:
                real_cat = "internal"
        entry = {"catalog": real_cat, "schema": sch, "table": tbl,
                 "model": meta["model"], "source": meta["source"], "columns": cols}
        if cols is None:
            entry["mode"] = "missing"
            plan[(cat, sch, tbl)] = entry
            continue
        names = [c[0] for c in cols]
        entry["duck_columns"] = typemap.duckdb_columns(cols)
        entry["did_col"] = next((c for c in config.DID_COLUMNS if c in names), None)
        cond, why = partition_cond(table_partitions(src, real_cat, sch, tbl))
        entry["part_cond"] = cond
        entry["part_why"] = why
        entry["mode"] = "pending"
        plan[(cat, sch, tbl)] = entry
    return plan


def _write_table(src: Source, entry: dict, where: str, limit: int, keysets: dict):
    """执行抽样查询并写 CSV；返回 (行数, csv相对路径, sql)。异常向上抛。"""
    names = [c[0] for c in entry["columns"]]
    select = ",".join(f"`{n}`" for n in names)
    sql = f"SELECT {select} FROM {fqn(entry['catalog'], entry['schema'], entry['table'])}"
    if where:
        sql += " WHERE " + where
    sql += f" LIMIT {limit}"

    csv_path = config.CSV_DIR / entry["schema"] / f"{entry['table']}.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    collect = [n for n in names if n in config.JOIN_COLS]
    cap = config.FK_MAX_VALUES * 2

    n = 0
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(names)
        for row in src.stream(sql):
            w.writerow([cell_to_text(v) for v in row])
            for name, val in zip(names, row):
                if name in collect and val is not None:
                    s = keysets.setdefault(name, set())
                    if len(s) < cap:
                        s.add(cell_to_text(val))
            n += 1
    return n, str(csv_path.relative_to(config.ROOT)), sql


def _safe_unlink(path):
    try:
        path.unlink()
    except Exception:
        pass


def _extract_one(entry: dict, where: str, limit: int):
    """一条连接跑一张表；失败重连后退化为 LIMIT-only。返回 (updates, keysets)。"""
    keysets: dict[str, set] = {}
    src = Source()
    t0 = time.time()
    csv_path = config.CSV_DIR / entry["schema"] / f"{entry['table']}.csv"
    try:
        try:
            n, csv_rel, sql = _write_table(src, entry, where, limit, keysets)
            upd = {"rows": n, "csv": csv_rel, "sql": sql, "seconds": round(time.time()-t0, 1)}
        except Exception as ex:  # noqa: BLE001
            first = f"{type(ex).__name__}: {str(ex)[:150]}"
            _safe_unlink(csv_path)
            src.reconnect()
            try:
                n, csv_rel, sql = _write_table(src, entry, "", config.DIM_RANDOM_LIMIT, keysets)
                upd = {"rows": n, "csv": csv_rel, "sql": sql,
                       "seconds": round(time.time()-t0, 1),
                       "fallback": "LIMIT-only", "first_error": first}
            except Exception:  # noqa: BLE001
                _safe_unlink(csv_path)
                raise
    finally:
        src.close()
    return upd, keysets


def _log(e):
    tag = e.get("mode", "?")
    extra = f" <-{e.get('fk_col')}" if tag == "fk" else ""
    if e.get("fallback"):
        extra += f" [退化:{e['fallback']}]"
    if tag == "error":
        extra = " " + e.get("error", "")[:120]
    with _print_lock:
        print(f"  [{tag:5}]{extra} {e['table']} rows={e.get('rows','-')} "
              f"{e.get('seconds','')}s", file=sys.stderr, flush=True)


def _merge_keysets(dst: dict, src_ks: dict):
    cap = config.FK_MAX_VALUES * 2
    for k, vals in src_ks.items():
        d = dst.setdefault(k, set())
        for v in vals:
            if len(d) >= cap:
                break
            d.add(v)


def _run_pass(tasks, workers):
    """tasks: [(entry, where, limit), ...]，并发执行，返回逐个 (entry, upd, keysets)。"""
    out = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_extract_one, e, w, l): e for e, w, l in tasks}
        for fut in as_completed(futs):
            e = futs[fut]
            try:
                upd, ks = fut.result()
            except Exception as ex:  # noqa: BLE001
                upd, ks = {"mode": "error", "error": f"{type(ex).__name__}: {str(ex)[:180]}"}, {}
            out.append((e, upd, ks))
    return out


def extract(src: Source) -> dict:
    plan = build_plan(src)
    dids = pick_dids(src, config.N_DID)
    did_list = _in_list(dids, config.N_DID)
    src.close()   # 后续每个任务各用一条连接

    live = [(k, e) for k, e in plan.items() if e["mode"] != "missing"]
    did_tables = [(k, e) for k, e in live if e.get("did_col")]
    other_tables = [(k, e) for k, e in live if not e.get("did_col")]

    keysets: dict[str, set] = {}

    # ---- 第一趟：设备键表 ----
    tasks = []
    for _, e in sorted(did_tables, key=lambda kv: kv[1]["table"]):
        if e["part_cond"]:
            where = f"`{e['did_col']}` IN ({did_list}) AND {e['part_cond']}"
            e["mode"] = "did"
        elif e.get("part_why") == "无分区":
            where = ""            # 无分区可裁，退化为 LIMIT 以免全表扫
            e["mode"] = "ltd"
        else:
            where = f"`{e['did_col']}` IN ({did_list})"
            e["mode"] = "did"
        tasks.append((e, where, config.PER_TABLE_LIMIT))

    for e, upd, ks in _run_pass(tasks, config.WORKERS):
        if upd.get("mode") == "error":
            e["mode"] = "error"
        e.update({k: v for k, v in upd.items() if k != "mode"})
        _merge_keysets(keysets, ks)
        _log(e)

    # ---- 第二趟：其余表，优先 FK 补全 ----
    tasks = []
    for _, e in sorted(other_tables, key=lambda kv: kv[1]["table"]):
        names = [c[0] for c in e["columns"]]
        fk_col = next((c for c in names if c in keysets and keysets[c]), None)
        e["_fk"] = fk_col
        if fk_col:
            where = f"`{fk_col}` IN ({_in_list(keysets[fk_col], config.FK_MAX_VALUES)})"
            if e["part_cond"]:
                where += " AND " + e["part_cond"]
            e["mode"] = "fk"
        else:
            where = e["part_cond"] or ""
            e["mode"] = "random"
        tasks.append((e, where, config.PER_TABLE_LIMIT if fk_col else config.DIM_RANDOM_LIMIT))

    for e, upd, ks in _run_pass(tasks, config.WORKERS):
        e["fk_col"] = e.pop("_fk", None)
        if upd.get("mode") == "error":
            e["mode"] = "error"
        e.update({k: v for k, v in upd.items() if k != "mode"})
        _merge_keysets(keysets, ks)
        _log(e)

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "window": list(config.WINDOW),
        "n_did": len(dids),
        "per_table_limit": config.PER_TABLE_LIMIT,
        "dim_random_limit": config.DIM_RANDOM_LIMIT,
        "workers": config.WORKERS,
        "anchor_table": ".".join(config.ANCHOR_TABLE),
        "dids": dids,
        "tables": {".".join(k): {kk: vv for kk, vv in v.items() if kk != "columns"}
                   for k, v in sorted(plan.items())},
    }
    config.OUT_DIR.mkdir(parents=True, exist_ok=True)
    config.MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                               encoding="utf-8")
    return manifest

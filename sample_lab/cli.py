"""sample_lab 命令行：plan / extract / load / all / run。

    python -m sample_lab all                 # 抽取 + 建库
    python -m sample_lab run "SELECT ..."    # 在本地样本库上跑一条 SQL
    python -m sample_lab run --file q.sql    # 跑文件里的 SQL
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Windows 控制台默认 GBK，强制 utf-8，避免中文值打印乱码
try:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)
except Exception:
    pass

from . import config
from . import extract as extract_mod
from . import load as load_mod
from . import synth as synth_mod
from .source import Source


def _summarize(manifest: dict, title: str):
    tables = manifest["tables"]
    from collections import Counter
    c = Counter(v.get("mode", "?") for v in tables.values())
    print(f"=== {title} ===")
    print(f"窗口 {manifest['window'][0]}~{manifest['window'][1]} | "
          f"did={manifest['n_did']} | 表={len(tables)}")
    print("模式分布:", dict(c))
    missing = [k for k, v in tables.items() if v.get("mode") == "missing"]
    errs = [k for k, v in tables.items() if v.get("mode") == "error"]
    if missing:
        print(f"源端不存在 ({len(missing)}):", missing[:20])
    if errs:
        print(f"抽取报错 ({len(errs)}):")
        for k in errs[:20]:
            print("   ", k, "-", tables[k].get("error", "")[:120])


def cmd_plan(_args):
    src = Source()
    try:
        plan = extract_mod.build_plan(src)
    finally:
        src.close()
    from collections import Counter
    c = Counter(v["mode"] for v in plan.values())
    print("=== 抽样计划 ===")
    print("表数:", len(plan), "| 分类:", dict(c))
    missing = [".".join(k) for k, v in plan.items() if v["mode"] == "missing"]
    if missing:
        print("源端缺失:", missing)


def cmd_extract(_args):
    src = Source()
    try:
        manifest = extract_mod.extract(src)
    finally:
        src.close()
    _summarize(manifest, "抽取完成")
    print("manifest ->", config.MANIFEST.relative_to(config.ROOT))


def cmd_load(_args):
    manifest = json.loads(config.MANIFEST.read_text(encoding="utf-8"))
    res = load_mod.load(manifest)
    ok = {k: v for k, v in res.items() if isinstance(v, int)}
    bad = {k: v for k, v in res.items() if not isinstance(v, int) and v != "skip"}
    print("=== 建库完成 ===")
    print(f"库文件: {config.DB_FILE.relative_to(config.ROOT)}")
    print(f"入库表数: {len(ok)} | 总行数: {sum(ok.values())} | 跳过: {sum(1 for v in res.values() if v=='skip')}")
    if bad:
        print(f"失败 ({len(bad)}):")
        for k, v in list(bad.items())[:20]:
            print("   ", k, "-", v)


def cmd_fill(args):
    """给 0 行表生成测试数据（结构照抄源端），写回 manifest。"""
    manifest = json.loads(config.MANIFEST.read_text(encoding="utf-8"))
    report = synth_mod.fill(manifest, args.rows)
    config.MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                               encoding="utf-8")
    print("=== 测试数据填充完成 ===")
    print(f"填充表数: {len(report)} | 每表: {args.rows or config.SYNTH_ROWS} 行 "
          f"| 合计: {sum(report.values())} 行")
    for k in sorted(report):
        print("   ", k)


def cmd_topup(args):
    """给"空结果题"涉及的表追加测试数据（did 取自现有样本集），写回 manifest。"""
    manifest = json.loads(config.MANIFEST.read_text(encoding="utf-8"))
    if args.tables:
        tables = {t.strip() for t in args.tables.split(",") if t.strip()}
    else:
        con = load_mod.open_for_run()
        qs = _parse_questions(config.QUESTIONS_MD)
        tables = set()
        for qn in sorted(qs):
            try:
                cur, _ = load_mod.run_sql(con, qs[qn])
                if not cur.fetchall():
                    tables |= set(re.findall(r"(?:aw_hive\.)?final_szlm\.(\w+)", qs[qn]))
            except Exception:  # noqa: BLE001
                pass
        con.close()
    report = synth_mod.topup(manifest, tables, args.rows)
    config.MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                               encoding="utf-8")
    print("=== 追加测试数据完成 ===")
    print(f"追加表数: {len(report)} | 每表: {args.rows or config.SYNTH_ROWS} 行 "
          f"| 合计: {sum(report.values())} 行")
    for k in sorted(report):
        print("   ", k)
    print("接着 python -m sample_lab load 重建库")


def cmd_all(_args):
    cmd_extract(_args)
    cmd_fill(_args)
    cmd_load(_args)


def cmd_run(args):
    con = load_mod.open_for_run()
    sql = args.sql
    if args.file:
        sql = Path(args.file).read_text(encoding="utf-8")
    if not sql:
        print("需要 SQL：python -m sample_lab run \"SELECT ...\"")
        return 1
    try:
        cur, _used = load_mod.run_sql(con, sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchmany(args.limit)
        print(" | ".join(cols))
        for r in rows:
            print(" | ".join("NULL" if v is None else str(v) for v in r))
        print(f"({len(rows)} 行{'，已截断' if len(rows) == args.limit else ''})")
        return 0
    except Exception as ex:  # noqa: BLE001
        print(f"ERR {type(ex).__name__}: {ex}")
        return 1


_ANCHOR = re.compile(r"\*\*Q(\d+)[^*]*\*\*")
_SQLBLOCK = re.compile(r"```sql\s*(.*?)```", re.S)


def _parse_questions(md_path: Path):
    """从清单解析 {Qn: sql}。"""
    text = md_path.read_text(encoding="utf-8")
    hits = list(_ANCHOR.finditer(text))
    out = {}
    for i, m in enumerate(hits):
        qn = int(m.group(1))
        end = hits[i + 1].start() if i + 1 < len(hits) else len(text)
        blk = _SQLBLOCK.search(text, m.end(), end)
        if blk:
            out[qn] = blk.group(1).strip()
    return out


def cmd_check(args):
    """把清单里的 SQL 全部在本地样本库上跑一遍，统计成败。"""
    md = Path(args.md) if args.md else config.QUESTIONS_MD
    qs = _parse_questions(md)
    con = load_mod.open_for_run()
    ok, fail, empty = [], [], []
    first_err = {}
    for qn in sorted(qs):
        try:
            cur, _used = load_mod.run_sql(con, qs[qn])
            rows = cur.fetchall()
            (empty if not rows else ok).append(qn)
        except Exception as ex:  # noqa: BLE001
            fail.append(qn)
            first_err.setdefault(f"{type(ex).__name__}: {str(ex)[:90]}", []).append(qn)
    known = [q for q in fail if q in config.CHECK_KNOWN_FAIL]
    real = [q for q in fail if q not in config.CHECK_KNOWN_FAIL]
    print(f"=== 清单 SQL 本地执行：{len(qs)} 题 ===")
    print(f"成功(有结果) {len(ok)} | 成功(空结果) {len(empty)} | 失败 {len(real)}"
          + (f" | 已知差异 {len(known)}" if known else ""))
    if known:
        print(f"已知差异(引擎严格性,不计失败): {known}")
    if real:
        print("失败题号:", real[:40])
        print("失败原因 Top:")
        for k, v in sorted(first_err.items(), key=lambda kv: -len(kv[1]))[:12]:
            vv = [q for q in v if q not in config.CHECK_KNOWN_FAIL]
            if vv:
                print(f"  x{len(vv):<3} {k}  题:{vv[:8]}")
    return 0 if not real else 1


def main(argv=None):
    p = argparse.ArgumentParser(prog="sample_lab")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("plan", help="只分类目标表，不拉数")
    sub.add_parser("extract", help="抽样并落 CSV")
    f = sub.add_parser("fill", help="给 0 行表生成测试数据（结构照抄源端）")
    f.add_argument("--rows", type=int, default=None, help="每表行数（默认 config.SYNTH_ROWS）")
    sub.add_parser("load", help="从 CSV 建 DuckDB")
    t = sub.add_parser("topup", help="给空结果题涉及的表追加测试数据")
    t.add_argument("--rows", type=int, default=None, help="每表行数（默认 config.SYNTH_ROWS）")
    t.add_argument("--tables", default=None, help="逗号分隔的表名（默认自动取空结果题涉及的表）")
    sub.add_parser("all", help="extract + fill + load")

    r = sub.add_parser("run", help="在本地样本库上跑 SQL")
    r.add_argument("sql", nargs="?", default=None)
    r.add_argument("--file", default=None)
    r.add_argument("--limit", type=int, default=50)

    c = sub.add_parser("check", help="把清单里的 SQL 全跑一遍，统计成败")
    c.add_argument("--md", default=None, help="清单 md 路径（默认 200道问题SQL清单-修订.md）")

    args = p.parse_args(argv)
    return {
        "plan": cmd_plan, "extract": cmd_extract, "load": cmd_load,
        "fill": cmd_fill, "topup": cmd_topup, "all": cmd_all,
        "run": cmd_run, "check": cmd_check,
    }[args.cmd](args) or 0


if __name__ == "__main__":
    raise SystemExit(main())

# sql_compiler/cli.py
# ---------------------------------------------------------------------------
# 命令行入口,整个编译器最外面的一层「壳」:
# 解析命令行参数 -> 加载语义层 -> 调用 compile_sql -> 打印 JSON -> 返回退出码。
# 业务逻辑一行都没有,真正的编译流程全在 compiler.py。
#
# 用法示例(pip 安装后可用 sql-compile,源码下可用 python -m sql_compiler):
#   python -m sql_compiler "SELECT amt FROM orders"                  # 不传 --emit,默认 catalog
#   python -m sql_compiler "SELECT amt FROM orders" --emit schema     # 显式指定其它形态
#   sql-compile "SELECT net_revenue FROM orders" --semantic-root semantic_schema
#
# 输出永远是 stdout 上的「单个 JSON 对象」,成功失败都一样,方便程序解析:
#   成功 -> {"ok": true,  "physical_sql": "...", "warnings": [...], "expansions": [...]}
#   失败 -> {"ok": false, "phase": "validation", "error": "column_not_found",
#            "message": "...", "hints": {...}}
# 约定:stdout 只放 JSON,不掺日志;退出码 0 表示成功、1 表示失败。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse   # 标准库命令行解析:负责 --help、参数校验、choices 限制
import json       # 把结果 dict 序列化成 stdout 上的 JSON
import sys        # 下面 __main__ 分支里 sys.exit() 用
from pathlib import Path   # 把字符串路径包成 Path,交给 load_layer 读目录

from .compiler import compile_sql   # 核心 API:模型 SQL -> 物理 SQL / 错误 dict
from .layer import load_layer       # 读取 semantic_schema/ 下的 YAML 定义
from .models import Options         # 把命令行开关打包成编译选项


def main(argv=None) -> int:
    """命令行入口:解析参数 -> 加载语义层 -> 编译 -> 打印 JSON。

    参数
    ----
    argv : list[str] | None
        命令行参数列表。传 None 时由 argparse 自己读 sys.argv[1:];
        测试里可以直接传列表调用本函数,省得起子进程。

    返回
    ----
    int
        0 表示编译成功(out['ok'] 为 True),1 表示失败。
        由 __main__.py 和 pyproject.toml 里的 console_script 交给 sys.exit,
        最终变成进程退出码。

    设计要点
    --------
    语义层加载失败和 SQL 编译失败走的是同一条输出路径:两者都是结构化错误
    dict(加载失败的 phase 固定为 'layer'),调用方读同一个字段就能定位问题,
    不必为「哪一步失败」写两套解析逻辑。
    """
    # prog 只影响 --help 里显示的程序名,不影响功能。
    p = argparse.ArgumentParser(prog='sql_compiler')

    # 位置参数:Agent 写的那条「模型 SQL」。用引号包住整条 SQL 传进来,
    # 里面的空格才不会被 shell 拆成多个参数。
    p.add_argument('sql')

    # 语义层 YAML 所在目录。默认指向仓库根的 semantic_schema/;
    # 测试会把它换成一个小型合成语义层(只有几张表),跑得快也好构造缺陷。
    p.add_argument('--semantic-root', default='semantic_schema')

    # 物理表名要带几段名字(默认 catalog,即不带 --emit 时输出三段全名):
    #   bare    -> t_order_info_2024
    #   schema  -> demo_schema.t_order_info_2024
    #   catalog -> demo_catalog.demo_schema.t_order_info_2024
    # choices 让拼错的值直接由 argparse 拦下,不用等到编译期。
    p.add_argument('--emit', choices=['bare', 'schema', 'catalog'], default='catalog')

    # SQL 方言:既决定「怎么解析输入 SQL」,也决定「怎么渲染输出 SQL」,
    # 两边必须一致,否则可能解析成 Hive、却渲染成另一种方言的语法。
    p.add_argument('--dialect', default='hive')
    a = p.parse_args(argv)

    # 先加载语义层。dialect 传进去是因为 YAML 里的计算列表达式 / view statement /
    # relationship condition 都是 SQL 片段,需要用同一方言预先解析成 AST。
    loaded = load_layer(Path(a.semantic_root), dialect=a.dialect)

    # 有 errors 时 LoadResult.layer 一定是 None(见 models.py 的约定),
    # 所以这里必须短路:只输出第一条加载错误,绝不拿半残的语义层继续编译。
    # errors 已经在 load_layer 里按文件排序生成,取 [0] 保证结果确定。
    # 否则把命令行开关打包成 Options 再调用主编排函数 compile_sql。
    out = loaded.errors[0] if loaded.errors else compile_sql(
        a.sql, loaded.layer, Options(dialect=a.dialect, emit=a.emit))

    # ensure_ascii=False 让中文 message / hints 原样输出而不是变成 \uXXXX,
    # 便于人直接读;indent=2 是为了让人和 Agent 都容易扫一眼。
    print(json.dumps(out, ensure_ascii=False, indent=2))

    # 无论成功还是失败,out 里都有 'ok' 字段(成功结果由 compiler.py 构造,
    # 失败结果由 CompileError.to_dict() 构造),所以这里可以无条件读取。
    return 0 if out['ok'] else 1


# 直接执行本文件时也调用 main()。注意包内模块用的是相对导入,
# 所以实际推荐 `python -m sql_compiler` 或安装后的 `sql-compile` 命令
# (直接 `python sql_compiler/cli.py` 会因为找不到父包而导入失败)。
if __name__ == '__main__':
    sys.exit(main())

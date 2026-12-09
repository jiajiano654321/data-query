# sql_compiler/__main__.py
# ---------------------------------------------------------------------------
# 让包可以像脚本一样运行: python -m sql_compiler "SELECT amt FROM orders"
# Python 执行 `python -m <包名>` 时,会到包里找 __main__.py 并执行,
# 所以这个文件只做一件事:调用 cli.main(),并把返回值交给操作系统当退出码。
#
# 为什么退出码重要:CLI 约定「成功 0 / 失败 1」,
# Shell 脚本、CI、Agent 框架可以直接用 $? 判断结果,不必去解析 stdout 的 JSON。
#
# 注意这里必须用 sys.exit(...) 而不是直接 main():
# 只有 sys.exit(int) 才会设置进程退出码,直接调用的话失败时也会返回 0。
# 命令行参数由 cli.py 里的 argparse 从 sys.argv 自行读取,这里不需要传参。
# ---------------------------------------------------------------------------
import sys

from .cli import main

# main() 返回 int(0 或 1),sys.exit(int) 会原样作为进程退出码
sys.exit(main())

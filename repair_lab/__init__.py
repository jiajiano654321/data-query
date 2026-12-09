# repair_lab/__init__.py
# ---------------------------------------------------------------------------
# 迭代 2 的离线闭环实验装置:生成 SQL -> compile_sql -> 失败时把结构化错误
# 喂回 LLM -> 再编译。sql_compiler/ 与 semantic_schema/ 保持只读。
#
# 子模块按依赖顺序阅读:
#   cases.py    评测 case 的加载与语义上下文渲染
#   feedback.py A/B/C 三套反馈内容的构造
#   llm.py      LLM 调用与 JSONL 磁带(record / replay)
#   loop.py     单 case 的 generate -> compile -> repair 闭环
#   trace.py    trace / manifest / summary 落盘
#   cli.py      命令行入口
#
# 这里故意只写注释、不 import 任何子模块:
#   1) 光是 import repair_lab 不该产生读文件、读环境变量之类的副作用;
#   2) 子模块之间有依赖顺序(cases -> feedback -> llm -> loop -> trace -> cli),
#      在 __init__ 里统一导入容易踩循环导入,也把「用到哪个才导入哪个」
#      这件事弄复杂了。
#   调用方一律写 from repair_lab.xxx import yyy;命令行入口是
#   python -m repair_lab.cli,由 Python 自己按模块路径加载,不需要这里代劳。
# ---------------------------------------------------------------------------

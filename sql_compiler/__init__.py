# sql_compiler/__init__.py
# ---------------------------------------------------------------------------
# 包的「门面」:只负责把对外承诺的 4 个名字重新导出,本身没有任何逻辑。
# 外部调用方(CLI、测试、其它 Agent 框架)只需要写:
#     from sql_compiler import load_layer, compile_sql, Options, CompileError
# 不必关心内部到底拆成了几个模块。
#
# 【这个包是干什么的】
# 把「Agent 用语义层名字写的 SQL」翻译成「数据库能直接执行的物理 SQL」,例如:
#     SELECT net_revenue FROM orders o JOIN customers c
#       -> SELECT (o.gross_revenue - o.tax) FROM t_order_info_2024 o
#          JOIN dim_customer c ON o.customer_id = c.id
# 也就是替 Agent 完成三件事:把模型名换成真实表名、把计算列换成表达式、
# 把「不带 ON 的 JOIN」按 relationships.yml 补上连接条件。
# 全程离线:不连数据库、不执行 SQL、不用 EXPLAIN、不用正则替换文本,
# 所有中间产物都是 sqlglot 语法树(AST)或 dataclass。
#
# 【推荐阅读顺序:由外到内】
#   1. cli.py        命令行入口:参数 -> 加载语义层 -> 编译 -> 打印 JSON
#   2. compiler.py   主编排:解析 -> 校验 -> 展开 -> 渲染 -> 重新解析 -> 再校验
#   3. layer.py      把 semantic_schema/ 下的 YAML 读成内存对象(SemanticLayer)
#   4. models.py     上面那些对象的定义(纯数据,无处理逻辑)
#   5. parse.py      第一道门:SQL 字符串 -> AST + 语句形态检查
#   6. validate.py   参数化校验器:同一个 analyze() 跑两遍,只换 catalog 与 policy
#   7. expand.py     AST 改写:视图 / 计算列 / 关系 JOIN / 表名映射
#   8. emit.py       AST -> SQL 字符串
#   9. errors.py     统一的结构化错误与「did you mean」建议
#
# 【几个贯穿全局的约定】
#   - 失败永远返回 dict 而不是抛异常:
#         {"ok": false, "phase": "validation", "error": "...", "hints": {...}}
#     phase 指明是哪一步出的问题,方便 Agent 按提示自我修正。
#   - 语义层对象一律是 frozen dataclass,加载完就只读;编译过程只改写 AST。
#   - bindings / sources 等字典用 id(AST 节点) 当键(sqlglot 节点不可哈希),
#     所以这类字典只在「同一棵树」的处理期间有效;树一旦 copy 就要重新 analyze。
#   - 各模块顶部的 from __future__ import annotations 让类型注解延迟求值,
#     因此可以直接写 str | None、以及尚未定义的类名,导入时不会报错。
# ---------------------------------------------------------------------------
from .compiler import compile_sql      # 主 API:模型 SQL -> 物理 SQL(或结构化错误 dict)
from .errors import CompileError       # 内部统一的错误对象(调用方一般只读它的 to_dict())
from .layer import load_layer          # 从 YAML 目录加载语义层,返回 LoadResult
from .models import Options            # 编译选项:dialect / emit / max_expansion_depth

# __all__ 有两个作用:
#   1) `from sql_compiler import *` 只导入这 4 个名字;
#   2) 明确「公开 API 的边界」:parse / validate / expand 等属于内部实现,
#      以后重构它们不算破坏兼容性。
__all__ = ['CompileError', 'Options', 'compile_sql', 'load_layer']

# sql_compiler/emit.py
# ---------------------------------------------------------------------------
# 全项目唯一的「AST -> SQL 字符串」出口。
# 它只做序列化,不连接数据库、不执行 SQL,也不做任何语义判断。
# 之所以单独一个文件,是为了让「渲染」这件事只有一个地方可查。
#
# 容易混淆的一点:文件名里的 emit 指「输出 SQL 字符串」;
# 而 Options.emit('bare' / 'schema' / 'catalog',默认 catalog) 指「表名带几段」,
# 后者在 models.py 的 PhysicalTable.render() 与 expand.py 里已经生效,
# 到这里时 AST 里的表名早就定好了,本函数不再关心它。
# ---------------------------------------------------------------------------
from .models import Options


def emit_sql(ast, options: Options) -> str:
    """把改写完成的语法树序列化成一条目标方言的 SQL 字符串。

    参数
    ----
    ast : sqlglot 表达式节点
        expand() 改写后的整棵语法树,里面的表名、计算列、JOIN 条件
        此时都已经是物理形态。
    options : Options
        只用得到 options.dialect。

    返回
    ----
    str
        可直接交给 Hive / Spark 执行的 SQL 文本。

    为什么 dialect 必须和解析时一致
    ------------------------------
    sqlglot 的 .sql(dialect=...) 会按方言重写引号、标识符、函数写法等;
    若与 parse_sql() 的 read= 不一致,同一棵树可能被渲染成另一种方言,
    后面「重新解析生成出来的字符串」的二次校验就会失去意义。
    """
    return ast.sql(dialect=options.dialect)

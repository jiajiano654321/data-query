# sql_compiler/parse.py
# ---------------------------------------------------------------------------
# 第一道门:把 SQL 字符串拆成一棵 sqlglot 语法树。
# 这里只回答「这条语句的结构我们认不认」,完全不查语义层、不查列名、不碰数据库。
# compiler 会调用它两次:第一次解析 Agent 写的模型 SQL,第二次解析展开后的物理 SQL;
# 靠 phase 参数区分错误归属,所以同一个函数能复用。
#
# 本迭代支持的语句形态很有限(单条 SELECT),多余的构造一律显式拒绝,
# 而不是「半懂不懂地放过」—— 悄悄丢掉半句 SQL 比报错危险得多。
# ---------------------------------------------------------------------------
from __future__ import annotations

import sqlglot                         # SQL 解析 / AST / 渲染库
from sqlglot import exp                # exp.Select、exp.Join 等节点类型
from sqlglot.errors import SqlglotError  # 所有 sqlglot 解析异常的基类

from .errors import CompileError
from .models import Options

# 给错误信息用的「支持清单」:不是给机器判定的配置,而是一句人能看懂的说明,
# 会原样出现在 unsupported_syntax 的 hints.supported 里,告诉 Agent 该往哪改。
SUPPORTED = ['单条 SELECT(可含 CTE / 派生表 / JOIN / 聚合 / WHERE / GROUP BY / HAVING / ORDER BY / LIMIT)']
# 不支持的语句节点黑名单。用 getattr + hasattr 动态取,是因为不同 sqlglot 版本
# 的类名可能少一两个;缺的跳过即可,不能让整个模块在导入时就崩掉。
# 例:SetOperation 覆盖 UNION / EXCEPT / INTERSECT,Command 覆盖各类杂项命令。
_UNSUPPORTED = tuple(getattr(exp, n) for n in
                     ('SetOperation', 'Insert', 'Update', 'Delete', 'Create', 'Drop', 'Command')
                     if hasattr(exp, n))


def parse_sql(sql: str, options: Options, phase: str = 'parse'):
    """解析一条 SQL,并做语句形态检查。

    参数
    ----
    sql : str
        要解析的 SQL 文本。可以是 Agent 写的模型 SQL,也可以是 emit 出来的物理 SQL。
    options : Options
        只用 options.dialect 作为 sqlglot 的 read= 方言。
    phase : str
        出错时写进错误 dict 的阶段标记。第一次编译传 'parse',
        重新解析物理 SQL 时传 'post_validation'。

    返回
    ----
    (ast, None) 或 (None, error_dict)
        固定二元组,调用方统一写 `ast, err = ...; if err: return err`。
        错误码只有两种:'parse_error'(语法错误)与 'unsupported_syntax'(形态不支持)。

    检查顺序(先便宜后昂贵)
    ----------------------
    1. 能否解析成语句列表;2. 是否恰好一条;3. 根节点是否 SELECT;
    4. 整棵树里有无黑名单节点;5. JOIN 的 kind 是否为 CROSS。
    """
    # 返回 (ast, None) 或 (None, 错误字典),让调用方可以统一写 if err: return err。
    try:
        # 用 parse(复数)而不是 parse_one:只有拿到列表才能发现「多语句」。
        statements = sqlglot.parse(sql, read=options.dialect)
    except SqlglotError as e:
        # 必须抓基类:未闭合引号抛的是 TokenError,它和 ParseError 是兄弟。
        # 只抓 ParseError 会让异常逃出编译流程,破坏「永远返回结构化错误」的约定。
        return None, CompileError(phase, 'parse_error', 'SQL 解析失败', {'message': str(e)}).to_dict()
    # 多语句(例如 "SELECT 1; SELECT 2")直接拒绝:否则后半句会被悄悄丢掉。
    if len(statements) != 1:
        return None, CompileError(phase, 'unsupported_syntax', '只支持单条语句',
                                  {'statement_types': [type(s).__name__ for s in statements],
                                   'supported': SUPPORTED}).to_dict()
    root = statements[0]
    # 根节点必须是 SELECT。本迭代只做查询编译,DML / DDL 一律挡在门外。
    if not isinstance(root, exp.Select):
        return None, CompileError(phase, 'unsupported_syntax', '只支持 SELECT 语句',
                                  {'statement_types': [type(root).__name__], 'supported': SUPPORTED}).to_dict()
    # 外层是 SELECT 不代表里面干净:子查询里也可能藏着 UNION / INSERT 之类,
    # 所以遍历整棵树逐个节点检查。
    # walk() 会连根节点一起遍历,find_all() 只挑某一种类型;这里需要「全部节点」。
    for node in root.walk():
        if isinstance(node, _UNSUPPORTED):
            return None, CompileError(phase, 'unsupported_syntax', '包含本迭代不支持的语句构造',
                                      {'statement_types': [type(node).__name__], 'supported': SUPPORTED}).to_dict()
    # CROSS JOIN 不是独立节点,而是 Join 的 kind 参数,只能单独扫一遍。
    # kind 可能是 None(普通 JOIN),所以 or '' 之后再 upper,避免 None.upper() 报错。
    for join in root.find_all(exp.Join):
        if str(join.args.get('kind') or '').upper() == 'CROSS':
            return None, CompileError(phase, 'unsupported_syntax', 'CROSS JOIN 不在本迭代范围',
                                      {'statement_types': ['CROSS JOIN'], 'supported': SUPPORTED}).to_dict()
    return root, None

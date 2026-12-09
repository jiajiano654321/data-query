# sql_compiler/validate.py
# ---------------------------------------------------------------------------
# 参数化校验器:整个项目只写「一套」列归属判定逻辑,跑两遍解决两个问题。
#
#   ┌───────────────┬──────────────────────────┬──────────┬─────────────────────┐
#   │ 调用           │ catalog(名字 -> 列集合)  │ policy   │ 关心什么            │
#   ├───────────────┼──────────────────────────┼──────────┼─────────────────────┤
#   │ validation    │ semantic_columns():      │ lenient  │ Agent 写的模型 SQL  │
#   │ (第一次)      │ model/view 名 -> 可见列   │          │ 有没有引用不存在的  │
#   │               │ (含计算列)               │          │ 表/列、歧义列       │
#   ├───────────────┼──────────────────────────┼──────────┼─────────────────────┤
#   │ post_validation│ physical_columns(emit): │ strict   │ 展开后的物理 SQL    │
#   │ (第二次)      │ 真实表名 -> 物理列        │          │ 有没有残留视图名 /  │
#   │               │ (不含计算列)             │          │ 计算列名 / 空 ON    │
#   └───────────────┴──────────────────────────┴──────────┴─────────────────────┘
#
# 核心函数 analyze() 做两件事:
#   A. 按作用域(scope)建立「数据来源清单」sources:每个 FROM / JOIN 是什么、
#      它有哪些列、SQL 里该用哪个别名引用它;
#   B. 给每个 exp.Column 找到它属于哪个来源,成功记进 bindings,失败生成错误。
# bindings 随后被 expand() 用来判断「这一列是不是计算列」;
# sources 被 expand() 用来判断「一个无 ON 的 JOIN 左右各是谁」。
#
# 【为什么字典用 id(节点) 当键】
# sqlglot 的 AST 节点不可哈希,不能当 dict 的键;而校验和展开必须在同一棵树、
# 同一批处理里完成,所以用 id() 这个进程内唯一标识临时关联。
# 代价:bindings / sources 只在「这棵树被改写之前」有效 —— 这正是
# expand() 展开视图之后要重新 analyze 一次的原因。
# ---------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlglot import exp

from .errors import CompileError, candidate_hints
from .models import Options, SemanticLayer
from .parse import SUPPORTED


@dataclass(frozen=True)
class Source:
    """一个 SELECT 作用域里的「数据来源」(一个 FROM 项或一个 JOIN 项)。

    字段
    ----
    alias : str                      SQL 里可以用来限定列的名字(显式别名或表名)
    key : str                        归一化后的名字;表用 table_key(),派生表用别名
    model : str | None               语义模型名;CTE / 派生表 / 未知表为 None
    columns : frozenset[str] | None  该来源可见的列;None 表示「列清单未知」,
                                     此时不轻易报列不存在(避免误伤)
    container : Any                  承载它的 exp.From / exp.Join 节点。
                                     expand._plan_relationships() 靠它判断
                                     JOIN 在语句里的先后位置
    explicit_alias : str | None      用户显式写的别名;没写为 None。
                                     补 ON 条件时,有别名就只能用别名引用列
    """

    alias: str
    key: str
    model: str | None
    columns: frozenset[str] | None
    container: Any
    explicit_alias: str | None


@dataclass(frozen=True)
class Binding:
    """「某个 Column 节点绑定到哪个来源」的结论。

    expand._expand_calculated() 只用 model 字段:非空且该名字是计算列时,
    才把这个列替换成表达式。alias / key 保留下来供后续扩展与错误信息使用。
    """

    alias: str
    key: str
    model: str | None


@dataclass
class Analysis:
    """analyze() 的产出(不是 frozen:分析过程中会不断往里填)。

    字段
    ----
    bindings : dict[int, Binding]        键是 id(Column 节点)
    sources : dict[int, list[Source]]    键是 id(Select 节点),即每个作用域的来源清单
    errors : list[CompileError]          按优先级排好的错误列表,调用方只取第 0 个
    """

    bindings: dict[int, Binding] = field(default_factory=dict)
    sources: dict[int, list[Source]] = field(default_factory=dict)
    errors: list[CompileError] = field(default_factory=list)


def table_key(t: exp.Table) -> str:
    """把 AST 里的表名三段(catalog / db / name)拼成 catalog 字典的键。

    例:物理 SQL 里的 `demo_schema.t_order_info_2024` 被解析成 db + name,
    拼回来仍是 'demo_schema.t_order_info_2024',正好等于
    PhysicalTable.render('schema') 生成的键 —— 第二次校验就是这样对上号的。
    """
    return '.'.join(p for p in (t.catalog, t.db, t.name) if p)


def cte_names(ast) -> set[str]:
    """列出整棵树里出现过的所有 CTE 名字(辅助函数,目前模块内没有调用者)。

    与 visible_ctes 的区别:这个不区分作用域,是「全树」集合,
    适合排查作用域问题时快速看一眼,不能拿来判定某个表是否指向 CTE。
    """
    return {n.alias_or_name for n in ast.walk() if isinstance(n, exp.CTE)}


def visible_ctes(node) -> set[str]:
    """返回 node 所在位置「可见」的 CTE 名字集合。

    做法:从 node 所在的 Select 开始,沿祖先链一层层往上走,
    把每层 Select 的 WITH 里声明的 CTE 名字都收进来。
    (find_ancestor 不含节点自身,所以循环会自然跳到外层 Select。)

    这是有意简化的作用域模型:只看「有没有哪层 WITH 声明过」,
    不检查 CTE 声明的先后顺序。因此一个 CTE 的定义体内部也会看到自己的名字,
    expand.py 才需要额外的 in_own_definition 判断把「引用同名真实表」区分出来。
    """
    names = set()
    sel = node if isinstance(node, exp.Select) else node.find_ancestor(exp.Select)
    while sel is not None:
        w = sel.args.get('with_')
        if w is not None:
            names.update(c.alias_or_name for c in w.expressions)
        sel = sel.find_ancestor(exp.Select)
    return names


def _depth(node) -> int:
    """数一数 node 有多少层 Select 祖先 —— 用来判断嵌套深浅。

    内层(CTE / 派生表)的 Select 深度更大,analyze 会先处理它们,
    这样外层引用 CTE 时,它的输出列清单已经算好了。
    """
    d, parent = 0, node.parent
    while parent is not None:
        if isinstance(parent, exp.Select):
            d += 1
        parent = parent.parent
    return d


def _outputs(select: exp.Select, scope_map: dict[int, list[Source]]):
    """算出一个 SELECT 对外暴露的列名集合(给 CTE / 派生表当列索引用)。

    返回 frozenset[str] 或 None:
      - 投影里有 `*`:输出 = 所有来源列的并集;只要有一个来源列清单未知,
        就返回 None(表示「无法判定」,而不是瞎猜一个空集合);
      - 否则取每个投影项的别名/列名,丢掉 '*'。
    """
    if any(isinstance(p, exp.Star) for p in select.expressions):
        cols: set[str] = set()
        for s in scope_map.get(id(select), []):
            if s.columns is None:
                return None
            cols |= set(s.columns)
        return frozenset(cols)
    names = {p.alias_or_name for p in select.expressions
             if p.alias_or_name and p.alias_or_name != '*'}
    return frozenset(names)


def implicit_join(join: exp.Join) -> bool:
    """判断一个 JOIN 是否「等于没写连接条件」。

    两种情况算空条件:完全没有 ON(on is None),或者写了 `ON TRUE`
    (sqlglot 把它表示成 exp.Boolean(this=True))。
    只有这类 JOIN 才需要 expand() 按 relationships.yml 补 ON;
    显式 ON 和 USING(...) 都要原样保留(USING 由调用方单独判断)。
    """
    on = join.args.get('on')
    return on is None or (isinstance(on, exp.Boolean) and on.this is True)


def _column_error(col, sources, catalog, layer, phase, policy) -> CompileError:
    """构造「列不存在」的错误,并尽量给出有用的修正线索。

    hints 内容:
      missing / available / suggestion  来自 errors.candidate_hints(),
        候选优先取「当前作用域可见的列」,一个都没有时退化为 catalog 的键(表名);
      found_in  列出其它模型里的同名列,回答「是不是写到别的表去了」。
    错误码按 policy 分流:lenient -> column_not_found;
    strict -> physical_column_not_found(物理 SQL 里的列必须真实存在)。
    """
    in_scope: set[str] = set()
    for s in sources:
        if s.columns:
            in_scope |= set(s.columns)
    hints = candidate_hints(col.name, in_scope or catalog.keys())
    hints['found_in'] = sorted(
        f'{m}.{col.name}' for m, mm in layer.models.items()
        if col.name in mm.columns and m not in {s.model for s in sources})
    code = 'column_not_found' if policy == 'lenient' else 'physical_column_not_found'
    return CompileError(phase, code, f'列 {col.name} 不存在', hints)


def _strict_calc_residual(col, sources, catalog, layer, phase):
    """strict 专用:判断一个列引用是不是「计算列没展开干净」的残留。

    计算列名只可能是派生表/CTE 的合法输出别名;绑定到物理表才是残留。
    返回 CompileError 或 None。判断是保守的 —— 拿不准就返回 None,
    宁可放过也不误报,因为合法 SQL 里确实可能出现同名的输出别名。

    放行的三种情况
    --------------
    1. 名字根本不在 layer.calculated_names() 里:普通列,与本检查无关;
    2. 不带表限定名、出现在 ORDER BY / HAVING 里、且正是同一 SELECT 的投影别名:
       例如 `SELECT SUM(x) AS net_revenue ... ORDER BY net_revenue`,这是合法别名引用;
    3. 命中派生表 / CTE(key 不在 catalog 中)或来源列清单未知:
       派生表可以合法地输出一个和计算列同名的别名,不该被当成残留。

    只有「绑定到已登记的物理表、而该表的物理列里又没有这个名字」时才报错,
    hints 带 origin='calculated_column' 与 source,便于定位是哪张表漏了展开。
    """
    if col.name not in layer.calculated_names():
        return None
    if not col.table:
        sel = col.find_ancestor(exp.Select)
        clause = col.find_ancestor(exp.Order, exp.Having)
        aliases = {p.alias for p in sel.expressions if isinstance(p, exp.Alias)} if sel else set()
        if (sel is not None and clause is not None
                and clause.find_ancestor(exp.Select) is sel and col.name in aliases):
            # ORDER BY / HAVING 中不带限定的同名投影别名是合法引用,不是计算列残留
            return None
    if col.table:
        hits = [s for s in sources if s.alias == col.table or s.key == col.table]
    else:
        hits = [s for s in sources if s.columns is None or col.name in s.columns]
    # 派生表/CTE 明确暴露输出别名,或来源未知:不是计算列残留
    if any(s.key not in catalog or s.columns is None for s in hits):
        return None
    physical = [s for s in sources if s.key in catalog]
    if not physical or (hits and col.name in (hits[0].columns or frozenset())):
        return None
    source = hits[0].key if hits else physical[0].key
    return CompileError(phase, 'residual_semantic_reference',
        '展开后的物理 SQL 仍引用计算列',
        {'missing': col.name, 'origin': 'calculated_column', 'source': source})


def analyze(ast, catalog: dict[str, frozenset[str]], *, layer: SemanticLayer,
            options: Options, phase: str, policy: str) -> Analysis:
    """参数化校验主函数:建立作用域、绑定列归属、收集错误。

    参数
    ----
    ast : sqlglot 节点            要校验的整棵语法树
    catalog : dict[str, frozenset[str]]
        名字 -> 该名字下合法的列集合。第一次传 semantic_columns(),
        第二次传 physical_columns(emit);这是两遍校验唯一的实质差别之一。
    layer : SemanticLayer         用于查模型、视图、计算列名(只读)
    options : Options             主要用 dialect 生成错误信息里的 SQL 片段
    phase : str                   错误 dict 里的阶段标记
    policy : str                  'lenient'(第一次)或 'strict'(第二次)

    返回
    ----
    Analysis
        bindings / sources 供 expand() 使用;errors 按优先级排序,
        调用方只取第一个(fail-fast + 结果确定)。

    两趟循环
    --------
    趟一(按 Select 由深到浅):建立每个作用域的 Source 清单与 CTE 输出列;
    趟二(按 AST 文档顺序):给每个 Column 找归属,成功写 bindings,失败记错误。

    错误优先级:residual(残留语义构造) > table_errors(表未登记) >
    column_errors(列问题)。固定顺序保证同一 SQL 每次报的是同一个错。
    """
    result = Analysis()
    # 只取 Select 节点:每个 Select 就是一个独立作用域(CTE、派生表各自算一个)。
    selects = [n for n in ast.walk() if isinstance(n, exp.Select)]
    # 负号 = 深的排前面。内层 SELECT 的输出列必须先算出来,
    # 外层引用 CTE / 派生表时才能拿到正确的列集合。
    selects.sort(key=lambda s: -_depth(s))
    scope_map: dict[int, list[Source]] = {}
    # 先把所有 CTE 名字登记为「输出列未知」;趟一走到定义体时再填上真实值。
    cte_outputs: dict[str, frozenset[str] | None] = {
        n.alias_or_name: None for n in ast.walk() if isinstance(n, exp.CTE)}
    # 三类错误分开存,最后按优先级拼接。
    residual: list[CompileError] = []
    table_errors: list[CompileError] = []
    column_errors: list[CompileError] = []

    # ---- strict 专属的「残留检查」:在解析列之前先扫整体结构 -----------------
    if policy == 'strict':
        for j in ast.find_all(exp.Join):
            if implicit_join(j):
                # 展开之后还留着无 ON 的 JOIN,说明关系没补上,是展开的锅。
                residual.append(CompileError(phase, 'residual_semantic_reference',
                    '展开后的物理 SQL 仍存在无 ON 的 JOIN',
                    {'join': j.this.sql(dialect=options.dialect), 'origin': 'relationship'}))
        for t in ast.find_all(exp.Table):
            # 物理 SQL 里还写着视图名(且没有被同名 CTE 遮蔽)-> 视图没展开干净。
            if t.name in layer.views and t.name not in visible_ctes(t):
                residual.append(CompileError(phase, 'residual_semantic_reference',
                    '展开后的物理 SQL 仍引用视图名', {'missing': t.name, 'origin': 'view'}))

    # ---- 趟一:为每个 Select 建立来源清单 --------------------------------------
    for sel in selects:
        visible = visible_ctes(sel)
        containers = []
        f = sel.args.get('from_')
        if f is not None:
            containers.append(f)
        containers.extend(sel.args.get('joins') or [])
        sources = []
        for c in containers:
            src = c.this           # exp.From / exp.Join 里真正装着表或子查询的节点
            if isinstance(src, exp.Table):
                key = table_key(src)
                # 有别名就用别名;没别名用表名 —— 这就是 SQL 里合法的限定名。
                alias = src.alias_or_name or src.name
                alias_node = src.args.get('alias')
                # 只有显式写了 AS 别名的才算 explicit_alias;补 ON 时要靠它区分
                # 「能写 o.col」还是「必须写完整表名.col」。
                explicit = src.alias_or_name if alias_node is not None else None
                if key in visible and key in cte_outputs:
                    # 指向 CTE:列集合是 CTE 定义体的投影输出(尚未算出时为 None)。
                    cols, model = cte_outputs[key], None
                elif key in catalog:
                    # 已登记的表:列清单由本次的 catalog 决定(语义列 or 物理列)。
                    cols = catalog[key]
                    # lenient 时额外记下模型名,expand() 判断计算列要用;
                    # strict 不需要,统一留 None。
                    model = key if policy == 'lenient' and key in layer.models else None
                else:
                    # 未登记:列清单未知(None),同时记一条表错误。
                    # 这里不 continue,仍然建一个 Source,让后续列校验能继续给出信息。
                    cols, model = None, None
                    hints = candidate_hints(src.name, list(catalog))
                    code = 'table_not_found' if policy == 'lenient' else 'physical_table_not_found'
                    table_errors.append(CompileError(phase, code,
                        f'表/模型 {src.name} 未登记', hints))
                sources.append(Source(alias, key, model, cols, c, explicit))
            elif isinstance(src, exp.Subquery):
                # 派生表:靠 _outputs() 读它内部 SELECT 的输出列。
                # 因为按深度排序,内层 SELECT 的 scope_map 此时一定已经填好。
                alias = src.alias_or_name or 'subquery'
                cols = _outputs(src.this, scope_map)
                sources.append(Source(alias, alias, None, cols, c, alias))
        scope_map[id(sel)] = sources
        if policy == 'lenient':
            # 本迭代不支持同一 model 在同一作用域出现多个别名(self-join):
            # 关系补 ON 时无法判断该连哪个别名,直接明确拒绝比猜错好。
            seen: dict[str, str] = {}
            for s in sources:
                if s.model is None:
                    continue
                if s.model in seen and seen[s.model] != s.alias:
                    column_errors.append(CompileError(phase, 'unsupported_syntax',
                        '同一 model 在同一作用域出现多个别名(self-join)',
                        {'model': s.model, 'aliases': sorted({seen[s.model], s.alias}),
                         'supported': SUPPORTED}))
                    break
                seen[s.model] = s.alias
        # 找到「定义体正是当前 SELECT」的 CTE 节点,把它的输出列写进索引。
        # 这里为了简单每次都全树扫一遍找 CTE,查询规模不大,可读性优先。
        for n in ast.walk():
            if isinstance(n, exp.CTE) and id(n.this) == id(sel):
                cte_outputs[n.alias_or_name] = _outputs(sel, scope_map)

    # ---- 趟二:逐个 Column 判定归属 -------------------------------------------
    for col in ast.find_all(exp.Column):
        # `SELECT *` / `COUNT(*)` 里的星号不是具体列,不参与校验,原样保留。
        if isinstance(col.this, exp.Star):
            continue
        sel = col.find_ancestor(exp.Select)
        sources = scope_map.get(id(sel), [])
        if policy == 'strict':
            # strict 优先查「计算列残留」,命中就不必再做普通列校验了。
            r = _strict_calc_residual(col, sources, catalog, layer, phase)
            if r:
                residual.append(r)
                continue
        aliases = {p.alias for p in sel.expressions if isinstance(p, exp.Alias)} if sel else set()
        clause = col.find_ancestor(exp.Order, exp.Group, exp.Having)
        if isinstance(clause, exp.Group):
            # GROUP BY 里不算「投影别名豁免」:严格模式下,计算列名出现在
            # GROUP BY 中依然要当残留查出来,不能被同名别名掩护过去。
            aliases -= layer.calculated_names()
        if (not col.table and col.name in aliases and clause is not None
                and clause.find_ancestor(exp.Select) is sel):
            # SQL 允许 ORDER BY / GROUP BY / HAVING 直接引用同一层的投影别名,
            # 例如 SELECT amt*2 AS x ... ORDER BY x;这类引用不必在表里存在。
            # `clause.find_ancestor(...) is sel` 保证别名属于当前作用域,不是外层的。
            continue
        if col.table:
            # 带限定名(o.amt):限定名必须能解析到某个来源,再查该来源有没有这列。
            hits = [s for s in sources if s.alias == col.table or s.key == col.table]
            if not hits:
                hints = candidate_hints(col.table, [s.alias for s in sources] or list(catalog))
                code = 'table_not_found' if policy == 'lenient' else 'physical_table_not_found'
                column_errors.append(CompileError(phase, code, f'列限定名 {col.table} 无法解析', hints))
                continue
            s = hits[0]
            if s.columns is not None and col.name not in s.columns:
                column_errors.append(_column_error(col, sources, catalog, layer, phase, policy))
                continue
            result.bindings[id(col)] = Binding(s.alias, s.key, s.model)
        else:
            # 不带限定名(amt):在当前作用域所有来源里找。
            # s.columns is None(来源未知)也计入命中 —— 拿不准就不误报,
            # 物理 SQL 那一轮或真实数据库会给出最终答案。
            hits = [s for s in sources if s.columns is None or col.name in s.columns]
            if len(hits) > 1:
                code = 'ambiguous_column' if policy == 'lenient' else 'physical_column_not_found'
                column_errors.append(CompileError(phase, code, f'列 {col.name} 有多个来源',
                    {'column': col.name,
                     'candidates': [f'{s.alias}.{col.name}' for s in hits],
                     'suggestion': '请加表别名限定'}))
                continue
            if not hits:
                column_errors.append(_column_error(col, sources, catalog, layer, phase, policy))
                continue
            s = hits[0]
            result.bindings[id(col)] = Binding(s.alias, s.key, s.model)

    result.sources = scope_map
    # 优先级顺序固定:残留 > 表 > 列。调用方统一取 errors[0],
    # 从而做到「同一条 SQL 永远报同一个错」。
    result.errors = residual + table_errors + column_errors
    return result


def validate_semantic(ast, layer: SemanticLayer, options: Options):
    """第一次校验(模型 SQL)的便捷封装。

    用 semantic_columns() 作 catalog、policy='lenient'、phase='validation'。

    返回 (Analysis, error_dict | None):
      与 validate_physical 不同,这里把 Analysis 一并返回,
      因为 compiler / expand 之后需要 bindings 与 sources(虽然 expand 会因
      视图展开再跑一次 analyze,但保留返回值便于单独测试校验器)。
    """
    a = analyze(ast, layer.semantic_columns(), layer=layer, options=options,
                phase='validation', policy='lenient')
    return a, (a.errors[0].to_dict() if a.errors else None)


def validate_physical(ast, layer: SemanticLayer, options: Options):
    """第二次校验(物理 SQL)的便捷封装。

    用 physical_columns(options.emit) 作 catalog、policy='strict'、
    phase='post_validation'。emit 必须和展开时一致,否则表名键对不上。

    返回 error_dict | None:这一步不需要 bindings,所以只给错误。
    """
    a = analyze(ast, layer.physical_columns(options.emit), layer=layer, options=options,
                phase='post_validation', policy='strict')
    return a.errors[0].to_dict() if a.errors else None

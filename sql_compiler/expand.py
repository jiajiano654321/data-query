# sql_compiler/expand.py
# ---------------------------------------------------------------------------
# 编译器的「改写车间」:拿到通过语义校验的 AST,把里面的语义层概念逐个替换成
# 数据库认识的物理概念,产出新的 AST 和一份展开轨迹(trace)。
#
# 一共做四种展开,全部是 AST 节点替换(绝不是字符串替换):
#   1. 视图     FROM some_view  ->  FROM (SELECT ...) AS some_view
#   2. 计算列   net_revenue     ->  (gross_revenue - tax),可递归、带括号
#   3. 关系 JOIN JOIN customers ->  JOIN customers ON o.customer_id = c.id
#   4. 表名     orders          ->  t_order_info_2024(按 emit 决定带几段)
#
# 【步骤顺序不能随便换】
#   expand() 末尾的顺序是:视图 -> 重新 analyze -> 计算列 -> 关系规划
#            -> 表名映射 -> 补 ON 条件。
#   - 视图必须先展开:它改变了树结构,后面 analyze 才能看到派生表的输出列;
#   - 计算列要在 analyze 之后:需要 bindings 才知道每个列属于哪个 model;
#   - 关系规划要在表名映射之前:那时 sources 里保存的还是语义模型名,
#     才能和 relationships.yml 里的模型名对上;
#   - 补 ON 条件要在表名映射之后:ON 里必须引用渲染后的物理表名/实际别名。
#
# 所有改写都发生在 parse 出来的 AST 上;语义层对象(layer)全程只读,
# 里面的 view / 计算列 AST 每次都先 .copy() 再用,避免污染缓存。
# ---------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlglot import exp

from .errors import CompileError, warning
from .models import Options, PhysicalTable
from .validate import analyze, implicit_join, visible_ctes


@dataclass
class ExpansionResult:
    """expand() 的返回值(注意它不是 frozen:展开过程会往里追加内容)。

    字段
    ----
    ast : Any                改写完成的新语法树;失败时为 None
    trace : list[dict]       展开轨迹,每条是 {'kind','from','to'},按发生顺序排列
    warnings : list[dict]    不阻断的提示(目前只有 catalog_unresolved)
    error : dict | None      编译错误(已是 to_dict() 后的 dict),非 None 表示失败
    """

    ast: Any = None
    trace: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    error: dict | None = None


def _trace(trace, kind, frm, to):
    """往轨迹里追加一条「什么被改成了什么」。

    kind 共四种:'view' / 'calculated_column' / 'relationship' / 'table'。
    轨迹既给人做审计,也在出错时放进 hints,帮助定位是哪一步改写出了问题。
    """
    trace.append({'kind': kind, 'from': frm, 'to': to})


def _physical_node(p: PhysicalTable, options: Options, alias_node):
    """把 PhysicalTable 的渲染结果变回 sqlglot 的 exp.Table 节点。

    例:render('catalog') 得到 'demo_catalog.demo_schema.t_order_info_2024',
    拆成三段后分别塞进 node 的 catalog / db / this 字段。

    alias_node 是原 Table 节点上的别名(如 `orders o` 里的 `o`),
    必须原样 copy 过来,否则后面的 `o.col`、补出来的 ON 条件都会失去限定名。
    """
    parts = p.render(options.emit).split('.')
    # 最后一段永远是表名,先建出最内层节点。
    node = exp.Table(this=exp.to_identifier(parts[-1]))
    # parts 可能是 1/2/3 段:缺 catalog 就只设 db,缺 schema 就都不设,
    # 与 PhysicalTable.render() 的「缺段跳过」保持一致。
    if len(parts) >= 2:
        node.set('db', exp.to_identifier(parts[-2]))
    if len(parts) >= 3:
        node.set('catalog', exp.to_identifier(parts[0]))
    if alias_node is not None:
        node.set('alias', alias_node.copy())
    return node


def _map_tables(ast, layer, options, trace):
    """展开类型 4:把 SQL 里的语义模型名替换成物理表名。

    返回本次用到的 PhysicalTable 列表(供调用方判断是否需要 catalog 警告)。

    哪些 Table 节点「不能」替换:
      - 指向可见 CTE 的:CTE 是查询内部临时结果,不是模型;
      - 不在 layer.models 里的:可能是已经渲染好的物理表、视图名或其它,
        保持原样,留给二次校验去判定合不合法。
    """
    used = []
    # list(...) 做快照:下面会 t.replace(node) 改树,不能边遍历边改。
    for t in list(ast.find_all(exp.Table)):
        cte = t.find_ancestor(exp.CTE)
        # 特例:`WITH orders AS (SELECT ... FROM orders)` —— 定义体内部、且表名
        # 恰好等于该 CTE 名字时,这个 FROM 指的是真实模型而不是 CTE 自身
        # (非递归 CTE 不能引用自己),所以不能跳过,要照常映射成物理表。
        in_own_definition = cte is not None and cte.alias_or_name == t.name
        if t.name in visible_ctes(t) and not in_own_definition:
            continue
        model = layer.models.get(t.name)
        if model is None:
            continue
        node = _physical_node(model.physical, options, t.args.get('alias'))
        _trace(trace, 'table', t.name, node.sql(dialect=options.dialect))
        used.append(model.physical)
        t.replace(node)
    return used


def _expand_views(ast, layer, options, trace, chain, outer_ctes=frozenset()):
    """展开类型 1:递归地把视图引用替换成派生表子查询。

    参数
    ----
    chain : list[str]
        当前递归路径上的视图名,用于检测 A -> B -> A 之类的环。
    outer_ctes : frozenset[str]
        外层查询里可见的 CTE 名字。递归进视图自带的 SELECT 时,
        这些名字仍然是可见的,必须一起带进内层作用域。

    返回
    ----
    CompileError | None
        出错(循环引用 / 超过深度上限)时返回错误对象;成功返回 None。

    实现要点
    --------
    - layer.views[name].ast 必须 .copy():同一视图可能在一条 SQL 里出现两次,
      直接改原对象会污染语义层缓存。
    - 没有显式别名时补一个与视图同名的别名,让 `view名.列` 这类限定引用
      在变成子查询后依然有效。
    """
    for t in list(ast.find_all(exp.Table)):
        name = t.name
        cte = t.find_ancestor(exp.CTE)
        # 与 _map_tables 同样的「CTE 自身定义体」特例。
        in_own_definition = cte is not None and cte.alias_or_name == t.name
        # 当前作用域 + 外层递归带进来的 CTE 名字,统一算作「已遮蔽」的名字。
        in_scope = visible_ctes(t) | set(outer_ctes)
        if name in in_scope and not in_own_definition:
            continue
        if name not in layer.views:
            continue
        if name in chain:
            return CompileError('expansion', 'view_cycle', '视图递归引用自身', {'chain': chain + [name]})
        if len(chain) > options.max_expansion_depth:
            return CompileError('expansion', 'expansion_depth_exceeded', '视图展开超过深度上限',
                                {'chain': chain + [name]})
        inner = layer.views[name].ast.copy()
        # 先递归展开视图内部嵌套的其它视图,再把整体挂成子查询。
        # 传 in_scope 作为下一层的 outer_ctes,保持作用域链不断。
        err = _expand_views(inner, layer, options, trace, chain + [name], in_scope)
        if err:
            return err
        alias = t.args.get('alias')
        alias_node = alias.copy() if alias is not None else exp.TableAlias(this=exp.to_identifier(name))
        sub = exp.Subquery(this=inner, alias=alias_node)
        # 轨迹里截断到 160 字符:整条 SELECT 可能很长,别把结果 JSON 撑爆。
        _trace(trace, 'view', f'TABLE {name}', sub.sql(dialect=options.dialect)[:160])
        t.replace(sub)
    return None


def _calc_expr(model, name, options, chain, qualifier=None):
    """递归构造一个计算列展开后的表达式 AST。

    参数
    ----
    model : Model          计算列所属模型
    name : str             要展开的计算列名
    chain : list[str]      递归路径上的计算列名,用于检测循环引用
    qualifier : str | None 外层 SQL 里写这个列时用的表别名(如 `o.net_revenue` 的 'o')

    返回
    ----
    (exp.Paren | None, CompileError | None)
        成功返回包好括号的表达式;失败返回错误(循环或深度超限)。

    三个关键处理
    ------------
    1) 表达式里若引用了别的计算列,递归展开后替换该节点(支持链式定义);
    2) 表达式里的 `model名.列` 限定名要去掉 —— 展开后模型名已变成物理表名,
       再留着就是无效引用;
    3) 如果外层写的是带别名的列,就把别名补回表达式里的每个列,
       避免在 JOIN 查询里出现歧义列。
    最后统一用 exp.Paren 包一层,保证 `a * net_revenue` 展开成
    `a * (g - t)` 而不是 `a * g - t`(运算符优先级不能变)。
    """
    if name in chain:
        return None, CompileError('expansion', 'calc_column_cycle', '计算列递归引用自身', {'chain': chain + [name]})
    if len(chain) > options.max_expansion_depth:
        return None, CompileError('expansion', 'expansion_depth_exceeded', '计算列展开超过深度上限', {'chain': chain})
    expr = model.calculated[name].ast.copy()
    for inner in list(expr.find_all(exp.Column)):
        if inner.name in model.calculated:
            # 嵌套计算列:递归展开,把 inner 节点换成括号表达式。
            # continue 是因为新换进去的节点已经处理好了,不要再走下面的限定名改写。
            sub, err = _calc_expr(model, inner.name, options, chain + [name], qualifier)
            if err:
                return None, err
            inner.replace(sub)
            continue
        if inner.table == model.name:
            # 去掉 `orders.xxx` 里的模型限定名(连带 db / catalog 一起清掉)。
            inner.set('table', None)
            inner.set('db', None)
            inner.set('catalog', None)
        if qualifier:
            # 用外层实际别名重新限定,例如 o.gross_revenue - o.tax。
            inner.set('table', exp.to_identifier(qualifier))
            inner.set('db', None)
            inner.set('catalog', None)
    return exp.Paren(this=expr), None


def _expand_calculated(ast, layer, options, bindings, trace):
    """展开类型 2:根据 bindings 把计算列引用换成表达式。

    bindings 由 validate.analyze() 产出,键是 id(Column 节点)。
    「列属于哪个模型」这件事必须由校验器判定:同一个名字可能在不同表里
    一个是物理列、一个是计算列,不能只看名字就替换。
    """
    for col in list(ast.find_all(exp.Column)):
        b = bindings.get(id(col))
        # 没绑定 / 绑定不到模型(CTE、派生表、未知来源)的列不处理。
        if not b or not b.model:
            continue
        model = layer.models.get(b.model)
        if model is None or col.name not in model.calculated:
            continue
        # 用户写 `orders.net_revenue` 时限定名就是模型名,展开后已无意义,丢掉;
        # 写 `o.net_revenue` 时 o 是别名,必须保留并传给表达式里的每一列。
        qualifier = col.table if col.table and col.table != b.key else None
        new_expr, err = _calc_expr(model, col.name, options, [], qualifier)
        if err:
            return err
        _trace(trace, 'calculated_column', f'{b.model}.{col.name}', new_expr.sql(dialect=options.dialect))
        col.replace(new_expr)
    return None


def _plan_relationships(ast, layer, sources_by_select, options):
    """展开类型 3(前半):为每个「无 ON 的 JOIN」找出应该补哪条关系。

    只做「规划」不改写 AST,结果交给 _attach_conditions() 在表名映射之后执行。

    参数 sources_by_select : dict[int, list[Source]]
        analyze() 按 id(Select) 存下的数据来源清单。此时表名还是语义模型名,
        正好能和 relationships.yml 里的模型名对上。

    返回
    ----
    (plans, None) 或 ([], CompileError)
        plans 里每项是 (join 节点, 关系边, 左侧 Source, 右侧 Source)。

    三种失败
    --------
    - 右侧不是已登记模型(例如 JOIN 了一个派生表)-> relationship_not_found;
    - 右侧与作用域内其它模型没有直连关系 -> relationship_not_found;
    - 存在多条直连关系 -> relationship_ambiguous(本迭代不猜,让人改 SQL)。
    错误 hints 里带 available_relationships / candidates / suggestion,
    引导调用方补 relationships.yml 或改成显式 ON。
    """
    plans = []
    for j in ast.find_all(exp.Join):
        # USING(...) 已经给了连接列;显式 ON 也不能动 —— 只处理「什么都没写」的 JOIN。
        if j.args.get('using') or not implicit_join(j):
            continue
        sel = j.find_ancestor(exp.Select)
        sources = sources_by_select.get(id(sel), []) if sel else []
        joins = (sel.args.get('joins') or []) if sel else []
        # 找出当前 JOIN 在 FROM/JOIN 列表里的位置:
        # 只有排在它「前面」的数据源才算左表候选,SQL 的作用域就是这么定的。
        idx = next((i for i, x in enumerate(joins) if x is j), len(joins))
        prior = {id(c) for c in
                 ([sel.args.get('from_')] if sel else []) + joins[:idx]
                 if c is not None}
        # 每个 Source.container 就是承载它的 exp.From / exp.Join 节点。
        right = next((s for s in sources if s.container is j), None)
        lefts = [s for s in sources if s is not right and s.model
                 and id(s.container) in prior]
        # 右侧模型关联的所有关系,出错时原样列进 hints 供人参考。
        touching = [f'{e.name}: {e.condition}' for e in layer.relationships
                    if right is not None and right.model in (e.model_a, e.model_b)]
        if right is None or right.model is None:
            return [], CompileError('expansion', 'relationship_not_found',
                '无法定位 JOIN 右侧模型',
                {'left': [s.model for s in lefts],
                 'right': j.this.name or type(j.this).__name__,
                 'available_relationships': touching,
                 'suggestion': '请检查 relationships.yml,或改写为显式 ON'})
        # 集合相等比较:边是无向的,{a,b} == {右,左} 不论 YAML 里左右怎么写都算命中。
        matches = [(e, s) for s in lefts for e in layer.relationships
                   if {e.model_a, e.model_b} == {right.model, s.model}]
        if not matches:
            return [], CompileError('expansion', 'relationship_not_found',
                f'{right.model} 与作用域内其它模型没有直连关系',
                {'left': [s.model for s in lefts], 'right': right.model,
                 'available_relationships': touching,
                 'suggestion': '请检查 relationships.yml,或改写为显式 ON'})
        if len(matches) > 1:
            return [], CompileError('expansion', 'relationship_ambiguous',
                f'{right.model} 存在多条直连关系',
                {'left': [s.model for s in lefts], 'right': right.model,
                 'candidates': [{'name': e.name, 'condition': e.condition} for e, _ in matches]})
        plans.append((j, matches[0][0], matches[0][1], right))
    return plans, None


def _ref(col, node, explicit_alias):
    """为 ON 条件构造一侧的列引用。

    col 是列名字符串;node 是这一侧的表节点(此时已经被 _map_tables 换成物理表)。
    有显式别名(`FROM orders o`)就只写 `o.col` —— 这是 SQL 里唯一合法的引用方式;
    没有别名时用表节点自身的 name / db / catalog 拼出完整限定名。
    """
    if explicit_alias:
        return exp.column(col, table=explicit_alias)
    return exp.column(col, table=node.name, db=node.db or None, catalog=node.catalog or None)


def _attach_conditions(plans, options, trace):
    """展开类型 3(后半):把规划好的关系写成 JOIN 的 ON 条件。

    必须在 _map_tables 之后调用:_ref() 读的 node 已是物理表节点,
    所以补出来的 ON 里不会出现语义模型名。
    """
    for j, edge, left, right in plans:
        # container 是 exp.From / exp.Join,.this 就是里面的表(或子查询)节点。
        left_node = left.container.this
        right_node = right.container.this
        # YAML 里的条件写成 `orders.customer_id = customers.id`,
        # 但 SQL 里可能是 `FROM customers c JOIN orders o`,左右正好相反。
        # 因此要按「实际谁在左、谁在右」决定 column_a / column_b 的归属。
        if edge.model_a == left.model and edge.model_b == right.model:
            lc, rc = edge.column_a, edge.column_b
        else:
            rc, lc = edge.column_a, edge.column_b
        eq = exp.EQ(this=_ref(lc, left_node, left.explicit_alias),
                    expression=_ref(rc, right_node, right.explicit_alias))
        _trace(trace, 'relationship', f'JOIN {right.model}', eq.sql(dialect=options.dialect))
        # set('on', ...) 既适用于原本没有 ON 的 JOIN,也能覆盖 `JOIN ... ON TRUE`
        # 这种被 implicit_join() 判定为「空条件」的情形。
        j.set('on', eq)


def expand(ast, layer, options):
    """展开总入口:按固定顺序跑完四种改写,返回 ExpansionResult。

    参数
    ----
    ast : sqlglot 节点
        已通过 validate_semantic() 的模型 SQL 语法树(会被原地改写)。
    layer : SemanticLayer
        只读语义层。
    options : Options
        emit 决定表名形态,max_expansion_depth 限制递归,dialect 用于生成轨迹文本。

    返回
    ----
    ExpansionResult
        失败时 error 非 None;成功时 ast 是改写后的树,trace / warnings 一并带回。
    """
    result = ExpansionResult()

    # ① 视图先展开:它会往树里插入新的 SELECT,之后的 analyze 必须基于新树。
    err = _expand_views(ast, layer, options, result.trace, [])
    if err:
        result.error = err.to_dict()
        return result

    # ② 重新 analyze 一次,拿到「展开视图之后」每个列属于哪个模型的 bindings。
    #    为什么不能复用 compiler 里第一次的 Analysis:那次还没有派生表,
    #    id(Column) 与现在的树也对不上。
    a = analyze(ast, layer.semantic_columns(), layer=layer, options=options,
                phase='expansion', policy='lenient')
    # 故意不检查 a.errors:坏 view statement 里的列必须流到 post_validation 报 physical_column_not_found
    #    —— view 的 statement 来自语义层而不是 Agent,在这里报「列不存在」会把锅
    #    甩给写 SQL 的人;让它继续走到第二次校验,才能归因为语义层定义问题。
    err = _expand_calculated(ast, layer, options, a.bindings, result.trace)
    if err:
        result.error = err.to_dict()
        return result

    # ③ 关系规划要用 a.sources(里面还是模型名),所以必须排在表名映射之前。
    plans, err = _plan_relationships(ast, layer, a.sources, options)
    if err:
        result.error = err.to_dict()
        return result

    # ④ 表名映射:从这一刻起,AST 里不再有语义模型名。
    used = _map_tables(ast, layer, options, result.trace)

    # ⑤ 补 ON 条件:现在 _ref() 才能读到物理表节点,生成合法的表限定名。
    _attach_conditions(plans, options, result.trace)

    # 用户要三段全名,但有些表元数据里没有 catalog,render() 会静默降级。
    # 这里补一条 warning 明说,而不是悄悄换一个未确认的默认值。
    if options.emit == 'catalog' and any(p.catalog is None for p in used):
        result.warnings.append(warning('catalog_unresolved',
            '部分表没有 catalog,已降级为 schema.table;请确认 project.yml 的 catalog'))
    result.ast = ast
    return result

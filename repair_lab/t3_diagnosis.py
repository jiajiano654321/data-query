# T3 扣分归类诊断:给「已判为 inequivalent」的观测补一个诊断标签,拆成三摞。
#
# 硬约束:不动裁决。t3.judge() / 三条 status / 等价率 / reason 一律不改,本模块只是
# 在内存里的观测行上新增 diagnosis / r018 字段,并产出一份新报告。判定依据只来自
# 两条 SQL 文本(sqlglot 重新解析出的结构),不猜题意、不引外部知识、不接 LLM。
#
# 三摞(每条只落一摞):
#   layout_only 白扣的   —— 只差排版级差异(顶层投影别名、布尔条件冗余括号),SQL 意思没变;
#   uncertain   说不清的 —— 换了写法 / 结构差异无法从文本断定,只登记不裁决;
#   material    真该扣的 —— 文本里能读出表 / 列 / 聚合 / 条件 / 子句 / 子查询作用域变了。
# R-018 是叠加标记(按 §2 裁决的 3 题),不是第四摞;undecided 单独列,不进三摞。
# 白扣的与说不清的都只是诊断,不改等价率、不进达标计算,也不改归一器。

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.errors import ErrorLevel

from . import t3

BUCKETS = ('layout_only', 'uncertain', 'material')
BUCKET_LABELS = {'layout_only': '白扣的', 'uncertain': '说不清的', 'material': '真该扣的'}
CONFIGS = ('A', 'B', 'C')
SCOPES = ('where', 'having', 'join_on')
GROUPS = ('tables', 'columns', 'aggregates', 'projections', 'where', 'having',
          'join_on', 'joins', 'group', 'order', 'limit', 'distinct', 'select_shape')
CODE = {
    'tables': 'table_changed', 'columns': 'column_changed',
    'aggregates': 'aggregate_changed', 'projections': 'projection_changed',
    'where': 'condition_changed', 'having': 'condition_changed',
    'join_on': 'join_condition_changed', 'joins': 'join_changed',
    'group': 'clause_changed', 'order': 'clause_changed',
    'limit': 'clause_changed', 'distinct': 'clause_changed',
    'select_shape': 'subquery_scope',
}
DETAIL = {
    'tables': '表及其出现次数不同：标准答案 {g}，最终 SQL {f}',
    'columns': '用到的列及其出现次数不同：标准答案 {g}，最终 SQL {f}',
    'aggregates': '聚合表达式不同：标准答案 {g}，最终 SQL {f}',
    'projections': 'SELECT 表达式不同：标准答案 {g}，最终 SQL {f}',
    'where': 'WHERE 条件不同：标准答案 {g}，最终 SQL {f}',
    'having': 'HAVING 条件不同：标准答案 {g}，最终 SQL {f}',
    'join_on': 'JOIN ON 条件不同：标准答案 {g}，最终 SQL {f}',
    'joins': 'JOIN 结构不同：标准答案 {g}，最终 SQL {f}',
    'group': 'GROUP BY 子句不同：标准答案 {g}，最终 SQL {f}',
    'order': 'ORDER BY 子句不同：标准答案 {g}，最终 SQL {f}',
    'limit': 'LIMIT 子句不同：标准答案 {g}，最终 SQL {f}',
    'distinct': 'DISTINCT 子句不同：标准答案 {g}，最终 SQL {f}',
    'select_shape': '子查询层级 / 作用域不同：标准答案 {g}，最终 SQL {f}',
}
EMPTY = '（无对应片段）'
REWRITE_NOTE = '意思可能一样，但光看结构不敢断定，需要人工或后续等价改写规则才能判'


def _parse(sql):
    """只吃 SQL 文本:解析不了 / 多语句 / 非查询返回 None(应归 undecided)。"""
    if not isinstance(sql, str) or not sql.strip():
        return None
    try:
        statements = sqlglot.parse(sql, read='hive', error_level=ErrorLevel.RAISE)
        if len(statements) != 1 or not isinstance(statements[0], exp.Query):
            return None
        return statements[0]
    except Exception:
        return None


def _canon(node):
    return t3._canon(node)


def _snip(node):
    return ' '.join(node.sql(dialect='hive').split()) if node is not None else EMPTY


def _clip(text, width=110):
    text = ' '.join(str(text).split())
    return text if len(text) <= width else text[:width - 1] + '…'


def _cell(text):
    """Markdown 表格单元格:片段里可能有正则的 |,必须转义。"""
    return _clip(text).replace('|', '\\|')


def _sels(ast):
    return list({id(n): n for n in (ast, *ast.find_all(exp.Select))}.values())


def _conjuncts(node):
    out = []

    def walk(n):
        if isinstance(n, exp.And):
            walk(n.this)
            walk(n.args.get('expression'))
        elif n is not None:
            out.append(n)

    walk(node)
    return out


# --------------------------------------------------------------------------
# 排版级探针:只用于诊断,绝不写回 t3 的归一器
# --------------------------------------------------------------------------
def _layout_ast(ast):
    """去掉顶层投影别名、拆掉布尔条件外的冗余括号;返回 AST 副本。"""
    copy = ast.copy()
    for sel in _sels(copy):
        exprs = sel.args.get('expressions') or []
        sel.set('expressions', [e.this.copy() if isinstance(e, exp.Alias) else e
                               for e in exprs])

    def unwrap(node):
        if isinstance(node, exp.Paren) and isinstance(node.this, exp.Condition):
            return node.this
        return node

    copy.transform(unwrap, copy=False)
    return copy


def _alias_names(ast):
    names = Counter()
    for sel in _sels(ast):
        for e in sel.expressions:
            if isinstance(e, exp.Alias):
                names[_snip(e.args.get('alias'))] += 1
    return names


def _boolean_parens(ast):
    return Counter(_snip(n) for n in ast.find_all(exp.Paren)
                   if isinstance(n.this, exp.Condition))


def _layout_diff(code, g, f, detail):
    return {'group': 'layout', 'code': code, 'hint': 'layout',
            'golden': _clip(g), 'final': _clip(f), 'detail': detail}


def _layout_diffs(ga, fa):
    diffs = []
    for counter_g, counter_f, code, label in (
            (_alias_names(ga), _alias_names(fa), 'projection_alias', '顶层投影别名'),
            (_boolean_parens(ga), _boolean_parens(fa), 'boolean_paren', '布尔条件冗余括号')):
        left = sorted((counter_g - counter_f).elements())
        right = sorted((counter_f - counter_g).elements())
        for i in range(max(len(left), len(right))):
            g = left[i] if i < len(left) else EMPTY
            f = right[i] if i < len(right) else EMPTY
            diffs.append(_layout_diff(code, g, f,
                                      f'只差{label}：标准答案 {g}，最终 SQL {f}；'
                                      'SQL 意思没变（本轮不改归一器，仍记 inequivalent）'))
    if not diffs:
        diffs.append(_layout_diff('layout_unknown', _snip(ga), _snip(fa),
                                  '只差排版级差异；SQL 意思没变（本轮不改归一器）'))
    return diffs


# --------------------------------------------------------------------------
# 文本里能读出来的结构特征
# --------------------------------------------------------------------------
def _join_key(join):
    return ('join', _canon(join.this), _canon(join.args.get('on')))


def _features(ast):
    f = {'c': {g: Counter() for g in GROUPS},
         'snips': {g: {} for g in GROUPS},
         'nodes': {g: {} for g in GROUPS},
         'conjuncts': {s: [] for s in SCOPES},
         'joins': list(ast.find_all(exp.Join)), 'ast': ast}

    def add(group, node, key=None):
        k = _canon(node) if key is None else key
        f['c'][group][k] += 1
        f['snips'][group].setdefault(k, _snip(node))
        f['nodes'][group].setdefault(k, node)

    for table in ast.find_all(exp.Table):
        add('tables', table, ('table', table.name.lower()))
    for column in ast.find_all(exp.Column):
        add('columns', column, ('column', column.name.lower()))
    for agg in ast.find_all(exp.AggFunc):
        add('aggregates', agg)
    for sel in _sels(ast):
        for e in sel.expressions:
            add('projections', e.this if isinstance(e, exp.Alias) else e)
    for scope, cls in (('where', exp.Where), ('having', exp.Having)):
        for node in ast.find_all(cls):
            for conjunct in _conjuncts(node.this):
                key = _canon(conjunct)
                add(scope, conjunct, key)
                f['conjuncts'][scope].append((key, conjunct))
    for join in f['joins']:
        for conjunct in _conjuncts(join.args.get('on')):
            key = _canon(conjunct)
            add('join_on', conjunct, key)
            f['conjuncts']['join_on'].append((key, conjunct))
        add('joins', join, _join_key(join))
    for group, cls in (('group', exp.Group), ('order', exp.Order), ('limit', exp.Limit)):
        for node in ast.find_all(cls):
            add(group, node)
    for sel in _sels(ast):
        if sel.args.get('distinct') is not None:
            add('distinct', sel.args['distinct'], ('distinct', True))
            f['snips']['distinct'][('distinct', True)] = 'DISTINCT'
    # 子查询层级的片段就用整条 SQL 的渲染文本(在 _make_diff 里截短),
    # 保证每条依据都能在 SQL 文本里核对到。
    add('select_shape', ast, ('select_count', len(_sels(ast))))
    return f


def _strip_literals(node):
    if not isinstance(node, tuple):
        return node
    if len(node) == 2 and node[0] == 'Literal':
        return ('Literal', '?')
    return tuple(_strip_literals(x) for x in node)


def _strip_qualifiers(node):
    if not isinstance(node, tuple):
        return node
    if len(node) == 2 and node[0] == 'Column' and isinstance(node[1], tuple):
        return ('Column', tuple(item for item in node[1]
                                if not (isinstance(item, tuple) and item
                                        and item[0] == 'table')))
    return tuple(_strip_qualifiers(x) for x in node)


def _count_kind(node):
    if isinstance(node, exp.Count):
        if isinstance(node.this, exp.Star):
            return 'star'
        if isinstance(node.this, exp.Literal):
            return 'literal'
    return None


# --------------------------------------------------------------------------
# 疑似等价改写(说不清的):只登记,不裁决
# --------------------------------------------------------------------------
def _bounds_signatures(f, scope):
    items = f['conjuncts'][scope]
    sigs = {}
    for key, node in items:
        if isinstance(node, exp.Between):
            sig = ('between', _canon(node.this), _canon(node.args.get('low')),
                   _canon(node.args.get('high')))
            rec = sigs.setdefault(sig, {'kind': 'between', 'keys': Counter(), 'snip': ''})
            if rec['kind'] == 'between':
                rec['keys'][key] += 1
                rec['snip'] = _snip(node)
    ge = [(k, n) for k, n in items if isinstance(n, exp.GTE)]
    le = [(k, n) for k, n in items if isinstance(n, exp.LTE)]
    used = set()
    for gk, gn in ge:
        for lk, ln in le:
            if gk in used or lk in used or _canon(gn.this) != _canon(ln.this):
                continue
            sig = ('between', _canon(gn.this), _canon(gn.args.get('expression')),
                   _canon(ln.args.get('expression')))
            rec = sigs.setdefault(sig, {'kind': 'bounds', 'keys': Counter(), 'snip': ''})
            if rec['kind'] != 'bounds':
                continue
            rec['keys'][gk] += 1
            rec['keys'][lk] += 1
            rec['snip'] = f'{_snip(gn)} AND {_snip(ln)}'
            used.update((gk, lk))
            break
    return sigs


def _rewrite_diff(code, g, f, detail):
    return {'group': 'rewrite', 'code': code, 'hint': 'rewrite',
            'golden': _clip(g), 'final': _clip(f), 'detail': detail}


def _predicate_columns(f, scope, key):
    """被改写剔掉的合取支里的列，也从 columns 计数中剔掉（避免 dt 出现两次的假差异）。"""
    node = next((n for k, n in f['conjuncts'][scope] if k == key), None)
    return Counter(('columns', ('column', c.name.lower()))
                   for c in (list(node.find_all(exp.Column)) if node is not None else []))


def _comma_join_pair(fg, ff):
    """一边是逗号 JOIN(kind=CROSS) + WHERE 连接谓词,另一边是 JOIN ... ON。"""
    for left, right, left_is_golden in ((fg, ff, True), (ff, fg, False)):
        cross = [j for j in left['joins']
                 if j.args.get('kind') == 'CROSS' and not j.args.get('on')]
        on_joins = [j for j in right['joins'] if j.args.get('on')]
        if not cross or not on_joins or left['c']['tables'] != right['c']['tables']:
            continue
        for join in on_joins:
            preds = {_canon(c) for c in _conjuncts(join.args.get('on'))}
            matches = [(k, n) for k, n in left['conjuncts']['where'] if k in preds]
            if matches:
                return left, right, left_is_golden, cross, on_joins, join, matches
    return None


def _rewrite_info(fg, ff):
    """返回 (golden 侧剔除的键, final 侧剔除的键, 改写依据)。"""
    rg, rf, diffs = Counter(), Counter(), []

    # BETWEEN <-> >= AND <=
    for scope in SCOPES:
        gs, fs = _bounds_signatures(fg, scope), _bounds_signatures(ff, scope)
        for sig in sorted(set(gs) & set(fs), key=repr):
            if gs[sig]['kind'] == fs[sig]['kind']:
                continue
            for key, n in gs[sig]['keys'].items():
                rg[(scope, key)] += n
                rg.update({k: v * n for k, v in _predicate_columns(fg, scope, key).items()})
            for key, n in fs[sig]['keys'].items():
                rf[(scope, key)] += n
                rf.update({k: v * n for k, v in _predicate_columns(ff, scope, key).items()})
            diffs.append(_rewrite_diff(
                'between_vs_bounds', gs[sig]['snip'], fs[sig]['snip'],
                f'BETWEEN 与 >= AND <= 写法互换：{REWRITE_NOTE}'))

    # 逗号 JOIN <-> JOIN ... ON
    pair = _comma_join_pair(fg, ff)
    if pair:
        left, right, left_is_golden, cross, on_joins, join, matches = pair
        lg, lf = (rg, rf) if left_is_golden else (rf, rg)
        for j in cross:
            lg[('joins', _join_key(j))] += 1
        for key, _ in matches:
            lg[('where', key)] += 1
            lg.update(_predicate_columns(left, 'where', key))
        for j in on_joins:
            lf[('joins', _join_key(j))] += 1
        for c in _conjuncts(join.args.get('on')):
            key = _canon(c)
            lf[('join_on', key)] += 1
            lf.update(_predicate_columns(right, 'join_on', key))
        diffs.append(_rewrite_diff(
            'comma_join_vs_on',
            f'{_snip(cross[0])} / WHERE {_snip(matches[0][1])}', _snip(join),
            f'逗号 JOIN 与 JOIN ... ON 写法互换：{REWRITE_NOTE}'))
    return rg, rf, diffs


def _make_diff(group, gk, fk, fg, ff):
    g = _clip(fg['snips'][group].get(gk, EMPTY))
    f = _clip(ff['snips'][group].get(fk, EMPTY))
    detail = DETAIL[group].format(g=g, f=f)
    code, hint = CODE[group], 'material'
    if gk is not None and fk is not None:
        gn, fn = fg['nodes'][group].get(gk), ff['nodes'][group].get(fk)
        kinds = (_count_kind(gn), _count_kind(fn))
        if group == 'aggregates' and all(kinds) and kinds[0] != kinds[1]:
            code, hint = 'count_literal_rewrite', 'rewrite'
            detail = (f'COUNT(*) 与 COUNT(字面量) 写法互换：标准答案 {g}，'
                      f'最终 SQL {f}；{REWRITE_NOTE}')
        elif group in SCOPES and _strip_literals(gk) == _strip_literals(fk):
            code = 'predicate_literal'
            detail = (f'条件里的字面量不同：标准答案 {g}，最终 SQL {f}；'
                      '日期 / 取值口径不同（只陈述结构差异，不判断数据里有没有）')
        elif group not in ('tables', 'columns', 'distinct', 'limit', 'select_shape') \
                and _strip_qualifiers(gk) == _strip_qualifiers(fk):
            code, hint = 'qualifier_rewrite', 'rewrite'
            detail = (f'列限定符 / 别名写法不同：标准答案 {g}，最终 SQL {f}；{REWRITE_NOTE}')
    return {'group': group, 'code': code, 'hint': hint,
            'golden': g, 'final': f, 'detail': detail}


def _diff_features(fg, ff, rg, rf):
    rg, rf = Counter(rg), Counter(rf)

    def paired(group):
        lc = fg['c'][group] - Counter({k[1]: n for k, n in rg.items() if k[0] == group})
        rc = ff['c'][group] - Counter({k[1]: n for k, n in rf.items() if k[0] == group})
        left = sorted((lc - rc).elements(), key=repr)
        right = sorted((rc - lc).elements(), key=repr)
        return [(left[i] if i < len(left) else None,
                 right[i] if i < len(right) else None)
                for i in range(max(len(left), len(right)))]

    # COUNT(*) ↔ COUNT(字面量) 在 aggregates 与 projections 里是同一处差异，只登记一次。
    for gk, fk in paired('aggregates'):
        if gk is None or fk is None:
            continue
        kinds = (_count_kind(fg['nodes']['aggregates'].get(gk)),
                 _count_kind(ff['nodes']['aggregates'].get(fk)))
        if all(kinds) and kinds[0] != kinds[1]:
            rg[('projections', gk)] += 1
            rf[('projections', fk)] += 1

    diffs = []
    for group in GROUPS:
        for gk, fk in paired(group):
            diffs.append(_make_diff(group, gk, fk, fg, ff))
    return diffs


def _result(bucket, diffs):
    shown = diffs[:4]
    note = '；'.join(d['detail'] for d in shown)
    if len(diffs) > len(shown):
        note += f'；另 {len(diffs) - len(shown)} 处差异按同一规则归类'
    return {'bucket': bucket, 'bucket_label': BUCKET_LABELS[bucket],
            'reason_code': diffs[0]['code'] if diffs else 'no_visible_diff',
            'diffs': diffs, 'note': note}


def classify(golden_sql, final_sql):
    """给一条 inequivalent 观测归类;返回新增诊断字段(不改任何已有字段)。"""
    ga, fa = _parse(golden_sql), _parse(final_sql)
    if ga is None or fa is None:
        return {'bucket': None, 'bucket_label': None, 'reason_code': 'unparseable',
                'diffs': [], 'note': '解析失败 / 非查询：应归 undecided，不进三摞'}
    if _canon(_layout_ast(ga)) == _canon(_layout_ast(fa)):
        return _result('layout_only', _layout_diffs(ga, fa))
    fg, ff = _features(ga), _features(fa)
    rg, rf, rewrites = _rewrite_info(fg, ff)
    diffs = rewrites + _diff_features(fg, ff, rg, rf)
    if not diffs:
        diffs = [{'group': 'unknown', 'code': 'structure_unknown', 'hint': 'unknown',
                  'golden': _clip(_snip(ga), 160), 'final': _clip(_snip(fa), 160),
                  'detail': f'归一特征未覆盖的结构差异：{REWRITE_NOTE}'}]
    bucket = 'material' if any(d['hint'] == 'material' for d in diffs) else 'uncertain'
    return _result(bucket, diffs)


# --------------------------------------------------------------------------
# 重算三档:复用 t3.evaluate_run,只在 inequivalent 行上附加诊断
# --------------------------------------------------------------------------
def diagnose_run(run_dir, cases_path, arm=None):
    base = t3.evaluate_run(run_dir, cases_path)
    flagged = frozenset(r018_cases(json.loads(Path(cases_path).read_bytes())))
    cache = {}
    rows = []
    for o in base['observations']:
        row = dict(o)
        if o['status'] == 'inequivalent':
            key = (o['golden_sql'], o['final_sql'])
            if key not in cache:
                cache[key] = classify(*key)
            row['diagnosis'] = cache[key]
            row['r018'] = o['case_id'] in flagged
        rows.append(row)
    rid = base['run_id']
    return {'run_id': rid, 'arm': arm or rid.rsplit('fair-', 1)[-1],
            'summary': base['summary'], 'observations': rows}


def r018_cases(cases) -> tuple[str, ...]:
    """R-018 叠加标记的题号：标准答案里仍在用已停更表的那些题。

    由 cases **现场推出**、不是手写常量 —— 标准答案一改，这个集合自己就跟着变，
    既不会出现「答案已经对齐、标记还挂着」，也不会反过来漏标。
    判定只看 golden SQL 文本里有没有那张表，不猜题意、不引外部知识。
    """
    return tuple(sorted(case['id'] for case in cases
                        if t3.DEPRECATED_TABLE in (case.get('fixed_sql') or '')))


def _ineq(rows):
    return [o for o in rows if o['status'] == 'inequivalent']


def _bucket_counts(rows):
    return {b: sum(o['diagnosis']['bucket'] == b for o in _ineq(rows))
            for b in BUCKETS}


def _pct(n, total):
    return 'n/a' if not total else f'{n / total * 100:.1f}%'


def _diff_cells(o, limit=3):
    diffs = o['diagnosis']['diffs'][:limit]
    g = ' / '.join(d['golden'] for d in diffs)
    f = ' / '.join(d['final'] for d in diffs)
    extra = len(o['diagnosis']['diffs']) - len(diffs)
    return (_cell(g + (f' / 另 {extra} 处' if extra else '')),
            _cell(f + (f' / 另 {extra} 处' if extra else '')))


def build_report(results, cases_count=31):
    # R-018 叠加标记的题号从观测里现场取（`r018` 由 cases 推出，见 r018_cases()）：
    # 用快照重算时仍是那 3 题、用收口后的新标准答案时为空集，报告文字随之变。
    flagged = sorted({o['case_id'] for r in results for o in r['observations']
                      if o.get('r018')})
    lines = [
        '# 迭代 3 第二步 T3 扣分归类诊断（三摞 + 三档公平磁带重算）',
        '',
        '> 面向读者：迭代 3 的评审者与后续接手者（读过'
        ' [T3 判分说明](迭代3第二步T3语义等价判分说明.md)、'
        '[公平对照分析报告](迭代3第二步公平对照分析报告.md)、'
        '[用法说明](../repair_lab/README.md) 的人）',
        f'> 数据版本：2026-12-10，{len(results)} 条公平模式 run，各 '
        f'{cases_count} 题 × A/B/C = {results[0]["summary"]["observations"]} 观测；'
        '纯离线，未录 LLM、未生成新磁带或 trace',
        '> 数据来源：[cases/s2gs_official.json](../cases/s2gs_official.json)、'
        '[三次公平录制的 traces](../traces/)、[尺子](../repair_lab/t3.py)、'
        '[归类实现](../repair_lab/t3_diagnosis.py)',
        ('> **版本边界（2026-12-11）**：本报告按**收口前**的标准答案（归档快照 '
           '[`cases/archive/s2gs_official.r018-unclosed.json`]'
           '(../cases/archive/s2gs_official.r018-unclosed.json)）重算已录制批次 —— '
           '与 trace 里录制当时的四要素分同源，避免混基线。属 **R-018 未收口基线**，'
           '不可与本轮之后的数字直接比。'
           if flagged else
           '> **版本边界（2026-12-11）**：本报告按**收口后**的标准答案重算；'
           '收口前那版的三摞条数与 §8 的叠加观测可用归档快照重跑。'
           '早于本轮的数字化为「R-018 未收口基线」，不可与本轮之后的数字直接比。'),
        '',
        '**这是诊断不是达标结论**：只把已判为 `inequivalent` 的观测拆成三摞，'
        '不比较各档上下文的高下、不推算还要补多少题，也不给达标与否的判定；'
        '`judge()` 的裁决、三条 `status`、三档等价率、`reason` 与差距数值一个都没动。',
        '',
        '---',
        '',
        '## 1. 三摞口径',
        '',
        '| 摞 | 收什么 | 归类依据（只从两条 SQL 文本读） |',
        '| --- | --- | --- |',
        '| 白扣的 `layout_only` | 只差排版级差异，SQL 意思没变 | '
        '顶层投影别名、布尔条件冗余括号；用「排版探针」验证两侧归一 AST 相等。'
        '空白 / 大小写 / 分号 / AND 条件顺序已被 `judge()` 归一吸收 |',
        '| 说不清的 `uncertain` | 换了个写法，意思可能一样，光看结构不敢断定 | '
        '`BETWEEN ↔ >= AND <=`、`COUNT(*) ↔ COUNT(字面量)`、'
        '逗号 `JOIN ↔ JOIN ... ON`、列限定符 / 别名写法、未覆盖的结构差异 |',
        '| 真该扣的 `material` | 结构差异会改变结果口径 | '
        '换表 / 换列 / 换聚合 / 漏或加条件 / `ON` 不同 / 条件字面量（日期格式）不同 / '
        '`GROUP BY`·`ORDER BY`·`LIMIT`·`DISTINCT` 子句不同 / 子查询层级与作用域不同 |',
        '',
        '- 每条 inequivalent **只落一摞**：有任一明确 material 差异 → 真该扣的；'
        '否则有改写或无法断定的差异 → 说不清的；排版探针相等 → 白扣的。'
        '依据只能是 SQL 文本里读得出来的东西，不猜题意、不引外部知识、不接 LLM。',
        '- 每条都带题号、配置、标准答案与最终 SQL 的相关片段、以及一句白话「差在哪」；'
        '完整明细见 §9 附录。归一器**没有**加别名 / `BETWEEN` / `COUNT(1)` 规则，'
        '布局探针只用于诊断。',
        '- **说不清的只登记、不裁决**：既不算等价也不算真错，不进任何达标计算；'
        f'单列于 §6，写明「{REWRITE_NOTE}」。',
        '- `R-018` 是**叠加标记**（[判分说明](迭代3第二步T3语义等价判分说明.md) §2 '
        + ('裁决的 ' + str(len(flagged)) + ' 题：' + ', '.join(flagged) + '），' if flagged
           else '裁决的 0 题：本批标准答案里已无题在用停更表，锚点与规则一致），')
        + '可叠在任一摞上，不是第四摞，单列于 §8；'
        '按该裁决属判分锚点与业务规则的口径冲突，不是模型答错。',
        '- 只归类 `inequivalent`；`undecided` 独立单列（§6 末），不混进三摞。',
        '- `93` 观测不是 93 个独立样本（generate 起点按 31 题塌缩，'
        '磁带 key 不含 `config`）；§4 另报按题去重口径。',
        '',
        '## 2. 三档各自三摞条数与占比',
        '',
        '分母是**该档 inequivalent 条数**（不是 93 观测，也不是达标分母）。',
        '',
        '| 档 | inequivalent | 白扣的 | 说不清的 | 真该扣的 | 白扣的占比 | '
        '说不清的占比 | 真该扣的占比 | R-018 叠加 | undecided |',
        '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |',
    ]
    for r in results:
        rows = r['observations']
        c = _bucket_counts(rows)
        n = len(_ineq(rows))
        lines.append(
            f'| `{r["run_id"]}` ({r["arm"]}) | {n} | {c["layout_only"]} | '
            f'{c["uncertain"]} | {c["material"]} | {_pct(c["layout_only"], n)} | '
            f'{_pct(c["uncertain"], n)} | {_pct(c["material"], n)} | '
            f'{sum(o["r018"] for o in _ineq(rows))} | '
            f'{r["summary"]["undecided"]} |')
    lines += [
        '',
        '## 3. 按档 × A/B/C 配置分开报',
        '',
        '| 档 | 配置 | inequivalent | 白扣的 | 说不清的 | 真该扣的 | '
        '白扣的占比 | 说不清的占比 | 真该扣的占比 |',
        '| --- | --- | --- | --- | --- | --- | --- | --- | --- |',
    ]
    for r in results:
        for config in CONFIGS:
            rows = [o for o in r['observations'] if o['config'] == config]
            c = _bucket_counts(rows)
            n = len(_ineq(rows))
            lines.append(f'| {r["arm"]} | {config} | {n} | {c["layout_only"]} | '
                         f'{c["uncertain"]} | {c["material"]} | '
                         f'{_pct(c["layout_only"], n)} | {_pct(c["uncertain"], n)} | '
                         f'{_pct(c["material"], n)} |')
    lines += [
        '',
        '## 4. 按题去重口径',
        '',
        '按档分别去重：一是「`(题号, 最终 SQL)` 唯一对」（同一题三个配置写出同一条 SQL 只算一次），'
        '二是「题号集合」。一题若在不同配置下写出不同 SQL，会占多个唯一对，但题号只算一次；'
        '归类跟着唯一对走，不做「取最严 / 取最松」的额外裁决。',
        '',
        '| 档 | 摞 | 唯一 (题号, 最终 SQL) 对 | 去重题数 |',
        '| --- | --- | --- | --- |',
    ]
    for r in results:
        for b in BUCKETS:
            obs = [o for o in _ineq(r['observations']) if o['diagnosis']['bucket'] == b]
            pairs = {(o['case_id'], o['final_sql']) for o in obs}
            lines.append(f'| {r["arm"]} | {BUCKET_LABELS[b]} `{b}` | {len(pairs)} | '
                         f'{len({o["case_id"] for o in obs})} |')
    lines.append('')
    for r in results:
        obs = _ineq(r['observations'])
        lines.append(f'- {r["arm"]}：{len(obs)} 条观测 → '
                     f'{len({(o["case_id"], o["final_sql"]) for o in obs})} 个唯一 '
                     f'(题号, 最终 SQL) 对 / {len({o["case_id"] for o in obs})} 道题；'
                     '上表三摞的唯一对之和即为该档的去重后样本数。')
    lines += [
        '',
        '## 5. 「零件齐但语义不等价」落在哪一摞',
        '',
        '口径仍是 `trace[\'grade\'][\'key_elements\'][\'pass\']` 且 `status=inequivalent`；'
        '逐观测列出，方便核对四要素 4/4 与三摞的关系。',
        '',
        '| 档 | 题号 | 配置 | 摞 | 归类依据（首条） |',
        '| --- | --- | --- | --- | --- |',
    ]
    for r in results:
        for o in _ineq(r['observations']):
            if o['key_elements_pass']:
                d = o['diagnosis']
                first = d['diffs'][0] if d['diffs'] else {'detail': d['note']}
                lines.append(f'| {r["arm"]} | {o["case_id"]} | {o["config"]} | '
                             f'{d["bucket_label"]} | {_cell(first["detail"])} |')
    lines += [
        '',
        '按摞汇总（观测数）：',
    ]
    for r in results:
        parts = [o for o in _ineq(r['observations']) if o['key_elements_pass']]
        counts = Counter(o['diagnosis']['bucket'] for o in parts)
        lines.append(f'- {r["arm"]}：{len(parts)} 条，'
                     + '；'.join(f'{BUCKET_LABELS[b]} {counts[b]}'
                                for b in BUCKETS))
    lines += [
        '',
        '## 6. 说不清的：只登记，不裁决',
        '',
    ]
    for r in results:
        obs = [o for o in _ineq(r['observations'])
               if o['diagnosis']['bucket'] == 'uncertain']
        cases = sorted({o['case_id'] for o in obs})
        codes = dict(Counter(o['diagnosis']['reason_code'] for o in obs))
        lines.append(f'- {r["arm"]}：{len(obs)} 条 / 去重 {len(cases)} 题；'
                     f'题号：{", ".join(cases) if cases else "无"}；'
                     f'首条依据分布：{json.dumps(codes, ensure_ascii=False, sort_keys=True)}')
    lines += [
        '',
        '另有**伴随的疑似等价改写特征**只作差异依据登记：这些观测同时还有明确的'
        '结构差异，因此整条仍落在「真该扣的」那一摞；改写特征本身不裁决、不进达标计算。',
        '',
        '| 档 | 伴有改写特征的观测 | 去重题号 | 改写特征计数 |',
        '| --- | --- | --- | --- |',
    ]
    for r in results:
        obs = _ineq(r['observations'])
        with_rewrite = [o for o in obs
                        if any(x['hint'] == 'rewrite' for x in o['diagnosis']['diffs'])]
        cases = sorted({o['case_id'] for o in with_rewrite})
        codes = dict(Counter(x['code'] for o in obs for x in o['diagnosis']['diffs']
                             if x['hint'] == 'rewrite'))
        lines.append(f'| {r["arm"]} | {len(with_rewrite)} | '
                     f'{", ".join(cases) if cases else "无"} | '
                     f'{json.dumps(codes, ensure_ascii=False, sort_keys=True)} |')
    lines += [
        '',
        f'这一摞**既不算等价也不算真错，不进任何达标计算**；{REWRITE_NOTE}。'
        '等价改写规则属于后面单独一轮，本轮没有放宽归一口径。',
        '',
        '`undecided` 独立列出（不混进三摞）：'
        + '；'.join(f'{r["arm"]} {r["summary"]["undecided"]} 条'
                   + (f'（{", ".join(r["summary"]["undecided_cases"])}）'
                      if r['summary']['undecided_cases'] else '（无题号）')
                   for r in results) + '。',
        '',
        '## 7. 白扣的：只差排版',
        '',
    ]
    for r in results:
        obs = [o for o in _ineq(r['observations'])
               if o['diagnosis']['bucket'] == 'layout_only']
        lines.append(f'- {r["arm"]}：{len(obs)} 条 / 去重 '
                     f'{len({o["case_id"] for o in obs})} 题（'
                     + (', '.join(sorted({o['case_id'] for o in obs})) or '无') + '）；'
                     '只登记为诊断，不改判分、不回写归一器。')
    lines += [
        '',
        '## 8. R-018 叠加标记（按判分说明 §2 裁决单列）',
        '',
        ('这 ' + str(len(flagged)) + ' 题的标准答案 `case[\'fixed_sql\']` 仍用已停更的 '
         '`dwd_trace_di`，而判分说明 §2 已裁决这是判分锚点与业务规则的口径冲突、不是模型答错；'
         '下表只说明这些观测分别落在哪一摞，**不把它们并入「真该扣的」的结论**。'
         if flagged else
         '本批标准答案里**没有题再用已停更的 `dwd_trace_di`**：判分锚点与业务规则 '
         'R-018 已经一致，没有需要单列的口径冲突观测，下表为空。'),
        '',
        '| 档 | 题号 | 配置 | 摞 | 首条差异依据 |',
        '| --- | --- | --- | --- | --- |',
    ]
    for r in results:
        for o in _ineq(r['observations']):
            if not o['r018']:
                continue
            d = o['diagnosis']
            first = d['diffs'][0] if d['diffs'] else {'detail': d['note']}
            lines.append(f'| {r["arm"]} | {o["case_id"]} | {o["config"]} | '
                         f'{d["bucket_label"]} | {_cell(first["detail"])} |')
    lines += [
        '',
        '按摞汇总（观测数）：',
    ]
    for r in results:
        obs = [o for o in _ineq(r['observations']) if o['r018']]
        counts = Counter(o['diagnosis']['bucket'] for o in obs)
        lines.append(f'- {r["arm"]}：{len(obs)} 条，'
                     + '；'.join(f'{BUCKET_LABELS[b]} {counts[b]}' for b in BUCKETS))
    lines += [
        '',
        '## 9. 附录：每条 inequivalent 的可核对依据',
        '',
        '片段来自标准答案与最终 SQL 文本的 sqlglot 节点原文，按差异项归并；'
        '一行一条观测，片段与白话说明都可回查 §10 命令现场重算。'
        '（片段中的 `|` 已转义，长文本截断用 `…`。）',
        '',
    ]
    for r in results:
        obs = sorted(_ineq(r['observations']),
                     key=lambda o: (o['config'], o['case_id']))
        lines += [f'### {r["run_id"]}（{len(obs)} 条 inequivalent）', '',
                  '| 题号 | 配置 | 摞 | R-018 | 标准答案片段 | 最终 SQL 片段 | 差在哪 |',
                  '| --- | --- | --- | --- | --- | --- | --- |']
        for o in obs:
            d = o['diagnosis']
            g, f = _diff_cells(o)
            lines.append(f'| {o["case_id"]} | {o["config"]} | {d["bucket_label"]} | '
                         f'{"✓" if o["r018"] else "—"} | `{g}` | `{f}` | '
                         f'{_cell(d["note"])} |')
        lines.append('')
    lines += [
        '## 10. 复核方式与边界',
        '',
        '```bash',
        '# 1) 归类离线测试（三摞正例 / 三个边界 / 守护断言）',
        '.venv/Scripts/python.exe -m pytest -q tests/test_t3_diagnosis.py',
        '',
        '# 2) 重算三档并生成本诊断报告（--out 指向临时路径即可逐字节核对）',
        '.venv/Scripts/python.exe -m repair_lab.t3_diagnosis \\',
        '  --cases cases/s2gs_official.json \\',
        '  --run traces/official-2026-12-10-fair-names \\',
        '  --run traces/official-2026-12-10-fair-rich \\',
        '  --run traces/official-2026-12-10-fair-select \\',
        '  --out <任一临时报告路径>',
        '',
        '# 3) 全套回归（不要设置 PYTHONIOENCODING）',
        '.venv/Scripts/python.exe -m pytest -q',
        '```',
        '',
        '归类只以新增模块、新增报告、新增测试出现：`t3.judge()` / `grade_case()` / '
        '`cli.py` / `trace.py` / 四份 `prompts/` / `sql_compiler/` / `semantic_schema/` / '
        '`retrieval/index.json` / `cases/` / 磁带与已有 trace、manifest、既有报告一字未动；'
        '不加任何新开关，默认路径产物与现在逐字节一样，历史磁带照常回放。',
        '没有录 LLM、没有联网、没有生成新磁带或 trace；没有改判据、没有放宽等价口径、'
        '没有调低门槛，也没有接 knowledge / cubes 或给模型加工具权。'
        '「对齐靶子」、重复录制 + 置信区间、等价改写规则都是后面单独一轮的事。',
        '',
    ]
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='T3 扣分归类诊断：三摞 + 新报告')
    parser.add_argument('--cases', default='cases/s2gs_official.json')
    parser.add_argument('--run', action='append', required=True, help='run 目录，可重复给出')
    parser.add_argument('--out', default='docs/迭代3第二步T3扣分归类报告.md')
    args = parser.parse_args(argv)
    results = [diagnose_run(run, args.cases) for run in args.run]
    text = build_report(results, cases_count=len(json.loads(Path(args.cases).read_bytes())))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    raw = text.encode('utf-8')
    out.write_bytes(raw)
    print('WROTE', out, len(raw), 'bytes', hashlib.sha256(raw).hexdigest()[:16])
    for r in results:
        c = _bucket_counts(r['observations'])
        print(r['run_id'], 'inequivalent', len(_ineq(r['observations'])),
              'layout/uncertain/material',
              c['layout_only'], c['uncertain'], c['material'],
              'r018', sum(o['r018'] for o in _ineq(r['observations'])))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

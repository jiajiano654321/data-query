# repair_lab/grading.py
# ---------------------------------------------------------------------------
# 纯离线判分:T1 定位准 / T2 关键条件保留 / T4 可编译(沿用 trace.final_ok)。
# 只读 case 与 trace,不联网、不碰 LLM / 语义层 / 编译器、不修改入参。
# 判分不进 prompt、不进磁带 key,规则调整后用同一份磁带 replay 即可重算。
#
# 为什么不用 sqlglot 解析:S2-01 / S2-02 注入的就是 parse_error,AST 必然
# 解析失败;而 token 序列在语法错误下仍可逐例比较。
# 例外:迭代 3 的「关键要素」只解析最终 SQL;解析不了就记 parse_ok=False,
# 不抛异常,也不影响 T1/T2 的 token 判据。
# ---------------------------------------------------------------------------
from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

import sqlglot
from sqlglot import exp

# 字符串字面量 / ASCII 标识符(允许 t.did 这种带点名字) / 数字 / 运算符标点。
# 不匹配的字面量反斜杠、ANSI 下划线转义直接跳过。
_TOKEN = re.compile(
    r"'(?:[^']|'')*'"
    r"|[A-Za-z_][A-Za-z_0-9.]*"
    r"|\d+(?:\.\d+)?"
    r"|<=|>=|!=|<>|\|\||[(),;=<>+\-*/]"
)
_ANSI = re.compile(r'\x1b\[[0-9;]*m')
_LINE_COL = re.compile(r'Line\s+(\d+),\s*Col:\s*(\d+)')
# 只从这五个键取报错锚点:available / candidates / aliases 这类清单会引入
# 过多无关下标,让 at_error 形同虚设。
_ANCHOR_KEYS = ('missing', 'column', 'model', 'left', 'right')
_TOLERANCE = 2          # 修复区 / 锚点 / 改动位置向两侧的 token 容差
_SIMILARITY_FLOOR = 0.55
_SIMILARITY_MARGIN = 0.15


def tokenize(sql: str) -> list[str]:
    """把 SQL 切成可比较的 token 序列;统一小写、忽略首尾空白与结尾分号。"""
    return [token for token, _, _ in _spans(sql)]


def _spans(sql: str) -> list[tuple[str, int, int]]:
    text = sql.strip().rstrip(';').strip().lower()
    return [(m.group(0), m.start(), m.end()) for m in _TOKEN.finditer(text)]


def _ratio(left: list[str], right: list[str]) -> float:
    """序列相似度:只留作人工复核重排幅度,不参与判定。"""
    return SequenceMatcher(None, left, right, autojunk=False).ratio()


def _multiset_ratio(left: list[str], right: list[str]) -> float:
    """顺序不敏感的 Dice 相似度,只看两边共同拥有的 token 个数(含重复)。

    SequenceMatcher 遇到 WHERE 条件重排会给出很低的分,把「只调了顺序」误判
    成整条重写;把 token 当一袋词比,重排得分不变,删条件 / 换表名仍会降分。
    """
    if not left and not right:
        return 1.0
    common = sum((Counter(left) & Counter(right)).values())
    return 2 * common / (len(left) + len(right))


def _changed_positions(broken: list[str], other: list[str]) -> set[int]:
    """broken → other 的差异落在 broken 侧的哪些下标。

    SequenceMatcher 对 insert 给出 i1 == i2,此时没有 token 被删,但「在这里
    插入了东西」仍然是改动,所以补记插入点 i1 与 i1-1。
    """
    positions: set[int] = set()
    for tag, i1, i2, _j1, _j2 in SequenceMatcher(
            None, broken, other, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        positions.update(range(i1, i2))
        if i1 == i2:
            positions.add(i1)
            if i1 > 0:
                positions.add(i1 - 1)
    return positions


def _expand(positions: set[int], size: int) -> set[int]:
    return {q for p in positions
            for q in range(p - _TOLERANCE, p + _TOLERANCE + 1)
            if 0 <= q < size}


def _ranges(positions: set[int]) -> list[list[int]]:
    """把下标集合压成升序半开区间 [[start, end), ...],便于写进 trace。"""
    out: list[list[int]] = []
    for p in sorted(positions):
        if out and p == out[-1][1]:
            out[-1][1] = p + 1
        else:
            out.append([p, p + 1])
    return out


def _first_feedback(case: dict) -> dict:
    """取首轮错误 JSON;E 组(S2-26/27/28)是带轮次的数组。"""
    feedback = case.get('feedback_json')
    if isinstance(feedback, list):
        feedback = feedback[0].get('feedback_json', {}) if feedback else {}
    return feedback if isinstance(feedback, dict) else {}


def _error_anchor(case: dict, broken_sql: str, broken: list[str],
                  repair_zone: set[int]) -> tuple[set[int], str, list[str]]:
    """把报错指出的位置映射到 broken token 下标;映射不到就退回修复区。

    返回 (扩展后的下标集合, 来源, 点名的词)。parse 错误没有结构化行列字段,
    只能从 hints.message 的 `Line 1, Col: N` 读;ANSI 下划线转义先剥掉。
    """
    hints = _first_feedback(case).get('hints') or {}
    found: set[int] = set()
    terms: set[str] = set()
    sources: list[str] = []
    for key in _ANCHOR_KEYS:
        value = hints.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        term = value.strip().lower()
        hit = {i for i, token in enumerate(broken)
               if token == term or (len(term) >= 3 and term in token)}
        if hit:
            found |= hit
            terms.add(term)
            sources.append(f'hints.{key}')
    if not found and isinstance(hints.get('message'), str):
        match = _LINE_COL.search(_ANSI.sub('', hints['message']))
        if match:
            line, col = int(match.group(1)), int(match.group(2))
            # 行列偏移按原始 SQL 文本算;spans 用的是去首尾空白后的小写文本,
            # 只在 parse 错误(基本都是 Line 1)上用到,偏差在 _TOLERANCE 内。
            lines = broken_sql.splitlines()
            if 1 <= line <= len(lines):
                offset = sum(len(text) + 1 for text in lines[:line - 1]) + col - 1
                spans = _spans(broken_sql)
                covering = [i for i, (_t, start, end) in enumerate(spans)
                            if start <= offset < end]
                if not covering and spans:
                    covering = [min(range(len(spans)),
                                    key=lambda i: abs(spans[i][1] - offset))]
                if covering:
                    found |= set(covering)
                    terms.add(f'Line {line}, Col: {col}')
                    sources = ['hints.message']
    if not found:
        return repair_zone, 'golden_diff', []
    return _expand(found, len(broken)), '+'.join(sources), sorted(terms)


# ---- 迭代 3:关键要素(表 / 聚合 / 分组 / 过滤)-----------------------------
# 不做 SQL 等价判定,只比「关键零件在不在」。所有零件都归一化成字符串,
# 表与分组用集合,聚合与过滤用多重集(重复的条件也算零件)。
_ELEMENT_MULTISETS = ('aggregates', 'filters')
_ELEMENT_KEYS = ('tables', 'aggregates', 'group_by', 'filters')


def _canon(node) -> str:
    """把 AST 节点规范成可比较字符串:去列的表限定、压空白、小写、去外层括号。"""
    copy = node.copy()
    for column in copy.find_all(exp.Column):
        column.set('table', None)
    text = ' '.join(copy.sql(dialect='hive', normalize=True).split())
    while text.startswith('(') and text.endswith(')'):
        text = text[1:-1].strip()
    return text


def _conjuncts(node) -> list:
    """WHERE / HAVING 的 AND 链拆成单个条件;OR 组整条保留,不拆散。"""
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    return [node]


def _aggregate(node) -> str:
    """COUNT(DISTINCT did) / COUNT(*) / MIN(CASE WHEN ...) 统一成一个零件名。"""
    arg = node.this
    distinct = 'DISTINCT ' if node.args.get('distinct') else ''
    return f"{type(node).__name__.upper()}({distinct}{_canon(arg) if arg is not None else ''})"


def extract_elements(sql: str) -> dict:
    """从一条(模型)SQL 里抠出四样关键零件;解析失败返回空集并标 parse_ok=False。"""
    empty = {'parse_ok': False, 'tables': [], 'aggregates': [], 'group_by': [], 'filters': []}
    if not isinstance(sql, str) or not sql.strip():
        return empty
    try:
        ast = sqlglot.parse_one(sql, read='hive')
    except Exception:
        return empty
    if ast is None:
        return empty
    with_clause = ast.args.get('with')
    ctes = {c.alias.lower() for c in with_clause.expressions} if with_clause else set()
    tables = {t.name.lower() for t in ast.find_all(exp.Table)
              if t.name and t.name.lower() not in ctes}
    aggregates = Counter(_aggregate(a) for a in ast.find_all(exp.AggFunc))
    group_by = {_canon(e) for g in ast.find_all(exp.Group) for e in g.expressions}
    filters = Counter(
        _canon(c)
        for clause in list(ast.find_all(exp.Where)) + list(ast.find_all(exp.Having))
        for c in _conjuncts(clause.this))
    return {
        'parse_ok': True,
        'tables': sorted(tables),
        'aggregates': sorted(aggregates.elements()),
        'group_by': sorted(group_by),
        'filters': sorted(filters.elements()),
    }


def _compare_one(golden, final, multiset: bool) -> dict:
    """逐项比一类零件,并给出 missing / extra 供人工复核。"""
    if multiset:
        g, f = Counter(golden), Counter(final)
        missing, extra = sorted((g - f).elements()), sorted((f - g).elements())
        left, right = sorted(g.elements()), sorted(f.elements())
    else:
        g, f = set(golden), set(final)
        missing, extra = sorted(g - f), sorted(f - g)
        left, right = sorted(g), sorted(f)
    return {'pass': g == f, 'golden': left, 'final': right,
            'missing': missing, 'extra': extra}


def compare_elements(golden_sql: str, final_sql: str) -> dict:
    """标准答案 vs 最终 SQL 的四要素逐项比对,返回 0~4 分与复核明细。"""
    g, f = extract_elements(golden_sql), extract_elements(final_sql)
    elements = {
        key: _compare_one(g[key], f[key], key in _ELEMENT_MULTISETS)
        for key in _ELEMENT_KEYS
    }
    score = sum(item['pass'] for item in elements.values())
    return {'parse_ok': f['parse_ok'], 'score': score, 'pass': score == 4,
            'elements': elements}


def grade_case(case: dict, trace: dict) -> dict:
    """给一条 case 的 trace 打 T1 / T2 / T4 与关键要素,返回可 json.dumps 的 dict。"""
    broken_sql = case.get('broken_sql')
    fixed_sql = case.get('fixed_sql')
    if not isinstance(broken_sql, str) or not broken_sql.strip():
        raise ValueError(f"case {case.get('id')} 缺少 broken_sql,无法判分")
    if not isinstance(fixed_sql, str) or not fixed_sql.strip():
        raise ValueError(f"case {case.get('id')} 缺少 fixed_sql,无法判分")

    broken = tokenize(broken_sql)
    fixed = tokenize(fixed_sql)
    final = tokenize(trace['rounds'][-1]['sql'])
    size = len(broken)

    # T1:修复区来自标准答案 broken → fixed 的差异;改动位置来自 broken → final。
    repair_zone = _expand(_changed_positions(broken, fixed), size)
    changed = _expand(_changed_positions(broken, final), size)
    anchor, anchor_source, anchor_terms = _error_anchor(
        case, broken_sql, broken, repair_zone)
    at_error = bool(changed & (anchor | repair_zone))
    # no_rewrite 用顺序不敏感的多重集相似度:WHERE 条件换个次序不算整条重写。
    # 序列值仍记下来,便于人工复核「改了多少顺序」。
    golden_similarity = _multiset_ratio(broken, fixed)
    similarity = _multiset_ratio(broken, final)
    sequence_similarity = _ratio(broken, final)
    threshold = max(_SIMILARITY_FLOOR, golden_similarity - _SIMILARITY_MARGIN)
    no_rewrite = similarity >= threshold
    collateral = len(changed - repair_zone)

    # T2:标准答案也保留下来的 token 多重集,必须在最终 SQL 里一个不少。
    invariant = Counter(broken) & Counter(fixed)
    missing = invariant - Counter(final)
    t2_pass = not missing
    t4_pass = bool(trace['final_ok'])
    t1_pass = at_error and no_rewrite
    # 关键要素是纯离线重算:只吃 fixed_sql 与最终 SQL,不进 prompt、不进磁带 key。
    key_elements = compare_elements(fixed_sql, trace['rounds'][-1]['sql'])

    return {
        'schema': 3,
        't1': {
            'pass': t1_pass,
            'at_error': at_error,
            'no_rewrite': no_rewrite,
            'similarity': round(similarity, 6),
            'sequence_similarity': round(sequence_similarity, 6),
            'golden_similarity': round(golden_similarity, 6),
            'threshold': round(threshold, 6),
            'collateral_tokens': collateral,
            'repair_zone': _ranges(repair_zone),
            'error_anchor': {
                'source': anchor_source,
                'terms': anchor_terms,
                'positions': sorted(anchor),
            },
            'changed_positions': sorted(changed),
        },
        't2': {
            'pass': t2_pass,
            'invariant_count': sum(invariant.values()),
            'missing_tokens': sorted(missing.elements()),
        },
        't4': {'pass': t4_pass},
        'targeted_ok': bool(t1_pass and t2_pass and t4_pass),
        'key_elements': key_elements,
    }

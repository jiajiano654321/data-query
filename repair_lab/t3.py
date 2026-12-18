# T3 语义等价判据:独立的离线尺子,只吃 case 与产物,不进 prompt / 磁带 key / trace。
#
# 与 repair_lab.grading 的关系:grading.grade_case() 产出的五条判据(schema / t1 / t2 /
# t4 / targeted_ok / key_elements)一个字都不改,本模块不 import cli / loop / trace / llm,
# 也不写任何已有产物。它是「新增判据 + 新增报告」,由 python -m repair_lab.t3 显式调用。
#
# 口径(详见 docs/迭代3第二步T3语义等价判分说明.md):
# - 量什么:一条观测(case × config)的「标准答案 SQL 与最终 SQL 是否等价」。
# - 按哪一层比:模型 SQL 层,case['fixed_sql'] vs trace['rounds'][-1]['sql'];
#   不比编译后的 physical_sql,不用 expected_physical_sql(D5),不连库、不执行 SQL。
# - 算不算等价:sqlglot 29.0.1 以 hive 方言解析,归一成嵌套 AST 元组,严格结构相等才算等价。
#   归一只做明确保语义的几项(标识符大小写、AND/OR 交换律与结合律、对称比较的左右交换、
#   JOIN / INNER JOIN 的 kind、缺省 None 与空 args);JOIN ON、SELECT 表达式、别名、列限定名、
#   子查询作用域、括号、字面量一律保留。这是保守的充分判据,不是完备的语义等价证明:
#   允许「写法不同但语义相同」被记成不等价(假阴性),不允许把不同的 ON / 表达式 / 作用域
#   判成等价。
# - 解析不了的题单列 undecided,既不算通过也不算失败,不进等价率分子分母。

import argparse
import hashlib
import json
import math
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.errors import ErrorLevel

GATE = 0.80
CONFIGS = ('A', 'B', 'C')
STATUSES = ('equivalent', 'inequivalent', 'undecided')
# 只用于报告的 R-018 冲突审计,不参与等价判定本身。
DEPRECATED_TABLE = 'dwd_trace_di'

_FLATTEN = (exp.And, exp.Or)
_SYMMETRIC = (exp.EQ, exp.NEQ, exp.NullSafeEQ, exp.NullSafeNEQ)


def _canon_args(node, skip=()):
    """把 Expression.args 归一成按 key 排序的 (key, value) 元组。"""
    items = []
    for key, value in node.args.items():
        if key in skip or key == 'comments':
            continue
        canon = _canon(value)
        if canon is None or canon == () or canon == []:
            continue
        items.append((key, canon))
    return tuple(sorted(items, key=repr))


def _canon(node):
    """sqlglot AST → 可哈希、可比较的嵌套元组;归一规则见模块头。"""
    if node is None:
        return None
    if isinstance(node, (bool, int, float, str)):
        return node
    if isinstance(node, (list, tuple)):
        return tuple(_canon(v) for v in node)
    if isinstance(node, dict):
        return tuple(sorted(((k, _canon(v)) for k, v in node.items()), key=repr))
    if not isinstance(node, exp.Expression):
        return repr(node)
    name = type(node).__name__
    if isinstance(node, exp.Identifier):
        return (name, str(node.this).lower())
    if isinstance(node, _FLATTEN):
        parts = []

        def walk(current):
            for child in (current.this, current.args.get('expression')):
                if isinstance(child, type(node)):
                    walk(child)
                elif child is not None:
                    parts.append(_canon(child))

        walk(node)
        return (name, tuple(sorted(parts, key=repr)))
    if isinstance(node, _SYMMETRIC) and 'expression' in node.args:
        pair = sorted((_canon(node.this), _canon(node.args['expression'])), key=repr)
        return (name, _canon_args(node, skip=('this', 'expression'))
                + (('expression', pair[1]), ('this', pair[0])))
    skip = ('kind',) if isinstance(node, exp.Join) and node.args.get('kind') == 'INNER' else ()
    return (name, _canon_args(node, skip=skip))


def canonical_ast(sql):
    """解析成可比较的规范 AST;任何解析 / 归一异常返回 None,由 judge 记未判定。"""
    if not isinstance(sql, str) or not sql.strip():
        return None
    try:
        statements = sqlglot.parse(sql, read='hive', error_level=ErrorLevel.RAISE)
        if len(statements) != 1 or not isinstance(statements[0], exp.Query):
            return None
        return _canon(statements[0])
    except Exception:
        return None


def _first_diff(left, right, path='ast'):
    """给出最浅的归一 AST 分歧位置,只用于 reason 诊断,不参与裁决。"""
    if isinstance(left, tuple) and isinstance(right, tuple):
        if len(left) == 2 and isinstance(left[0], str) and left[0] == right[0]:
            path = f'{path}.{left[0]}'
        if len(left) != len(right):
            return path
        for i, (a, b) in enumerate(zip(left, right)):
            if a != b:
                return _first_diff(a, b, f'{path}[{i}]')
    return path


def judge(golden_sql, final_sql):
    """一条观测的 T3 裁决:equivalent / inequivalent / undecided。"""
    golden = canonical_ast(golden_sql)
    final = canonical_ast(final_sql)
    if golden is None or final is None:
        reason = 'golden_unparseable' if golden is None else 'final_unparseable'
        if golden is None and final is None:
            reason = 'both_unparseable'
        return {'status': 'undecided', 'equivalent': None, 'reason': reason}
    if golden == final:
        return {'status': 'equivalent', 'equivalent': True, 'reason': 'canonical_ast_equal'}
    return {'status': 'inequivalent', 'equivalent': False,
            'reason': 'canonical_ast_differ@' + _first_diff(golden, final)}


def _load_json(path):
    return json.loads(Path(path).read_bytes())


def evaluate_run(run_dir, cases_path):
    """只读一份 run 目录与 case 文件,重算 31 × 3 条观测;不写任何已有产物。"""
    run_dir = Path(run_dir)
    cases = _load_json(cases_path)
    manifest = _load_json(run_dir / 'manifest.json')
    observations = []
    for case in cases:
        for config in CONFIGS:
            path = run_dir / config / f'{case["id"]}.json'
            if not path.is_file():
                continue
            t = _load_json(path)
            final_sql = t['rounds'][-1]['sql']
            verdict = judge(case.get('fixed_sql'), final_sql)
            observations.append({
                'case_id': case['id'], 'config': config,
                'golden_sql': case.get('fixed_sql'), 'final_sql': final_sql,
                'key_elements_pass': bool(t['grade']['key_elements']['pass']),
                'key_elements_score': t['grade']['key_elements']['score'],
                'final_ok': bool(t['final_ok']), **verdict,
            })
    return {'run_id': manifest['run_id'], 'manifest': manifest,
            'observations': observations, 'summary': summarize(observations)}


def summarize(observations):
    """汇总一条尺子在一组产物上的结果;等价率分母只取已判定观测。"""
    counts = {s: sum(o['status'] == s for o in observations) for s in STATUSES}
    judged = counts['equivalent'] + counts['inequivalent']
    rate = counts['equivalent'] / judged if judged else None
    need = math.ceil(GATE * judged)
    parts = [o for o in observations
             if o['key_elements_pass'] and o['status'] == 'inequivalent']
    by_config = {}
    for config in CONFIGS:
        obs = [o for o in observations if o['config'] == config]
        c = {s: sum(o['status'] == s for o in obs) for s in STATUSES}
        n = c['equivalent'] + c['inequivalent']
        by_config[config] = {**c, 'judged': n,
                             'rate': c['equivalent'] / n if n else None,
                             'parts_but_inequivalent': sum(
                                 o['key_elements_pass'] and o['status'] == 'inequivalent'
                                 for o in obs)}
    return {
        'observations': len(observations), **counts, 'judged': judged, 'rate': rate,
        'gate': GATE, 'need': need, 'gap': max(0, need - counts['equivalent']),
        'gap_pp': max(0.0, GATE - (rate if rate is not None else 0.0)),
        'gate_pass': rate is not None and rate >= GATE,
        'parts_but_inequivalent': len(parts),
        'parts_but_inequivalent_cases': sorted({o['case_id'] for o in parts}),
        'undecided_cases': sorted({o['case_id'] for o in observations
                                  if o['status'] == 'undecided'}),
        'by_config': by_config,
    }


def _audit_r018(results):
    """R-018 冲突审计:golden 用停更表的题数,以及末轮 SQL 未用该表的观测数。"""
    audit = {}
    for r in results:
        golden = {o['case_id'] for o in r['observations']
                  if DEPRECATED_TABLE in (o['golden_sql'] or '')}
        final = [o for o in r['observations'] if o['case_id'] in golden]
        audit[r['run_id']] = {
            'golden_cases': sorted(golden),
            'golden_observations': len(final),
            'final_without_table': sum(DEPRECATED_TABLE not in (o['final_sql'] or '')
                                      for o in final),
            'inequivalent_without_table': sum(
                DEPRECATED_TABLE not in (o['final_sql'] or '')
                and o['status'] == 'inequivalent' for o in final),
        }
    return audit


def _pct(value):
    return 'n/a' if value is None else f'{value * 100:.1f}%'


def build_report(results, cases_count=31):
    """生成一份简短判分说明;数字全部由 evaluate_run / summarize 现场重算。"""
    audit = _audit_r018(results)
    # R-018 那一段按数据现算：传进来的标准答案里还有没有题在用停更表。
    # 用归档快照重算时非空（历史记录照旧），用收口后的新标准答案时为空（改说「已收口」）。
    r018_golden = sorted({cid for r in results for cid in audit[r['run_id']]['golden_cases']})
    lines = [
        '# 迭代 3 第二步 T3 语义等价判分说明（新增判据 + 三档公平磁带重算）',
        '',
        '> 面向读者：迭代 3 的评审者与后续接手者（读过'
        ' [公平对照分析报告](迭代3第二步公平对照分析报告.md)、'
        '[用法说明](../repair_lab/README.md) 的人）',
        f'> 数据版本：2026-12-10，{len(results)} 条公平模式 run，各 '
        f'{cases_count} 题 × A/B/C = '
        f'{results[0]["summary"]["observations"]} 观测；纯离线，未录 LLM、未生成新磁带或 trace',
        '> 数据来源：[cases/s2gs_official.json](../cases/s2gs_official.json)、'
        '[三次公平录制的 traces](../traces/)、[尺子实现](../repair_lab/t3.py)',
        ('> **版本边界（2026-12-11）**：本报告按**收口前**的标准答案（归档快照 '
           '[`cases/archive/s2gs_official.r018-unclosed.json`]'
           '(../cases/archive/s2gs_official.r018-unclosed.json)）重算已录制批次 —— '
           'trace 里的 `grade` 是录制当时按那一版算的，用同一版重算才不会出现'
           '「零件分用旧答案、T3 裁决用新答案」的混基线。属 **R-018 未收口基线**，'
           '不可与本轮之后的数字直接比。'
           if r018_golden else
           '> **版本边界（2026-12-11）**：本报告按**收口后**的标准答案重算；'
           '想复现收口前那版的口径冲突与逐题数字，用归档快照 '
           '[`cases/archive/s2gs_official.r018-unclosed.json`]'
           '(../cases/archive/s2gs_official.r018-unclosed.json) 重跑。'
           '早于本轮的数字化为「R-018 未收口基线」，不可与本轮之后的数字直接比。'),
        '',
        '**这不是生成优化结论**：本轮只补尺子、裁决口径与一次重算，'
        '没有改生成、改检索、改 prompt、改上下文，也没有调低门槛。',
        '',
        '---',
        '',
        '## 1. 尺子量什么、按哪一层比、算不算等价',
        '',
        '| 口径项 | 本轮裁定 |',
        '| --- | --- |',
        '| 量什么 | 一条观测（`case × config`）上「标准答案 SQL 与最终 SQL 是否语义等价」，'
        '三值：`equivalent` / `inequivalent` / `undecided` |',
        '| 按哪一层比 | **模型 SQL 层**：`case[\'fixed_sql\']` vs '
        '`trace[\'rounds\'][-1][\'sql\']`。不比编译后的 `physical_sql`，'
        '不用 `expected_physical_sql`（D5：只随 trace 记下供人工对照），不连库、不执行 SQL |',
        '| 怎么算等价 | `sqlglot 29.0.1` 以 `read=\'hive\'` 重新解析，归一成嵌套 AST 元组，'
        '两边**严格结构相等**才算等价（`s2gs.md` 的 `ast_equal` 口径：忽略大小写、空白、'
        '分号、别名排版） |',
        '| 归一允许的项 | 标识符小写；`AND`/`OR` 展平并按内容排序（交换律 / 结合律）；'
        '`=`/`!=`/`<=>` 等对称比较左右排序；`JOIN` 与 `INNER JOIN` 的 `kind` 归一；'
        '忽略缺省 `None` / 空 args / `comments` |',
        '| 一律保留的项 | `JOIN ON` 条件、`SELECT` 表达式、投影别名、列限定名（作用域）、'
        '子查询结构与作用域、括号、字面量大小写与取值、`GROUP` / `WHERE` / `HAVING` / '
        '`ORDER` / `LIMIT` / `DISTINCT` 的结构位置 |',
        '| 未判定 | 解析抛错、空 SQL、多语句、根不是 `exp.Query`、归一异常 → `undecided`；'
        '**单独列出，既不算通过也不算失败**，不进等价率分子分母 |',
        f'| 等价率 / 门槛 | `equivalent / (equivalent + inequivalent)`，门槛 ≥ '
        f'{GATE:.0%}；{results[0]["summary"]["judged"]} 条已判定观测需 '
        f'{results[0]["summary"]["need"]} 条等价 |',
        '| 与五条判据的关系 | **独立新增**：`grade_case()` 的 `schema` / `t1` / `t2` / `t4` / '
        '`targeted_ok` / `key_elements` 一字未改，`summary.json` 与 trace / manifest 逐字节不变；'
        'T3 只以「新增模块 + 新增报告」出现 |',
        '| 「零件齐但语义不等价」 | `trace[\'grade\'][\'key_elements\'][\'pass\']` 为真且 '
        'T3 为 `inequivalent` 的观测；另报去重后的题目数 |',
        '',
        '这是**保守的充分判据，不是完备的语义等价证明**：不同的 AST 一律记不等价，'
        '因此 `BETWEEN` 改写、CTE 与子查询互换、别名重命名、代数变形等「语义相同但写法不同」'
        '可能被记成不等价（假阴性）；但不同的 `ON`、不同的 `SELECT` 表达式、不同的子查询作用域'
        '不会被判成等价——正好补上四要素（`tables` / `aggregates` / `group_by` / `filters`）'
        '看不到的地方。判分只吃 case 与盘上产物、纯离线：不进 prompt、不进磁带 key、不联网，'
        '所以三档公平磁带无需重录。',
        '',
        f'本轮门槛取「T3 等价率 ≥ {GATE:.0%}」；注意 [s2gs.md](../s2gs.md) §5.5 的 '
        'A2 定向修复率 ≥ 80%（Wilson 95% CI 下限 ≥ 70%）是**四判据合出来的另一条指标**，'
        '不是本次的 T3 等价率，也不在本轮做 Wilson 区间 / 重复录制。'
        '`s2gs.md` 的 93 次观测是 31 例 × 3 次重复，本装置的是 31 题 × A/B/C 三档配置，'
        '且 generate 磁带 key 不含 `config`，31 条生成 SQL 被三档共用：93 不是 93 个独立样本。',
        '',
        '## 2. R-018 口径（冲突已收口；历史记录另存快照）',
        '',
        '**规则事实**：`semantic_schema/knowledge/rules/business_rules.md` R-018 写明 '
        '`dwd_trace_di`「**已停止更新**」，与 `dwd_device_history_track_di` 加 '
        "`type='gps'` 等价，「**不应再作为默认选表**」，且没有 `ts` 列；"
        '2026-12-10 更新后的 [200 题清单](../200道问题SQL清单-修订.md) 已把这 14 道 SQL '
        '改成 `dwd_device_history_track_di`，`dwd_trace_di` 不再出现在 gold / 频次先验里。',
        '',
        ('**本轮已收口（2026-12-11，显式一轮）**：把当时仍与规则冲突的 '
           'S2-20 / S2-21 / S2-28 的 `fixed_sql` 对齐到清单的权威口径（Q15 / Q16 / Q49）——'
           'S2-20 / S2-21 去掉那个多余的 `JOIN dwd_trace_di g ON t.aoi_id = g.aoi_id`，'
           "S2-28 改用主力表并加 `type='gps'`；连同 `broken_sql` / `feedback_json` / "
           '`expected_physical_sql` / 锚点一并重造。**本批标准答案里已无一处用停更表**，'
           '所以下表全为 0 —— 判分锚点与业务规则不再冲突。'
           if not r018_golden else
           '**冲突事实（尚未收口的基线）**：官方 `fixed_sql` 仍在 '
           + '、'.join(f'`{cid}`' for cid in r018_golden) + ' 里用停更表'
           '（S2-20 / 21 是 `JOIN dwd_trace_di g`，S2-28 是主表与子查询）。'),
        '',
        '**判据口径一字未改**：T3 只量「与官方标准答案 `case[\'fixed_sql\']` 的归一 AST '
        '是否相等」，**不量「是否符合业务规则」**；判分锚点仍是 `fixed_sql`，'
        '不给规则加权、不设例外放行、不动 `t3.judge()` 的归一规则。'
        '收口改的是**标准答案本身**，不是尺子；也**不因为它们判不等价而把观测从分母里剔掉**。',
        '',
        '**收口不改 T3 的分**：把收口后的标准答案拿去判作为 3 题 × 3 档 × 12 次既有录制的 '
        '108 个 cell，裁决**一条都没翻转**（详见 [阶段 C 报告](../docs/迭代3第二步阶段C尺子补齐.md) §6）；'
        '变的是四要素分（旧标准答案一直在扣规则正确写法的分，120 → 204 / 432），'
        '这是**披露出来的后果，不是收口的理由**。',
        '',
        '**已录制的批次怎么读**：本报告按**收口前**那版标准答案重算 —— trace 里的 '
        '`grade` 是录制当时按那一版算的，verdict 若换新答案就成了混基线。'
        '标准答案是收口后那一版（未来录制与 `--grade` 回放用的）时，本节会改说「已收口」。',
        '',
        '**历史记录另存快照**：收口前的标准答案冻结在 '
        '[`cases/archive/s2gs_official.r018-unclosed.json`](../cases/archive/s2gs_official.r018-unclosed.json)'
        '（内容指纹等于 21 个 `official-*` run 的 `cases_sha256`）。'
        '**早于本轮的数字化为「R-018 未收口基线」，不可与本轮之后的数字直接比。**',
        '',
        '| run | golden 用停更表的题 / 观测 | 末轮 SQL 未用该表的观测 | 其中 T3 不等价 |',
        '| --- | --- | --- | --- |',
    ]
    for r in results:
        a = audit[r['run_id']]
        lines.append(f'| `{r["run_id"]}` | {", ".join(a["golden_cases"])} / '
                     f'{a["golden_observations"]} | {a["final_without_table"]} | '
                     f'{a["inequivalent_without_table"]} |')
    lines += [
        '',
        '## 3. 三档公平磁带实测（各重算一次）',
        '',
        '| run | 等价 | 不等价 | 未判定 | 已判定 | T3 等价率 | 距 ≥ 80% | '
        '零件齐但语义不等价（观测 / 题） | 四项全中观测 |',
        '| --- | --- | --- | --- | --- | --- | --- | --- | --- |',
    ]
    for r in results:
        s = r['summary']
        lines.append(
            f'| `{r["run_id"]}` | {s["equivalent"]} | {s["inequivalent"]} | '
            f'{s["undecided"]} | {s["judged"]} | **{_pct(s["rate"])}** | '
            f'差 {s["gap"]} 条（{s["gap_pp"] * 100:.1f} 个百分点） | '
            f'{s["parts_but_inequivalent"]} / {len(s["parts_but_inequivalent_cases"])} | '
            f'{sum(o["key_elements_pass"] for o in r["observations"])} |')
    lines += [
        '',
        '距门槛的「差 N 条」按已判定观测算：'
        f'需 `{math.ceil(GATE * results[0]["summary"]["judged"])}` 条等价，'
        '未判定不折算成通过也不折算成失败。三档均**未达 ≥ 80%**，如实记录，'
        '没有调低线、没有改生成或检索来凑分。',
        '',
        '| run | 档 | 等价 / 不等价 / 未判定 | 零件齐但语义不等价 |',
        '| --- | --- | --- | --- |',
    ]
    for r in results:
        for config in CONFIGS:
            c = r['summary']['by_config'][config]
            lines.append(f'| `{r["run_id"]}` | {config} | '
                         f'{c["equivalent"]} / {c["inequivalent"]} / {c["undecided"]} | '
                         f'{c["parts_but_inequivalent"]} |')
    lines += [
        '',
        '「零件齐但语义不等价」的去重题号：',
        '',
    ]
    for r in results:
        cases_ids = r['summary']['parts_but_inequivalent_cases']
        lines.append(f'- `{r["run_id"]}`：{len(cases_ids)} 题，'
                     + (', '.join(cases_ids) if cases_ids else '无'))
    lines += [
        '',
        '未判定题号：'
        + ('；'.join(f'`{r["run_id"]}`：'
                    + (', '.join(r['summary']['undecided_cases']) or '无')
                    for r in results)),
        '',
        '## 4. 未实现的一半与明确的「非结论」',
        '',
        '- **「干扰题漂移」未实现**：`s2gs.md` 的 T3 原式是 '
        '`ast_equal(out, golden_sql) and not ast_equal(out, case.distractor_sql)`。'
        '官方 31 题只有 S2-29 / 30 / 31 带 `distractor`（近义题 Q 号与描述），'
        '**没有任何 `distractor_sql` 字段**；'
        '[官方案例设计说明](superpowers/specs/2026-12-05-s2gs-official-cases-design.md) '
        '明确记过「不伪造、不从其它案例拼接」，材料不足，本轮只交付等价判定这一半。'
        '「等价于干扰题」与「意图漂移率」不计入本报告数字，也不凑题、不造题。',
        '- ❌ **这不是生成优化结论**：不写「哪档上下文更好 / 更差」，不改 prompt、'
        '不改上下文、不动检索参数（先验 / 桥接 / top-N / rerank 权重）、不重建缓存、'
        '不改那两张漏项表的 YAML，不接 knowledge / cubes、不给模型加工具权或二次检索。',
        '- ❌ 93 观测不是 93 个独立样本（generate 起点按 31 题塌缩）；'
        '单模型、单温度、每组一次录制，无重复录制、按题配对 bootstrap、'
        'Wilson 置信区间与负向对照——按约定都是后面单独一轮的事。',
        '- ❌ 不等价不等于「模型答错」：除归一器的假阴性外，还有 R-018 口径冲突（§2）。',
        '- ❌ 等价不等于「能编译」或「跑得对」：本尺子不调编译器、不连库、不执行 SQL，'
        '`final_ok` / `t4` 由原有判据记录，T3 不改写它们。',
        '',
        '## 5. 复核方式',
        '',
        '```bash',
        '# 1) 尺子的离线测试（等价 / 不等价 / 未判定 / 反例 / 守护断言）',
        '.venv/Scripts/python.exe -m pytest -q tests/test_semantic_equivalence.py',
        '',
        '# 2) 重算三档并生成本说明（--out 指向临时路径即可逐字节核对）',
        '.venv/Scripts/python.exe -m repair_lab.t3 \\',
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
        '本说明的数字全部来自 `repair_lab.t3.evaluate_run()` 对三条 run 的现场重算：'
        '只读 `case[\'fixed_sql\']`、末轮 SQL、`grade[\'key_elements\']` 与 `final_ok`，'
        '没有引入外部数据，没有录 LLM、没有生成新磁带或 trace 产物。'
        '尺子不写任何已有字段；`grade_case()` / `cli.py` / `trace.py` / 四份 `prompts/` / '
        '`sql_compiler/` / `semantic_schema/` / `retrieval/index.json` 一字未动。',
        '',
    ]
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='T3 语义等价判据：离线重算并出判分说明')
    parser.add_argument('--cases', default='cases/s2gs_official.json')
    parser.add_argument('--run', action='append', required=True,
                        help='run 目录，可重复给出')
    parser.add_argument('--out', default='docs/迭代3第二步T3语义等价判分说明.md')
    args = parser.parse_args(argv)
    results = [evaluate_run(run, args.cases) for run in args.run]
    text = build_report(results, cases_count=len(_load_json(args.cases)))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(text.encode('utf-8'))
    print('WROTE', out, len(text.encode('utf-8')), 'bytes',
          hashlib.sha256(text.encode('utf-8')).hexdigest()[:16])
    for r in results:
        s = r['summary']
        print(r['run_id'], 'equivalent', s['equivalent'], 'inequivalent',
              s['inequivalent'], 'undecided', s['undecided'],
              'rate', _pct(s['rate']), 'gap', s['gap'],
              'parts_but_inequivalent', s['parts_but_inequivalent'])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

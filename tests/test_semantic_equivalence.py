# tests/test_semantic_equivalence.py
# ---------------------------------------------------------------------------
# T3 语义等价判据(repair_lab/t3.py)的离线测试:
#   1) 确实等价的算等价、明显不等价的算不等价、解析不了的记未判定;
#   2) 「零件齐但 JOIN / 表达式 / 子查询作用域语义不同」的反例;
#   3) 守护断言:同一份公平磁带上现有五条判据逐值一致、历史 run 回放成功。
# 全部只读盘上产物,不联网、不录 LLM、不写仓库内文件。
# ---------------------------------------------------------------------------
import hashlib
import json
from pathlib import Path

from repair_lab.cli import main
from repair_lab.grading import compare_elements, grade_case
from repair_lab.t3 import (DEPRECATED_TABLE, GATE, build_report, canonical_ast,
                           evaluate_run, judge, summarize)
from repair_lab.t3 import _audit_r018
from repair_lab.trace import sha256_tree

ROOT = Path(__file__).parent.parent
CASES = ROOT / 'cases/s2gs_official.json'
# 冻结的历史断言读**归档快照**：三条公平磁带是拿这一版标准答案录的、也是拿它判的。
# R-018 收口换了 cases 内容，改读新文件就等于「顺带改守护」；读快照才是
# 「标准答案改了、历史仍逐值可复现」。快照指纹见 tests/test_r018_closure.py。
HISTORICAL_CASES = ROOT / 'cases/archive/s2gs_official.r018-unclosed.json'
QUESTIONS = ROOT / '200道问题SQL清单-修订.md'
INDEX = ROOT / 'retrieval/index.json'
# 12-11 重建过检索缓存；历史磁带录的是 2026-12-09 那一份，归档在这里。
ARCHIVED_INDEX = ROOT / 'docs/archive/retrieval-index-2026-12-09.json'
FAIR_RUNS = {ctx: ROOT / 'traces' / f'official-2026-12-10-fair-{ctx}'
             for ctx in ('names', 'rich', 'select')}
# 改动前在三条公平磁带上算出的指纹:run-id + manifest/summary 字节 +
# 每份 trace 的相对路径 + grade 全量 JSON(现有五条判据逐值)。
GRADE_DIGEST = '161b65f06d01209744d44f26ccb0942667471ad518a8358d1c56a152cb957226'

JOIN_GOLDEN = ("SELECT COUNT(DISTINCT a.did) FROM dws_szlm_open_category_did_mi a "
               "INNER JOIN dws_device_industry_pref_mi b ON a.did = b.did "
               "WHERE a.mt = '202605' AND b.mt = '202605';")


def _json(path):
    return json.loads(Path(path).read_bytes())


def _grade_digest():
    h = hashlib.sha256()
    for ctx, run in FAIR_RUNS.items():
        rid = f'official-2026-12-10-fair-{ctx}'
        h.update(rid.encode())
        h.update((run / 'manifest.json').read_bytes())
        h.update((run / 'summary.json').read_bytes())
        for path in sorted(run.rglob('*.json')):
            if path.name in ('manifest.json', 'summary.json'):
                continue
            trace = _json(path)
            h.update(path.relative_to(run).as_posix().encode())
            h.update(json.dumps(trace['grade'], sort_keys=True,
                                ensure_ascii=False).encode())
    return h.hexdigest()


# --------------------------------------------------------------------------
# 尺子本身
# --------------------------------------------------------------------------
def test_equivalent_rewrites_are_equivalent():
    """大小写 / 空白 / 分号 / AND 交换 / 对称比较换边 / JOIN vs INNER JOIN。"""
    variants = [
        JOIN_GOLDEN.replace('INNER JOIN', 'JOIN'),
        JOIN_GOLDEN.replace("a.mt = '202605' AND b.mt = '202605'",
                            "b.mt = '202605' AND a.mt = '202605'"),
        JOIN_GOLDEN.replace('a.did = b.did', 'b.did = a.did'),
        JOIN_GOLDEN.replace('SELECT', 'select').replace('FROM', 'from'),
        JOIN_GOLDEN.strip().rstrip(';'),
    ]
    assert canonical_ast(JOIN_GOLDEN) is not None
    for sql in variants:
        result = judge(JOIN_GOLDEN, sql)
        assert result == {'status': 'equivalent', 'equivalent': True,
                          'reason': 'canonical_ast_equal'}, (sql, result)
    # 对称性:反过来比也是等价的。
    assert judge(variants[0], JOIN_GOLDEN)['status'] == 'equivalent'


def test_obviously_inequivalent_sql_is_inequivalent():
    """换表 / 换过滤条件 / 换聚合 / 去掉条件都算不等价。"""
    variants = [
        JOIN_GOLDEN.replace('dws_device_industry_pref_mi', 'dws_device_industry_pref_mi_v2'),
        JOIN_GOLDEN.replace("a.mt = '202605'", "a.mt = '202606'"),
        JOIN_GOLDEN.replace('COUNT(DISTINCT a.did)', 'COUNT(a.did)'),
        JOIN_GOLDEN.replace("AND b.mt = '202605'", ''),
    ]
    for sql in variants:
        result = judge(JOIN_GOLDEN, sql)
        assert result['status'] == 'inequivalent', (sql, result)
        assert result['equivalent'] is False
        assert result['reason'].startswith('canonical_ast_differ@')


def test_unparseable_or_non_query_sql_is_undecided():
    """解析不了 / 多语句 / 非查询 / 空串单列未判定,既不算通过也不算失败。"""
    for sql, reason in [('SELECT (', 'final_unparseable'),
                        ('SELECT FROM WHERE', 'final_unparseable'),
                        ('', 'final_unparseable'),
                        ('this is not sql', 'final_unparseable'),
                        ('SELECT 1; SELECT 2', 'final_unparseable')]:
        assert canonical_ast(sql) is None, sql
        assert judge(JOIN_GOLDEN, sql) == {'status': 'undecided',
                                           'equivalent': None, 'reason': reason}
    assert judge('', JOIN_GOLDEN)['reason'] == 'golden_unparseable'
    assert judge('', '')['reason'] == 'both_unparseable'
    assert judge(None, JOIN_GOLDEN)['reason'] == 'golden_unparseable'


def test_parts_complete_but_join_condition_differs():
    """反例:四要素 4/4,但 JOIN ON 换成另一列,T3 必须判不等价。"""
    final = JOIN_GOLDEN.replace('a.did = b.did', 'a.did = b.mt')
    elements = compare_elements(JOIN_GOLDEN, final)
    assert elements['score'] == 4 and elements['pass'] is True
    assert judge(JOIN_GOLDEN, final)['status'] == 'inequivalent'


def test_parts_complete_but_select_expression_differs():
    """反例:SELECT 表达式由 a+b 改成 a-b,四要素看不到,T3 要看到。"""
    golden, final = 'SELECT a + b FROM t', 'SELECT a - b FROM t'
    assert compare_elements(golden, final)['pass'] is True
    assert judge(golden, final)['status'] == 'inequivalent'


def test_parts_complete_but_subquery_scope_differs():
    """反例:子查询作用域被扁平化,四要素相同,T3 要判不等价。"""
    golden = "SELECT COUNT(*) FROM (SELECT did FROM t WHERE dt='x') q"
    final = "SELECT COUNT(*) FROM t WHERE dt='x'"
    assert compare_elements(golden, final)['pass'] is True
    assert judge(golden, final)['status'] == 'inequivalent'


def test_canonicalization_keeps_aliases_literals_and_parens():
    """归一不能吞掉别名 / 字面量 / 括号这些会改变语义的结构。"""
    golden = "SELECT COUNT(DISTINCT did) AS n FROM t WHERE dt = '20261001'"
    for final in (golden.replace('AS n', 'AS c'),
                  golden.replace("'20261001'", "'20261030'"),
                  golden.replace("dt = '20261001'", "(dt) = '20261001'"),
                  # 保守尺子的假阴性:WHERE 整体加括号,语义相同但 AST 多一层 Paren。
                  golden.replace('WHERE ', 'WHERE (').rstrip() + ')'):
        assert judge(golden, final)['status'] == 'inequivalent', final


def test_golden_standard_answers_are_parseable_and_self_equivalent():
    """31 题标准答案全部可解析;同一条 SQL 自己比自己必为等价。"""
    cases = _json(CASES)
    assert len(cases) == 31
    assert all(canonical_ast(c['fixed_sql']) is not None for c in cases)
    assert all(judge(c['fixed_sql'], c['fixed_sql'])['status'] == 'equivalent'
               for c in cases)


def test_summarize_counts_undecided_separately():
    """未判定不进分母,也不折算成通过或失败。"""
    obs = [{'case_id': f'S2-{i:02d}', 'config': 'A',
            'status': s, 'key_elements_pass': i < 2}
           for i, s in enumerate(['equivalent', 'inequivalent', 'undecided'])]
    s = summarize(obs)
    assert (s['equivalent'], s['inequivalent'], s['undecided']) == (1, 1, 1)
    assert s['judged'] == 2 and s['rate'] == 0.5
    assert s['gate'] == GATE and s['need'] == 2 and s['gap'] == 1
    assert s['gate_pass'] is False
    assert s['parts_but_inequivalent'] == 1
    assert s['parts_but_inequivalent_cases'] == ['S2-01']
    assert s['undecided_cases'] == ['S2-02']


def test_evaluate_run_is_pure_offline_on_synthetic_products(tmp_path):
    """只吃 case 与产物:合成一份 run,三种状态与「零件齐但不等价」都要能算。"""
    cases = [{'id': 'X-1', 'fixed_sql': 'SELECT a FROM t'},
             {'id': 'X-2', 'fixed_sql': 'SELECT b FROM t'},
             {'id': 'X-3', 'fixed_sql': 'SELECT ('}]
    cases_path = tmp_path / 'cases.json'
    cases_path.write_text(json.dumps(cases, ensure_ascii=False), encoding='utf-8')
    run = tmp_path / 'run'
    (run / 'A').mkdir(parents=True)
    (run / 'manifest.json').write_text(json.dumps({'run_id': 'synthetic'}),
                                       encoding='utf-8')
    finals = {'X-1': 'SELECT a FROM t', 'X-2': 'SELECT a + 1 FROM t',
              'X-3': 'SELECT a FROM t'}
    for cid, sql in finals.items():
        (run / 'A' / f'{cid}.json').write_text(json.dumps({
            'final_ok': True,
            'grade': {'key_elements': {'pass': cid != 'X-2', 'score': 4}},
            'rounds': [{'sql': sql}],
        }, ensure_ascii=False), encoding='utf-8')
    result = evaluate_run(run, cases_path)
    assert result['run_id'] == 'synthetic'
    assert [(o['case_id'], o['status']) for o in result['observations']] == [
        ('X-1', 'equivalent'), ('X-2', 'inequivalent'), ('X-3', 'undecided')]
    assert (result['summary']['equivalent'], result['summary']['inequivalent'],
            result['summary']['undecided']) == (1, 1, 1)
    assert result['summary']['parts_but_inequivalent'] == 0


# --------------------------------------------------------------------------
# 守护断言:现有五条判据 / 历史磁带 / 报告口径
# --------------------------------------------------------------------------
def test_archived_inputs_match_the_fingerprints_the_tapes_recorded():
    """输入也按代归档：历史磁带记的那些输入指纹，必须能在归档里对上。

    缺了这一步，一份输入被就地改掉之后，拿它跑过的那一代产物就再也说不清、也回放不出来
    —— 2026-12-11 的语义层就是这么丢的（`5aef8f24…`，只改了那两个文件、没有留档）。
    """
    assert sha256_tree(ARCHIVED_INDEX) ==         '04d5f0a2c77e8ffa43515b5d8839529a409417cbf6295eeafd856f1cc9a4a6d4'
    archived_layer = ROOT / 'docs/archive/semantic_schema-2026-12-11'
    assert sha256_tree(archived_layer) ==         'ea41b75c4c239feee1157e5a9f0a13c875b33641d9f7b54ab86ba97bf5e4df7f'


def test_existing_five_criteria_values_are_frozen_on_fair_tapes():
    """同一份公平磁带:grade 全量逐值一致,现场重算也一致,没有多出 t3 字段。"""
    assert _grade_digest() == GRADE_DIGEST
    # 用收口前的标准答案重算 grade:这三条磁带就是在那版上录的。
    cases = {c['id']: c for c in _json(HISTORICAL_CASES)}
    for run in FAIR_RUNS.values():
        manifest = _json(run / 'manifest.json')
        assert manifest['options']['fair_context'] is True
        # 磁带是拿 2026-12-09 那份缓存录的；12-11 重建过缓存，活缓存指纹已变，
        # 所以这里比对的是归档下来的那一份（`04d5f0a2…`）。
        assert (manifest['options']['retrieval_index_sha256']
                == sha256_tree(ARCHIVED_INDEX))
        summary = _json(run / 'summary.json')
        assert all('t3' not in cfg for cfg in summary.values())
        for path in sorted(run.rglob('*.json')):
            if path.name in ('manifest.json', 'summary.json'):
                continue
            trace = _json(path)
            grade = trace['grade']
            assert 't3' not in grade
            assert set(grade) == {'schema', 't1', 't2', 't4',
                                  'targeted_ok', 'key_elements'}
            assert grade == grade_case(cases[trace['case_id']], trace)


def test_historical_tapes_replay_status_is_exactly_what_is_known(tmp_path):
    """两批历史磁带现在能回放到什么程度：一条清楚断言，不含糊也不假装没事。

    事实分两半（2026-12-11 复核）：
      · `official-2026-12-08-unified`（`--start broken`、`--context names`）**仍能回放**，
        trace 逐字节一致；唯一差异是 manifest 的 `semantic_root_sha256` —— 那是输入指纹，
        语义层改过（旧层 `5aef8f24…` 无留档 → 新层 `ea41b75c…`，已归档）时它本来就该变。
      · `official-2026-12-10-fair-names`（`--fair-context`，依赖检索缓存）**回放不了**：
        `--context` 的表集合由缓存里的向量 / 精排分决定，而 12-11 重建过缓存
        （`04d5f0a2…` → `f6b6c1e5…`），选表一变 prompt 就变 → `CassetteMiss`。
        旧缓存与旧层是一对，两者都没有同时留档，所以这一代无法复现。
    磁带本身完好：两批都与各自 manifest 记的 `cassette_sha256` 逐字节一致。
    哪天真按 trace 里记的 prompt 回放（或旧层/旧缓存重现），这一条会转红。
    """
    for rid, argv, replays in (
        ('official-2026-12-08-unified',
         ['--mode', 'replay', '--run-id', 'official-2026-12-08-unified',
          '--config', 'all', '--cases', str(HISTORICAL_CASES),
          '--prompts', str(ROOT / 'prompts'), '--cassettes', str(ROOT / 'cassettes'),
          '--out', str(tmp_path / 'out'), '--semantic-root', str(ROOT / 'semantic_schema'),
          '--dialect', 'hive', '--emit', 'catalog',
          '--start', 'broken', '--grade', '--rounds', '4'], True),
        ('official-2026-12-10-fair-names',
         ['--mode', 'replay', '--run-id', 'official-2026-12-10-fair-names',
          '--config', 'all', '--cases', str(HISTORICAL_CASES),
          '--prompts', str(ROOT / 'prompts'), '--cassettes', str(ROOT / 'cassettes'),
          '--out', str(tmp_path / 'out'), '--semantic-root', str(ROOT / 'semantic_schema'),
          '--dialect', 'hive', '--emit', 'catalog', '--start', 'generate',
          '--grade', '--rounds', '4', '--context', 'names', '--fair-context',
          '--retrieval-index', str(INDEX), '--top-n', '12',
          '--rerank-weight', '0.5', '--prior-weight', '1.0',
          '--prior-questions', str(QUESTIONS), '--column-desc-budget', '800'], False),
    ):
        committed = ROOT / 'traces' / rid
        manifest = _json(committed / 'manifest.json')
        cassette = ROOT / 'cassettes' / f'{rid}.jsonl'
        assert sha256_tree(cassette) == manifest['cassette_sha256'], rid
        code = main(argv)
        assert code == (0 if replays else 1), rid
        if not replays:
            assert not (tmp_path / 'out' / rid).exists(), rid
            continue
        replayed = tmp_path / 'out' / rid
        assert {p.relative_to(replayed).as_posix() for p in replayed.rglob('*.json')} ==                {p.relative_to(committed).as_posix() for p in committed.rglob('*.json')}
        # 不复比 trace 内容:这批 12-08 的 `grade` 是更老的判分器版本(`schema 2`、
        # 没有 `key_elements`),今天的判分器回放必然多出 `key_elements`。
        left, right = _json(committed / 'manifest.json'), _json(replayed / 'manifest.json')
        assert left.pop('mode') == 'record' and right.pop('mode') == 'replay'
        left.pop('semantic_root_sha256')
        right.pop('semantic_root_sha256')
        assert left == right
    # 磁带内容里不该出现尺子的痕迹（与层无关，照旧守）。
    for rid in ('official-2026-12-08-unified', 'official-2026-12-10-fair-names'):
        for path in sorted((ROOT / 'traces' / rid).rglob('*.json')):
            assert 't3' not in _json(path)


def test_report_states_ruler_gate_unimplemented_half_and_r018():
    """报告口径、三档实测值与 R-018 那一段都由现场重算得出(读收口前的标准答案)。"""
    results = [evaluate_run(run, HISTORICAL_CASES) for run in FAIR_RUNS.values()]
    text = build_report(results, cases_count=31)
    for r in results:
        assert r['run_id'] in text
        assert f'{r["summary"]["equivalent"]} | {r["summary"]["inequivalent"]}' in text
        assert f'差 {r["summary"]["gap"]} 条' in text
    assert '零件齐但语义不等价' in text
    assert '严格结构相等' in text and "case['fixed_sql']" in text
    assert '未判定' in text and '干扰题漂移' in text and '未实现' in text
    assert '这不是生成优化结论' in text
    # 收口前基线:这一段报的是「冲突事实」,并逐档量化冲突范围。
    assert DEPRECATED_TABLE in text and '冲突事实（尚未收口的基线）' in text
    assert 'distractor_sql' in text


def test_report_records_the_r018_closure_on_the_new_standard_answers():
    """收口之后同一份报告改说「已收口」,且三档的数字一个不变(裁决没有翻转)。"""
    historical = [evaluate_run(run, HISTORICAL_CASES) for run in FAIR_RUNS.values()]
    current = [evaluate_run(run, CASES) for run in FAIR_RUNS.values()]
    text = build_report(current, cases_count=31)
    assert '本轮已收口' in text and '已无一处用停更表' in text
    assert '冲突事实（尚未收口的基线）' not in text
    assert 'R-018 未收口基线' in text          # 版本边界写清
    for before, after in zip(historical, current):
        assert before['summary']['equivalent'] == after['summary']['equivalent']
        assert before['summary']['inequivalent'] == after['summary']['inequivalent']
        assert before['summary']['undecided'] == after['summary']['undecided']
        audited = _audit_r018([after])[after['run_id']]
        assert audited['golden_cases'] == []   # 新标准答案里没有停更表

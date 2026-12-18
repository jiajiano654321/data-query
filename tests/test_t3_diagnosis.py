# tests/test_t3_diagnosis.py
# ---------------------------------------------------------------------------
# T3 扣分归类诊断(repair_lab/t3_diagnosis.py)的离线测试:
#   1) 三摞各至少一条正例,以及「只差别名」「换表」「BETWEEN 改写」三个边界;
#   2) 每条 inequivalent 只落一摞、带可核对的片段与白话依据;undecided 不进三摞;
#   3) 守护断言:同一批观测的 status / 等价率 / reason 改动前后逐值一致;
#   4) 报告口径:三摞条数与占比、按档 × A/B/C、按题去重、R-018 单列、非达标结论。
# 不联网、不录 LLM、不写仓库内文件(--out 一律指向 tmp_path)。
# ---------------------------------------------------------------------------
import hashlib
import json
from pathlib import Path

from repair_lab import t3
from repair_lab import t3_diagnosis as diag

ROOT = Path(__file__).parent.parent
# 冻结的历史断言一律读**归档快照**：三条公平磁带是用那一版标准答案录的、
# 也是用那一版判的。R-018 收口之后 cases/s2gs_official.json 换了内容，
# 若这里改读新文件，下面这些逐值守护就会变成「改标准答案顺带改守护」，
# 而不是「标准答案改了、历史仍然可复现」。快照与录制当时的指纹一致，
# 见 tests/test_r018_closure.py。
HISTORICAL_CASES = ROOT / 'cases/archive/s2gs_official.r018-unclosed.json'
FAIR_RUNS = {ctx: ROOT / 'traces' / f'official-2026-12-10-fair-{ctx}'
             for ctx in ('names', 'rich', 'select')}
# 归类前在三条公平磁带上冻结的裁决指纹:run-id + summary 全量 + 每条观测的
# (case_id, config, status, equivalent, reason) 逐条 json dumps(sort_keys)。
VERDICT_DIGEST = 'fbdcdff60dc927b046b0367e4e728d5e26ecc06555603c9fcbe5074f727c987d'
EQUIVALENT_SQL = {
    'golden': "SELECT COUNT(*) FROM t WHERE dt='20261001' AND c='x'",
    'final': "SELECT COUNT(*) FROM t WHERE dt='20261001' AND c='x'",
}


def _verdict_digest():
    h = hashlib.sha256()
    for run in FAIR_RUNS.values():
        r = t3.evaluate_run(run, HISTORICAL_CASES)
        h.update(r['run_id'].encode())
        h.update(json.dumps(r['summary'], sort_keys=True, ensure_ascii=False).encode())
        for o in r['observations']:
            h.update(json.dumps({k: o[k] for k in
                                 ('case_id', 'config', 'status', 'equivalent', 'reason')},
                                sort_keys=True, ensure_ascii=False).encode())
    return h.hexdigest()


def _results():
    return [diag.diagnose_run(run, HISTORICAL_CASES, arm)
            for arm, run in FAIR_RUNS.items()]


def _ineq(results):
    return [o for r in results for o in r['observations']
            if o['status'] == 'inequivalent']


# --------------------------------------------------------------------------
# 三摞正例与三个边界
# --------------------------------------------------------------------------
def test_layout_only_bucket_on_alias_only_pair():
    """边界「只差别名」:judge 仍判 inequivalent,诊断落白扣的,证据里读到别名。"""
    golden = "SELECT COUNT(*) AS n FROM t WHERE dt='20261001'"
    final = golden.replace(' AS n', '')
    assert t3.judge(golden, final)['status'] == 'inequivalent'
    out = diag.classify(golden, final)
    assert out['bucket'] == 'layout_only' and out['bucket_label'] == '白扣的'
    assert out['reason_code'] == 'projection_alias'
    assert out['diffs'][0]['golden'] == 'n'
    assert out['diffs'][0]['final'] == diag.EMPTY
    assert '投影别名' in out['note'] and '意思没变' in out['note']

    # 另一条白扣的正例:WHERE 整体冗余括号(保守尺子的已知假阴性)。
    paren_g = 'SELECT * FROM t WHERE (a=1 AND b=2)'
    paren_f = 'SELECT * FROM t WHERE a=1 AND b=2'
    assert t3.judge(paren_g, paren_f)['status'] == 'inequivalent'
    paren = diag.classify(paren_g, paren_f)
    assert paren['bucket'] == 'layout_only'
    assert paren['reason_code'] == 'boolean_paren'

    # 空白 / 大小写 / 分号 / AND 条件顺序已被 judge() 归一吸收,根本不在 inequivalent 里。
    g = "SELECT COUNT(*) FROM t WHERE a=1 AND b=2;"
    for sql in (g.lower(), g.rstrip(';'), '  SELECT  COUNT(*)  FROM t WHERE a=1 AND b=2 ',
                g.replace('a=1 AND b=2', 'b=2 AND a=1')):
        assert t3.judge(g, sql)['status'] == 'equivalent'


def test_material_bucket_on_table_change():
    """边界「换表」:真该扣的,且依据只陈述文本里读得到的结构差异。"""
    golden = 'SELECT COUNT(*) FROM t'
    final = 'SELECT COUNT(*) FROM t2'
    assert t3.judge(golden, final)['status'] == 'inequivalent'
    out = diag.classify(golden, final)
    assert out['bucket'] == 'material' and out['bucket_label'] == '真该扣的'
    assert out['reason_code'] == 'table_changed'
    assert out['diffs'][0]['golden'] == 't' and out['diffs'][0]['final'] == 't2'
    assert '表' in out['note']

    # 换列 / 换聚合 / 漏条件 / 日期字面量格式不同也都是真该扣的。
    variants = [
        ("SELECT a FROM t", 'SELECT b FROM t', 'column_changed'),
        ('SELECT COUNT(*) FROM t', 'SELECT MAX(a) FROM t', 'aggregate_changed'),
        ("SELECT * FROM t WHERE a=1 AND b=2", 'SELECT * FROM t WHERE a=1',
         'condition_changed'),
        ("SELECT * FROM t WHERE dt BETWEEN '20260801' AND '20261030'",
         "SELECT * FROM t WHERE dt BETWEEN '2026-08-01' AND '2026-10-30'",
         'predicate_literal'),
    ]
    for g, f, code in variants:
        assert t3.judge(g, f)['status'] == 'inequivalent'
        result = diag.classify(g, f)
        assert result['bucket'] == 'material', (f, result)
        assert code in [x['code'] for x in result['diffs']]
    # 不靠外部知识断言数据里有没有这种日期,只说字面量不同。
    assert '只陈述结构差异' in diag.classify(*variants[-1][:2])['note']


def test_uncertain_bucket_on_between_and_other_rewrites():
    """边界「BETWEEN 改写」及另两种改写:只登记不裁决,落说不清的。"""
    cases = [
        ("SELECT COUNT(*) FROM t WHERE dt BETWEEN '20260801' AND '20261030'",
         "SELECT COUNT(*) FROM t WHERE dt >= '20260801' AND dt <= '20261030'",
         'between_vs_bounds'),
        ('SELECT COUNT(*) FROM t', 'SELECT COUNT(1) FROM t', 'count_literal_rewrite'),
        ("SELECT COUNT(*) FROM a, b WHERE a.id = b.id AND a.mt='202605'",
         "SELECT COUNT(*) FROM a JOIN b ON a.id = b.id WHERE a.mt='202605'",
         'comma_join_vs_on'),
        ('SELECT a.did FROM a', 'SELECT did FROM a', 'qualifier_rewrite'),
    ]
    for g, f, code in cases:
        assert t3.judge(g, f)['status'] == 'inequivalent'
        out = diag.classify(g, f)
        assert out['bucket'] == 'uncertain' and out['bucket_label'] == '说不清的', (f, out)
        assert out['reason_code'] == code
        assert diag.REWRITE_NOTE in out['note']
        assert all(x['hint'] != 'material' for x in out['diffs'])
        assert all(x['golden'] and x['final'] for x in out['diffs'])
    # 改写 + 一处明确漏条件 → 仍是真该扣的(每条只落一摞)。
    g = ("SELECT COUNT(DISTINCT country) AS country_cnt FROM t "
         "WHERE country IS NOT NULL AND dt BETWEEN '20260801' AND '20261030'")
    f = ("SELECT COUNT(DISTINCT country) FROM t "
         "WHERE dt >= '20260801' AND dt <= '20261030'")
    mixed = diag.classify(g, f)
    assert mixed['bucket'] == 'material'
    assert 'between_vs_bounds' in [x['code'] for x in mixed['diffs']]
    assert 'condition_changed' in [x['code'] for x in mixed['diffs']]


# --------------------------------------------------------------------------
# 三档真实数据:只归类 inequivalent、依据可核对、R-018 是叠加标记
# --------------------------------------------------------------------------
def test_every_inequivalent_has_one_bucket_and_readable_evidence():
    """258 条 inequivalent 每条只落一摞,且片段来自两条 SQL 的文本。"""
    results = _results()
    obs = _ineq(results)
    assert len(obs) == 258
    assert [sum(o['status'] == 'inequivalent' for o in r['observations'])
            for r in results] == [90, 84, 84]
    for r in results:
        counts = diag._bucket_counts(r['observations'])
        assert sum(counts.values()) == len(diag._ineq(r['observations']))
        assert counts['layout_only'] == (6 if r['arm'] == 'select' else 0)
        assert counts['uncertain'] == 0
        assert counts['material'] == (78 if r['arm'] == 'select'
                                      else 84 if r['arm'] == 'rich' else 90)
    for o in obs:
        d = o['diagnosis']
        assert d['bucket'] in diag.BUCKETS and isinstance(d['bucket'], str)
        assert d['bucket_label'] == diag.BUCKET_LABELS[d['bucket']]
        assert d['diffs'] and d['note'] and d['reason_code']
        assert d['reason_code'] == d['diffs'][0]['code']
        for x in d['diffs']:
            assert set(x) == {'group', 'code', 'hint', 'golden', 'final', 'detail'}
            assert x['code'] and x['golden'] and x['final'] and x['detail']
            assert x['hint'] in ('layout', 'rewrite', 'material', 'unknown')
        # 片段是两条 SQL 重新解析后 sqlglot 节点渲染出来的原文(可现场复核),
        # 而不是猜出来的描述;删掉截断符后必须能在整条 SQL 的渲染文本里找到。
        g = diag._snip(diag._parse(o['golden_sql']))
        f = diag._snip(diag._parse(o['final_sql']))
        for x in d['diffs']:
            assert x['golden'] == diag.EMPTY or x['golden'].rstrip('…') in g
            assert x['final'] == diag.EMPTY or x['final'].rstrip('…') in f
    # 只给 inequivalent 加字段,其它状态一个不动。
    for r in results:
        for o in r['observations']:
            if o['status'] != 'inequivalent':
                assert 'diagnosis' not in o and 'r018' not in o
        assert r['summary']['undecided'] == 0
        assert r['summary']['undecided_cases'] == []


def test_r018_is_an_overlay_not_a_fourth_bucket():
    """那条历史批次上:3 题 × 3 配置 = 9 观测打叠加标记,仍落在三摞之一。"""
    results = _results()
    snapshot = json.loads(HISTORICAL_CASES.read_bytes())
    expected = set(diag.r018_cases(snapshot))
    assert expected == {'S2-20', 'S2-21', 'S2-28'}
    for r in results:
        flagged = [o for o in diag._ineq(r['observations']) if o['r018']]
        assert len(flagged) == 9
        assert {o['case_id'] for o in flagged} == expected
        assert all(o['diagnosis']['bucket'] in diag.BUCKETS for o in flagged)
    assert expected not in diag.BUCKETS
    assert len(diag.BUCKETS) == 3


def test_diagnose_run_keeps_verdict_values_exactly():
    """守护断言:同一批观测的 status / 等价率 / reason 改动前后逐值一致。"""
    assert _verdict_digest() == VERDICT_DIGEST
    frozen = {'names': (0.03225806451612903, 72, 3, 90, 0),
              'rich': (0.0967741935483871, 66, 9, 84, 0),
              'select': (0.0967741935483871, 66, 9, 84, 0)}
    for arm, run in FAIR_RUNS.items():
        before = t3.evaluate_run(run, HISTORICAL_CASES)
        after = diag.diagnose_run(run, HISTORICAL_CASES, arm)
        assert after['run_id'] == before['run_id']
        assert after['summary'] == before['summary']
        assert len(after['observations']) == len(before['observations'])
        for old, new in zip(before['observations'], after['observations']):
            assert {k: v for k, v in new.items()
                    if k not in ('diagnosis', 'r018')} == old
    for arm, values in frozen.items():
        s = diag.diagnose_run(FAIR_RUNS[arm], HISTORICAL_CASES, arm)['summary']
        assert (s['rate'], s['gap'], s['equivalent'], s['inequivalent'],
                s['undecided']) == values


# --------------------------------------------------------------------------
# 报告口径
# --------------------------------------------------------------------------
def test_report_has_counts_ratios_sections_and_diagnosis_only_claim():
    """三摞条数与占比、按档 × A/B/C、去重、零件齐、R-018、说不清的、undecided 全在。"""
    results = _results()
    text = diag.build_report(results, cases_count=31)
    for r in results:
        rows = r['observations']
        counts = diag._bucket_counts(rows)
        n = len(diag._ineq(rows))
        assert r['run_id'] in text
        for bucket in diag.BUCKETS:
            assert f'| {counts[bucket]} |' in text
            assert diag._pct(counts[bucket], n) in text
        for config in diag.CONFIGS:
            c = diag._bucket_counts([o for o in rows if o['config'] == config])
            assert f'| {r["arm"]} | {config} | 30 |' in text or \
                   f'| {r["arm"]} | {config} | 28 |' in text
            assert all(f'{c[b]}' in text for b in diag.BUCKETS)
    for heading in ('## 1. 三摞口径', '## 2. 三档各自三摞条数与占比',
                    '## 3. 按档 × A/B/C 配置分开报', '## 4. 按题去重口径',
                    '## 5. 「零件齐但语义不等价」落在哪一摞',
                    '## 6. 说不清的：只登记，不裁决', '## 7. 白扣的：只差排版',
                    '## 8. R-018 叠加标记', '## 9. 附录', '## 10. 复核方式与边界'):
        assert heading in text
    assert '这是诊断不是达标结论' in text
    assert diag.REWRITE_NOTE in text and '需要人工或后续等价改写规则才能判' in text
    assert '不进任何达标计算' in text and '不是第四摞' in text
    assert '不是模型答错' in text and '观测不是 93 个独立样本' in text
    assert 'undecided` 独立列出' in text
    assert '零件齐但语义不等价' in text
    assert '另有**伴随的疑似等价改写特征**' in text
    assert '- names：90 条观测 → 37 个唯一' in text
    assert '- rich：84 条观测 → 36 个唯一' in text
    assert '- select：84 条观测 → 36 个唯一' in text
    for cid in diag.r018_cases(json.loads(HISTORICAL_CASES.read_bytes())):
        assert cid in text
    # 附录:258 行,每行都有题号 / 配置 / 摞 / 两侧片段 / 白话说明。
    appendix = text.split('## 9. 附录', 1)[1]
    rows = [line for line in appendix.splitlines() if line.startswith('| S2-')]
    assert len(rows) == 258
    assert all(len(row.split(' | ')) == 7 for row in rows)
    for o in _ineq(results):
        d = o['diagnosis']
        assert f'| {o["case_id"]} | {o["config"]} | {d["bucket_label"]} |' in text
    # 明确的非结论口径:不写达标 / 上下文高下 / 还差几道题。
    for banned in ('未达 ≥ 80%', '差 72 条', '哪档上下文更好', '模型还差几道题'):
        assert banned not in text


def test_main_writes_only_the_new_report_path_and_is_deterministic(tmp_path):
    """命令行只写 --out 指定的新报告,重跑逐字节一致。"""
    out = tmp_path / 'report.md'
    argv = ['--cases', str(HISTORICAL_CASES)]
    for run in FAIR_RUNS.values():
        argv += ['--run', str(run)]
    argv += ['--out', str(out)]
    assert diag.main(argv) == 0
    first = out.read_bytes()
    assert diag.main(argv) == 0
    assert out.read_bytes() == first
    assert first == diag.build_report(_results(), cases_count=31).encode('utf-8')

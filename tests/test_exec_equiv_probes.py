from exec_lab import probes


S1 = "SELECT scene, SUM(active_cnt) FROM dwd_szlm_did_ip_di WHERE dt BETWEEN '20260731' AND '20260806' GROUP BY scene"
S3 = "SELECT COUNT(DISTINCT country) FROM dwd_device_history_track_di WHERE country IS NOT NULL AND dt BETWEEN '20260801' AND '20261030'"
S10 = "SELECT t.did FROM dwd_device_history_track_di t LEFT JOIN dim_did_info_kudu d ON t.did = d.did"


def _names(sql):
    return {name for name, _ in probes.generate_probes(sql)}


def test_date_shift_generates_two_probes():
    names = _names(S1)
    assert 'date_plus1' in names and 'date_minus1' in names


def test_count_distinct_drop():
    out = dict(probes.generate_probes(S3))
    assert 'count_distinct_drop' in out
    assert 'DISTINCT' not in out['count_distinct_drop']


def test_where_conjunct_drop():
    out = dict(probes.generate_probes(S3))
    assert 'where_drop_0' in out


def test_join_swap():
    out = dict(probes.generate_probes(S10))
    assert 'join_swap' in out
    assert 'LEFT JOIN' not in out['join_swap']


def test_discrimination_detects_planted_feature():
    from exec_lab import store
    con = store.connect(); store.build(con)
    # S2-03：COUNT(*) 里 country 有重复、且 COUNT(DISTINCT) 不同 → 有区分度
    d = probes.discrimination(con, S3, broken_sql=None)
    assert d['discriminating'] is True
    assert 'count_distinct_drop' in d['probes_hit']


def test_discrimination_reports_nondiscriminating_case():
    from exec_lab import store
    con = store.connect(); store.build(con)
    # 一条恒真的查询：任何扰动都不改结果 → 怎么写都对
    sql = 'SELECT 1'
    d = probes.discrimination(con, sql, broken_sql=None)
    assert d['discriminating'] is False
    assert d['probes_ran'] == 0  # 无法生成任何可跑探针 → 无法判定
    assert d['category'] == 'undetermined'


def test_join_swap_handles_explicit_inner():
    sql = 'SELECT t.did FROM dwd_device_history_track_di t INNER JOIN dim_did_info_kudu d ON t.did = d.did'
    out = dict(probes.generate_probes(sql))
    assert 'join_swap' in out
    assert 'LEFT INNER' not in out['join_swap']
    import sqlglot
    sqlglot.parse_one(out['join_swap'], read='hive')  # 产出必须可解析


def test_join_swap_four_common_shapes_stay_parseable():
    import sqlglot
    tpl = 'SELECT t.did FROM dwd_device_history_track_di t {j} dim_did_info_kudu d ON t.did = d.did'
    for join in ('JOIN', 'INNER JOIN', 'LEFT JOIN', 'LEFT OUTER JOIN'):
        out = dict(probes.generate_probes(tpl.format(j=join)))
        swapped = out['join_swap']
        assert 'LEFT INNER' not in swapped, (join, swapped)
        sqlglot.parse_one(swapped, read='hive')  # 四种常见形态都要能解析回去


def test_join_swap_cross_is_skipped():
    sql = 'SELECT t.did FROM dwd_device_history_track_di t CROSS JOIN dim_did_info_kudu d'
    assert 'join_swap' not in _names(sql)


def test_eight_digit_non_date_literal_does_not_raise():
    # 20260230 是合法 8 位串但不是合法日期：此前 ValueError 打破 generate_probes 不抛异常契约
    assert probes.generate_probes("SELECT '20260230'") == []


def test_discrimination_nondiscriminating_category():
    from exec_lab import store
    con = store.connect(); store.build(con)
    # 日期窗极宽、两个谓词恒真：丢哪个 conjunct、挪哪天结果都不变 → 怎么写都对
    sql = "SELECT COUNT(*) FROM dwd_device_history_track_di WHERE dt > '20000101' AND dt < '29990101'"
    d = probes.discrimination(con, sql, broken_sql=None)
    assert d['discriminating'] is False
    assert d['category'] == 'nondiscriminating'
    assert d['probes_ran'] == 4


def test_discrimination_golden_cannot_run():
    from exec_lab import store
    con = store.connect(); store.build(con)
    d = probes.discrimination(con, 'SELECT no_such_col FROM dwd_device_history_track_di', broken_sql=None)
    assert d['discriminating'] is False
    assert d['category'] == 'golden_cannot_run'
    assert d['golden_reason'].startswith('exec_error')


def test_discrimination_broken_sql_and_probes_cannot():
    from exec_lab import store
    con = store.connect(); store.build(con)
    # broken_sql 跑不动记进 probes_cannot；其余 AST 探针照跑、判定照出
    d = probes.discrimination(con, S3, broken_sql='SELECT FROM WHERE (')
    assert d['probes_cannot'][0][0] == 'broken'
    assert d['probes_cannot'][0][1].startswith('parse_error')
    assert d['discriminating'] is True
    assert 'count_distinct_drop' in d['probes_hit']

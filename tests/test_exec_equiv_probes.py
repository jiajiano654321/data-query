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

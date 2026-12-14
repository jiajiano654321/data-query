from exec_lab import judge


def test_row_multiset_ignores_row_order():
    v = judge.compare([(1,), (2,), (1,)], 1, [(2,), (1,), (1,)], 1)
    assert v['status'] == 'match'


def test_duplicate_rows_matter():
    v = judge.compare([(1,), (1,)], 1, [(1,)], 1)
    assert v['status'] == 'mismatch'


def test_column_count_mismatch():
    v = judge.compare([(1, 2)], 2, [(1,)], 1)
    assert v['status'] == 'mismatch'
    assert v['reason'].startswith('column_count')


def test_numeric_types_unified_and_tolerance():
    import decimal
    v = judge.compare([(4,)], 1, [(decimal.Decimal('4.0'),)], 1)
    assert v['status'] == 'match'


def test_null_is_a_sentinel_not_equal_to_empty_string():
    v = judge.compare([(None,)], 1, [('',)], 1)
    assert v['status'] == 'mismatch'


def test_run_one_exec_error_is_cannot_run():
    from exec_lab import store
    con = store.connect(); store.build(con)
    r = judge.run_one(con, 'SELECT no_such_col FROM dwd_device_history_track_di')
    assert r['status'] == 'cannot_run'
    assert r['reason'].startswith('exec_error')


def test_run_one_translate_error_is_cannot_run():
    from exec_lab import store
    con = store.connect(); con and store.build(con)
    r = judge.run_one(con, 'SELECT FROM WHERE (')
    assert r['status'] == 'cannot_run'
    assert r['reason'].startswith('parse_error')


def test_judge_case_matches_identical_sql():
    from exec_lab import store
    con = store.connect(); store.build(con)
    sql = "SELECT COUNT(DISTINCT country) FROM dwd_device_history_track_di WHERE country IS NOT NULL AND dt BETWEEN '20260801' AND '20261030'"
    r = judge.judge_case(con, sql, sql)
    assert r['status'] == 'match'
    assert r['rows'] == 1

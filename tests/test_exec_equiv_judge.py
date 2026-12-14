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
    con = store.connect(); store.build(con)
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


def test_nine_decimal_rounding_masks_only_sub_9_decimal_noise():
    assert judge.compare([(1.0000000001,)], 1, [(1.0,)], 1)['status'] == 'match'
    assert judge.compare([(1.00000001,)], 1, [(1.0,)], 1)['status'] == 'mismatch'


def test_identical_nan_results_match():
    nan = float('nan')
    assert judge.compare([(nan,)], 1, [(nan,)], 1)['status'] == 'match'
    assert judge.compare([(float('inf'),)], 1, [(float('inf'),)], 1)['status'] == 'match'


def test_huge_decimals_do_not_collapse_to_inf():
    import decimal
    a, b = decimal.Decimal('1e999'), decimal.Decimal('2e999')
    assert judge.compare([(a,)], 1, [(a,)], 1)['status'] == 'match'
    assert judge.compare([(a,)], 1, [(b,)], 1)['status'] == 'mismatch'


def test_judge_case_mismatch_and_cannot_run():
    from exec_lab import store
    con = store.connect(); store.build(con)
    gold = 'SELECT COUNT(*) FROM dwd_device_history_track_di'
    assert judge.judge_case(con, gold, 'SELECT 1')['status'] == 'mismatch'
    bad = judge.judge_case(con, gold, 'SELECT no_such_col FROM dwd_device_history_track_di')
    assert bad['status'] == 'cannot_run'
    assert bad['reason'].startswith('final:exec_error')

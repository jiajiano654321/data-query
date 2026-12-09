# tests/test_validate.py
from sql_compiler.parse import parse_sql
from sql_compiler.validate import validate_semantic


def _validate(sql, layer, opts, phase='validation'):
    ast, err = parse_sql(sql, opts, phase=phase)
    assert err is None, err
    return validate_semantic(ast, layer, opts)


def test_column_not_found_exact_json(min_layer, opts):
    _, out = _validate('SELECT amount FROM orders', min_layer, opts)
    assert out == {
        'ok': False,
        'phase': 'validation',
        'error': 'column_not_found',
        'message': '列 amount 不存在',
        'hints': {
            'missing': 'amount',
            'available': ['amt'],
            'suggestion': "did you mean 'amt'?",
            'found_in': ['other.amount'],
        },
    }


def test_column_nowhere_has_empty_found_in(min_layer, opts):
    _, out = _validate('SELECT zzzz FROM orders', min_layer, opts)
    assert out['error'] == 'column_not_found'
    assert out['hints']['found_in'] == []
    assert out['hints']['available'] == ['amt', 'customer_id', 'discount_amt', 'gross_revenue', 'name']
    assert 'suggestion' not in out['hints']


def test_ambiguous_column(min_layer, opts):
    _, out = _validate('SELECT name FROM orders o JOIN customers c', min_layer, opts)
    assert out['error'] == 'ambiguous_column'
    assert out['hints']['candidates'] == ['o.name', 'c.name']


def test_table_not_found(min_layer, opts):
    _, out = _validate('SELECT amt FROM orderz', min_layer, opts)
    assert out['error'] == 'table_not_found'
    assert 'orders' in out['hints']['available']


def test_star_is_allowed(min_layer, opts):
    _, out = _validate('SELECT * FROM orders', min_layer, opts)
    assert out is None


def test_cte_and_derived_table_columns(min_layer, opts):
    _, out = _validate('WITH x AS (SELECT amt FROM orders) SELECT amt FROM x', min_layer, opts)
    assert out is None
    _, out = _validate('SELECT amt FROM (SELECT amt FROM orders) d', min_layer, opts)
    assert out is None


def test_qualified_column_resolves_by_alias(min_layer, opts):
    analysis, out = _validate('SELECT o.amt FROM orders o JOIN customers c ON o.customer_id = c.id', min_layer, opts)
    assert out is None
    assert any(b.key == 'orders' for b in analysis.bindings.values())


def test_self_join_unsupported(min_layer, opts):
    _, out = _validate('SELECT a.amt FROM orders a JOIN orders b ON a.customer_id = b.customer_id', min_layer, opts)
    assert out['phase'] == 'validation'
    assert out['error'] == 'unsupported_syntax'
    assert out['hints']['model'] == 'orders'


def test_qualified_star_is_allowed(min_layer, opts):
    _, out = _validate('SELECT o.* FROM orders o', min_layer, opts)
    assert out is None


def test_unaliased_expression_subquery_rejects_unknown_column(min_layer, opts):
    _, out = _validate('SELECT zzzz FROM (SELECT SUM(amt) FROM orders) d', min_layer, opts)
    assert out['error'] == 'column_not_found'
    assert out['hints']['missing'] == 'zzzz'


def test_unaliased_expression_cte_rejects_unknown_column(min_layer, opts):
    _, out = _validate('WITH x AS (SELECT amt + 1 FROM orders) SELECT zzzz FROM x', min_layer, opts)
    assert out['error'] == 'column_not_found'


def test_projection_alias_in_order_by_and_group_by(min_layer, opts):
    _, out = _validate('SELECT amt AS a FROM orders ORDER BY a', min_layer, opts)
    assert out is None
    _, out = _validate('SELECT amt AS a FROM orders GROUP BY a', min_layer, opts)
    assert out is None


def test_scalar_subquery_in_order_by_does_not_skip_column_check(min_layer, opts):
    _, out = _validate('SELECT amt FROM orders ORDER BY (SELECT amt AS a, a FROM orders)', min_layer, opts)
    assert out['error'] == 'column_not_found'
    assert out['hints']['missing'] == 'a'


def test_star_over_empty_derived_output_rejects_unknown_column(min_layer, opts):
    _, out = _validate('SELECT zzzz FROM (SELECT * FROM (SELECT SUM(amt) FROM orders) d) e',
                       min_layer, opts)
    assert out['error'] == 'column_not_found'
    assert out['hints']['missing'] == 'zzzz'


def test_projection_alias_in_having(min_layer, opts):
    _, out = _validate('SELECT amt AS a FROM orders HAVING a > 0', min_layer, opts)
    assert out is None

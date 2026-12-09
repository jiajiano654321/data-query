# tests/test_expand_calc_view.py
from conftest import edit, expand_to_sql
from sql_compiler.models import Options
from sql_compiler.parse import parse_sql
from sql_compiler.expand import expand
from sql_compiler.validate import validate_physical


def test_calculated_column_in_select_where_group_by(min_layer, opts):
    sql, result = expand_to_sql(
        'SELECT net_revenue FROM orders WHERE net_revenue > 0 GROUP BY net_revenue', min_layer, opts)
    assert sql.count('(gross_revenue - tax)') == 3
    assert 'net_revenue' not in sql
    assert sum(t['kind'] == 'calculated_column' for t in result.trace) == 3


def test_view_becomes_subquery_with_calc_expanded(min_layer, opts):
    sql, result = expand_to_sql('SELECT customer_id, net_revenue FROM v_order_summary', min_layer, opts)
    assert 'AS v_order_summary' in sql
    assert '(gross_revenue - tax) AS net_revenue' in sql
    assert 't_order_info_2024' in sql
    assert any(t['kind'] == 'view' for t in result.trace)


def test_calc_column_cycle(opts, layer_builder):
    def mutate(dst):
        edit(dst / 'models' / 'orders' / 'metadata.yml',
             lambda d: d['columns'][-1].update(expression='net_revenue + tax'))
    loaded = layer_builder(mutate)
    assert not loaded.errors
    ast, err = parse_sql('SELECT net_revenue FROM orders', opts)
    assert err is None
    out = expand(ast, loaded.layer, opts)
    assert out.error['phase'] == 'expansion'
    assert out.error['error'] == 'calc_column_cycle'


def test_view_cycle(opts, layer_builder):
    def mutate(dst):
        edit(dst / 'views' / 'v_order_summary' / 'metadata.yml',
             lambda d: d.update(statement='SELECT customer_id FROM v_order_summary'))
    loaded = layer_builder(mutate)
    assert not loaded.errors
    ast, err = parse_sql('SELECT customer_id FROM v_order_summary', opts)
    assert err is None
    out = expand(ast, loaded.layer, opts)
    assert out.error['error'] == 'view_cycle'


def test_expansion_depth_exceeded(layer_builder):
    def mutate(dst):
        def fn(d):
            d['columns'].append({'name': 'net_revenue2', 'type': 'BIGINT',
                                 'is_calculated': True, 'expression': 'net_revenue + tax'})
            d['columns'].append({'name': 'net_revenue3', 'type': 'BIGINT',
                                 'is_calculated': True, 'expression': 'net_revenue2 + tax'})
        edit(dst / 'models' / 'orders' / 'metadata.yml', fn)
    loaded = layer_builder(mutate)
    assert not loaded.errors
    opts = Options(max_expansion_depth=1)
    ast, err = parse_sql('SELECT net_revenue3 FROM orders', opts)
    assert err is None
    out = expand(ast, loaded.layer, opts)
    assert out.error['error'] == 'expansion_depth_exceeded'


def test_cte_named_like_view_is_not_expanded(min_layer, opts):
    sql, result = expand_to_sql(
        'WITH v_order_summary AS (SELECT customer_id FROM orders) '
        'SELECT customer_id FROM v_order_summary', min_layer, opts)
    assert 'WITH v_order_summary AS (SELECT customer_id FROM t_order_info_2024)' in sql
    assert 'AS v_order_summary' not in sql
    assert not any(t['kind'] == 'view' for t in result.trace)
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, min_layer, opts) is None


def test_qualified_calc_column_keeps_source_alias(opts, layer_builder):
    def mutate(dst):
        def fn(d):
            d['columns'].append({'name': 'gross_revenue', 'type': 'BIGINT', 'is_calculated': False})
            d['columns'].append({'name': 'tax', 'type': 'BIGINT', 'is_calculated': False})
        edit(dst / 'models' / 'customers' / 'metadata.yml', fn)
    loaded = layer_builder(mutate)
    assert not loaded.errors
    sql, _ = expand_to_sql(
        'SELECT o.net_revenue FROM orders o JOIN customers c ON o.customer_id = c.id',
        loaded.layer, opts)
    assert '(o.gross_revenue - o.tax)' in sql
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, loaded.layer, opts) is None


def test_model_qualified_calc_expression_is_stripped(opts, layer_builder):
    def mutate(dst):
        edit(dst / 'models' / 'orders' / 'metadata.yml',
             lambda d: d['columns'][-1].update(expression='orders.gross_revenue - orders.tax'))
    loaded = layer_builder(mutate)
    assert not loaded.errors
    sql, _ = expand_to_sql('SELECT net_revenue FROM orders', loaded.layer, opts)
    assert '(gross_revenue - tax)' in sql
    assert 'orders.gross_revenue' not in sql
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, loaded.layer, opts) is None


def test_calc_alias_of_same_name_in_group_by_is_expanded(min_layer, opts):
    sql, _ = expand_to_sql(
        'SELECT net_revenue AS net_revenue FROM orders GROUP BY net_revenue', min_layer, opts)
    assert sql.count('(gross_revenue - tax)') == 2
    assert 'GROUP BY (gross_revenue - tax)' in sql
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, min_layer, opts) is None


def test_single_view_allowed_at_zero_depth(min_layer):
    opts = Options(max_expansion_depth=0)
    sql, result = expand_to_sql('SELECT customer_id FROM v_order_summary', min_layer, opts)
    assert 'AS v_order_summary' in sql
    assert 't_order_info_2024' in sql
    assert any(t['kind'] == 'view' for t in result.trace)
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, min_layer, opts) is None


def test_nested_views_respect_depth_limit(opts, layer_builder):
    def mutate(dst):
        v = dst / 'views' / 'v_outer'
        v.mkdir()
        (v / 'metadata.yml').write_text(
            "name: v_outer\nstatement: 'SELECT customer_id FROM v_order_summary'\n",
            encoding='utf-8')
    loaded = layer_builder(mutate)
    assert not loaded.errors
    deep = Options(max_expansion_depth=0)
    ast, err = parse_sql('SELECT customer_id FROM v_outer', deep)
    assert err is None
    out = expand(ast, loaded.layer, deep)
    assert out.error['error'] == 'expansion_depth_exceeded'


def test_view_cycle_precedes_depth_limit(opts, layer_builder):
    def mutate(dst):
        edit(dst / 'views' / 'v_order_summary' / 'metadata.yml',
             lambda d: d.update(statement='SELECT customer_id FROM v_order_summary'))
    loaded = layer_builder(mutate)
    assert not loaded.errors
    deep = Options(max_expansion_depth=0)
    ast, err = parse_sql('SELECT customer_id FROM v_order_summary', deep)
    assert err is None
    out = expand(ast, loaded.layer, deep)
    assert out.error['error'] == 'view_cycle'


def test_view_statement_cte_does_not_leak_into_outer_scope(opts, layer_builder):
    def mutate(dst):
        edit(dst / 'views' / 'v_order_summary' / 'metadata.yml',
             lambda d: d.update(statement='WITH orders AS '
                                          '(SELECT id AS customer_id FROM customers) '
                                          'SELECT customer_id FROM orders'))
    loaded = layer_builder(mutate)
    assert not loaded.errors
    sql, _ = expand_to_sql(
        'SELECT o.net_revenue, v.customer_id FROM orders o JOIN v_order_summary v '
        'ON o.customer_id = v.customer_id', loaded.layer, opts)
    assert 'FROM t_order_info_2024 AS o' in sql
    assert '(o.gross_revenue - o.tax)' in sql
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, loaded.layer, opts) is None


def test_order_by_calc_named_alias_is_not_expanded(min_layer, opts):
    sql, _ = expand_to_sql(
        'SELECT -net_revenue AS net_revenue FROM orders ORDER BY net_revenue',
        min_layer, opts)
    assert 'SELECT -(gross_revenue - tax) AS net_revenue' in sql
    assert 'ORDER BY net_revenue' in sql
    assert 'ORDER BY (gross_revenue - tax)' not in sql
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, min_layer, opts) is None


def test_order_by_alias_over_unrelated_column_is_not_expanded(min_layer, opts):
    sql, _ = expand_to_sql(
        'SELECT customer_id AS net_revenue FROM orders ORDER BY net_revenue',
        min_layer, opts)
    assert 'SELECT customer_id AS net_revenue' in sql
    assert 'ORDER BY net_revenue' in sql
    assert '(gross_revenue - tax)' not in sql
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, min_layer, opts) is None


def test_having_calc_named_alias_is_not_expanded(min_layer, opts):
    sql, _ = expand_to_sql(
        'SELECT SUM(net_revenue) AS net_revenue FROM orders HAVING net_revenue > 0',
        min_layer, opts)
    assert 'SUM((gross_revenue - tax)) AS net_revenue' in sql
    assert 'HAVING net_revenue > 0' in sql
    assert 'HAVING (gross_revenue - tax)' not in sql
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, min_layer, opts) is None


def test_order_by_alias_over_function_is_not_expanded(min_layer, opts):
    sql, _ = expand_to_sql(
        'SELECT ABS(net_revenue) AS net_revenue FROM orders ORDER BY net_revenue',
        min_layer, opts)
    assert 'ABS((gross_revenue - tax)) AS net_revenue' in sql
    assert 'ORDER BY net_revenue' in sql
    assert 'ORDER BY (gross_revenue - tax)' not in sql
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, min_layer, opts) is None

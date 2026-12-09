# tests/test_post_validate.py
from sql_compiler.parse import parse_sql
from sql_compiler.validate import validate_physical


def _physical(sql, layer, opts):
    ast, err = parse_sql(sql, opts, phase='post_validation')
    assert err is None, err
    return validate_physical(ast, layer, opts)


def test_residual_on_less_join(min_layer, opts):
    out = _physical('SELECT amt FROM t_order_info_2024 JOIN dim_customer', min_layer, opts)
    assert out['phase'] == 'post_validation'
    assert out['error'] == 'residual_semantic_reference'
    assert out['hints']['origin'] == 'relationship'


def test_residual_calculated_column(min_layer, opts):
    out = _physical('SELECT t_order_info_2024.net_revenue FROM t_order_info_2024', min_layer, opts)
    assert out['error'] == 'residual_semantic_reference'
    assert out['hints']['origin'] == 'calculated_column'


def test_residual_view_name(min_layer, opts):
    out = _physical('SELECT customer_id FROM v_order_summary', min_layer, opts)
    assert out['error'] == 'residual_semantic_reference'
    assert out['hints']['origin'] == 'view'


def test_unknown_physical_column(min_layer, opts):
    out = _physical('SELECT ghost FROM t_order_info_2024', min_layer, opts)
    assert out['error'] == 'physical_column_not_found'
    assert out['hints']['missing'] == 'ghost'


def test_unknown_physical_table(min_layer, opts):
    out = _physical('SELECT amt FROM ghost_table', min_layer, opts)
    assert out['error'] == 'physical_table_not_found'


def test_valid_physical_sql_passes(min_layer, opts):
    out = _physical('SELECT o.amt FROM t_order_info_2024 o JOIN dim_customer c ON o.customer_id = c.id', min_layer, opts)
    assert out is None


def test_view_output_alias_is_not_residual(min_layer, opts):
    # 视图展开后的合法形态:net_revenue 只是派生表输出别名,不是物理表上的计算列残留
    sql = ('SELECT net_revenue FROM (SELECT customer_id, '
           '(gross_revenue - tax) AS net_revenue FROM t_order_info_2024) AS v_order_summary')
    assert _physical(sql, min_layer, opts) is None


def test_qualified_alias_name_in_order_by_is_still_calc_residual(min_layer, opts):
    out = _physical('SELECT amt AS net_revenue FROM t_order_info_2024 '
                    'ORDER BY t_order_info_2024.net_revenue', min_layer, opts)
    assert out['error'] == 'residual_semantic_reference'
    assert out['hints']['origin'] == 'calculated_column'


def test_calc_alias_from_derived_table_with_join_is_not_residual(min_layer, opts):
    sql = ('SELECT net_revenue FROM (SELECT customer_id, '
           '(gross_revenue - tax) AS net_revenue FROM t_order_info_2024) d '
           'JOIN dim_customer c ON d.customer_id = c.id')
    assert _physical(sql, min_layer, opts) is None


def test_unqualified_calc_residual_with_two_physical_sources(min_layer, opts):
    out = _physical('SELECT net_revenue FROM t_order_info_2024 o '
                    'JOIN dim_customer c ON o.customer_id = c.id', min_layer, opts)
    assert out['error'] == 'residual_semantic_reference'
    assert out['hints']['origin'] == 'calculated_column'

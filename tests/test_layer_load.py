from sql_compiler.models import PhysicalTable


def test_load_min_layer(min_layer):
    layer = min_layer
    assert set(layer.models) == {'orders', 'customers', 'other'}
    assert layer.models['orders'].physical == PhysicalTable('demo_catalog', 'demo_schema', 't_order_info_2024')
    assert layer.models['orders'].physical_columns == frozenset({
        'amt', 'total_amt', 'discount_amt', 'gross_revenue', 'tax', 'customer_id', 'name'})
    assert set(layer.models['orders'].calculated) == {'net_revenue'}
    assert layer.models['orders'].calculated['net_revenue'].expression == 'gross_revenue - tax'
    assert len(layer.relationships) == 2
    assert 'v_order_summary' in layer.views
    assert layer.views['v_order_summary'].output_columns == frozenset({'customer_id', 'net_revenue'})
    assert layer.project_catalog == 'demo_catalog'
    assert layer.warnings == ()


def test_semantic_and_physical_catalogs(min_layer):
    sem = min_layer.semantic_columns()
    assert 'orders' in sem and 'v_order_summary' in sem
    phy = min_layer.physical_columns('bare')
    assert phy['t_order_info_2024'] == min_layer.models['orders'].physical_columns
    assert min_layer.physical_columns('schema')['demo_schema.dim_customer'] == frozenset({'id', 'name'})

# tests/test_layer_defects.py
from conftest import edit


def test_bad_calc_expression_is_layer_error(layer_builder):
    def mutate(dst):
        edit(dst / 'models' / 'orders' / 'metadata.yml',
             lambda d: d['columns'][-1].update(expression='missing_col + tax'))
    result = layer_builder(mutate)
    assert result.layer is None
    assert result.errors[0]['phase'] == 'layer'
    assert result.errors[0]['error'] == 'semantic_layer_error'


def test_bad_relationship_condition_is_layer_error(layer_builder):
    def mutate(dst):
        edit(dst / 'relationships.yml',
             lambda d: d['relationships'][0].update(condition='orders.missing = customers.id'))
    result = layer_builder(mutate)
    assert result.errors and result.errors[0]['phase'] == 'layer'


def test_view_statement_non_select_is_layer_error(layer_builder):
    def mutate(dst):
        edit(dst / 'views' / 'v_order_summary' / 'metadata.yml',
             lambda d: d.update(statement='DELETE FROM orders'))
    result = layer_builder(mutate)
    assert result.errors and result.errors[0]['phase'] == 'layer'


def test_duplicate_calc_and_physical_name_is_layer_error(layer_builder):
    def mutate(dst):
        def fn(d):
            d['columns'].append({'name': 'net_revenue', 'type': 'BIGINT', 'is_calculated': False})
        edit(dst / 'models' / 'orders' / 'metadata.yml', fn)
    result = layer_builder(mutate)
    assert result.errors and result.errors[0]['phase'] == 'layer'


def test_missing_views_dir_is_allowed(layer_builder):
    import shutil
    def mutate(dst):
        shutil.rmtree(dst / 'views')
    result = layer_builder(mutate)
    assert not result.errors
    assert result.layer.views == {}

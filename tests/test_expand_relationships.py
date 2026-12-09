# tests/test_expand_relationships.py
import json

from conftest import edit, expand_to_sql
from sql_compiler.expand import expand
from sql_compiler.models import Options
from sql_compiler.parse import parse_sql
from sql_compiler.validate import validate_physical


def test_on_less_join_gets_relationship_on(min_layer, opts):
    sql, result = expand_to_sql('SELECT o.amt FROM orders o JOIN customers c', min_layer, opts)
    assert 'ON o.customer_id = c.id' in sql
    assert any(t['kind'] == 'relationship' for t in result.trace)


def test_no_alias_uses_physical_table_qualifiers(min_layer, opts):
    sql, _ = expand_to_sql('SELECT amt FROM orders JOIN customers', min_layer, opts)
    assert 'ON t_order_info_2024.customer_id = dim_customer.id' in sql


def test_three_emit_modes_keep_explicit_aliases(min_layer):
    for emit in ('bare', 'schema', 'catalog'):
        sql, _ = expand_to_sql('SELECT o.amt FROM orders o JOIN customers c',
                               min_layer, Options(emit=emit))
        assert 'ON o.customer_id = c.id' in sql, (emit, sql)


def test_explicit_on_is_untouched(min_layer, opts):
    sql, result = expand_to_sql(
        'SELECT o.amt FROM orders o JOIN customers c ON o.name = c.name', min_layer, opts)
    assert 'ON o.name = c.name' in sql
    assert not any(t['kind'] == 'relationship' for t in result.trace)


def test_relationship_not_found(opts, layer_builder):
    def mutate(dst):
        edit(dst / 'relationships.yml', lambda d: d['relationships'].pop(0))
    loaded = layer_builder(mutate)
    assert not loaded.errors
    ast, err = parse_sql('SELECT o.amt FROM orders o JOIN customers c', opts)
    assert err is None
    out = expand(ast, loaded.layer, opts)
    assert out.error['phase'] == 'expansion'
    assert out.error['error'] == 'relationship_not_found'
    assert 'other_customers' in str(out.error['hints']['available_relationships'])


def test_relationship_ambiguous(opts, layer_builder):
    def mutate(dst):
        def fn(d):
            d['relationships'].append({
                'name': 'orders_customers_secondary',
                'models': ['orders', 'customers'],
                'join_type': 'MANY_TO_ONE',
                'condition': 'orders.name = customers.name',
            })
        edit(dst / 'relationships.yml', fn)
    loaded = layer_builder(mutate)
    assert not loaded.errors
    ast, err = parse_sql('SELECT o.amt FROM orders o JOIN customers c', opts)
    assert err is None
    out = expand(ast, loaded.layer, opts)
    assert out.error['error'] == 'relationship_ambiguous'
    assert len(out.error['hints']['candidates']) == 2


def test_chained_joins_only_match_sources_introduced_before_each_join(min_layer, opts):
    sql, result = expand_to_sql(
        'SELECT o.amt FROM orders o JOIN customers c JOIN other x', min_layer, opts)
    assert 'ON o.customer_id = c.id' in sql
    assert 'ON c.id = x.customer_id' in sql
    assert sum(t['kind'] == 'relationship' for t in result.trace) == 2
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, min_layer, opts) is None


def test_using_join_is_not_rewritten(min_layer, opts):
    sql, result = expand_to_sql(
        'SELECT o.amt FROM orders o JOIN customers c USING (name)', min_layer, opts)
    assert 'USING (name)' in sql
    assert not any(t['kind'] == 'relationship' for t in result.trace)
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, min_layer, opts)['error'] == 'residual_semantic_reference'


def test_derived_table_right_source_has_consistent_hints(min_layer, opts):
    ast, err = parse_sql(
        'SELECT o.amt FROM orders o JOIN (SELECT id, customer_id FROM customers) c', opts)
    assert err is None
    out = expand(ast, min_layer, opts)
    assert out.error['error'] == 'relationship_not_found'
    hints = out.error['hints']
    assert hints['right']
    assert 'left' in hints and 'suggestion' in hints and 'available_relationships' in hints
    assert json.loads(json.dumps(out.error, ensure_ascii=False)) == out.error


def test_reversed_relationship_condition_keeps_on_direction(opts, layer_builder):
    def mutate(dst):
        edit(dst / 'relationships.yml',
             lambda d: d['relationships'][0].update(
                 condition='customers.id = orders.customer_id'))
    loaded = layer_builder(mutate)
    assert not loaded.errors
    sql, _ = expand_to_sql('SELECT o.amt FROM orders o JOIN customers c', loaded.layer, opts)
    assert 'ON o.customer_id = c.id' in sql

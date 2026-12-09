import sqlglot
from sqlglot import exp

from conftest import expand_to_sql
from sql_compiler.models import Options
from sql_compiler.parse import parse_sql
from sql_compiler.validate import validate_physical


def _emit_and_revalidate(model_sql, layer, emit):
    opts = Options(emit=emit)
    sql, _ = expand_to_sql(model_sql, layer, opts)
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None, err2
    assert validate_physical(ast2, layer, opts) is None
    return sql


def test_emit_bare(min_layer):
    sql = _emit_and_revalidate('SELECT amt FROM orders', min_layer, 'bare')
    assert 'FROM t_order_info_2024' in sql
    assert isinstance(sqlglot.parse_one(sql, read='hive'), exp.Select)


def test_emit_schema(min_layer):
    sql = _emit_and_revalidate('SELECT amt FROM orders', min_layer, 'schema')
    assert 'FROM demo_schema.t_order_info_2024' in sql
    assert 'demo_catalog' not in sql


def test_emit_catalog(min_layer):
    sql = _emit_and_revalidate('SELECT amt FROM orders', min_layer, 'catalog')
    assert 'FROM demo_catalog.demo_schema.t_order_info_2024' in sql


def test_alias_is_preserved(min_layer):
    sql = _emit_and_revalidate('SELECT o.amt FROM orders o', min_layer, 'schema')
    assert 'AS o' in sql
    assert 'o.amt' in sql


def test_expansion_trace_has_table_mapping(min_layer, opts):
    _, result = expand_to_sql('SELECT amt FROM orders', min_layer, opts)
    assert result.trace == [{'kind': 'table', 'from': 'orders', 'to': 't_order_info_2024'}]


def test_cte_named_like_model_still_expands_definition_body(min_layer, opts):
    sql = 'WITH orders AS (SELECT amt FROM orders) SELECT amt FROM orders'
    out, result = expand_to_sql(sql, min_layer, opts)
    assert 'WITH orders AS (SELECT amt FROM t_order_info_2024)' in out
    assert result.trace == [{'kind': 'table', 'from': 'orders', 'to': 't_order_info_2024'}]
    ast2, err2 = parse_sql(out, opts, phase='post_validation')
    assert err2 is None
    assert validate_physical(ast2, min_layer, opts) is None

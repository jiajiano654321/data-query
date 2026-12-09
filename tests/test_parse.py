# tests/test_parse.py
from sqlglot import exp

from sql_compiler.parse import parse_sql


def test_parse_valid_select(opts):
    ast, err = parse_sql('SELECT amt FROM orders WHERE amt > 1', opts)
    assert err is None
    assert isinstance(ast, exp.Select)


def test_parse_error(opts):
    ast, err = parse_sql('SELECT FROM', opts)
    assert ast is None
    assert err['ok'] is False
    assert err['phase'] == 'parse'
    assert err['error'] == 'parse_error'


def test_multi_statement_unsupported(opts):
    _, err = parse_sql('SELECT 1; SELECT 2', opts)
    assert err['error'] == 'unsupported_syntax'
    assert err['phase'] == 'parse'


def test_union_unsupported(opts):
    _, err = parse_sql('SELECT amt FROM orders UNION SELECT amt FROM other', opts)
    assert err['error'] == 'unsupported_syntax'


def test_cross_join_unsupported(opts):
    _, err = parse_sql('SELECT * FROM orders CROSS JOIN customers', opts)
    assert err['error'] == 'unsupported_syntax'


def test_implicit_join_keeps_boolean_true(opts):
    ast, err = parse_sql('SELECT * FROM orders JOIN customers', opts)
    assert err is None
    on = ast.args['joins'][0].args['on']
    assert isinstance(on, exp.Boolean) and on.this is True


def test_nested_union_in_cte_unsupported(opts):
    _, err = parse_sql('WITH c AS (SELECT 1 UNION SELECT 2) SELECT * FROM c', opts)
    assert err['error'] == 'unsupported_syntax'
    assert err['hints']['statement_types'] == ['Union']


def test_phase_propagates(opts):
    _, err = parse_sql('DELETE FROM t', opts, phase='post_validation')
    assert err['phase'] == 'post_validation'


def test_unclosed_quote_is_parse_error(opts):
    ast, err = parse_sql("SELECT 'abc", opts)
    assert ast is None
    assert err['phase'] == 'parse'
    assert err['error'] == 'parse_error'

# tests/test_compiler.py
import json

from conftest import edit
from sql_compiler.compiler import compile_sql
from sql_compiler.models import Options


def test_user_example_error(min_layer, opts):
    out = compile_sql('SELECT amount FROM orders', min_layer, opts)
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


def test_parse_error_short_circuits(min_layer, opts):
    out = compile_sql('SELECT FROM', min_layer, opts)
    assert out['phase'] == 'parse'
    assert out['error'] == 'parse_error'


def test_compile_sql_without_options_uses_catalog(min_layer):
    out = compile_sql('SELECT amt FROM orders', min_layer)
    assert out['ok'] is True, out
    assert out['emit'] == 'catalog'
    assert 'demo_catalog.demo_schema.t_order_info_2024' in out['physical_sql']


def test_full_success_with_three_emit_modes(min_layer):
    for emit in ('bare', 'schema', 'catalog'):
        out = compile_sql('SELECT net_revenue FROM orders o JOIN customers c',
                          min_layer, Options(emit=emit))
        assert out['ok'] is True, out
        assert 't_order_info_2024' in out['physical_sql']
        assert '(gross_revenue - tax)' in out['physical_sql']
        assert 'ON o.customer_id = c.id' in out['physical_sql']
        assert out['emit'] == emit
        assert out['dialect'] == 'hive'
        assert any(w['code'] == 'unverified_physical_columns' for w in out['warnings'])
        assert any(t['kind'] == 'relationship' for t in out['expansions'])
        assert any(t['kind'] == 'calculated_column' for t in out['expansions'])


def test_view_compiles_end_to_end(min_layer, opts):
    out = compile_sql('SELECT customer_id, net_revenue FROM v_order_summary', min_layer, opts)
    assert out['ok'] is True, out
    assert 'AS v_order_summary' in out['physical_sql']
    assert '(gross_revenue - tax) AS net_revenue' in out['physical_sql']
    assert any(t['kind'] == 'view' for t in out['expansions'])


def test_bad_view_statement_fails_post_validation(opts, layer_builder):
    def mutate(dst):
        edit(dst / 'views' / 'v_order_summary' / 'metadata.yml',
             lambda d: d.update(statement='SELECT ghost FROM orders'))
    loaded = layer_builder(mutate)
    assert not loaded.errors
    out = compile_sql('SELECT ghost FROM v_order_summary', loaded.layer, opts)
    assert out['ok'] is False
    assert out['phase'] == 'post_validation'
    assert out['error'] == 'physical_column_not_found'
    assert out['hints']['missing'] == 'ghost'


def test_determinism_and_json_serializable(min_layer, opts):
    a = compile_sql('SELECT net_revenue FROM orders o JOIN customers c', min_layer, opts)
    b = compile_sql('SELECT net_revenue FROM orders o JOIN customers c', min_layer, opts)
    assert a == b
    assert json.loads(json.dumps(a, ensure_ascii=False)) == a


def test_second_parse_failure_is_residual(min_layer, opts, monkeypatch):
    import sql_compiler.compiler as c
    monkeypatch.setattr(c, 'emit_sql', lambda ast, options: 'SELECT 1; SELECT 2')
    out = c.compile_sql('SELECT amt FROM orders', min_layer, opts)
    assert out['ok'] is False
    assert out['phase'] == 'post_validation'
    assert out['error'] == 'residual_semantic_reference'

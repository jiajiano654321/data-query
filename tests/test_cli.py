# tests/test_cli.py
import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import edit

ROOT = Path(__file__).resolve().parents[1]
MIN = ROOT / 'tests' / 'fixtures' / 'semantic_min'


def run_cli(*args):
    env = dict(os.environ)
    env['PYTHONPATH'] = str(ROOT) + os.pathsep + env.get('PYTHONPATH', '')
    return subprocess.run([sys.executable, '-m', 'sql_compiler', *args],
                          cwd=ROOT, env=env, capture_output=True, text=True)


def test_cli_error_exit_1():
    r = run_cli('SELECT amount FROM orders', '--semantic-root', str(MIN))
    assert r.returncode == 1, r.stderr
    out = json.loads(r.stdout)
    assert out['ok'] is False
    assert out['phase'] == 'validation'
    assert out['error'] == 'column_not_found'


def test_cli_success_exit_0():
    r = run_cli('SELECT amt FROM orders', '--semantic-root', str(MIN), '--emit', 'schema')
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out['ok'] is True
    assert 'demo_schema.t_order_info_2024' in out['physical_sql']


def test_cli_default_emit_is_catalog():
    r = run_cli('SELECT amt FROM orders', '--semantic-root', str(MIN))
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out['emit'] == 'catalog'
    assert 'demo_catalog.demo_schema.t_order_info_2024' in out['physical_sql']


def test_cli_layer_error_exit_1(tmp_path, layer_builder):
    def mutate(dst):
        edit(dst / 'models' / 'orders' / 'metadata.yml',
             lambda d: d['columns'][-1].update(expression='missing_col + tax'))
    loaded = layer_builder(mutate)
    assert loaded.errors
    r = run_cli('SELECT amt FROM orders', '--semantic-root', str(tmp_path / 'layer'))
    assert r.returncode == 1, r.stderr
    out = json.loads(r.stdout)
    assert out['phase'] == 'layer'
    assert out['error'] == 'semantic_layer_error'


def test_public_exports():
    from sql_compiler import CompileError, Options, compile_sql, load_layer
    assert callable(compile_sql) and callable(load_layer)
    assert Options().emit == 'catalog'
    assert CompileError('parse', 'parse_error', 'x', {}).to_dict()['ok'] is False

# tests/test_real_layer.py
import shutil
from pathlib import Path

import yaml

from sql_compiler.compiler import compile_sql
from sql_compiler.layer import load_layer
from sql_compiler.models import Options

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / 'semantic_schema'


def test_real_layer_loads_without_errors():
    result = load_layer(REAL)
    assert not result.errors, result.errors[:1]
    assert len(result.layer.models) == 170
    assert len(result.layer.relationships) == 11
    assert result.layer.views == {}
    # project.yml 的 catalog 实际值是 aw_hive,与 161 个三段 full_name 一致 → 无 catalog_conflict
    assert not any(w['code'] == 'catalog_conflict' for w in result.warnings)


def test_catalog_conflict_mechanism_via_synthetic_fixture(tmp_path):
    dst = tmp_path / 'layer'
    shutil.copytree(ROOT / 'tests' / 'fixtures' / 'semantic_min', dst)
    p = dst / 'project.yml'
    data = yaml.safe_load(p.read_text(encoding='utf-8'))
    data['catalog'] = 'other_catalog'
    p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')
    result = load_layer(dst)
    assert not result.errors
    assert result.warnings[0]['code'] == 'catalog_conflict'


def test_real_select_and_real_relationship_join():
    layer = load_layer(REAL).layer
    out = compile_sql('SELECT deviceifa FROM dwd_trace_di', layer, Options())
    assert out['ok'] is True, out
    assert 'dwd_trace_di' in out['physical_sql']
    assert 'deviceifa' in out['physical_sql']

    out2 = compile_sql('SELECT a.deviceifa FROM dwd_trace_di a JOIN dwd_aoi_info b', layer, Options())
    assert out2['ok'] is True, out2
    assert 'ON a.aoi_id = b.id' in out2['physical_sql']

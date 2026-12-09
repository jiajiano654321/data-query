# tests/test_metadata.py
# ---------------------------------------------------------------------------
# 迭代 3:富元数据索引加载的完整性、缺字段容错与确定性。
# 全离线:真实 semantic_schema 只读,小夹具覆盖没有富字段的情形。
# ---------------------------------------------------------------------------
from pathlib import Path

from repair_lab.metadata import load_metadata

ROOT = Path(__file__).parent.parent
REAL = ROOT / 'semantic_schema'
MIN = ROOT / 'tests' / 'fixtures' / 'semantic_min'


def test_real_layer_loads_all_rich_metadata():
    idx = load_metadata(REAL)
    assert len(idx.models) == 170
    assert len(idx.rules) == 20
    assert [r.rule_id for r in idx.rules] == [f'R-{n:03d}' for n in range(1, 21)]
    m = idx.models['dwd_szlm_did_ip_di']
    assert m.primary_key == 'did'
    assert m.cn_name == '设备IP活跃汇总表'
    assert '汇总表' in m.description
    col = m.columns['did']
    assert col.description == '设备唯一标识'
    assert col.is_primary_key is True
    assert col.sample_values == ('QC1Q83L880F8SHHBR', '8L9FVNK43006TRBN9', 'WJE70G43MWYJR2DFX')
    assert m.columns['time_period'].enum_values == '00:00-05:59;06:00-11:59;12:00-17:59;18:00-23:59'
    assert m.columns['time_period'].is_partition is True
    assert m.columns['dt'].db_distinct_values == ()
    assert '分区过滤强制生效' in idx.rules[0].text


def test_min_fixture_missing_fields_is_safe_and_deterministic():
    idx = load_metadata(MIN)
    assert set(idx.models) == {'orders', 'customers', 'other'}
    assert idx.rules == ()
    assert idx.models['orders'].columns['amt'].description is None
    assert idx.models['orders'].columns['amt'].sample_values == ()
    assert load_metadata(MIN) == idx


def test_rules_file_missing_gives_empty_index(tmp_path):
    idx = load_metadata(tmp_path)
    assert idx.models == {}
    assert idx.rules == ()

# tests/test_rich_context.py
# ---------------------------------------------------------------------------
# 迭代 3:rich 上下文的内容、范围与逐字节稳定性。
# 富信息进磁带 key,顺序一变旧磁带就会失效,所以确定性是这里的重点。
# ---------------------------------------------------------------------------
from pathlib import Path

import pytest
from sql_compiler.layer import load_layer

from repair_lab.cases import render_context, render_rich_context
from repair_lab.metadata import load_metadata

ROOT = Path(__file__).parent.parent
REAL = ROOT / 'semantic_schema'


@pytest.fixture(scope='module')
def layer():
    loaded = load_layer(REAL)
    assert not loaded.errors, loaded.errors
    return loaded.layer


@pytest.fixture(scope='module')
def metadata():
    return load_metadata(REAL)


def test_rich_starts_with_the_original_names_only_context(layer, metadata):
    text = render_rich_context(layer, ['dwd_szlm_did_ip_di'], metadata)
    assert text.startswith(render_context(layer, ['dwd_szlm_did_ip_di']) + '\n')


def test_rich_contains_model_and_column_business_info(layer, metadata):
    text = render_rich_context(layer, ['dwd_szlm_did_ip_di'], metadata)
    assert '设备IP活跃汇总表' in text
    assert '主键: did' in text
    assert '设备唯一标识' in text
    assert 'QC1Q83L880F8SHHBR' in text
    assert '00:00-05:59;06:00-11:59;12:00-17:59;18:00-23:59' in text
    assert 'R-001' in text and 'R-020' in text
    assert '分区过滤强制生效' in text


def test_rich_only_renders_selected_models(layer, metadata):
    text = render_rich_context(layer, ['dwd_szlm_did_ip_di'], metadata)
    assert '- model dwd_szlm_did_ip_di 业务信息' in text
    assert 'dwd_aoi_info' not in text


def test_rich_is_deterministic_and_order_independent(layer, metadata):
    models = ['dwd_aoi_info', 'dwd_szlm_did_ip_di']
    assert render_rich_context(layer, models, metadata) == \
        render_rich_context(layer, list(reversed(models)), metadata)
    assert render_rich_context(layer, models, metadata) == \
        render_rich_context(layer, models + ['dwd_szlm_did_ip_di'], metadata)


def test_rich_rejects_unknown_model(layer, metadata):
    with pytest.raises(ValueError, match='unknown model'):
        render_rich_context(layer, ['not_a_model'], metadata)

# tests/test_delivery.py
# ---------------------------------------------------------------------------
# 阶段 A 的送达核验装置(repair_lab/delivery.py):离线渲染 select 上下文,
# 逐题核对「正确表的值域锚列(分区列 ∪ 地理行政层级列)富信息是否送达」,
# 并如实披露干扰表一侧的样例来路。全离线:只读 retrieval/index.json、
# 语义层与 200 题清单,不联网、不重建缓存、不写仓库产物。
#
# 只断言**不变量**(31 题无缺口 / 开关只增不减 / 选表集合不动),不与某一份
# Markdown 逐字节绑定 —— cases 或清单一旦修订,报告须重跑,但「送达」这件事
# 本身该一直成立。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

import pytest
from sql_compiler import load_layer

from repair_lab.delivery import build_delivery_report, delivery_rows
from repair_lab.metadata import load_metadata
from repair_lab.recall import gold_frequency_prior, parse_question_sql_list
from repair_lab.retrieval_index import load_index

ROOT = Path(__file__).parent.parent
REAL = ROOT / 'semantic_schema'
CASES = ROOT / 'cases/s2gs_official.json'
QUESTIONS = ROOT / '200道问题SQL清单-修订.md'
INDEX = ROOT / 'retrieval/index.json'


@pytest.fixture(scope='module')
def layer():
    loaded = load_layer(REAL, dialect='hive')
    assert not loaded.errors, loaded.errors
    return loaded.layer


@pytest.fixture(scope='module')
def metadata():
    return load_metadata(REAL)


@pytest.fixture(scope='module')
def index(metadata, layer):
    return load_index(INDEX, metadata, layer, 800)


@pytest.fixture(scope='module')
def prior(layer):
    return gold_frequency_prior(parse_question_sql_list(QUESTIONS, layer))


@pytest.fixture(scope='module')
def cases():
    return json.loads(CASES.read_text(encoding='utf-8'))


@pytest.fixture(scope='module')
def rows(cases, index, metadata, layer, prior):
    return delivery_rows(cases, index, layer, metadata, prior)


def test_delivery_rows_cover_all_official_cases(rows, cases):
    """31 题逐题一行,题号与官方集一一对应。"""
    assert [row['id'] for row in rows] == [case['id'] for case in cases]
    assert len(rows) == 31


def test_delivery_switch_leaves_no_value_domain_gap(rows):
    """阶段 A 的验收数:已选中的正确表,值域锚列富信息一律送达,缺口为空。"""
    assert [row['missing'] for row in rows if row['missing']] == []
    assert sum(1 for row in rows if row['needed']) > 20      # 不是全靠空集凑数
    assert sum(row['delivered'] for row in rows) == sum(row['needed'] for row in rows)


def test_delivery_switch_only_adds_richness_and_keeps_table_set(rows, cases):
    """开关只动渲染:每题选表集合与关档逐题相同,且新增的富信息列不为负。"""
    for case, row in zip(cases, rows):
        assert row['models_on'] == row['models_off']          # 选表一个字不动
        assert row['added'] == row['delivered'] - row['already']
        assert row['added'] >= 0 and row['already'] >= 0
        assert row['needed'] == row['delivered'] + len(row['missing'])
    # 开关确实在起作用:31 题合计新增了值域锚列的富信息。
    assert sum(row['added'] for row in rows) > 0


def test_delivery_report_states_headline_disclosure_and_boundary(rows):
    """报告正文有 31/31 结论、有干扰表披露、有不改选表的边界声明。"""
    text = build_delivery_report(
        rows, cases_path=CASES, questions_path=QUESTIONS,
        corpus_sha256='0' * 64, index_sha256='1' * 64, column_desc_budget=800,
        top_n=12, rerank_weight=0.5, prior_weight=1.0)
    assert '31/31' in text
    assert '干扰' in text and '不改选表' in text
    assert all(row['id'] in text for row in rows)


def test_delivery_report_records_volume_honestly(rows):
    """体积一栏如实记录:开着比关着大,但仍远小于同表集合的 rich 档。"""
    assert all(row['chars_on'] > row['chars_off'] for row in rows)
    assert all(row['chars_on'] < row['chars_rich'] for row in rows)

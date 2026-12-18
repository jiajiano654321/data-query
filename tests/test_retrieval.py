# tests/test_retrieval.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:粗召回 / 精排 / 桥接 / 列裁剪 / 上下文渲染。全离线。
# ---------------------------------------------------------------------------
from pathlib import Path

import pytest

from repair_lab.metadata import ColumnMeta, MetadataIndex, ModelMeta
from repair_lab.retrieval import (
    Selection, bridge_models, column_decisions, render_retrieved_context,
    select_models,
)
from repair_lab.retrieval_index import RetrievalIndex
from sql_compiler import load_layer
from sql_compiler.models import Model, PhysicalTable, RelationshipEdge, SemanticLayer

ROOT = Path(__file__).parent.parent
REAL = ROOT / 'semantic_schema'
QUESTION = '查询轨迹表覆盖国家数'


def _column(name, description=None, primary=False, samples=()):
    return ColumnMeta(name, 'STRING', description, tuple(samples), None, (), primary, False)


def _metadata():
    models = {
        'alpha': ModelMeta('alpha', '设备轨迹明细', '轨迹表', '位置', '明细', '天', '设备轨迹',
                           'did', {
                               'did': _column('did', '设备唯一标识', True),
                               'city': _column('city', '城市名称'),
                               'country': _column('country', '国家'),
                               'dt': _column('dt', '分区日期'),
                           }),
        'beta': ModelMeta('beta', 'AOI 信息', 'AOI 表', '位置', '维表', '静态', '兴趣点',
                          'id', {
                              'id': _column('id', 'AOI 编号', True),
                              'industry': _column('industry', '行业', samples=('政府',)),
                              'name': _column('name', '名称'),
                          }),
        'gamma': ModelMeta('gamma', '应用分类', '应用表', '应用', '维表', '静态', '社交 App',
                           'pkg', {'pkg': _column('pkg', '包名', True)}),
        'delta': ModelMeta('delta', '国家覆盖统计', '国家分布表', '位置', '统计', '天',
                           '覆盖国家数', 'country', {
                               'country': _column('country', '国家', True),
                               'cnt': _column('cnt', '数量'),
                           }),
    }
    return MetadataIndex(models, ())


def _layer():
    metadata = _metadata()
    models = {}
    for name, meta in metadata.models.items():
        columns = tuple(sorted(meta.columns))
        models[name] = Model(name, PhysicalTable(None, None, name),
                             columns, frozenset(columns), {})
    edge = RelationshipEdge('alpha_beta', 'alpha', 'did', 'beta', 'id',
                            'alpha.did = beta.id')
    return SemanticLayer(models, {}, (edge,), None, None)


def _index():
    return RetrievalIndex(
        models=('alpha', 'beta', 'gamma', 'delta'),
        documents=('设备轨迹明细 轨迹表 国家', 'AOI 信息 行业',
                   '应用分类 包名', '国家分布 覆盖国家数'),
        vectors=((1.0, 0.0), (0.0, 1.0), (1.0, 1.0), (0.0, 0.0)),
        question_vectors={QUESTION: (1.0, 0.0), '同分题': (1.0, 0.0)},
        rerank_scores={
            QUESTION: {'alpha': 0.1, 'gamma': 0.9, 'delta': 0.5},
            '同分题': {'alpha': 0.0, 'beta': 0.0, 'gamma': 0.0, 'delta': 0.0},
        },
        embed_model='fake-embed', rerank_model='fake-rerank',
        corpus_sha256='0' * 64, candidate_k=2,
    )


def test_rerank_is_only_part_of_the_weighted_score():
    index, layer, metadata = _index(), _layer(), _metadata()
    fused = select_models(QUESTION, index, layer, metadata,
                          top_n=2, stages=('literal', 'embed'))
    selection = select_models(QUESTION, index, layer, metadata, top_n=2)
    assert selection.models == ('alpha', 'delta')
    assert selection.candidates == ('alpha', 'delta', 'gamma')
    assert selection.bridges == ()
    assert set(selection.scores) == set(selection.models)
    # 权重为 0 时和「不开 rerank」逐字段一致:融合分没有被覆盖掉。
    assert select_models(QUESTION, index, layer, metadata,
                         top_n=2, rerank_weight=0) == fused
    # 默认权重 0.3:候选内 rerank 分归一化(除以 max=0.9)后叠加,
    # alpha 从 0.1/0.9 拿到 0.3*0.111...,融合分原样保留。
    assert abs(selection.scores['alpha'] - fused.scores['alpha'] - 0.3 * 0.1 / 0.9) < 1e-6
    # 权重加到很大才轮到 rerank 主导,说明默认口径下它只占一部分权重。
    assert select_models(QUESTION, index, layer, metadata,
                         top_n=2, rerank_weight=10).models == ('delta', 'gamma')


def test_frequency_prior_is_a_switchable_score_component():
    index, layer, metadata = _index(), _layer(), _metadata()
    prior = {'alpha': 1.0, 'gamma': 0.5, 'delta': 0.25}
    stages_without = ('literal', 'embed', 'rerank')
    stages_with = (*stages_without, 'prior')
    base = select_models(QUESTION, index, layer, metadata, top_n=2,
                         stages=stages_without)
    # 两处开关都生效:alpha=0,或 stage 里去掉 'prior'(先验照样传进去)。
    assert select_models(QUESTION, index, layer, metadata, top_n=2,
                         stages=stages_with, prior=prior, prior_weight=0) == base
    assert select_models(QUESTION, index, layer, metadata, top_n=2,
                         stages=stages_without, prior=prior, prior_weight=1.0) == base
    # 默认 stages 含 'prior',但不传 prior 字典时也没有任何加分。
    assert select_models(QUESTION, index, layer, metadata, top_n=2) == base
    on = select_models(QUESTION, index, layer, metadata, top_n=2,
                       stages=stages_with, prior=prior, prior_weight=1.0)
    # 分数就是「底座 + alpha × prior」,不在候选集内再归一化一次。
    assert abs(on.scores['alpha'] - base.scores['alpha'] - 1.0) < 1e-6
    assert on.models == ('alpha', 'gamma')
    # 用 top_n=3 的基线拿到 gamma 原来的融合分,再加 alpha × prior['gamma']。
    three = select_models(QUESTION, index, layer, metadata, top_n=3,
                          stages=stages_without)
    assert abs(on.scores['gamma'] - three.scores['gamma'] - 0.5) < 1e-6
    assert on.candidates == base.candidates and on.bridges == base.bridges
    with pytest.raises(ValueError):
        select_models(QUESTION, index, layer, metadata, prior=prior, prior_weight=-1)


def test_equal_scores_break_ties_by_model_name():
    selection = select_models('同分题', _index(), _layer(), _metadata(),
                              top_n=1, stages=('rerank',))
    assert selection.models == ('alpha',)


def test_stage_ablation_is_offline_and_deterministic():
    index, layer, metadata = _index(), _layer(), _metadata()
    literal = select_models(QUESTION, index, layer, metadata,
                            top_n=2, stages=('literal',))
    fused = select_models(QUESTION, index, layer, metadata,
                          top_n=2, stages=('literal', 'embed'))
    assert literal == select_models(QUESTION, index, layer, metadata,
                                    top_n=2, stages=('literal',))
    assert fused == select_models(QUESTION, index, layer, metadata,
                                  top_n=2, stages=('literal', 'embed'))
    assert literal.bridges == fused.bridges == ()


def test_bridge_bfs_adds_real_intermediate_models():
    layer = load_layer(REAL).layer
    first = bridge_models(('dwd_trace_di', 'dwd_device_history_track_di'), layer)
    second = bridge_models(('dim_did_info_kudu', 'dwd_aoi_info'), layer)
    assert 'dwd_aoi_info' in first
    assert 'dwd_trace_di' in second
    assert bridge_models(('dim_did_info_kudu', 'dwd_device_history_track_di'), layer,
                         max_hops=1) == ()


def test_effective_max_tables_follows_top_n_without_shrinking_default():
    from repair_lab.retrieval import (
        BRIDGE_QUOTA, MAX_TABLES, effective_max_tables)
    # 额度是独立常量,不能再写成 MAX_TABLES - DEFAULT_TOP_N:默认 top-N 抬到 20
    # 之后那样算会得到负数,又会把桥接静默关掉。
    assert BRIDGE_QUOTA == 3
    # MAX_TABLES - BRIDGE_QUOTA 及以下:上限还是原来的 MAX_TABLES,旧口径逐字段不变。
    for top_n in range(1, MAX_TABLES - BRIDGE_QUOTA + 1):
        assert effective_max_tables(top_n) == MAX_TABLES
    # top-N 调大时上限跟着抬,始终留 BRIDGE_QUOTA 张桥接额度。
    for top_n in (13, 15, 20, 40):
        assert effective_max_tables(top_n) - top_n == BRIDGE_QUOTA


def test_default_config_keeps_a_fixed_bridge_quota_at_top_n_20():
    from repair_lab import retrieval
    assert retrieval.DEFAULT_TOP_N == 20
    assert retrieval.DEFAULT_RERANK_WEIGHT == 0.3
    assert retrieval.DEFAULT_PRIOR_WEIGHT == 1.0
    # 新默认档仍有 3 张补桥额度;12 张的旧上限一字不变。
    assert retrieval.effective_max_tables(retrieval.DEFAULT_TOP_N) == 23
    assert retrieval.effective_max_tables(12) == retrieval.MAX_TABLES == 15


def _chain_layer():
    """alpha—beta—gamma 两跳链:beta 是两端都选中时唯一该补的中间表。"""
    metadata = _metadata()
    models = {}
    for name, meta in metadata.models.items():
        columns = tuple(sorted(meta.columns))
        models[name] = Model(name, PhysicalTable(None, None, name),
                             columns, frozenset(columns), {})
    edges = (
        RelationshipEdge('alpha_beta', 'alpha', 'did', 'beta', 'id', 'alpha.did = beta.id'),
        RelationshipEdge('beta_gamma', 'beta', 'id', 'gamma', 'pkg', 'beta.id = gamma.pkg'),
    )
    return SemanticLayer(models, {}, edges, None, None)


def test_bridge_keeps_its_quota_when_top_n_reaches_the_cap(monkeypatch):
    """top-N 调到 MAX_TABLES 时,补桥额度不能被静默压成 0。"""
    from repair_lab import retrieval
    monkeypatch.setattr(retrieval, 'MAX_TABLES', 3)
    index = RetrievalIndex(
        models=('alpha', 'beta', 'gamma', 'delta'),
        documents=('alpha 设备轨迹', 'beta AOI 信息', 'gamma 应用分类', 'delta 国家分布'),
        vectors=((1.0, 0.0),) * 4,
        question_vectors={}, rerank_scores={},
        embed_model='fake-embed', rerank_model='fake-rerank',
        corpus_sha256='0' * 64, candidate_k=3,
    )
    selection = retrieval.select_models('alpha gamma delta', index, _chain_layer(),
                                        _metadata(), top_n=3, stages=('literal', 'bridge'))
    assert selection.candidates == ('alpha', 'delta', 'gamma')
    assert selection.bridges == ('beta',)
    assert selection.models == ('alpha', 'beta', 'delta', 'gamma')


def test_column_decisions_keep_primary_join_and_mentioned_columns():
    question = '查询 did 在城市 city 的政府设备数'
    decisions = column_decisions(question, _layer(), _metadata(), ('alpha', 'beta'))
    assert decisions['alpha'] == {'did': True, 'city': True, 'country': False, 'dt': False}
    assert decisions['beta'] == {'id': True, 'industry': True, 'name': False}


def test_selected_context_is_stable_and_excludes_unselected_models_and_rules():
    layer, metadata = _layer(), _metadata()
    question = '查询 did 在城市 city 的政府设备数'
    columns = column_decisions(question, layer, metadata, ('alpha', 'beta'))
    first = Selection(('alpha', 'beta'), {}, (), columns, ('alpha', 'beta'))
    second = Selection(('beta', 'alpha'), {}, (), columns, ('alpha', 'beta'))
    text = render_retrieved_context(layer, metadata, first)
    assert text == render_retrieved_context(layer, metadata, second)
    assert '- model alpha' in text and '- model beta' in text
    assert '- model gamma' not in text
    assert 'relationship alpha_beta' in text
    assert '业务规则' not in text and 'R-001' not in text
    assert '  columns: city, country, did, dt' in text
    assert '  列 dt' not in text and '分区日期' not in text
    assert '说明: 城市名称' in text


def test_retrieved_context_writes_each_plain_column_name_once():
    """非富信息列只出现在 columns: 清单里,不再重复占一行(锁住上下文长度)。"""
    layer, metadata = _layer(), _metadata()
    question = '查询 did 在城市 city 的政府设备数'
    columns = column_decisions(question, layer, metadata, ('alpha', 'beta'))
    selection = Selection(('alpha', 'beta'), {}, (), columns, ('alpha', 'beta'))
    text = render_retrieved_context(layer, metadata, selection)
    assert '  columns: city, country, did, dt' in text
    assert '  columns: id, industry, name' in text
    # 只有 4 列为 True(alpha: did/city,beta: id/industry),且每行都带富信息。
    detail = [line for line in text.splitlines() if line.startswith('  列 ')]
    assert len(detail) == sum(bool(flag) for flags in columns.values() for flag in flags.values()) == 4
    assert all(';' in line for line in detail)
    # 与旧口径(每个 False 列再写一行「列 <名>」)相比的字符节省。
    plain = sum(1 for flags in columns.values() for flag in flags.values() if not flag)
    assert plain == 3
    old_length = len(text) + sum(len(f'\n  列 {name}') for name in ('country', 'dt', 'name'))
    assert old_length - len(text) == 28

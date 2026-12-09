# tests/test_retrieval.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:粗召回 / 精排 / 桥接 / 列裁剪 / 上下文渲染。全离线。
# ---------------------------------------------------------------------------
from pathlib import Path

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


def test_rerank_scores_drive_top_n_and_names_are_sorted():
    selection = select_models(QUESTION, _index(), _layer(), _metadata(), top_n=2)
    assert selection.models == ('delta', 'gamma')
    assert selection.candidates == ('alpha', 'delta', 'gamma')
    assert selection.bridges == ()
    assert set(selection.scores) == set(selection.models)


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
    assert '  列 dt' in text and '分区日期' not in text
    assert '说明: 城市名称' in text

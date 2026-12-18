# tests/test_holdout.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:新题独立验收的离线测试。全部用注入式假端点 / 假语料,
# 不联网、不读 config.local.md、不碰真实缓存与磁带。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

import pytest

from repair_lab.endpoints import EndpointConfig
from repair_lab.holdout import (
    HOLDOUT_PATH, MAX_CONTAINMENT, MAX_JACCARD, TIERS, acceptance, augment_index,
    build_holdout_report, existing_questions, independence_report, load_holdout, main,
)
from repair_lab.metadata import ColumnMeta, MetadataIndex, ModelMeta, load_metadata
from repair_lab.recall import gold_frequency_prior, parse_question_sql_list
from repair_lab.retrieval_index import RetrievalIndex
from sql_compiler import load_layer
from sql_compiler.models import Model, PhysicalTable, SemanticLayer

ROOT = Path(__file__).parent.parent
REAL = ROOT / 'semantic_schema'

CONFIG = EndpointConfig(
    embed_base='http://embed.test/v1', embed_model='fake-embed', embed_api_key='empty',
    rerank_base='http://rerank.test/v1', rerank_model='fake-rerank', rerank_api_key='empty',
)


def _col(name, primary=False):
    return ColumnMeta(name, 'STRING', f'{name} 的说明', (), None, (), primary, False)


def _metadata():
    models = {
        'alpha': ModelMeta('alpha', '设备轨迹明细', '轨迹表', '位置', '明细', '天',
                           '轨迹类问题统一用本表', 'did',
                           {'did': _col('did', True), 'lat': _col('lat')}),
        'beta': ModelMeta('beta', 'AOI 信息', 'AOI 表', '位置', '维表', '静态',
                          '兴趣点', 'id', {'id': _col('id', True), 'classname': _col('classname')}),
        'gamma': ModelMeta('gamma', '应用分类', '应用表', '应用', '维表', '静态',
                           '社交 App', 'pkg', {'pkg': _col('pkg', True), 'category': _col('category')}),
    }
    return MetadataIndex(models, ())


def _layer():
    models = {}
    for name, meta in _metadata().models.items():
        columns = tuple(sorted(meta.columns))
        models[name] = Model(name, PhysicalTable(None, None, name),
                             columns, frozenset(columns), {})
    return SemanticLayer(models, {}, (), None, None)


def _index():
    return RetrievalIndex(
        models=('alpha', 'beta', 'gamma'),
        documents=('轨迹表 设备轨迹明细 did lat', 'AOI 表 AOI 信息 id classname',
                   '应用表 应用分类 pkg category'),
        vectors=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
        question_vectors={'已有题目': (1.0, 0.0, 0.0)},
        rerank_scores={'已有题目': {'alpha': 0.9, 'beta': 0.5, 'gamma': 0.1}},
        embed_model='fake-embed', rerank_model='fake-rerank',
        corpus_sha256='0' * 64, candidate_k=3,
    )


def _poster(url, payload, api_key, timeout):
    if url.endswith('/embeddings'):
        return {'data': [{'embedding': [1.0, float(len(text) % 3), 0.5]}
                         for text in payload['input']]}
    return {'results': [{'index': i, 'relevance_score': 1.0 / (i + 1)}
                        for i in range(len(payload['documents']))]}


def _questions():
    return [
        {'id': 'T-1', 'tier': '直述', 'question': '轨迹表里 lat 非空的记录数',
         'gold': ('alpha',), 'basis': 'x', 'rationale': 'y'},
        {'id': 'T-2', 'tier': '转述', 'question': '按 classname 分组看兴趣点命中设备数',
         'gold': ('alpha', 'beta'), 'basis': 'x', 'rationale': 'y'},
        {'id': 'T-3', 'tier': '多表', 'question': '应用分类里 category 的分布',
         'gold': ('gamma',), 'basis': 'x', 'rationale': 'y'},
    ]


def test_holdout_set_is_fresh_and_grounded():
    """真实新题集:文本独立、gold 都能落到语义层、且确实有一大批表在先验之外。"""
    questions = load_holdout(ROOT / HOLDOUT_PATH)
    assert len(questions) == 40
    assert len({item['id'] for item in questions}) == len(questions)
    assert all(item['gold'] == tuple(sorted(item['gold'])) for item in questions)
    assert all(item['basis'] and item['rationale'] for item in questions)
    assert all(item['tier'] in TIERS for item in questions)
    layer = load_layer(REAL).layer
    metadata = load_metadata(REAL)
    assert all(name in layer.models and name in metadata.models
               for item in questions for name in item['gold'])

    report = independence_report(questions, existing_questions(ROOT))
    assert report['passed']
    assert report['exact'] == [] and report['substrings'] == [] and report['overlaps'] == []
    assert report['max_jaccard'] < MAX_JACCARD
    assert report['max_containment'] < MAX_CONTAINMENT
    assert report['source_counts']['200题清单'] == 200
    assert report['source_counts']['缓存题目'] == 200

    prior = gold_frequency_prior(parse_question_sql_list(
        ROOT / '200道问题SQL清单-修订.md', layer))
    # 2026-12-10 清单更新后 `dwd_trace_di` 不再是 gold 表，至此是 48 张。
    # 2026-12-11 清单把 Q30 的 gold 从 `dim_did_info_parquet` 换成 `dim_did_info_kudu`
    # （kudu 本来就在先验里，`_parquet` 从此不再出现在任何 gold SQL 里）→ 48 → 47。
    assert len(prior) == 47
    outside = sum(1 for item in questions if any(name not in prior for name in item['gold']))
    assert outside >= 15  # 不是只在 48 张先验支持表上换措辞


def test_independence_report_catches_exact_and_near_copies():
    """独立性判定必须能抓到「完全相同 / 子串 / 换个日期」三种抄题。"""
    questions = [
        {'id': 'X-1', 'question': '设备历史轨迹明细表里 2026-11-03 的记录数'},
        {'id': 'X-2', 'question': '设备历史轨迹明细表里 2026-11-03 的记录数？补充一点说明'},
        {'id': 'X-3', 'question': '设备历史轨迹明细表里 2026-11-03 的记录数的分布情况'},
        {'id': 'X-4', 'question': '完全不相干的城市线级映射维表中 city_level 的分组数'},
    ]
    sources = {'清单': ('设备历史轨迹明细表里 2026-11-03 的记录数',
                        '设备历史轨迹明细表里 2026-11-03 的记录数的分布情况')}
    report = independence_report(questions, sources)
    assert not report['passed']
    ids = {label for label, _, _ in report['exact']}
    assert ids == {'X-1', 'X-3'}
    assert any(label == 'X-2' for label, _, _ in report['substrings'])
    assert any(label == 'X-3' for label, _, _ in report['exact'])
    assert report['source_counts'] == {'清单': 2}
    assert report['max_jaccard'] > MAX_JACCARD or report['max_containment'] > MAX_CONTAINMENT


def test_augment_index_adds_only_new_questions_offline():
    """只给新题补向量与 rerank 分,旧缓存字段不动,重复调用不再调端点。"""
    calls = []

    def poster(url, payload, api_key, timeout):
        calls.append(url.rsplit('/', 1)[-1])
        return _poster(url, payload, api_key, timeout)

    original = _index()
    new = ['轨迹表里 lat 非空的记录数', '按 classname 分组看兴趣点命中设备数']
    augmented, pending, counts = augment_index(original, [*new, '已有题目'], CONFIG, poster=poster)
    assert pending == tuple(sorted(new))
    assert counts == {'embed_batches': 1, 'rerank': 2}
    assert calls == ['embeddings', 'rerank', 'rerank']
    # 只增加两个题目键;语料 / 身份 / 旧题目分一字不动。
    assert augmented.models == original.models
    assert augmented.documents == original.documents
    assert augmented.vectors == original.vectors
    assert augmented.corpus_sha256 == original.corpus_sha256
    assert augmented.candidate_k == original.candidate_k
    assert augmented.question_vectors['已有题目'] == original.question_vectors['已有题目']
    assert augmented.rerank_scores['已有题目'] == original.rerank_scores['已有题目']
    assert set(augmented.question_vectors) == {'已有题目', *new}
    assert set(augmented.rerank_scores) == {'已有题目', *new}
    for question in new:
        assert len(augmented.question_vectors[question]) == 3
        assert set(augmented.rerank_scores[question]) <= set(original.models)
    again, pending_again, again_counts = augment_index(augmented, new, CONFIG, poster=poster)
    assert again == augmented and pending_again == ()
    assert again_counts == {'embed_batches': 0, 'rerank': 0}
    assert len(calls) == 3


def test_augment_index_rejects_wrong_model_or_dimension():
    """模型名不符 / 向量维度不符都要当场失败,不留下半份扩版缓存。"""
    wrong_config = EndpointConfig(
        embed_base=CONFIG.embed_base, embed_model='other-embed',
        embed_api_key=CONFIG.embed_api_key, rerank_base=CONFIG.rerank_base,
        rerank_model=CONFIG.rerank_model, rerank_api_key=CONFIG.rerank_api_key)
    with pytest.raises(ValueError, match='模型名'):
        augment_index(_index(), ['新题'], wrong_config, poster=_poster)

    def bad_poster(url, payload, api_key, timeout):
        if url.endswith('/embeddings'):
            return {'data': [{'embedding': [1.0, 0.0]} for _ in payload['input']]}
        raise AssertionError('维度不符时不应该走到 rerank')

    with pytest.raises(ValueError, match='维度'):
        augment_index(_index(), ['新题'], CONFIG, poster=bad_poster)


def test_acceptance_and_report_are_deterministic_offline():
    """验收与报告纯读盘可复算:同一输入两次逐字节一致,且不含敏感串。"""
    index, calls = _index(), {'embed_batches': 1, 'rerank': 1}
    questions = _questions()
    augmented, _, _ = augment_index(index, [q['question'] for q in questions],
                                    CONFIG, poster=_poster)
    prior = {'alpha': 1.0, 'beta': 0.5}
    result = acceptance(questions, augmented, _layer(), _metadata(), prior, top_n=2)
    result['prior_support_names'] = tuple(sorted(prior))
    assert len(result['full']) == len(questions)
    assert len(result['prior_off']) == len(questions)
    independence = independence_report(questions, {'清单': ('轨迹表里 lat 非空的记录数',)})
    # 故意放一条完全相同的既有题目,验证报告如实写「不通过」而不是掩饰。
    assert not independence['passed']
    kwargs = dict(questions=questions, independence=independence, result=result,
                  index=index, calls=calls, augmented=('x',), baselines=None)
    first = build_holdout_report(**kwargs)
    second = build_holdout_report(**kwargs)
    assert first == second
    assert '闭卷合成留出集' in first and '独立性判定：**不通过**' in first
    assert '端点补分与缓存口径' in first and '没有录制' in first
    for forbidden in ('http://', 'https://', 'api_key', 'Bearer', 'LLM_API_KEY', 'SR_CONFIG'):
        assert forbidden not in first


def test_holdout_main_fails_cleanly_with_missing_file(tmp_path):
    """缺题集时只报短句和退出码 1,不写报告、不读真实配置。"""
    out = tmp_path / 'report.md'
    assert main(['--holdout', str(tmp_path / 'missing.json'), '--out', str(out)],
                poster=_poster, config=CONFIG) == 1
    assert not out.exists()

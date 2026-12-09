# tests/test_retrieval_index.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:确定性检索缓存。假 embed / 假 rerank 全离线,不碰端点。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

import pytest

from repair_lab.endpoints import EndpointConfig
from repair_lab.metadata import ColumnMeta, MetadataIndex, ModelMeta, load_metadata
from repair_lab.retrieval_index import (
    build_documents, build_index, candidate_models, collect_questions, cosine,
    literal_scores, load_index, pack_floats, parse_questions, unpack_floats,
    write_index,
)
from repair_lab.trace import write_json
from sql_compiler.models import Model, PhysicalTable, SemanticLayer

ROOT = Path(__file__).parent.parent
REAL = ROOT / 'semantic_schema'
QUESTIONS_FILE = ROOT / '200道问题SQL清单-修订.md'
CASES_FILE = ROOT / 'cases' / 's2gs_official.json'

CONFIG = EndpointConfig(
    embed_base='http://embed.test/v1', embed_model='fake-embed', embed_api_key='empty',
    rerank_base='http://rerank.test/v1', rerank_model='fake-rerank', rerank_api_key='empty',
)


def _meta():
    def col(name, description=None, primary=False):
        return ColumnMeta(name, 'STRING', description, (), None, (), primary, False)

    models = {
        'alpha': ModelMeta('alpha', '设备轨迹明细', '轨迹表', '位置', '明细', '天', '设备轨迹',
                           'did', {'did': col('did', '设备唯一标识', True),
                                   'country': col('country', '国家')}),
        'beta': ModelMeta('beta', 'AOI 信息', 'AOI 表', '位置', '维表', '静态', '兴趣点',
                          'id', {'id': col('id', 'AOI 编号', True),
                                 'industry': col('industry', '行业')}),
        'gamma': ModelMeta('gamma', '应用分类', '应用表', '应用', '维表', '静态', '社交 App',
                           'pkg', {'pkg': col('pkg', '包名', True),
                                   'category': col('category', '分类')}),
    }
    return MetadataIndex(models, ())


def _layer():
    models = {}
    for name, meta in _meta().models.items():
        columns = tuple(sorted(meta.columns))
        models[name] = Model(name, PhysicalTable(None, None, name),
                             columns, frozenset(columns), {})
    return SemanticLayer(models, {}, (), None, None)


def _vector(text):
    return [1.0, float(len(text) % 5 + 1), float(sum(ord(c) for c in text) % 7 + 1)]


def _poster(url, payload, api_key, timeout):
    if url.endswith('/embeddings'):
        return {'data': [{'embedding': _vector(text)} for text in payload['input']]}
    documents = payload['documents']
    return {'results': [{'index': i, 'relevance_score': 1.0 / (i + 1)}
                        for i in range(len(documents))]}


def test_real_corpus_is_deterministic_and_single_line():
    metadata = load_metadata(REAL)
    layer = __import__('sql_compiler').load_layer(REAL).layer
    first = build_documents(metadata, layer)
    second = build_documents(metadata, layer)
    assert first == second
    assert len(first.models) == 170
    assert len(first.documents) == 170
    assert list(first.models) == sorted(first.models)
    assert all(doc and '\n' not in doc and len(doc) <= 800 for doc in first.documents)
    assert len(first.sha256) == 64


def test_float32_round_trip():
    assert unpack_floats(pack_floats((1.0, -0.5, 0.25))) == pytest.approx((1.0, -0.5, 0.25))
    assert pack_floats(()) == ''


def test_literal_scores_prefer_matching_chinese_bigrams():
    names = ('alpha', 'beta')
    docs = ('设备轨迹明细 轨迹表 国家', 'AOI 信息 行业')
    scores = literal_scores('查询轨迹表覆盖国家数', names, docs)
    assert scores['alpha'] > scores['beta']
    assert cosine((1.0, 0.0), (1.0, 0.0)) == 1.0
    assert cosine((1.0, 0.0), (0.0, 1.0)) == 0.0


def test_build_index_with_fake_endpoints_and_deterministic_cache(tmp_path):
    metadata, layer = _meta(), _layer()
    questions = ('查询轨迹表', '查询 AOI 信息')
    index = build_index(metadata, layer, CONFIG, questions,
                        candidate_k=2, poster=_poster)
    assert index.models == ('alpha', 'beta', 'gamma')
    assert index.candidate_k == 2
    assert set(index.question_vectors) == set(questions)
    assert set(index.rerank_scores) == set(questions)
    assert all(set(scores) <= set(index.models) for scores in index.rerank_scores.values())
    assert candidate_models(questions[0], index) == tuple(sorted(candidate_models(questions[0], index)))

    path = tmp_path / 'index.json'
    write_index(path, index)
    first = path.read_bytes()
    write_index(path, index)
    assert path.read_bytes() == first
    text = path.read_text(encoding='utf-8')
    assert 'http' not in text and 'empty' not in text
    assert 'api_key' not in text and 'Bearer' not in text
    assert '2026-' not in text
    assert load_index(path, metadata, layer) == index


def test_load_index_rejects_corpus_fingerprint_mismatch(tmp_path):
    metadata, layer = _meta(), _layer()
    index = build_index(metadata, layer, CONFIG, ('查询轨迹表',), poster=_poster)
    path = tmp_path / 'index.json'
    write_index(path, index)
    payload = json.loads(path.read_text(encoding='utf-8'))
    payload['corpus_sha256'] = '0' * 64
    write_json(path, payload)
    with pytest.raises(ValueError, match='corpus_sha256'):
        load_index(path, metadata, layer)


def test_build_index_rejects_inconsistent_vector_dimensions():
    metadata, layer = _meta(), _layer()

    def poster(url, payload, api_key, timeout):
        return {'data': [{'embedding': _vector(text)[:2 if len(text) > 10 else 3]}
                         for text in payload['input']]}

    with pytest.raises(ValueError, match='向量维度'):
        build_index(metadata, layer, CONFIG, ('短题',), poster=poster)


def test_parse_all_200_questions_and_pair_each_with_one_sql_block():
    items = parse_questions(QUESTIONS_FILE)
    assert len(items) == 200
    assert [item['id'] for item in items] == [f'Q{i}' for i in range(1, 201)]
    assert all(item['question'] and item['sql'] for item in items)
    by_id = {item['id']: item for item in items}
    assert '会话时长' in by_id['Q185']['question']
    assert 'P95' in by_id['Q185']['question']
    assert '\\nFROM' in by_id['Q192']['sql']


def test_collect_questions_merges_official_cases_and_review_list():
    cases = json.loads(CASES_FILE.read_text(encoding='utf-8'))
    questions = collect_questions(CASES_FILE, QUESTIONS_FILE)
    assert len(questions) >= 200
    assert list(questions) == sorted(set(questions))
    assert all(case['question'] in questions for case in cases)

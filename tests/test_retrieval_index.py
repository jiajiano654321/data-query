# tests/test_retrieval_index.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:确定性检索缓存。假 embed / 假 rerank 全离线,不碰端点。
# ---------------------------------------------------------------------------
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from repair_lab.endpoints import EndpointConfig
from repair_lab.metadata import ColumnMeta, MetadataIndex, ModelMeta, load_metadata
from repair_lab.retrieval_index import (
    DEFAULT_DESC_BUDGET, NO_COMPRESSION, WIDE_DOC_THRESHOLD, RetrievalIndex,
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
    # -1 = 关掉宽表压缩,拿全文语料检查「不截长度」的口径。
    first = build_documents(metadata, layer, NO_COMPRESSION)
    second = build_documents(metadata, layer, NO_COMPRESSION)
    assert first == second
    assert len(first.models) == 170
    assert len(first.documents) == 170
    assert list(first.models) == sorted(first.models)
    assert all(doc and '\n' not in doc for doc in first.documents)
    # 取消 800 字符截断:真实语料确实有超长文档,末尾的列说明不能被砍掉。
    assert max(len(doc) for doc in first.documents) > 800
    name, longest = max(zip(first.models, first.documents), key=lambda pair: len(pair[1]))
    last_column = sorted(metadata.models[name].columns)[-1]
    description = metadata.models[name].columns[last_column].description
    assert last_column in longest
    if description:
        assert ' '.join(description.split()) in longest
    assert len(first.sha256) == 64


def test_wide_document_compression_is_switchable_and_deterministic():
    """默认 800 只压 5 份宽表:列名全留、列说明按 IDF 挑,其余 165 份一字不动。"""
    metadata = load_metadata(REAL)
    layer = __import__('sql_compiler').load_layer(REAL).layer
    full = build_documents(metadata, layer, NO_COMPRESSION)
    compressed = build_documents(metadata, layer)
    assert compressed == build_documents(metadata, layer)
    assert compressed.models == full.models
    assert compressed.sha256 != full.sha256 and len(compressed.sha256) == 64
    # 8192 字符级的那张表被压到 5496,但列名一个都没丢。
    long_name, long_text = max(zip(full.models, full.documents), key=lambda p: len(p[1]))
    assert long_name == 'ods_harmony_dna_1h' and len(long_text) == 8235
    i = full.models.index(long_name)
    assert len(compressed.documents[i]) == 5496
    for column_name in sorted(metadata.models[long_name].columns):
        assert column_name in compressed.documents[i]
    assert sum(1 for a, b in zip(full.documents, compressed.documents) if a == b) == 165
    assert sum(1 for doc in full.documents if len(doc) > WIDE_DOC_THRESHOLD) == 5
    assert max(map(len, compressed.documents)) == 5496
    # 2026-12-11 语义层两处 metadata 改动（`dim_did_info_parquet`、`dwd_szlm_did_ip_di`）
    # 让压缩后语料总字符少 1：94898 → 94897。这条常量跟着语料内容走，
    # 宽表压缩本身没变（最长文档仍 5496、仍有 165 份原样）。
    assert sum(map(len, compressed.documents)) == 94897
    assert DEFAULT_DESC_BUDGET == 800
    assert all(doc and '\n' not in doc for doc in compressed.documents)
    # 0 = 列说明一条不留(4698 字符),-2 等同 -1 的全文口径。
    assert len(build_documents(metadata, layer, 0).documents[i]) == 4698
    assert build_documents(metadata, layer, -2) == full
    # 预算越大,语料越长,指纹也跟着变:改预算就是改语料。
    assert len(build_documents(metadata, layer, 1600).documents[i]) == 6298
    assert build_documents(metadata, layer, 1600).sha256 != compressed.sha256


def test_compressed_corpus_is_stable_across_python_hash_seeds():
    """换 hash 种子重建语料必须逐字节一致;否则 load_index() 会误报「请重建」。"""
    script = (
        'from repair_lab.metadata import load_metadata; '
        'from repair_lab.retrieval_index import build_documents; '
        'from sql_compiler import load_layer; '
        'print(build_documents(load_metadata("semantic_schema"), '
        'load_layer("semantic_schema").layer).sha256)'
    )

    def digest(seed):
        env = dict(os.environ, PYTHONHASHSEED=str(seed))
        return subprocess.check_output([sys.executable, '-c', script], cwd=ROOT,
                                       env=env, text=True).strip()

    metadata = load_metadata(REAL)
    layer = __import__('sql_compiler').load_layer(REAL).layer
    assert digest(1) == digest(2) == build_documents(metadata, layer).sha256


def test_load_index_checks_the_same_document_budget(tmp_path):
    """用真实宽表语料造一份 budget=0 的假缓存:换预算读就过不了指纹关卡。"""
    metadata = load_metadata(REAL)
    layer = __import__('sql_compiler').load_layer(REAL).layer
    corpus = build_documents(metadata, layer, 0)
    index = RetrievalIndex(
        models=corpus.models, documents=corpus.documents,
        vectors=((1.0,),) * len(corpus.models), question_vectors={}, rerank_scores={},
        embed_model='fake-embed', rerank_model='fake-rerank',
        corpus_sha256=corpus.sha256, candidate_k=40,
    )
    path = tmp_path / 'index.json'
    write_index(path, index)
    assert load_index(path, metadata, layer, 0) == index
    with pytest.raises(ValueError, match='当前语义层语料不符'):
        load_index(path, metadata, layer)                 # 默认 800,语料不同
    with pytest.raises(ValueError, match='当前语义层语料不符'):
        load_index(path, metadata, layer, NO_COMPRESSION)  # 全文也不同
    # 不传 metadata / layer 时只校验缓存自指纹,诊断脚本仍可纯读盘。
    assert load_index(path).corpus_sha256 == corpus.sha256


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

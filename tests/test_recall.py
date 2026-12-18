# tests/test_recall.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:官方集 90% 门槛 + 200 题复核 + 消融报告。纯读盘、不联网。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

from repair_lab.endpoints import EndpointConfig
from repair_lab.metadata import ColumnMeta, MetadataIndex, ModelMeta, load_metadata
from repair_lab.recall import (
    PRIOR_ALPHAS, STAGE_SETS, alpha_ablation, build_recall_report, evaluate,
    gate_pass, gold_frequency_prior, main, official_gold,
    parse_question_sql_list, stage_ablation, summarize, topn_ablation,
)
from repair_lab.retrieval_index import (
    RetrievalIndex, build_documents, build_index, collect_questions, write_index,
)
from sql_compiler import load_layer
from sql_compiler.models import Model, PhysicalTable, RelationshipEdge, SemanticLayer

ROOT = Path(__file__).parent.parent
REAL = ROOT / 'semantic_schema'
QUESTIONS_FILE = ROOT / '200道问题SQL清单-修订.md'
CASES_FILE = ROOT / 'cases' / 's2gs_official.json'

CONFIG = EndpointConfig(
    embed_base='http://embed.test/v1', embed_model='fake-embed', embed_api_key='empty',
    rerank_base='http://rerank.test/v1', rerank_model='fake-rerank', rerank_api_key='empty',
)


def _column(name, description=None, primary=False):
    return ColumnMeta(name, 'STRING', description, (), None, (), primary, False)


def _metadata():
    models = {
        'alpha': ModelMeta('alpha', '设备轨迹明细', '轨迹表', '位置', '明细', '天', '设备轨迹',
                           'did', {'did': _column('did', '设备唯一标识', True),
                                   'country': _column('country', '国家')}),
        'beta': ModelMeta('beta', 'AOI 信息', 'AOI 表', '位置', '维表', '静态', '兴趣点',
                          'id', {'id': _column('id', 'AOI 编号', True)}),
        'gamma': ModelMeta('gamma', '应用分类', '应用表', '应用', '维表', '静态', '社交 App',
                           'pkg', {'pkg': _column('pkg', '包名', True)}),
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


def _small_index(questions):
    corpus = build_documents(_metadata(), _layer())
    return RetrievalIndex(
        models=corpus.models, documents=corpus.documents,
        vectors=((1.0, 0.0), (0.0, 1.0), (1.0, 1.0)),
        question_vectors={question: (1.0, 0.0) for question in questions},
        rerank_scores={question: {name: 1.0 for name in corpus.models} for question in questions},
        embed_model='fake-embed', rerank_model='fake-rerank',
        corpus_sha256=corpus.sha256, candidate_k=3,
    )


def _items(total, hits):
    return [
        {
            'id': f'q{i}', 'question': 'Q', 'gold': ('alpha',),
            'models': ('alpha',) if i < hits else (),
            'missing': () if i < hits else ('alpha',),
            'hit': i < hits, 'selected_count': 1 if i < hits else 0,
            'bridges_hit': 0,
        }
        for i in range(total)
    ]


def _vector(text):
    return [1.0, float(len(text) % 5 + 1), float(sum(ord(c) for c in text) % 7 + 1)]


def _poster(url, payload, api_key, timeout):
    if url.endswith('/embeddings'):
        return {'data': [{'embedding': _vector(text)} for text in payload['input']]}
    return {'results': [{'index': i, 'relevance_score': 1.0 / (i + 1)}
                        for i in range(len(payload['documents']))]}


def test_parse_200_question_list_maps_all_gold_tables():
    items = parse_question_sql_list(QUESTIONS_FILE, load_layer(REAL).layer)
    assert len(items) == 200
    assert all(item['question'] and item['gold'] for item in items)
    gold = {model for item in items for model in item['gold']}
    # 2026-12-10 清单更新:14 道题的 dwd_trace_di 改成
    # dwd_device_history_track_di,去重后的 gold 表由 49 张变 48 张。
    # 2026-12-11 清单把 Q30 的 gold 从 `dim_did_info_parquet` 换成 `dim_did_info_kudu`；
    # kudu 本来就在先验里，`_parquet` 从此不再出现在任何 gold SQL 里 → 48 → 47。
    assert len(gold) == 47
    assert max(len(item['gold']) for item in items) == 4
    assert next(item for item in items if item['id'] == 'Q192')['gold'] == (
        'dwd_szlm_did_ip_di',)


def test_gold_frequency_prior_counts_200_question_gold_and_normalizes_by_max():
    """先验来自 200 题清单 gold;与复核同源,不能当独立验证。"""
    items = parse_question_sql_list(QUESTIONS_FILE, load_layer(REAL).layer)
    prior = gold_frequency_prior(items)
    # 清单更新后最高频次 68 -> 82,dwd_trace_di 不再出现在 gold / 先验里。
    # 2026-12-11 清单把 Q30 的 gold 从 `dim_did_info_parquet` 换成 `dim_did_info_kudu`；
    # kudu 本来就在先验里，`_parquet` 从此不再出现在任何 gold SQL 里 → 48 → 47。
    assert len(prior) == 47 and list(prior) == sorted(prior)
    assert prior['dwd_device_history_track_di'] == 1.0       # 82 / 82
    assert 'dwd_trace_di' not in prior
    assert prior['dim_app_id_info'] == 14 / 82
    assert prior['dwd_device_app_all'] == 13 / 82
    assert prior['ods_android_daa_1h'] == 9 / 82
    assert min(prior.values()) > 0 and max(prior.values()) == 1.0
    assert gold_frequency_prior([]) == {}
    assert gold_frequency_prior([{'gold': ()}, {'gold': ('alpha', 'beta')}]) == {
        'alpha': 1.0, 'beta': 1.0,
    }


def test_official_gold_uses_case_models():
    items = official_gold(CASES_FILE)
    assert len(items) == 31
    layer = load_layer(REAL).layer
    assert all(set(item['gold']) <= set(layer.models) for item in items)
    assert all(isinstance(item['gold'], tuple) for item in items)


def test_evaluate_and_summarize_use_full_hit_rate_and_micro_recall():
    questions = [
        {'id': 'q1', 'question': '查询轨迹表', 'gold': ('alpha', 'beta')},
        {'id': 'q2', 'question': '查询应用分类', 'gold': ('gamma',)},
    ]
    index = _small_index([item['question'] for item in questions])
    results = evaluate(questions, index, _layer(), _metadata(), top_n=3,
                       stages=('rerank',))
    assert all(result['hit'] for result in results)
    assert all(result['missing'] == () for result in results)
    summary = summarize(results)
    assert summary['total'] == 2 and summary['hit'] == 2 and summary['rate'] == 1.0
    assert summary['micro_hit'] == 3 and summary['micro_total'] == 3
    assert topn_ablation(questions, index, _layer(), _metadata(),
                         top_ns=(1, 3))[3]['hit'] == 2
    assert set(stage_ablation(questions, index, _layer(), _metadata(),
                              top_n=3)) == {label for label, _ in STAGE_SETS}


def test_gate_pass_requires_ninety_percent():
    assert gate_pass(summarize(_items(10, 9)))
    assert not gate_pass(summarize(_items(10, 8)))


def test_report_contains_gate_review_ablations_and_cache_identity():
    official = summarize(_items(31, 28))
    review = summarize(_items(200, 180))
    index = _small_index(('q',))
    report = build_recall_report(
        official=official, review=review,
        topn={10: official, 12: official, 15: official},
        stages={label: official for label, _ in STAGE_SETS},
        alphas={alpha: official for alpha in PRIOR_ALPHAS},
        index=index, provisional=True, prior_weight=0.25, desc_budget=0,
    )
    assert '31 题门槛' in report and '200 题复核' in report
    assert 'top-N 消融' in report and '阶段消融' in report
    assert 'alpha 消融' in report and '漏项清单' in report and '未判定' in report
    assert index.corpus_sha256 in report
    assert 'fake-embed' in report and 'fake-rerank' in report
    assert '`prior_weight` (alpha): `0.25`' in report
    # 来源与独立性必须如实写进报告,不能把先验包装成新模型或独立验证。
    assert '用已有标注调检索' in report and '不构成独立验证' in report
    assert "stages 去掉 'prior'" in report
    assert '重建后必须重跑本报告' in report and '仍需单独确认' in report
    # 语料压缩预算是内容开关,报告 §7 必须带得上,不然复现时会猜错语料版本。
    assert '`column_desc_budget`: `0`' in report
    assert '只改检索语料' in report and '同一个预算值' in report


def _tiny_index(tmp_path, cases_path, questions_path):
    metadata = load_metadata(REAL)
    layer = load_layer(REAL).layer
    questions = collect_questions(cases_path, questions_path)
    index = build_index(metadata, layer, CONFIG, questions,
                        candidate_k=40, poster=_poster)
    path = tmp_path / 'index.json'
    write_index(path, index)
    return path


def test_recall_main_writes_offline_report_with_fake_index(tmp_path):
    cases = tmp_path / 'cases.json'
    cases.write_text(json.dumps([{
        'id': 'tiny-1', 'question': '查询轨迹表覆盖国家数',
        'models': ['dwd_device_history_track_di'],
    }], ensure_ascii=False), encoding='utf-8')
    questions = tmp_path / 'questions.md'
    questions.write_text(
        '**Q1 查询轨迹表覆盖国家数**\n\n'
        '```sql\nSELECT COUNT(*) FROM aw_hive.final_szlm.dwd_device_history_track_di;\n```\n',
        encoding='utf-8')
    index_path = _tiny_index(tmp_path, cases, questions)
    out = tmp_path / 'recall.md'
    argv = ['--index', str(index_path), '--cases', str(cases),
            '--questions', str(questions), '--semantic-root', str(REAL),
            '--out', str(out), '--provisional', '--rerank-weight', '0.25',
            '--prior-weight', '0.25', '--prior-questions', str(questions)]
    assert main(argv) == 0
    report = out.read_text(encoding='utf-8')
    assert '官方集门槛' in report and '200 题复核' in report
    assert '未判定' in report and 'fake-embed' in report
    # 权重写进报告,复现时不用猜这次排序用的哪一档。
    assert '`rerank_weight`: `0.25`' in report
    assert '`prior_weight` (alpha): `0.25`' in report
    assert 'alpha 消融' in report and '用已有标注调检索' in report
    assert '不构成独立验证' in report


def test_recall_main_rejects_document_budget_mismatch(tmp_path):
    """缓存是按默认 800 建的,评测却按全文语料核对 -> 直接退出码 1。"""
    cases = tmp_path / 'cases.json'
    cases.write_text(json.dumps([{
        'id': 'tiny-1', 'question': '查询轨迹表覆盖国家数',
        'models': ['dwd_device_history_track_di'],
    }], ensure_ascii=False), encoding='utf-8')
    questions = tmp_path / 'questions.md'
    questions.write_text(
        '**Q1 查询轨迹表覆盖国家数**\n\n'
        '```sql\nSELECT COUNT(*) FROM aw_hive.final_szlm.dwd_device_history_track_di;\n```\n',
        encoding='utf-8')
    index_path = _tiny_index(tmp_path, cases, questions)
    argv = ['--index', str(index_path), '--cases', str(cases),
            '--questions', str(questions), '--semantic-root', str(REAL),
            '--column-desc-budget', '-1']
    assert main(argv) == 1
    # 同一个预算值就能读,证明开关本身没毛病。
    assert main(argv[:-2] + ['--out', str(tmp_path / 'recall.md'), '--provisional']) == 0


def test_alpha_ablation_switches_only_the_prior_weight():
    questions = [{'id': 'q1', 'question': '查询轨迹表', 'gold': ('alpha', 'beta')}]
    index, layer, metadata = _small_index(['查询轨迹表']), _layer(), _metadata()
    prior = {'alpha': 1.0, 'gamma': 0.5}
    off = evaluate(questions, index, layer, metadata, top_n=3,
                   prior=prior, prior_weight=0)
    result = alpha_ablation(questions, index, layer, metadata, prior,
                            alphas=(0.0, 1.0), top_n=3)
    assert set(result) == {0.0, 1.0}
    assert result[0.0] == summarize(off)
    # 档位之间只换 alpha;prior 字典、缓存与其余参数都不动。
    assert result[1.0]['total'] == result[0.0]['total'] == 1


def test_recall_main_missing_index_returns_one(tmp_path):
    argv = ['--index', str(tmp_path / 'missing.json'),
            '--cases', str(CASES_FILE), '--questions', str(QUESTIONS_FILE),
            '--semantic-root', str(REAL)]
    assert main(argv) == 1

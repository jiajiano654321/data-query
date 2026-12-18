# tests/test_iter3_select_cli.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步端到端:--mode index 离线建缓存、--context select 的
# record/replay 一致性、缺缓存不落产物、旧 run 回放不回归。
# ---------------------------------------------------------------------------
import json
import shutil
from pathlib import Path

import pytest

from repair_lab.cli import main
from repair_lab.endpoints import EndpointConfig
from repair_lab.llm import LLMConfig, read_entries
from repair_lab.metadata import load_metadata
from repair_lab.retrieval_index import build_index, load_index, write_index
from repair_lab.trace import sha256_tree
from sql_compiler import load_layer

ROOT = Path(__file__).parent.parent
MIN = ROOT / 'tests' / 'fixtures' / 'semantic_min'
BROKEN = 'SELECT amount FROM orders'
FIXED = 'SELECT amt FROM orders'

CONFIG = EndpointConfig(
    embed_base='http://embed.test/v1', embed_model='fake-embed', embed_api_key='empty',
    rerank_base='http://rerank.test/v1', rerank_model='fake-rerank', rerank_api_key='empty',
)


def _vector(text):
    return [1.0, float(len(text) % 5 + 1), float(sum(ord(c) for c in text) % 7 + 1)]


def _poster(url, payload, api_key, timeout):
    if url.endswith('/embeddings'):
        return {'data': [{'embedding': _vector(text)} for text in payload['input']]}
    return {'results': [{'index': i, 'relevance_score': 1.0 / (i + 1)}
                        for i in range(len(payload['documents']))]}


def _lab(tmp_path):
    cases = tmp_path / 'cases.json'
    cases.write_text(json.dumps([{
        'id': 'q_amount', 'question': '查询 orders 的金额',
        'models': ['orders', 'other'], 'broken_sql': BROKEN, 'fixed_sql': FIXED,
    }], ensure_ascii=False), encoding='utf-8')
    prompts = tmp_path / 'prompts'
    shutil.copytree(ROOT / 'prompts', prompts)
    questions = tmp_path / 'questions.md'
    questions.write_text(
        '**Q1 查询 orders 的金额**\n\n```sql\nSELECT amt FROM orders;\n```\n',
        encoding='utf-8')
    return {'cases': cases, 'prompts': prompts, 'questions': questions,
            'cassettes': tmp_path / 'cassettes', 'root': MIN}


def _args(lab, mode, out, extra=()):
    return ['--mode', mode, '--run-id', 'run-1', '--config', 'A',
            '--cases', str(lab['cases']), '--prompts', str(lab['prompts']),
            '--cassettes', str(lab['cassettes']), '--out', str(out),
            '--semantic-root', str(lab['root']), '--emit', 'bare', '--rounds', '2',
            # 先验清单显式指向小 fixture,免得默认 200 题清单依赖 pytest 的 cwd。
            '--prior-questions', str(lab['questions']),
            *extra]


def _record(lab, out, extra=()):
    return main(_args(lab, 'record', out, extra), live=lambda prompt: FIXED,
                llm_config=LLMConfig(model='demo-model', temperature=0.0))


def _replay(lab, out, extra=()):
    return main(_args(lab, 'replay', out, extra))


def _fake_index(path, lab):
    metadata = load_metadata(lab['root'])
    layer = load_layer(lab['root']).layer
    cases = json.loads(lab['cases'].read_text(encoding='utf-8'))
    questions = [case['question'] for case in cases]
    index = build_index(metadata, layer, CONFIG, questions,
                        candidate_k=3, poster=_poster)
    write_index(path, index)
    return path


def _json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def test_mode_index_builds_cache_offline_without_run_id(tmp_path, capsys):
    lab = _lab(tmp_path)
    out = tmp_path / 'index.json'
    argv = ['--mode', 'index', '--cases', str(lab['cases']),
            '--questions', str(lab['questions']), '--semantic-root', str(lab['root']),
            '--index-out', str(out), '--candidate-k', '3']
    assert main(argv, poster=_poster, endpoint_config=CONFIG) == 0
    assert 'index 完成' in capsys.readouterr().out
    assert out.is_file()
    metadata, layer = load_metadata(lab['root']), load_layer(lab['root']).layer
    assert len(load_index(out, metadata, layer).models) == 3


def test_select_without_cache_fails_before_writing_artifacts(tmp_path):
    lab = _lab(tmp_path)
    out = tmp_path / 'out'
    extra = ('--context', 'select', '--retrieval-index', str(tmp_path / 'missing.json'),
             '--top-n', '3')
    assert _record(lab, out, extra) == 1
    assert not (lab['cassettes'] / 'run-1.jsonl').exists()
    assert not out.exists()


def test_select_record_replay_is_byte_identical(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = ('--start', 'broken', '--grade', '--context', 'select',
             '--retrieval-index', str(index_path), '--top-n', '3')
    recorded, replayed = tmp_path / 'recorded', tmp_path / 'replayed'
    assert _record(lab, recorded, extra) == 0
    assert _replay(lab, replayed, extra) == 0

    entries = read_entries(lab['cassettes'] / 'run-1.jsonl')
    assert entries and all('检索式上下文' in e['call']['prompt'] for e in entries)
    manifest = _json(recorded / 'run-1' / 'manifest.json')
    assert manifest['options']['context'] == 'select'
    assert manifest['options']['top_n'] == 3
    assert manifest['options']['retrieval_index_sha256'] == sha256_tree(index_path)
    assert 'column_desc_budget' not in manifest['options']  # 默认值不写进 options

    left = _json(recorded / 'run-1' / 'manifest.json')
    right = _json(replayed / 'run-1' / 'manifest.json')
    assert left.pop('mode') == 'record'
    assert right.pop('mode') == 'replay'
    assert left == right
    for name in ('summary.json', 'A/q_amount.json'):
        assert (recorded / 'run-1' / name).read_bytes() == (replayed / 'run-1' / name).read_bytes()


def test_cli_sorting_defaults_come_from_retrieval_constants():
    """CLI 默认值必须跟着检索模块的常量走,不许另抄一份数字。"""
    from repair_lab import retrieval
    from repair_lab.cli import _parser
    args = _parser().parse_args(['--mode', 'record'])
    assert args.top_n == retrieval.DEFAULT_TOP_N == 20
    assert args.rerank_weight == retrieval.DEFAULT_RERANK_WEIGHT == 0.3
    assert args.prior_weight == retrieval.DEFAULT_PRIOR_WEIGHT == 1.0


def test_select_rerank_weight_reaches_manifest_and_replays(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = ('--start', 'broken', '--context', 'select',
             '--retrieval-index', str(index_path), '--top-n', '3',
             '--rerank-weight', '0')
    recorded, replayed = tmp_path / 'recorded', tmp_path / 'replayed'
    assert _record(lab, recorded, extra) == 0
    assert _replay(lab, replayed, extra) == 0
    options = _json(recorded / 'run-1' / 'manifest.json')['options']
    assert options['context'] == 'select' and options['rerank_weight'] == 0
    assert (recorded / 'run-1' / 'A/q_amount.json').read_bytes() == (
        replayed / 'run-1' / 'A/q_amount.json').read_bytes()


def test_select_prior_weight_reaches_manifest_and_replays(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = ('--start', 'broken', '--context', 'select',
             '--retrieval-index', str(index_path), '--top-n', '3',
             '--prior-weight', '0.25')
    recorded, replayed = tmp_path / 'recorded', tmp_path / 'replayed'
    assert _record(lab, recorded, extra) == 0
    assert _replay(lab, replayed, extra) == 0
    options = _json(recorded / 'run-1' / 'manifest.json')['options']
    assert options['prior_weight'] == 0.25
    # 第五类输入(先验清单)只记内容指纹,不记端点 / 密钥 / 时间戳。
    assert options['prior_questions_sha256'] == sha256_tree(lab['questions'])
    assert (recorded / 'run-1' / 'A/q_amount.json').read_bytes() == (
        replayed / 'run-1' / 'A/q_amount.json').read_bytes()


def test_select_document_budget_reaches_manifest_and_replays(tmp_path):
    """语料预算非默认时记进 options;同一预算下 record/replay 逐字节一致。"""
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = ('--start', 'broken', '--context', 'select',
             '--retrieval-index', str(index_path), '--top-n', '3',
             '--column-desc-budget', '-1')
    recorded, replayed = tmp_path / 'recorded', tmp_path / 'replayed'
    assert _record(lab, recorded, extra) == 0
    assert _replay(lab, replayed, extra) == 0
    options = _json(recorded / 'run-1' / 'manifest.json')['options']
    assert options['column_desc_budget'] == -1
    assert (recorded / 'run-1' / 'A/q_amount.json').read_bytes() == (
        replayed / 'run-1' / 'A/q_amount.json').read_bytes()


def test_select_prior_off_skips_questions_fingerprint(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = ('--start', 'broken', '--context', 'select',
             '--retrieval-index', str(index_path), '--top-n', '3',
             '--prior-weight', '0')
    assert _record(lab, tmp_path / 'recorded', extra) == 0
    options = _json(tmp_path / 'recorded' / 'run-1' / 'manifest.json')['options']
    assert options['prior_weight'] == 0
    assert 'prior_questions_sha256' not in options


def test_invalid_context_is_rejected(tmp_path):
    lab = _lab(tmp_path)
    with pytest.raises(SystemExit) as exc:
        main(_args(lab, 'record', tmp_path / 'out', ('--context', 'nope')))
    assert exc.value.code == 2


def _normalise(name, obj):
    """旧 control 录于 key_elements 之前;只比不受判分升级影响的字段。

    也丢掉 manifest 的 `semantic_root_sha256`:那是**输入指纹**,2026-12-11 语义层
    改过一次(旧层 `5aef8f24…` 无留档 → 新层 `ea41b75c…`,已归档到 `docs/archive/`),
    旧 control 的 manifest 记的是旧值。丢掉的是「哪一代层」这个事实,不是回放能不能过
    —— 回放本身在这里仍要求退出码 0 且文件集合一致。
    """
    if name == 'manifest.json':
        obj.pop('mode', None)
        obj.pop('semantic_root_sha256', None)
    elif name == 'summary.json':
        for counts in obj.values():
            counts.pop('grade', None)
            counts.pop('key_elements', None)
    elif 'rounds' in obj:
        obj.pop('grade', None)
    return obj


def test_historical_control_replay_does_not_regress(tmp_path):
    out = tmp_path / 'old'
    # 这条历史对照磁带是拿收口前那版标准答案（含 `dwd_trace_di`）录的，
    # broken_sql 进了 prompt、manifest 也记着那一版指纹 —— 必须读归档快照，
    # 否则 R-018 收口会把它撞成 CassetteMiss。见 tests/test_r018_closure.py。
    argv = ['--mode', 'replay', '--run-id', 'official-2026-12-08-unified',
            '--config', 'all',
            '--cases', 'cases/archive/s2gs_official.r018-unclosed.json',
            '--prompts', 'prompts', '--cassettes', 'cassettes', '--out', str(out),
            '--semantic-root', 'semantic_schema', '--dialect', 'hive',
            '--emit', 'catalog', '--start', 'broken', '--grade', '--rounds', '4']
    assert main(argv) == 0
    committed = ROOT / 'traces' / 'official-2026-12-08-unified'
    replayed = out / 'official-2026-12-08-unified'
    left = {p.relative_to(committed).as_posix(): p for p in committed.rglob('*.json')}
    right = {p.relative_to(replayed).as_posix(): p for p in replayed.rglob('*.json')}
    assert set(left) == set(right)
    for name in sorted(left):
        assert _normalise(name, _json(left[name])) == _normalise(name, _json(right[name])), name

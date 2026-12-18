# tests/test_gold_context.py
# ---------------------------------------------------------------------------
# --gold-context(挂在 --two-round 上的默认关开关)的离线测试:前置校验、
# 整条跳过第一轮 select、第二轮上下文用 gold 表、修复反馈同集合、
# manifest 选项、默认关路径逐字节稳定、record/replay 一致。
# 全部 tmp_path + 注入式 live / 假端点,不联网、不碰仓库里的磁带 / trace / 缓存。
# ---------------------------------------------------------------------------
import hashlib
import json
import shutil
from pathlib import Path

import pytest
from sql_compiler import Options, load_layer

from repair_lab.cli import _parser, main
from repair_lab.endpoints import EndpointConfig
from repair_lab.feedback import build_feedback
from repair_lab.llm import Cassette, LLMConfig, read_entries
from repair_lab.loop import load_prompts, render_prompt, run_case
from repair_lab.metadata import load_metadata
from repair_lab.retrieval_index import build_index, write_index
from repair_lab.two_round import SELECT_INSTRUCTION, render_selected_context

ROOT = Path(__file__).parent.parent
MIN = ROOT / 'tests' / 'fixtures' / 'semantic_min'
BROKEN = 'SELECT amount FROM orders'
FIXED = 'SELECT amt FROM orders'
GOLD = ['orders', 'other']
CONFIG = LLMConfig(model='demo-model', temperature=0.0)
ENDPOINT = EndpointConfig(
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


def two_round_live(prompt):
    """第一轮只选 orders 这一张表和一句理由;第二轮写编译不过的 SQL,修复轮给对的。"""
    if SELECT_INSTRUCTION in prompt:
        return '- orders: 题干提到金额,orders 有金额列\n'
    if '上一轮 SQL' in prompt:
        return FIXED
    return BROKEN


def _lab(tmp_path):
    cases = tmp_path / 'cases.json'
    cases.write_text(json.dumps([{
        'id': 'q_amount', 'question': '查询 orders 的金额',
        'models': GOLD, 'broken_sql': BROKEN, 'fixed_sql': FIXED,
    }], ensure_ascii=False), encoding='utf-8')
    prompts = tmp_path / 'prompts'
    shutil.copytree(ROOT / 'prompts', prompts)
    questions = tmp_path / 'questions.md'
    questions.write_text(
        '**Q1 查询 orders 的金额**\n\n```sql\nSELECT amt FROM orders;\n```\n',
        encoding='utf-8')
    return {'cases': cases, 'prompts': prompts, 'questions': questions,
            'cassettes': tmp_path / 'cassettes', 'root': MIN}


def _cassette(lab, run_id='run-1'):
    return lab['cassettes'] / f'{run_id}.jsonl'


def _args(lab, mode, out, extra=(), *, run_id='run-1'):
    return ['--mode', mode, '--run-id', run_id, '--config', 'C',
            '--cases', str(lab['cases']), '--prompts', str(lab['prompts']),
            '--cassettes', str(lab['cassettes']), '--out', str(out),
            '--semantic-root', str(lab['root']), '--emit', 'bare', '--rounds', '3',
            '--prior-questions', str(lab['questions']), *extra]


def _record(lab, out, extra=(), *, run_id='run-1', live=two_round_live):
    return main(_args(lab, 'record', out, extra, run_id=run_id),
                live=live, llm_config=CONFIG)


def _replay(lab, out, extra=(), *, run_id='run-1'):
    return main(_args(lab, 'replay', out, extra, run_id=run_id))


def _fake_index(path, lab):
    metadata = load_metadata(lab['root'])
    layer = load_layer(lab['root']).layer
    cases = json.loads(lab['cases'].read_text(encoding='utf-8'))
    index = build_index(metadata, layer, ENDPOINT, [c['question'] for c in cases],
                        candidate_k=3, poster=_poster)
    write_index(path, index)
    return path


def _select_extra(index_path):
    return ('--context', 'select', '--retrieval-index', str(index_path),
            '--top-n', '3', '--fair-context', '--value-domain-columns')


def _json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def _trace(out, run_id='run-1'):
    return _json(out / run_id / 'C' / 'q_amount.json')


def _tree_digest(run):
    h = hashlib.sha256()
    for path in sorted(run.rglob('*.json')):
        h.update(path.relative_to(run).as_posix().encode('utf-8'))
        h.update(b'\0')
        h.update(path.read_bytes())
        h.update(b'\n')
    return h.hexdigest()


# --- 前置校验 ---------------------------------------------------------------

def test_switch_default_off_and_rejects_wrong_combinations(tmp_path, capsys):
    assert _parser().parse_args(['--mode', 'record', '--run-id', 'x']).gold_context is False
    lab = _lab(tmp_path)
    assert _record(lab, tmp_path / 'out', ('--gold-context',)) == 1
    assert '--two-round' in capsys.readouterr().err
    assert _record(lab, tmp_path / 'out',
                   ('--two-round', '--gold-context', '--start', 'broken')) == 1
    assert '--start generate' in capsys.readouterr().err
    assert not _cassette(lab).exists() and not (tmp_path / 'out').exists()


def test_run_case_rejects_gold_context_outside_two_round():
    case = {'id': 'q', 'question': '金额', 'models': GOLD}
    cassette = Cassette(Path('missing.jsonl'), CONFIG, mode='record', live=lambda p: '')
    layer = load_layer(MIN).layer
    metadata = load_metadata(MIN)
    with pytest.raises(ValueError, match='--two-round'):
        run_case(case, 'C', {}, cassette, layer, Options(),
                 gold_context=True, metadata=metadata)
    with pytest.raises(ValueError, match='--start generate'):
        run_case(case, 'C', {}, cassette, layer, Options(), start='broken',
                 two_round=True, gold_context=True, metadata=metadata)


# --- 打开的分支 -------------------------------------------------------------

def test_gold_context_skips_first_round_and_uses_gold_tables(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = (*_select_extra(index_path), '--two-round', '--gold-context')
    assert _record(lab, tmp_path / 'recorded', extra) == 0
    entries = read_entries(_cassette(lab))
    roles = [e['call']['role'] for e in entries]
    assert 'select' not in roles
    assert roles.count('generate') == 1
    generate = next(e for e in entries if e['call']['role'] == 'generate')
    assert generate['call']['config'] is None and generate['call']['round'] == 1
    assert generate['call']['case_id'] == 'q_amount'
    layer, metadata = load_layer(MIN).layer, load_metadata(MIN)
    context = render_selected_context(layer, metadata, GOLD)
    expected = render_prompt(load_prompts(lab['prompts'])['generate'],
                             question='查询 orders 的金额', schema_context=context,
                             sql='', feedback='', round=1)
    assert generate['call']['prompt'] == expected
    trace = _trace(tmp_path / 'recorded')
    selection = trace['table_selection']
    assert selection['status'] == 'skipped_gold_context'
    assert selection['models'] == GOLD
    assert selection['llm'] is None
    assert selection['call_status'] == {'select': 'skipped_gold_context', 'generate': 'ok'}
    assert not any(key in selection for key in
                   ('reasons', 'allowed_count', 'invalid', 'malformed', 'lines'))
    assert trace['rounds'][0]['llm']['role'] == 'generate'
    assert trace['rounds'][0]['llm']['key'] == generate['key']
    assert trace['rounds'][1]['feedback'] == build_feedback(
        'C', trace['rounds'][0]['compile'], layer, GOLD)
    manifest = _json(tmp_path / 'recorded' / 'run-1' / 'manifest.json')
    assert manifest['options']['gold_context'] is True
    assert manifest['options']['two_round'] is True


def test_gold_context_prompt_differs_from_first_round_selection(tmp_path):
    """关时第二轮只含第一轮选中的 orders;开时只含 gold(orders + other)。"""
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = (*_select_extra(index_path), '--two-round')
    assert _record(lab, tmp_path / 'off', extra) == 0
    assert _record(lab, tmp_path / 'on', (*extra, '--gold-context'), run_id='run-2') == 0
    off, on = _trace(tmp_path / 'off'), _trace(tmp_path / 'on', 'run-2')
    layer, metadata = load_layer(MIN).layer, load_metadata(MIN)
    off_second = off['rounds'][0]['llm']['prompt']
    on_second = on['rounds'][0]['llm']['prompt']
    assert off['table_selection']['models'] == ['orders']
    assert off['table_selection']['status'] == 'ok'
    assert off_second == render_prompt(load_prompts(lab['prompts'])['generate'],
                                       question='查询 orders 的金额',
                                       schema_context=render_selected_context(layer, metadata, ['orders']),
                                       sql='', feedback='', round=1)
    assert on_second == render_prompt(load_prompts(lab['prompts'])['generate'],
                                      question='查询 orders 的金额',
                                      schema_context=render_selected_context(layer, metadata, GOLD),
                                      sql='', feedback='', round=1)
    assert '- model other 业务信息' in on_second and '- model other 业务信息' not in off_second
    assert off['context_models'] == on['context_models']
    assert on['rounds'][1]['feedback'] == build_feedback(
        'C', on['rounds'][0]['compile'], layer, GOLD)


def test_gold_context_is_independent_of_rules_full(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    assert _record(lab, tmp_path / 'recorded',
                   (*_select_extra(index_path), '--two-round', '--gold-context',
                    '--rules-full')) == 0
    entries = read_entries(_cassette(lab))
    assert 'select' not in [e['call']['role'] for e in entries]
    second = next(e['call']['prompt'] for e in entries if e['call']['role'] == 'generate')
    assert second.count('- 业务规则') == 1
    assert _trace(tmp_path / 'recorded')['table_selection']['status'] == 'skipped_gold_context'
    options = _json(tmp_path / 'recorded' / 'run-1' / 'manifest.json')['options']
    assert options['gold_context'] is True and options['rules_full'] is True


def test_gold_context_record_replay_is_byte_identical(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = (*_select_extra(index_path), '--two-round', '--gold-context')
    assert _record(lab, tmp_path / 'recorded', extra) == 0
    assert _replay(lab, tmp_path / 'replayed', extra) == 0
    left, right = tmp_path / 'recorded' / 'run-1', tmp_path / 'replayed' / 'run-1'
    a, b = _json(left / 'manifest.json'), _json(right / 'manifest.json')
    assert a.pop('mode') == 'record' and b.pop('mode') == 'replay'
    assert a == b
    for name in ('summary.json', 'C/q_amount.json'):
        assert (left / name).read_bytes() == (right / name).read_bytes()


# --- 默认关路径 -------------------------------------------------------------

def test_default_off_path_is_byte_stable(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = (*_select_extra(index_path), '--two-round')
    assert _record(lab, tmp_path / 'first', extra) == 0
    assert _record(lab, tmp_path / 'second', extra) == 0
    # 同一 run-id / 磁带两次录制的产物逐字节一致(第二次命中同一批磁带记录)。
    assert _tree_digest(tmp_path / 'first' / 'run-1') == \
           _tree_digest(tmp_path / 'second' / 'run-1')
    manifest = _json(tmp_path / 'first' / 'run-1' / 'manifest.json')
    assert 'gold_context' not in manifest['options']
    trace = _trace(tmp_path / 'first')
    assert 'table_selection' in trace and trace['table_selection']['status'] == 'ok'
    roles = [e['call']['role'] for e in read_entries(_cassette(lab))]
    assert roles.count('select') == 1 and roles.count('generate') == 1

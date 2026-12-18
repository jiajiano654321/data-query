# tests/test_two_round.py
# ---------------------------------------------------------------------------
# 两轮生成(--two-round)与规则全文(--rules-full)两个默认关开关的离线测试:
# 纯函数口径、CLI record/replay 一致性、磁带角色分布、送达集合不被改写、
# 反馈档仍是 A/B/C、异常按题号记状态且不重试、历史磁带照常回放。
# 全部 tmp_path + 注入式 live,不联网、不碰仓库里的磁带 / trace / 缓存。
# ---------------------------------------------------------------------------
import hashlib
import json
import shutil
from pathlib import Path

import pytest
from sql_compiler import Options, compile_sql, load_layer

from repair_lab.cli import _parser, main
from repair_lab.endpoints import EndpointConfig
from repair_lab.feedback import build_feedback
from repair_lab.llm import Call, Cassette, CassetteConflict, CassetteMiss, LLMConfig, read_entries
from repair_lab.loop import _safe_complete
from repair_lab.metadata import load_metadata
from repair_lab.retrieval import select_models
from repair_lab.retrieval_index import build_index, load_index, write_index
from repair_lab.two_round import (
    FINAL_INSTRUCTION, SELECT_INSTRUCTION, allowed_models, append_rules,
    parse_selection, render_selected_context, selection_prompt,
)

ROOT = Path(__file__).parent.parent
MIN = ROOT / 'tests' / 'fixtures' / 'semantic_min'
REAL = ROOT / 'semantic_schema'
REAL_MODEL = 'ads_category_open_3m'
ACTIVE_RUN = 'official-2026-12-14-es2-20261214-list-top20-r03-nothink-select-r1'
BROKEN = 'SELECT amount FROM orders'
FIXED = 'SELECT amt FROM orders'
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


def _cassette(lab, run_id='run-1'):
    return lab['cassettes'] / f'{run_id}.jsonl'


def _args(lab, mode, out, extra=(), *, run_id='run-1'):
    return ['--mode', mode, '--run-id', run_id, '--config', 'all',
            '--cases', str(lab['cases']), '--prompts', str(lab['prompts']),
            '--cassettes', str(lab['cassettes']), '--out', str(out),
            '--semantic-root', str(lab['root']), '--emit', 'bare', '--rounds', '3',
            '--prior-questions', str(lab['questions']),
            *extra]


def _record(lab, out, extra=(), *, run_id='run-1', live=None):
    return main(_args(lab, 'record', out, extra, run_id=run_id),
                live=live or two_round_live, llm_config=CONFIG)


def _replay(lab, out, extra=(), *, run_id='run-1'):
    return main(_args(lab, 'replay', out, extra, run_id=run_id))


def two_round_live(prompt):
    """第一轮只给 orders 这一张表和一句理由;第二轮写一条编译不过的 SQL。"""
    if SELECT_INSTRUCTION in prompt:
        return '- orders: 题干提到金额,orders 有金额列\n'
    if '上一轮 SQL' in prompt:
        return FIXED
    return BROKEN


def _fake_index(path, lab):
    metadata = load_metadata(lab['root'])
    layer = load_layer(lab['root']).layer
    cases = json.loads(lab['cases'].read_text(encoding='utf-8'))
    index = build_index(metadata, layer, ENDPOINT, [c['question'] for c in cases],
                        candidate_k=3, poster=_poster)
    write_index(path, index)
    return path


def _json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def _trace(out, run_id='run-1', cfg='A'):
    return _json(out / run_id / cfg / 'q_amount.json')


def _tree_digest(run):
    h = hashlib.sha256()
    for path in sorted(run.rglob('*.json')):
        h.update(path.relative_to(run).as_posix().encode('utf-8'))
        h.update(b'\0')
        h.update(path.read_bytes())
        h.update(b'\n')
    return h.hexdigest()


def _select_extra(index_path):
    return ('--context', 'select', '--retrieval-index', str(index_path),
            '--top-n', '3', '--fair-context', '--value-domain-columns')


# --- 纯函数口径 -------------------------------------------------------------

def test_active_first_prompt_changes_only_last_instruction():
    """现役 E2-01 generate prompt 逐字节保留前文,只换末句;白名单 = 送达集合。"""
    entries = read_entries(ROOT / 'cassettes' / f'{ACTIVE_RUN}.jsonl')
    active = next(e['call']['prompt'] for e in entries
                  if e['call']['role'] == 'generate'
                  and e['call']['case_id'] == 'E2-01'
                  and e['call']['round'] == 1)
    assert active.endswith(FINAL_INSTRUCTION + '\n')
    first = selection_prompt(active)
    assert first.endswith(SELECT_INSTRUCTION + '\n')
    assert first[:-len(SELECT_INSTRUCTION + '\n')] == active[:-len(FINAL_INSTRUCTION + '\n')]
    assert SELECT_INSTRUCTION.count('R-0') == 0
    delivered = _json(ROOT / 'traces' / ACTIVE_RUN / 'A' / 'E2-01.json')['context_models']
    assert allowed_models(first) == tuple(sorted(set(delivered)))


def test_selection_prompt_rejects_other_endings():
    with pytest.raises(ValueError, match='末句任务指令'):
        selection_prompt('请写 SQL。\n')
    assert selection_prompt(FINAL_INSTRUCTION + '\n') == SELECT_INSTRUCTION + '\n'


def test_allowed_models_only_reads_model_lines():
    text = '\n'.join(['可用语义对象:', '- model b', '- model a', '- model a',
                      '- model a 业务信息', '  columns: x', '- relationship r: a = b', ''])
    assert allowed_models(text) == ('a', 'b')
    assert allowed_models(SELECT_INSTRUCTION + '\n') == ()


def test_parse_selection_keeps_only_allowed_names():
    allowed = ('customers', 'orders', 'other')
    answer = parse_selection(
        '\n'.join(['- orders: 题干提到金额', '- nonexistent: 乱写的表',
                   '- customers：此题要关联客户', '  - 这行不是清单',
                   '- orders: 重复行不覆盖理由', '- 少了冒号']), allowed)
    assert answer['models'] == ['customers', 'orders']
    assert answer['reasons'] == {'customers': '此题要关联客户', 'orders': '题干提到金额'}
    assert answer['invalid'] == ['nonexistent']
    assert answer['malformed'] == ['- 这行不是清单', '- 少了冒号']
    assert answer['lines'] == 6
    assert answer['status'] == 'partial'


def test_parse_selection_status_and_no_throw_on_bad_output():
    allowed = ('orders',)
    assert parse_selection('- orders: 因为金额\n', allowed)['status'] == 'ok'
    assert parse_selection('- orders: 因为金额: 含冒号\n', allowed)['reasons'] == {
        'orders': '因为金额: 含冒号'}
    empty = parse_selection('', allowed)
    assert empty == {'models': [], 'reasons': {}, 'status': 'no_valid_lines',
                     'invalid': [], 'malformed': [], 'lines': 0}
    assert parse_selection('- other: 不在白名单\n', allowed)['status'] == 'no_valid_lines'
    assert parse_selection('- orders:\n', allowed)['models'] == ['orders']


def test_render_selected_context_is_rich_and_rules_default_off():
    layer = load_layer(REAL).layer
    metadata = load_metadata(REAL)
    plain = render_selected_context(layer, metadata, [REAL_MODEL], rules_full=False)
    assert f'- model {REAL_MODEL}' in plain and '业务信息(' in plain
    assert '- 业务规则' not in plain
    for marker in ('列 ', '类型', '分区'):
        assert marker in plain
    # 只给选中的表:真实层里另外 169 张表不该出现。
    other = next(name for name in sorted(metadata.models) if name != REAL_MODEL)
    assert f'- model {other}' not in plain
    ruled = render_selected_context(layer, metadata, [], rules_full=True)
    assert '- 业务规则' in ruled
    ids = {r.rule_id for r in metadata.rules}
    assert len(ids) == 20
    assert all(rule_id in ruled for rule_id in ids)
    assert ruled.split('业务信息(')[0].strip().endswith('列名必须来自下面的清单):')


def test_append_rules_matches_rich_tail():
    metadata = load_metadata(REAL)
    layer = load_layer(REAL).layer
    from repair_lab.cases import render_context
    base = render_context(layer, [REAL_MODEL])
    rich = render_selected_context(layer, metadata, [REAL_MODEL], rules_full=True)
    tail = '- 业务规则\n' + '\n'.join(
        '  ' + line for rule in metadata.rules for line in rule.text.splitlines())
    assert rich.endswith(tail)
    assert append_rules(base, metadata).endswith(tail)
    assert append_rules(base, metadata).count('- 业务规则') == 1


def test_switches_default_off():
    args = _parser().parse_args(['--mode', 'record', '--run-id', 'x'])
    assert args.two_round is False and args.rules_full is False


def test_two_round_needs_metadata_and_generate_start():
    from repair_lab.loop import run_case
    case = {'id': 'q', 'question': '金额', 'models': ['orders']}
    cassette = Cassette(Path('missing.jsonl'), CONFIG, mode='record', live=lambda p: '')
    with pytest.raises(ValueError, match='metadata'):
        run_case(case, 'A', {}, cassette, load_layer(MIN).layer, Options(),
                 two_round=True)
    with pytest.raises(ValueError, match='--start generate'):
        run_case(case, 'A', {}, cassette, load_layer(MIN).layer, Options(),
                 start='broken', two_round=True, metadata=load_metadata(MIN))


# --- CLI 端到端 -------------------------------------------------------------

def test_two_round_record_replay_is_byte_identical(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = (*_select_extra(index_path), '--two-round')
    recorded, replayed = tmp_path / 'recorded', tmp_path / 'replayed'
    assert _record(lab, recorded, extra) == 0
    assert _replay(lab, replayed, extra) == 0
    left, right = recorded / 'run-1', replayed / 'run-1'
    # 惯例:manifest 的 mode 必然是 record / replay,其余产物逐字节比。
    recorded_manifest = _json(left / 'manifest.json')
    replayed_manifest = _json(right / 'manifest.json')
    assert recorded_manifest.pop('mode') == 'record'
    assert replayed_manifest.pop('mode') == 'replay'
    assert recorded_manifest == replayed_manifest
    for name in ('summary.json', 'A/q_amount.json',
                 'B/q_amount.json', 'C/q_amount.json'):
        assert (left / name).read_bytes() == (right / name).read_bytes()
    assert recorded_manifest['options']['two_round'] is True
    assert 'rules_full' not in recorded_manifest['options']


def test_two_round_calls_are_two_per_case_and_shared_by_a_b_c(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    assert _record(lab, tmp_path / 'recorded',
                   (*_select_extra(index_path), '--two-round')) == 0
    entries = read_entries(_cassette(lab))
    roles = [e['call']['role'] for e in entries]
    assert roles.count('select') == 1
    assert roles.count('generate') == 1
    assert roles.count('repair') == 3        # A/B/C 各一次,反馈档不同
    assert len({e['key'] for e in entries}) == len(entries)
    assert all(e['call']['config'] is None for e in entries
               if e['call']['role'] in ('select', 'generate'))
    assert all(e['call']['round'] == 1 for e in entries
               if e['call']['role'] in ('select', 'generate'))
    trace = _trace(tmp_path / 'recorded')
    generate = next(e for e in entries if e['call']['role'] == 'generate')
    select = next(e for e in entries if e['call']['role'] == 'select')
    assert trace['rounds'][0]['llm']['key'] == generate['key']
    assert trace['rounds'][0]['llm']['role'] == 'generate'
    assert trace['rounds'][0]['llm']['prompt'] == generate['call']['prompt']
    assert trace['table_selection']['llm']['key'] == select['key']
    assert trace['table_selection']['llm']['role'] == 'select'
    assert trace['table_selection']['call_status'] == {'select': 'ok', 'generate': 'ok'}
    assert trace['table_selection']['models'] == ['orders']
    assert trace['table_selection']['status'] == 'ok'
    assert trace['table_selection']['allowed_count'] == len(
        allowed_models(select['call']['prompt']))
    for cfg in ('A', 'B', 'C'):
        assert _trace(tmp_path / 'recorded', cfg=cfg)['rounds'][0]['llm']['key'] == generate['key']


def test_first_prompt_is_active_prompt_with_only_last_sentence_changed(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = _select_extra(index_path)
    assert _record(lab, tmp_path / 'off', extra) == 0
    assert _record(lab, tmp_path / 'on', (*extra, '--two-round'), run_id='run-2') == 0
    active_prompt = _trace(tmp_path / 'off')['rounds'][0]['llm']['prompt']
    first_prompt = _trace(tmp_path / 'on', 'run-2')['table_selection']['llm']['prompt']
    assert first_prompt == selection_prompt(active_prompt)
    assert active_prompt.endswith(FINAL_INSTRUCTION + '\n')
    assert first_prompt.endswith(SELECT_INSTRUCTION + '\n')
    assert first_prompt[:-len(SELECT_INSTRUCTION) - 1] == \
           active_prompt[:-len(FINAL_INSTRUCTION) - 1]


def test_second_prompt_only_has_selected_tables_rich_info(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    assert _record(lab, tmp_path / 'recorded',
                   (*_select_extra(index_path), '--two-round')) == 0
    trace = _trace(tmp_path / 'recorded')
    second = trace['rounds'][0]['llm']['prompt']
    assert '业务信息(' in second              # 完整富信息,不是 names-only
    assert '- 业务规则' not in second        # 规则全文默认关
    assert '检索式上下文' not in second      # 第二轮不走 select 裁剪
    assert allowed_models(second) == ('orders',)
    assert '- model other' not in second and '- model customers' not in second
    assert '- model orders 业务信息' in second
    assert SELECT_INSTRUCTION not in second  # 末句仍是写 SQL
    assert second.endswith(FINAL_INSTRUCTION + '\n')
    # 修复轮沿用第二轮上下文(A/B/C 的 common 一致)。
    assert trace['rounds'][1]['llm']['prompt'].count('业务信息(') == 1


def test_delivered_context_models_is_not_rewritten_by_two_round(tmp_path):
    """回归守护:两轮开关不得把 context_models 改成第一轮选中的表。"""
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = _select_extra(index_path)
    assert _record(lab, tmp_path / 'off', extra) == 0
    assert _record(lab, tmp_path / 'on', (*extra, '--two-round'), run_id='run-2') == 0
    off, on = _trace(tmp_path / 'off'), _trace(tmp_path / 'on', 'run-2')
    layer, metadata = load_layer(MIN).layer, load_metadata(MIN)
    index = load_index(index_path, metadata, layer, 800)
    expected = select_models('查询 orders 的金额', index, layer, metadata,
                             top_n=3, value_domain_columns=True)
    assert off['context_models'] == on['context_models'] == sorted(set(expected.models))
    assert on['table_selection']['models'] == ['orders']
    assert set(on['table_selection']['models']) != set(on['context_models'])


def test_repair_feedback_uses_chosen_tables_and_keeps_a_b_c(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    assert _record(lab, tmp_path / 'recorded',
                   (*_select_extra(index_path), '--two-round')) == 0
    layer = load_layer(MIN).layer
    for cfg in ('A', 'B', 'C'):
        trace = _trace(tmp_path / 'recorded', cfg=cfg)
        assert trace['rounds'][1]['feedback'] == build_feedback(
            cfg, trace['rounds'][0]['compile'], layer, trace['table_selection']['models'])
        assert trace['final_ok'] is True and trace['rounds_used'] == 2
    assert compile_sql(FIXED, layer, Options())['ok']


def test_rules_full_is_independent_and_does_not_change_first_prompt(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = (*_select_extra(index_path), '--two-round')
    assert _record(lab, tmp_path / 'plain', extra) == 0
    assert _record(lab, tmp_path / 'ruled', (*extra, '--rules-full'),
                   run_id='run-2') == 0
    plain, ruled = _trace(tmp_path / 'plain'), _trace(tmp_path / 'ruled', 'run-2')
    assert '- 业务规则' not in plain['rounds'][0]['llm']['prompt']
    assert '- 业务规则' in ruled['rounds'][0]['llm']['prompt']
    assert ruled['rounds'][1]['llm']['prompt'].count('- 业务规则') == 1
    assert ruled['table_selection']['llm']['prompt'] == \
           plain['table_selection']['llm']['prompt']  # 第一轮只改末句,不附规则
    assert _json(tmp_path / 'ruled' / 'run-2' / 'manifest.json')['options']['rules_full'] is True
    assert 'rules_full' not in _json(tmp_path / 'plain' / 'run-1' / 'manifest.json')['options']


def test_rules_full_on_default_path_does_not_double_append_in_rich(tmp_path):
    lab = _lab(tmp_path)
    extra = ('--context', 'rich', '--rounds', '1', '--rules-full')
    assert _record(lab, tmp_path / 'recorded', extra) == 0
    prompt = _trace(tmp_path / 'recorded')['rounds'][0]['llm']['prompt']
    assert prompt.count('- 业务规则') == 1


def test_default_off_outputs_are_byte_stable(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    extra = _select_extra(index_path)
    assert _record(lab, tmp_path / 'first', extra) == 0
    assert _record(lab, tmp_path / 'second', extra) == 0
    assert _tree_digest(tmp_path / 'first' / 'run-1') == \
           _tree_digest(tmp_path / 'second' / 'run-1')
    manifest = _json(tmp_path / 'first' / 'run-1' / 'manifest.json')
    assert 'two_round' not in manifest['options'] and 'rules_full' not in manifest['options']
    assert all('table_selection' not in _trace(tmp_path / 'first', cfg=cfg)
               for cfg in ('A', 'B', 'C'))


def test_two_round_rejects_fixed_start_without_artifacts(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    assert _record(lab, tmp_path / 'out',
                   (*_select_extra(index_path), '--two-round', '--start', 'broken')) == 1
    assert not _cassette(lab).exists()
    assert not (tmp_path / 'out').exists()


# --- 异常与失败路径 ---------------------------------------------------------

def test_safe_complete_reraises_cassette_errors(tmp_path):
    cassette = Cassette(tmp_path / 'missing.jsonl', CONFIG, mode='replay')
    with pytest.raises(CassetteMiss):
        _safe_complete(cassette, Call('select', None, 'q', 1, 'x'))
    conflict = tmp_path / 'conflict.jsonl'
    entry = {'key': 'same', 'call': {'role': 'select'}, 'response': 'first'}
    conflict.write_text('\n'.join([json.dumps(entry),
                                   json.dumps({**entry, 'response': 'second'})]) + '\n',
                        encoding='utf-8')
    with pytest.raises(CassetteConflict):
        Cassette(conflict, CONFIG, mode='replay')


def test_safe_complete_records_only_exception_class():
    class Failing:
        def __init__(self, exc):
            self.exc = exc

        def complete(self, call):
            raise self.exc

    for exc, label in ((RuntimeError('http://secret.test/v1 KEY'), 'RuntimeError'),
                       (OSError('urlopen error http://secret.test/v1'), 'OSError'),
                       (ValueError('bad payload'), 'ValueError')):
        answer, status = _safe_complete(Failing(exc), Call('select', None, 'q', 1, 'x'))
        assert answer == '' and status == f'error:{label}'
        assert 'secret' not in status and 'http' not in status


def test_live_error_is_recorded_per_case_without_retry(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    calls = []

    def failing(prompt):
        calls.append(prompt)
        raise OSError('urlopen error http://secret.test/v1')

    assert _record(lab, tmp_path / 'recorded',
                   (*_select_extra(index_path), '--two-round'), live=failing) == 1
    # 两轮各一次,没有重试;修复轮沿用原闭环,异常由 cli 收口,不落半个 run。
    assert len(calls) == 3
    assert not (tmp_path / 'recorded').exists()
    assert not _cassette(lab).exists()


def test_select_error_but_generate_ok_records_status_and_no_secret(tmp_path):
    lab = _lab(tmp_path)
    index_path = _fake_index(tmp_path / 'index.json', lab)
    calls = []

    def flaky(prompt):
        calls.append(prompt)
        if SELECT_INSTRUCTION in prompt:
            raise OSError('urlopen error http://secret.test/v1')
        return two_round_live(prompt)

    assert _record(lab, tmp_path / 'recorded',
                   (*_select_extra(index_path), '--two-round', '--config', 'A'),
                   live=flaky) == 0
    assert len(calls) == 3      # select / generate / repair 各一次,无重试
    trace = _trace(tmp_path / 'recorded')
    assert trace['table_selection']['call_status'] == {
        'select': 'error:OSError', 'generate': 'ok'}
    assert trace['table_selection']['status'] == 'no_valid_lines'
    assert trace['table_selection']['models'] == []
    cassette_text = _cassette(lab).read_text(encoding='utf-8')
    assert 'http://secret.test/v1' not in cassette_text
    assert (tmp_path / 'recorded' / 'run-1' / 'A' / 'q_amount.json').read_text(
        encoding='utf-8').count('http://secret.test/v1') == 0
    assert [e['call']['role'] for e in read_entries(_cassette(lab))] == ['generate', 'repair']

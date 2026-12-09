# tests/test_loop.py
# ---------------------------------------------------------------------------
# 迭代 2 新增测试:loop.py 的闭环(1 次 generate + 最多 2 次 repair)、
# prompt 模板占位符、LLM 输出清洗、A/B/C 共享 generate,以及 record/replay
# 的 trace 逐字节一致。
# 全程用 scripted_live() 这个「脚本化 LLM」:看到 repair 模板里的
# '上一轮 SQL' 就返回修好的 SQL,否则返回坏 SQL。这样不需要真 LLM,
# 却能确定性地造出「第 1 轮失败、第 2 轮修好」的闭环。
# BROKEN = SELECT amount FROM orders(列不存在),FIXED = SELECT amt FROM orders。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

import pytest

from sql_compiler import Options, compile_sql, load_layer
from repair_lab.feedback import CONFIGS, build_feedback
from repair_lab.llm import Cassette, LLMConfig, config_from_cassette, read_entries
from repair_lab.loop import extract_sql, load_prompts, render_prompt, run_case

ROOT = Path(__file__).parent.parent
MIN = ROOT / 'tests' / 'fixtures' / 'semantic_min'
PROMPTS = ROOT / 'prompts'                # 用仓库里真实的四份模板草稿
BROKEN = 'SELECT amount FROM orders'      # 第 1 轮故意写错的 SQL
FIXED = 'SELECT amt FROM orders'          # 修好后的 SQL


@pytest.fixture(scope='module')
def layer():
    """模块级共用的小语义层,加载失败先在这里暴露。"""
    result = load_layer(MIN)
    assert not result.errors, result.errors
    return result.layer


@pytest.fixture(scope='module')
def prompts():
    """四个模板(用真实文件,顺便验证占位符齐全)。"""
    return load_prompts(PROMPTS)


@pytest.fixture
def case():
    """一条最小 case;每条测试各拿一份新 dict,避免互相污染。"""
    return {
        'id': 'q_amount',
        'question': '查询 orders 的金额',
        'models': ['orders', 'other'],
        'expected_physical_sql': None,
    }


def config():
    """录制用的 LLMConfig:只需要 model / temperature,不需要端点或密钥,
    因为下面全部通过 live 注入回答。"""
    return LLMConfig(model='test-model', temperature=0.0)


def scripted_live(prompt, fixed=FIXED):
    """假 LLM:repair prompt 里带 '上一轮 SQL' 就给修好的 SQL,
    generate prompt 里没有这句话,于是给坏 SQL。"""
    return fixed if '上一轮 SQL' in prompt else BROKEN


def test_load_prompts_requires_all_four_templates(tmp_path):
    # 空目录里缺四份模板,load_prompts() 必须报错,而不是等跑到一半再炸。
    with pytest.raises(ValueError, match='prompt'):
        load_prompts(tmp_path)


@pytest.mark.parametrize('raw,expected', [
    ('SELECT amt FROM orders', 'SELECT amt FROM orders'),
    ('```sql\nSELECT amt FROM orders\n```', 'SELECT amt FROM orders'),
    ('```\nSELECT amt FROM orders;\n```', 'SELECT amt FROM orders'),
    ('好的,SQL 如下:\nSELECT amt FROM orders;', 'SELECT amt FROM orders'),
])
def test_extract_sql_handles_plain_fenced_and_chatty_output(raw, expected):
    # 四种常见输出:纯 SQL、带 sql 语言标记的代码块、无语言标记的代码块
    # (还带分号)、以及夹带中文说明的输出,都要洗成同一条 SQL。
    assert extract_sql(raw) == expected


def test_render_prompt_substitutes_all_placeholders(prompts):
    # repair_B 模板里的 question / schema_context / sql / feedback / round
    # 全部被替换;替换完不应再残留任何花括号占位符。
    text = render_prompt(prompts['repair_B'], question='Q', schema_context='CTX',
                         sql='SQL', feedback='FB', round=2)
    assert all(part in text for part in ('Q', 'CTX', 'SQL', 'FB', '第 2 轮'))
    assert '{' not in text and '}' not in text


def test_loop_repairs_broken_sql_in_round_two(tmp_path, layer, prompts, case):
    # 标准 happy path:第 1 轮坏 SQL -> column_not_found -> 第 2 轮修好,
    # 于是只用了 2 轮、stop_reason='ok',且第 1 轮没有 feedback。
    path = tmp_path / 'cassette.jsonl'
    cassette = Cassette(path, config(), mode='record', live=lambda p: scripted_live(p))

    trace = run_case(case, 'B', prompts, cassette, layer, Options(emit='bare'),
                     max_rounds=3, run_id='run-1')

    assert trace['final_ok'] is True
    assert trace['rounds_used'] == 2
    assert trace['stop_reason'] == 'ok'
    assert trace['rounds'][0]['sql'] == BROKEN
    assert trace['rounds'][0]['compile']['error'] == 'column_not_found'
    assert trace['rounds'][1]['sql'] == FIXED
    assert trace['rounds'][1]['compile']['ok'] is True
    assert trace['rounds'][0]['feedback'] is None
    assert trace['rounds'][1]['llm']['role'] == 'repair'


def test_loop_makes_at_most_three_compiles_and_two_repairs(tmp_path, layer, prompts, case):
    # live 永远返回坏 SQL:必须恰好编译 3 次、修复 2 次、磁带 3 行,
    # 然后以 max_rounds 收尾;这就是 D4「最多 3 次编译尝试」的落地。
    path = tmp_path / 'cassette.jsonl'
    cassette = Cassette(path, config(), mode='record', live=lambda p: BROKEN)

    trace = run_case(case, 'A', prompts, cassette, layer, Options(emit='bare'),
                     max_rounds=3, run_id='run-1')

    assert len(trace['rounds']) == 3
    assert trace['stop_reason'] == 'max_rounds'
    assert trace['final_ok'] is False
    assert [r['llm']['role'] for r in trace['rounds']] == ['generate', 'repair', 'repair']
    assert [e['call']['role'] for e in read_entries(path)] == ['generate', 'repair', 'repair']


def test_max_rounds_one_never_calls_repair(tmp_path, layer, prompts, case):
    # --rounds 1 时只有一次 compile,磁带里只能有 generate 一行。
    path = tmp_path / 'cassette.jsonl'
    cassette = Cassette(path, config(), mode='record', live=lambda p: BROKEN)

    trace = run_case(case, 'A', prompts, cassette, layer, Options(emit='bare'),
                     max_rounds=1, run_id='run-1')

    assert len(trace['rounds']) == 1
    assert trace['stop_reason'] == 'max_rounds'
    assert [e['call']['role'] for e in read_entries(path)] == ['generate']


def test_a_b_c_share_exactly_one_generate_call(tmp_path, layer, prompts, case):
    # 三种配置共用同一个 Cassette:磁带里 generate 只能有 1 行,三份 trace
    # 的起始 SQL 相同、都能修好;但 repair 的 key 有 3 个不同值
    # (config 参与 repair key),说明差异确实只发生在修复阶段。
    path = tmp_path / 'cassette.jsonl'
    cassette = Cassette(path, config(), mode='record', live=lambda p: scripted_live(p))

    traces = {
        name: run_case(case, name, prompts, cassette, layer, Options(emit='bare'),
                       max_rounds=3, run_id='run-1')
        for name in CONFIGS
    }

    entries = read_entries(path)
    assert [e['call']['role'] for e in entries].count('generate') == 1
    assert all(t['rounds'][0]['sql'] == BROKEN for t in traces.values())
    assert all(t['final_ok'] is True for t in traces.values())
    assert len({t['rounds'][1]['llm']['key'] for t in traces.values()}) == 3


def test_repair_prompts_share_context_and_differ_in_feedback(layer, prompts, case):
    # 直接渲染三份 repair prompt 比内容:question / 坏 SQL / 轮次 / 同一份
    # schema_context 都相同;A 不含错误码,B/C 含;B 不该出现 C 独有的
    # 「与错误相关的语义对象」和 '- found_in: other.amount' 两行。
    from repair_lab.cases import render_context

    error = compile_sql(BROKEN, layer, Options(emit='bare'))
    common = dict(question=case['question'], schema_context=render_context(layer, case['models']),
                  sql=BROKEN, round=2)
    rendered = {
        name: render_prompt(prompts[f'repair_{name}'],
                            feedback=build_feedback(name, error, layer, case['models']), **common)
        for name in CONFIGS
    }

    assert all(case['question'] in text and BROKEN in text and '第 2 轮' in text
               for text in rendered.values())
    assert 'column_not_found' not in rendered['A']
    assert 'column_not_found' in rendered['B'] and 'column_not_found' in rendered['C']
    # schema_context 三份都有 other;B 只有原始 JSON,C 才额外追加定位清单。
    assert '与错误相关的语义对象' not in rendered['B']
    assert '- found_in: other.amount' not in rendered['B']
    assert '与错误相关的语义对象' in rendered['C']
    assert '- found_in: other.amount' in rendered['C']


def test_replay_reproduces_the_recorded_trace_byte_for_byte(tmp_path, layer, prompts, case):
    # 先 record 再 replay 同一个 case/配置:两次 trace 序列化后必须完全
    # 一致。这是「离线回放能复现实验结果」的核心断言。
    path = tmp_path / 'cassette.jsonl'
    recorded = run_case(case, 'C', prompts, Cassette(path, config(), mode='record',
                                                    live=lambda p: scripted_live(p)),
                        layer, Options(emit='bare'), max_rounds=3, run_id='run-1')
    replayed = run_case(case, 'C', prompts,
                        Cassette(path, config_from_cassette(path), mode='replay'),
                        layer, Options(emit='bare'), max_rounds=3, run_id='run-1')

    assert json.dumps(replayed, ensure_ascii=False, sort_keys=True) == \
           json.dumps(recorded, ensure_ascii=False, sort_keys=True)


def test_unknown_config_is_rejected(tmp_path, layer, prompts, case):
    # 传 A/B/C 之外的配置名直接报错,不能静默退化成某一档。
    cassette = Cassette(tmp_path / 'cassette.jsonl', config(), mode='record', live=lambda p: BROKEN)

    with pytest.raises(ValueError, match='config'):
        run_case(case, 'D', prompts, cassette, layer, Options(emit='bare'))

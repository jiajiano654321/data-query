# tests/test_feedback.py
# ---------------------------------------------------------------------------
# 迭代 2 新增测试:feedback.py 的 A/B/C 三档反馈内容。
# 锚点不是手写的假 dict,而是真的用 compile_sql('SELECT amount FROM orders')
# 编译出来的错误 dict(column_not_found / available: ['amt'] /
# found_in: ['other.amount']),这样测的就是编译器实际给的 hints。
# 这些断言其实是在锁定「对照实验的自变量」:A 没有细节、B 恰好是原始
# JSON、C 是 B 加一段且不越出 case 的模型子集。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

import pytest

from sql_compiler import Options, compile_sql, load_layer
from repair_lab.feedback import CONFIGS, build_feedback

MIN = Path(__file__).parent / 'fixtures' / 'semantic_min'


@pytest.fixture(scope='module')
def layer():
    """模块级共用的小语义层;加载失败要在这里就暴露出来。"""
    result = load_layer(MIN)
    assert not result.errors, result.errors
    return result.layer


@pytest.fixture(scope='module')
def column_error(layer):
    """用真实的坏 SQL 换一份真实错误 dict,供下面所有测试共享。

    SELECT amount FROM orders 里的 amount 不存在,编译器会给
    column_not_found 并提示 amt 以及 other.amount —— 正好能覆盖 C 档
    反查「相关模型」的逻辑。"""
    error = compile_sql('SELECT amount FROM orders', layer, Options(emit='bare'))
    assert error['ok'] is False
    assert error['error'] == 'column_not_found'
    return error


def test_configs_are_exactly_a_b_c():
    # 配置集合写死成三档,防止某次改动悄悄多出/少掉一档而 summary 不变形。
    assert CONFIGS == ('A', 'B', 'C')


def test_a_gives_no_error_details(column_error, layer):
    # A 是基线:连错误码、写错的列名、建议的列名都不能出现,否则
    # 「不给错误细节」这一臂就不成立了。
    text = build_feedback('A', column_error, layer, ['orders', 'other'])

    assert 'column_not_found' not in text
    assert 'amount' not in text
    assert 'amt' not in text


def test_b_is_exactly_the_structured_error_json(column_error, layer):
    # B 一个字都不加:既和 json.dumps(...) 的结果完全相同,也能原样
    # json.loads 回同一个 error dict。
    raw = json.dumps(column_error, ensure_ascii=False, indent=2, sort_keys=True)
    text = build_feedback('B', column_error, layer, ['orders', 'other'])

    assert text == raw
    assert json.loads(text) == column_error


def test_c_starts_with_raw_json_and_adds_hint_driven_context(column_error, layer):
    # C = B 的原始 JSON 开头 + 追加段;追加段要含 hints 里的 other.amount、
    # 反查到的 other / orders 两个模型及 other 的完整列清单。
    raw = json.dumps(column_error, ensure_ascii=False, indent=2, sort_keys=True)
    text = build_feedback('C', column_error, layer, ['orders', 'other'])

    assert text.startswith(raw)
    assert 'other.amount' in text
    assert 'amt' in text
    assert '- model other' in text
    assert 'columns: amount, customer_id' in text
    assert '- model orders' in text


def test_c_context_stays_within_the_case_model_subset(column_error, layer):
    # 只选 orders 时,即使 hints 提到 other.amount,也不该把 other 的列
    # 清单泄进反馈:C 的补充信息不能越出 case 自己声明的上下文范围。
    text = build_feedback('C', column_error, layer, ['orders'])

    assert '- model other' not in text


def test_c_handles_error_without_usable_hints(layer):
    # parse_error 这类错误的 hints 里只有 message、没有可反查的名字。
    # C 必须照常工作(至少原样给出 B 的 JSON),不能因为缺 hints 崩掉。
    error = compile_sql('SELECT amt FROM orders WHERE', layer, Options(emit='bare'))
    assert error['ok'] is False
    assert error['error'] == 'parse_error'

    text = build_feedback('C', error, layer, ['orders'])
    assert text.startswith(json.dumps(error, ensure_ascii=False, indent=2, sort_keys=True))


def test_unknown_config_is_rejected(column_error, layer):
    # 传了 A/B/C 之外的名字要直接报错,避免静默退化成某一档反馈。
    with pytest.raises(ValueError, match='config'):
        build_feedback('D', column_error, layer, ['orders'])

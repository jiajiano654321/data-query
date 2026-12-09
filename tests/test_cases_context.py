# tests/test_cases_context.py
# ---------------------------------------------------------------------------
# 迭代 2 新增测试:cases.py 的两件事 —— 评测集加载校验、schema 上下文渲染。
# 全部用 tests/fixtures/semantic_min 这个 3 model / 1 view / 2 relationship
# 的小语义层,不碰真实 semantic_schema,也不需要 LLM 或网络。
# 重点验证「确定性」:上下文顺序固定,因为它是 prompt 的一部分,顺序一变
# 磁带 key 就变,离线回放会直接失败。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

import pytest

from sql_compiler.layer import load_layer
from repair_lab.cases import load_cases, render_context

MIN = Path(__file__).parent / 'fixtures' / 'semantic_min'


@pytest.fixture(scope='module')
def layer():
    """整个模块共用一个加载好的小语义层;先断言加载无错误,避免后面的
    断言失败其实是夹具本身坏了。"""
    result = load_layer(MIN)
    assert not result.errors, result.errors
    return result.layer


def test_load_cases_preserves_content_and_defaults_expected_sql(tmp_path):
    # case 里用户自己加的 group 字段必须原样保留;没写 expected_physical_sql
    # 时补 None,而且不能反向改动其它字段。
    path = tmp_path / 'cases.json'
    path.write_text(json.dumps([{
        'id': 'q_amount',
        'question': '查询 orders 的金额',
        'models': ['orders', 'other'],
        'group': 'A',
    }], ensure_ascii=False), encoding='utf-8')

    assert load_cases(path) == [{
        'id': 'q_amount',
        'question': '查询 orders 的金额',
        'models': ['orders', 'other'],
        'group': 'A',
        'expected_physical_sql': None,
    }]


def test_load_cases_rejects_duplicate_id(tmp_path):
    # id 后面要当 <case_id>.json 的文件名,重复会让两条 case 互相覆盖。
    path = tmp_path / 'cases.json'
    path.write_text(json.dumps([
        {'id': 'q1', 'question': '问题一', 'models': ['orders']},
        {'id': 'q1', 'question': '问题二', 'models': ['orders']},
    ], ensure_ascii=False), encoding='utf-8')

    with pytest.raises(ValueError, match='duplicate id'):
        load_cases(path)


def test_load_cases_rejects_empty_models(tmp_path):
    # models 决定 prompt 里能看到哪些语义对象,空数组等于没有上下文。
    path = tmp_path / 'cases.json'
    path.write_text(json.dumps([
        {'id': 'q1', 'question': '问题一', 'models': []},
    ], ensure_ascii=False), encoding='utf-8')

    with pytest.raises(ValueError, match='models'):
        load_cases(path)


def test_render_context_lists_selected_model_with_calculated_column(layer):
    # 只选 orders:必须列出它的全部列(含计算列 net_revenue)和计算表达式,
    # 同时不能把没被选中的 customers 也塞进来。
    text = render_context(layer, ['orders'])

    assert '- model orders' in text
    assert 'columns: amt, customer_id, discount_amt, gross_revenue, name, net_revenue, tax, total_amt' in text
    assert 'calculated net_revenue = gross_revenue - tax' in text
    assert '- model customers' not in text


def test_render_context_includes_view_that_references_selected_model(layer):
    # v_order_summary 的 statement 引用了 orders,所以选 orders 时要把这个
    # view 的输出列和(压平空白后的)定义一起给出。
    text = render_context(layer, ['orders'])

    assert '- view v_order_summary' in text
    assert 'SELECT customer_id, net_revenue AS net_revenue FROM orders' in text


def test_render_context_excludes_view_of_unselected_model(layer):
    # 反过来:只选 customers 时不该出现引用 orders 的 view。
    assert '- view v_order_summary' not in render_context(layer, ['customers'])


def test_render_context_includes_relationship_only_when_both_ends_selected(layer):
    # 两端都被选中(orders + customers)才输出 orders_customers;
    # other_customers 的 other 没被选中,所以不能出现。
    text = render_context(layer, ['customers', 'orders'])

    assert '- relationship orders_customers: orders.customer_id = customers.id' in text
    assert '- relationship other_customers' not in text


def test_render_context_is_deterministic_and_order_independent(layer):
    # 两条断言分别验证:换输入顺序结果一样;重复写同一个 model 结果一样。
    # 这保证同一 case 每次渲染出来的 prompt 逐字节相同。
    assert render_context(layer, ['orders', 'customers']) == render_context(layer, ['customers', 'orders'])
    assert render_context(layer, ['orders']) == render_context(layer, ['orders', 'orders'])


def test_render_context_rejects_unknown_model(layer):
    # 语义层里不存在的模型名要早点报错,而不是留给 compile_sql 报个
    # 和上下文无关的错误。
    with pytest.raises(ValueError, match='unknown model'):
        render_context(layer, ['not_a_model'])

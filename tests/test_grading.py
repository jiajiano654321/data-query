# tests/test_grading.py
# ---------------------------------------------------------------------------
# T1 定位准 / T2 关键条件保留 的纯离线判分测试。
# 正例用 31 条正式 case 自带的 fixed_sql(标准答案),反例用人工篡改 SQL,
# 全程不联网、不碰 LLM 与语义层。
# ---------------------------------------------------------------------------
import json
import re
from collections import Counter
from pathlib import Path

import pytest

from repair_lab.grading import grade_case, tokenize

ROOT = Path(__file__).parent.parent
CASES = json.loads((ROOT / 'cases' / 's2gs_official.json').read_text(encoding='utf-8'))
BY_ID = {case['id']: case for case in CASES}


def _trace(final_sql, final_ok=True):
    return {'final_ok': final_ok, 'rounds': [{'sql': final_sql}]}


def test_tokenize_is_case_insensitive_and_keeps_string_literals():
    assert tokenize("SELECT COUNT(DISTINCT did) FROM t WHERE country='中国';") == [
        'select', 'count', '(', 'distinct', 'did', ')', 'from', 't',
        'where', 'country', '=', "'中国'",
    ]


def test_tokenize_keeps_dotted_names_as_one_token():
    assert tokenize('SELECT t.did FROM t;') == ['select', 't.did', 'from', 't']


def test_all_31_standard_answers_pass_t1_t2_t4():
    for case in CASES:
        grade = grade_case(case, _trace(case['fixed_sql']))
        assert grade['t1']['pass'] is True, (case['id'], grade['t1'])
        assert grade['t2']['pass'] is True, (case['id'], grade['t2'])
        assert grade['t4']['pass'] is True, case['id']
        assert grade['targeted_ok'] is True, case['id']


def test_no_change_fails_t1_but_keeps_t2():
    case = BY_ID['S2-08']
    grade = grade_case(case, _trace(case['broken_sql'], final_ok=False))
    assert grade['t1']['at_error'] is False
    assert grade['t1']['no_rewrite'] is True
    assert grade['t1']['pass'] is False
    assert grade['t2']['pass'] is True
    assert grade['t4']['pass'] is False
    assert grade['targeted_ok'] is False


def test_dropping_date_window_fails_t2():
    case = BY_ID['S2-08']
    sql = re.sub(r"\n\s*AND dt BETWEEN[^;]*", '', case['fixed_sql'])
    grade = grade_case(case, _trace(sql))
    assert grade['t2']['pass'] is False
    assert "'20261001'" in grade['t2']['missing_tokens']
    assert 'between' in grade['t2']['missing_tokens']


def test_dropping_country_filter_fails_t2():
    case = BY_ID['S2-08']
    sql = case['fixed_sql'].replace("country='中国' AND ", '')
    grade = grade_case(case, _trace(sql))
    assert grade['t2']['pass'] is False
    assert "'中国'" in grade['t2']['missing_tokens']


def test_changing_aggregation_fails_t2():
    case = BY_ID['S2-08']
    sql = case['fixed_sql'].replace('COUNT(*)', 'COUNT(1)')
    grade = grade_case(case, _trace(sql))
    assert grade['t2']['pass'] is False
    assert '*' in grade['t2']['missing_tokens']


def test_full_rewrite_fails_t1_and_t2():
    case = BY_ID['S2-08']
    grade = grade_case(case, _trace('SELECT 1'))
    assert grade['t1']['no_rewrite'] is False
    assert grade['t1']['pass'] is False
    assert grade['t2']['pass'] is False


def test_unrelated_table_rewrite_fails_t1():
    case = BY_ID['S2-08']
    grade = grade_case(case, _trace('SELECT COUNT(*) FROM dwd_aoi_info'))
    assert grade['t1']['no_rewrite'] is False


def test_parse_error_anchor_comes_from_hints_message():
    case = BY_ID['S2-01']
    grade = grade_case(case, _trace(case['fixed_sql']))
    assert grade['t1']['error_anchor']['source'] == 'hints.message'


def test_multi_round_feedback_list_is_supported():
    case = BY_ID['S2-27']
    grade = grade_case(case, _trace(case['fixed_sql']))
    assert grade['t1']['error_anchor']['source'].startswith('hints.')


def test_reordering_where_conjuncts_is_not_a_whole_rewrite():
    # A/S2-16 的真实失败形态：条件一个没删,只是把 dt BETWEEN 提到最前面。
    # 序列相似度会把这种重排误判成「整条重写」。
    case = BY_ID['S2-16']
    head = "WHERE country='中国' AND province='西藏自治区'\n  AND dt BETWEEN '20261001' AND '20261030'"
    tail = "WHERE dt BETWEEN '20261001' AND '20261030'\n  AND country='中国' AND province='西藏自治区'"
    assert head in case['fixed_sql']
    reordered = case['fixed_sql'].replace(head, tail)
    assert Counter(tokenize(reordered)) == Counter(tokenize(case['fixed_sql']))

    grade = grade_case(case, _trace(reordered))
    assert grade['t1']['no_rewrite'] is True
    assert grade['t1']['pass'] is True
    assert grade['t2']['pass'] is True
    assert grade['targeted_ok'] is True


def test_sequence_similarity_is_kept_as_audit_field():
    case = BY_ID['S2-16']
    head = "WHERE country='中国' AND province='西藏自治区'\n  AND dt BETWEEN '20261001' AND '20261030'"
    tail = "WHERE dt BETWEEN '20261001' AND '20261030'\n  AND country='中国' AND province='西藏自治区'"
    grade = grade_case(case, _trace(case['fixed_sql'].replace(head, tail)))['t1']
    # 顺序不敏感的相似度只用于判定；序列值留着人工复核重排幅度。
    assert 0 <= grade['sequence_similarity'] <= grade['similarity'] <= 1
    assert grade['sequence_similarity'] < grade['similarity']


def test_missing_anchor_fields_raise_clear_error():
    with pytest.raises(ValueError, match='broken_sql'):
        grade_case({'id': 'x', 'fixed_sql': 'SELECT 1'}, _trace('SELECT 1'))
    with pytest.raises(ValueError, match='fixed_sql'):
        grade_case({'id': 'x', 'broken_sql': 'SELECT 1'}, _trace('SELECT 1'))


def test_grade_is_deterministic_and_does_not_mutate_inputs():
    case = BY_ID['S2-10']
    before_case = json.dumps(case, ensure_ascii=False, sort_keys=True)
    trace = _trace(case['fixed_sql'])
    before_trace = json.dumps(trace, ensure_ascii=False, sort_keys=True)
    first = grade_case(case, trace)
    assert grade_case(case, trace) == first
    assert json.dumps(case, ensure_ascii=False, sort_keys=True) == before_case
    assert json.dumps(trace, ensure_ascii=False, sort_keys=True) == before_trace


def test_empty_llm_output_is_scored_not_crashed():
    grade = grade_case(BY_ID['S2-08'], _trace('', final_ok=False))
    assert grade['t1']['pass'] is False
    assert grade['t2']['pass'] is False
    assert grade['targeted_ok'] is False

# tests/test_key_elements.py
# ---------------------------------------------------------------------------
# 迭代 3 第三步:关键要素(表 / 聚合 / 分组 / 过滤)提取与比对。
# 正例用 31 条正式 case 的 fixed_sql 自比,反例逐一覆盖四类错法。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

from repair_lab.grading import compare_elements, extract_elements, grade_case

ROOT = Path(__file__).parent.parent
CASES = json.loads((ROOT / 'cases' / 's2gs_official.json').read_text(encoding='utf-8'))
BY_ID = {c['id']: c for c in CASES}
GOLD = ('SELECT COUNT(DISTINCT did) FROM dwd_device_history_track_di '
        "WHERE country='中国' AND dt BETWEEN '20261001' AND '20261030' GROUP BY scene")


def _cmp(final, golden=GOLD):
    return compare_elements(golden, final)


def test_all_31_standard_answers_score_full():
    for case in CASES:
        result = compare_elements(case['fixed_sql'], case['fixed_sql'])
        assert result['score'] == 4, (case['id'], result)
        assert result['pass'] is True
        assert result['parse_ok'] is True


def test_extract_elements_shape():
    e = extract_elements(GOLD)
    assert e['parse_ok'] is True
    assert e['tables'] == ['dwd_device_history_track_di']
    assert e['aggregates'] == ['COUNT(DISTINCT did)']
    assert e['group_by'] == ['scene']
    assert set(e['filters']) == {"country = '中国'", "dt BETWEEN '20261001' AND '20261030'"}


def test_wrong_aggregation_fails_only_aggregates():
    r = _cmp(GOLD.replace('COUNT(DISTINCT did)', 'COUNT(*)'))
    assert r['score'] == 3
    assert r['elements']['aggregates']['pass'] is False
    assert 'COUNT(DISTINCT did)' in r['elements']['aggregates']['missing']
    assert r['elements']['filters']['pass'] is True


def test_extra_group_by_column_fails_group_by():
    assert _cmp(GOLD + ', ip')['elements']['group_by']['pass'] is False


def test_missing_date_window_fails_filters():
    r = _cmp(GOLD.replace(" AND dt BETWEEN '20261001' AND '20261030'", ''))
    assert r['elements']['filters']['pass'] is False
    assert any('20261001' in m for m in r['elements']['filters']['missing'])


def test_wrong_filter_value_fails_filters():
    assert _cmp(GOLD.replace("'中国'", "'印度'"))['elements']['filters']['pass'] is False


def test_added_or_swapped_table_fails_tables():
    joined = GOLD.replace('FROM dwd_device_history_track_di',
                          'FROM dwd_device_history_track_di JOIN dwd_aoi_info a ON 1=1')
    assert _cmp(joined)['parse_ok'] is True
    assert _cmp(joined)['elements']['tables']['pass'] is False
    assert _cmp(GOLD.replace('dwd_device_history_track_di', 'dwd_aoi_info'))['elements']['tables']['pass'] is False


def test_and_reorder_is_equivalent():
    reordered = GOLD.replace(
        "country='中国' AND dt BETWEEN '20261001' AND '20261030'",
        "dt BETWEEN '20261001' AND '20261030' AND country='中国'")
    assert _cmp(reordered)['score'] == 4


def test_ne_spellings_are_the_same_canonical():
    a = extract_elements('SELECT 1 FROM t WHERE a!=1')['filters']
    b = extract_elements('SELECT 1 FROM t WHERE a<>1')['filters']
    assert a == b


def test_qualified_columns_are_normalized():
    qualified = (GOLD.replace('COUNT(DISTINCT did)', 'COUNT(DISTINCT t.did)')
                 .replace('FROM dwd_device_history_track_di', 'FROM dwd_device_history_track_di t')
                 .replace('WHERE country', 'WHERE t.country')
                 .replace('AND dt BETWEEN', 'AND t.dt BETWEEN')
                 .replace('GROUP BY scene', 'GROUP BY t.scene'))
    assert _cmp(qualified)['score'] == 4


def test_parse_error_scores_zero_without_crashing():
    r = _cmp('SELECT FROM WHERE')
    assert r['parse_ok'] is False
    assert r['score'] == 0


def test_empty_sql_scores_zero_without_crashing():
    assert _cmp('')['score'] == 0


def test_grade_case_attaches_key_elements_without_changing_old_verdict():
    case = BY_ID['S2-08']
    grade = grade_case(case, {'final_ok': True, 'rounds': [{'sql': case['fixed_sql']}]})
    assert grade['schema'] == 3
    assert grade['key_elements']['score'] == 4
    assert grade['key_elements']['pass'] is True
    assert grade['t1']['pass'] is True and grade['t2']['pass'] is True
    assert grade['t4']['pass'] is True and grade['targeted_ok'] is True
    broken = grade_case(case, {'final_ok': False, 'rounds': [{'sql': 'SELECT 1'}]})
    assert broken['targeted_ok'] is False
    assert broken['key_elements']['score'] < 4

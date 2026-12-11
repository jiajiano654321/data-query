import pytest

from exec_lab.translate import CannotTranslate, translate


def test_backtick_identifier_becomes_double_quoted():
    duck, _ = translate("SELECT `type` FROM t WHERE `type`='gps'")
    assert '"type"' in duck


def test_three_part_name_preserved():
    duck, _ = translate('SELECT count(*) FROM aw_hive.final_szlm.dwd_device_history_track_di')
    assert 'aw_hive.final_szlm.dwd_device_history_track_di' in duck


def test_literal_backslash_n_is_cleaned_so_it_can_parse():
    # 两字符 `\n` 直接喂 sqlglot 会 ParseError；translate 先把它换成真换行才解析得出来。
    # 注意 sqlglot 生成的是单行 SQL，换行在输出里看不到——只能靠 notes 与「不报错」证明。
    duck, notes = translate("SELECT 1\\nFROM t")
    assert 'literal_newline' in notes
    assert '\\n' not in duck


def test_st_distance_sphere_carried_through_as_is():
    duck, notes = translate('SELECT st_distance_sphere(a,b,c,d) FROM t')
    assert 'st_distance_sphere' in duck.lower()
    assert 'udf:st_distance_sphere' in notes


def test_empty_sql_cannot_translate():
    with pytest.raises(CannotTranslate):
        translate('   ')


def test_garbage_cannot_translate():
    with pytest.raises(CannotTranslate):
        translate('SELECT FROM WHERE (')

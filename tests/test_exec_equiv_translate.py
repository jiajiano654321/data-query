import pytest

from exec_lab.translate import (
    NOTE_LITERAL_NEWLINE,
    NOTE_UDF_ST_DISTANCE,
    CannotTranslate,
    translate,
)


def test_backtick_identifier_becomes_double_quoted():
    duck, _ = translate("SELECT `type` FROM t WHERE `type`='gps'")
    assert '"type"' in duck


def test_three_part_name_preserved_and_backtick_translated():
    # 同时钉住“确实翻译过”：identity 实现会挂在这里
    duck, _ = translate('SELECT `type` FROM aw_hive.final_szlm.dwd_device_history_track_di')
    assert 'aw_hive.final_szlm.dwd_device_history_track_di' in duck
    assert '"type"' in duck


def test_literal_backslash_n_is_cleaned_so_it_can_parse():
    # 两字符 `\n` 直接喂 sqlglot 会 ParseError；translate 先把它换成真换行才解析得出来。
    # 注意 sqlglot 生成的是单行 SQL，换行在输出里看不到——只能靠 notes 与「不报错」证明。
    duck, notes = translate("SELECT 1\\nFROM t")
    assert NOTE_LITERAL_NEWLINE in notes
    assert '\\n' not in duck


def test_in_literal_backslash_n_still_means_newline():
    duck, _ = translate("SELECT 'a\\nb'")
    assert '\\n' not in duck
    assert '\n' in duck


def test_st_distance_sphere_carried_through_as_is():
    duck, notes = translate('SELECT st_distance_sphere(a,b,c,d) FROM t')
    assert 'st_distance_sphere' in duck.lower()
    assert NOTE_UDF_ST_DISTANCE in notes


def test_empty_sql_cannot_translate():
    with pytest.raises(CannotTranslate):
        translate('   ')


def test_garbage_cannot_translate():
    with pytest.raises(CannotTranslate):
        translate('SELECT FROM WHERE (')


def test_multi_statement_cannot_translate():
    with pytest.raises(CannotTranslate):
        translate('SELECT 1; SELECT 2')


@pytest.mark.parametrize('sql', [';', '-- just a comment', '/* just a comment */'])
def test_empty_statement_cannot_translate(sql):
    with pytest.raises(CannotTranslate):
        translate(sql)


@pytest.mark.parametrize('sql', ['DROP TABLE t', 'DELETE FROM t',
                                 'INSERT INTO t VALUES (1)', 'UPDATE t SET a=1'])
def test_non_query_cannot_translate(sql):
    with pytest.raises(CannotTranslate):
        translate(sql)


def test_trailing_semicolon_ok():
    duck, _ = translate('SELECT 1;')
    assert duck.strip() == 'SELECT 1'


@pytest.mark.parametrize('sql', ['SELECT 1 INTERSECT SELECT 2',
                                 'SELECT 1 EXCEPT SELECT 2',
                                 '(SELECT 1)'])
def test_other_read_only_roots_accepted(sql):
    duck, _ = translate(sql)
    assert duck.strip()

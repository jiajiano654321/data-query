# tests/test_models.py
from sql_compiler.models import PhysicalTable, Options


def test_physical_table_render():
    p = PhysicalTable('cat', 'sch', 'tbl')
    assert p.render('bare') == 'tbl'
    assert p.render('schema') == 'sch.tbl'
    assert p.render('catalog') == 'cat.sch.tbl'
    assert PhysicalTable(None, 'sch', 'tbl').render('catalog') == 'sch.tbl'


def test_options_defaults():
    o = Options()
    assert (o.dialect, o.emit, o.max_expansion_depth) == ('hive', 'catalog', 10)

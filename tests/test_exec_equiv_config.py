from exec_lab import config


def test_scope_pins_planned_ids():
    assert config.SCOPE == ('S2-01', 'S2-03', 'S2-10', 'S2-25', 'S2-28')


def test_data_paths_point_into_package():
    assert config.SCHEMA_SQL.name == 'schema.sql'
    assert config.SCHEMA_SQL.is_file()
    assert config.CSV_DIR.name == 'final_szlm'
    assert config.CSV_DIR.is_dir()


def test_catalog_and_schema_names():
    assert config.CATALOG == 'aw_hive'
    assert config.SCHEMA == 'final_szlm'
    assert config.CONFIGS == ('A', 'B', 'C')


def test_null_sentinel_and_default_paths():
    assert config.NULL_SENTINEL == '\\N'
    assert len(config.NULL_SENTINEL) == 2
    assert config.DEFAULT_CASES.name == 's2gs_official.json'
    assert config.DEFAULT_OUT.name == '迭代3执行等价判据说明.md'

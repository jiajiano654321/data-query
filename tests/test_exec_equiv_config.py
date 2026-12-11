from pathlib import Path

from exec_lab import config


def test_scope_is_first_five_cases():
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

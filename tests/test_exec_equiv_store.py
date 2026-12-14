import math

import pytest

from exec_lab import store


def test_build_loads_all_six_tables():
    con = store.connect()
    store.build(con)
    assert con.execute('SELECT count(*) FROM final_szlm.dwd_device_history_track_di').fetchone()[0] == 15
    assert con.execute('SELECT count(*) FROM final_szlm.dim_cell_info').fetchone()[0] == 10
    assert con.execute('SELECT count(*) FROM final_szlm.dim_did_info_kudu').fetchone()[0] == 3


def test_null_sentinel_distinguishes_null_from_empty_string():
    con = store.connect()
    store.build(con)
    # d5 的 country 是 NULL；d2/d3 印度行的 province 是空串
    nulls = con.execute("SELECT count(*) FROM final_szlm.dwd_device_history_track_di WHERE country IS NULL").fetchone()[0]
    empties = con.execute("SELECT count(*) FROM final_szlm.dwd_device_history_track_di WHERE province = ''").fetchone()[0]
    assert nulls == 1
    assert empties == 5


def test_one_two_three_part_names_all_resolve():
    con = store.connect()
    store.build(con)
    n1 = con.execute('SELECT count(*) FROM dwd_device_history_track_di').fetchone()[0]
    n2 = con.execute('SELECT count(*) FROM final_szlm.dwd_device_history_track_di').fetchone()[0]
    n3 = con.execute('SELECT count(*) FROM aw_hive.final_szlm.dwd_device_history_track_di').fetchone()[0]
    assert n1 == n2 == n3 == 15


def test_st_distance_sphere_udf_is_haversine_meters():
    con = store.connect()
    # 同一点 → 0；纬度差 1 度 ≈ 111.19 km
    assert con.execute('SELECT st_distance_sphere(71.0, 51.0, 71.0, 51.0)').fetchone()[0] == 0
    d = con.execute('SELECT st_distance_sphere(71.0, 51.0, 71.0, 52.0)').fetchone()[0]
    assert abs(d - 6371000 * math.radians(1)) < 100


def test_build_loads_exactly_the_six_expected_tables():
    con = store.connect()
    counts = store.build(con)
    assert set(counts) == {
        'final_szlm.dwd_device_history_track_di',
        'final_szlm.dwd_szlm_did_ip_di',
        'final_szlm.dim_cell_info',
        'final_szlm.dim_did_info_kudu',
        'final_szlm.dim_app_id_info',
        'final_szlm.dwd_device_app_all',
    }
    assert counts['final_szlm.dwd_szlm_did_ip_di'] == 7
    assert counts['final_szlm.dwd_device_app_all'] == 5


def test_build_is_idempotent():
    con = store.connect()
    store.build(con)
    store.build(con)
    assert con.execute('SELECT count(*) FROM final_szlm.dwd_device_history_track_di').fetchone()[0] == 15


def test_connect_refuses_existing_db_file(tmp_path):
    import duckdb
    path = tmp_path / 'existing.duckdb'
    con = duckdb.connect(str(path))
    con.execute('CREATE TABLE real_data (x INT)')
    con.execute('INSERT INTO real_data VALUES (42)')
    con.close()
    with pytest.raises(ValueError, match='拒绝改写'):
        store.connect(str(path))
    check = duckdb.connect(str(path))
    assert check.execute('SELECT x FROM real_data').fetchall() == [(42,)]
    check.close()


def test_connect_escapes_quote_in_db_path(tmp_path):
    path = tmp_path / "it's-a-temp.duckdb"
    con = store.connect(str(path))
    assert store.build(con)['final_szlm.dwd_szlm_did_ip_di'] == 7
    assert path.exists()


def test_build_rejects_a_csv_whose_header_does_not_match(tmp_path, monkeypatch):
    d = tmp_path / 'final_szlm'
    d.mkdir()
    # 列顺序写反（scene 与 did 对调）——按位置插入会静默错列，必须被挡下
    (d / 'dwd_szlm_did_ip_di.csv').write_text(
        'ip,scene,did,time_period,active_cnt,update_time,dt\n', encoding='utf-8')
    monkeypatch.setattr(store.config, 'CSV_DIR', d)
    con = store.connect()
    with pytest.raises(ValueError):
        store.build(con)

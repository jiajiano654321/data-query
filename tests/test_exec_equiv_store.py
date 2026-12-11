import math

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

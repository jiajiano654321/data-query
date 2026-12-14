# 执行等价判据（exec_equiv）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新增一条离线判据：把 gold SQL 与模型最终 SQL 都在 DuckDB 上执行、按钉死口径比较结果，产出 `match` / `mismatch` / `cannot_run` 三档；配套一套人造迷你样本库（故意埋区分特征）与 Hive→DuckDB 翻译层。

**Architecture:** 新建自包含包 `exec_lab/`：`store.py` 从 `data/` 的 `schema.sql` + CSV 建**内存** DuckDB（`ATTACH ':memory:' AS aw_hive` + `USE aw_hive` + `set search_path='final_szlm'`，使一段/两段/三段名都能解析），注册 `st_distance_sphere` UDF；`translate.py` 用仓库已有依赖 `sqlglot` 把 Hive 方言转 DuckDB；`judge.py` 执行 + 按「行多重集 + 位置对齐列」比较；`probes.py` 用 AST 扰动 gold 生成探针，测数据区分度；`cli.py`/`report.py` 出按题组织的报告。判据纯离线，不 import `repair_lab.cli/loop/trace/llm`，不写任何现有产物。

**Tech Stack:** Python 3.11、DuckDB 2.0.1、sqlglot 29.0.1、pytest 9.0.3。

**来源 spec:** [docs/superpowers/specs/2026-12-11-exec-equivalence-criterion-design.md](../specs/2026-12-11-exec-equivalence-criterion-design.md)

**关键口径（不得偏离）：**
- 三档：`match` / `mismatch` / `cannot_run`，不许只给两档。
- 比较：列数不等即 `mismatch`；否则每行当值元组、**按位置对齐列**、忽略列名/别名、忽略行序、数值归一（`round(float(v), 9)`）、NULL 用哨兵 → 排序后行**多重集**相等才 `match`。
- 区分度：探针（`broken_sql` + AST 扰动）任一结果 ≠ gold → 有区分度；全相等 → 怎么写都对；全跑不动 → 无法判定。
- 隔离：不注入 `trace['grade']`、不改 gold / prompt / 检索、不碰 `sample_lab/` 与真实库。

---

## File Structure

| 文件 | 职责 |
| --- | --- |
| `pyproject.toml`（改） | 增 `[project.optional-dependencies] exec = ['duckdb==2.0.1']` |
| `exec_lab/__init__.py`（新） | 包说明 |
| `exec_lab/config.py`（新） | 路径与常量（数据目录、首批题号、catalog/schema 名） |
| `exec_lab/data/schema.sql`（新） | `CREATE SCHEMA` + 6 张表 DDL |
| `exec_lab/data/final_szlm/*.csv`（新，6 个） | 人造数据 |
| `exec_lab/store.py`（新） | `connect()` 建内存 DuckDB + UDF；`build()` 灌数 |
| `exec_lab/translate.py`（新） | `translate()` Hive→DuckDB；`CannotTranslate` |
| `exec_lab/judge.py`（新） | `run_one()` / `compare()` / `judge_case()` |
| `exec_lab/probes.py`（新） | `generate_probes()` AST 扰动；`discrimination()` |
| `exec_lab/report.py`（新） | `build_report()` 生成 markdown |
| `exec_lab/cli.py`（新） | `build` / `check` 子命令 |
| `exec_lab/__main__.py`（新） | `from .cli import main; main()` |
| `exec_lab/README.md`（新） | 数据设计依据、路径、连接方式、复现步骤、局限 |
| `docs/迭代3执行等价判据说明.md`（新） | 判据说明报告 |
| `tests/test_exec_equiv_translate.py`（新） | 翻译 |
| `tests/test_exec_equiv_judge.py`（新） | 口径 |
| `tests/test_exec_equiv_probes.py`（新） | 探针 + 区分度 |
| `tests/test_exec_equiv_cases.py`（新） | 端到端 5 题 + 守护断言 |

---

### Task 1: 依赖声明 + 包骨架 + config

**Files:**
- Modify: `pyproject.toml`
- Create: `exec_lab/__init__.py`
- Create: `exec_lab/config.py`
- Test: `tests/test_exec_equiv_config.py`

- [x] **Step 1: 写失败测试**

`tests/test_exec_equiv_config.py`：
```python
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
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_config.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'exec_lab'`

- [x] **Step 3: 写 config 与包说明**

`exec_lab/__init__.py`：
```python
"""exec_lab —— 执行等价判据：把 gold SQL 与模型 SQL 都在 DuckDB 上跑一遍比结果。

纯离线、自包含：自带一套人造迷你样本库（data/），只读 case 与盘上 trace 的
末轮 SQL，不调 LLM、不进 prompt / 磁带 key / trace，不 import repair_lab 的
cli / loop / trace / llm，也不碰 sample_lab 的真实抽样库。
"""
```

`exec_lab/config.py`：
```python
"""路径与常量。第一批只做 5 道代表题，扩到 31 题时只补数据、不改代码。"""
from __future__ import annotations

from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
ROOT = PKG_DIR.parent

DATA_DIR = PKG_DIR / 'data'
SCHEMA_SQL = DATA_DIR / 'schema.sql'
CSV_DIR = DATA_DIR / 'final_szlm'

CATALOG = 'aw_hive'      # ATTACH ':memory:' AS aw_hive，使三段名 aw_hive.final_szlm.t 可解析
SCHEMA = 'final_szlm'    # set search_path，使一段名 t 与两段名 final_szlm.t 也可解析
NULL_SENTINEL = '\\N'    # CSV 里 NULL 的写法（值：反斜杠 + N）；空串仍是空串

SCOPE = ('S2-01', 'S2-03', 'S2-10', 'S2-25', 'S2-28')
CONFIGS = ('A', 'B', 'C')
DEFAULT_CASES = ROOT / 'cases' / 's2gs_official.json'
DEFAULT_OUT = ROOT / 'docs' / '迭代3执行等价判据说明.md'
```

- [x] **Step 4: pyproject 增 optional 依赖**

`pyproject.toml` 的 `[project.optional-dependencies]` 改为：
```toml
[project.optional-dependencies]
test = ['pytest==9.0.3']
exec = ['duckdb==2.0.1']
```

- [x] **Step 5: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_config.py`
Expected: 先因 `schema.sql` 不存在而 FAIL（`test_data_paths_point_into_package`）。Task 2 建好数据后会绿。这一步可先跑 `test_scope_is_first_five_cases` 确认包可导入：
Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_config.py::test_scope_pins_planned_ids tests/test_exec_equiv_config.py::test_null_sentinel_and_default_paths`
Expected: PASS

- [x] **Step 6: 提交**

```bash
git add pyproject.toml exec_lab/__init__.py exec_lab/config.py tests/test_exec_equiv_config.py
git commit -m "feat(exec_lab): 包骨架、config 与 duckdb optional 依赖"
```

---

### Task 2: 人造样本数据（schema.sql + 6 张 CSV）

**Files:**
- Create: `exec_lab/data/schema.sql`
- Create: `exec_lab/data/final_szlm/dwd_device_history_track_di.csv`
- Create: `exec_lab/data/final_szlm/dwd_szlm_did_ip_di.csv`
- Create: `exec_lab/data/final_szlm/dim_cell_info.csv`
- Create: `exec_lab/data/final_szlm/dim_did_info_kudu.csv`
- Create: `exec_lab/data/final_szlm/dim_app_id_info.csv`
- Create: `exec_lab/data/final_szlm/dwd_device_app_all.csv`

**数据设计依据（写进 README，此处为准）：** 列定义取自 `semantic_schema/models/` 对应 `metadata.yml`；`dt` 一律 `VARCHAR`（保留 Hive 字符串比较语义，日期格式错即漏纳/误纳）。五类刻意特征：
1. 重复值：`dwd_device_history_track_di` 里 `d1` 两行；`dwd_szlm_did_ip_di` 里 `社区`/`写字楼` 多行。
2. 边界日期：`20260731`/`20260806`（S2-01 端点）、`20260801`/`20261030`（S2-03）、`20261001`/`20261030`（S2-10）、`20261023`/`20261029`（S2-28 窗口端点，落在 d7/d12 上），及紧邻 `20260730`/`20260807`/`20260915`/`20261031`。
3. 条件反例：`d3` 是 `country='中国'` 且 `province='北京市'`（非西藏）；`network_type` 覆盖 2G/3G/4G/5G。
4. 空值与非空：`dim_cell_info` 里 lat/lon 有 `NULL` 与 `0`；`dwd_device_history_track_di` 里 `d5` 的 `country` 为 `NULL`。
5. JOIN 不成对：`dim_did_info_kudu` 只覆盖 d1/d3/d7 —— S2-10 的合格设备 `d2` **不在其中**，LEFT JOIN 出 `device_vendor=NULL` 的分组、换成 INNER JOIN 即整组丢行；`dwd_device_app_all` 另有 `d99`（`dim_app_id_info` 无 id=3）。

- [x] **Step 1: 写 `exec_lab/data/schema.sql`**

```sql
-- exec_lab 人造迷你样本库：为每张表建全量列，配一份最小合成数据集。
-- dt 用 VARCHAR 而非 DATE，保留 Hive 字符串比较语义（日期格式错即漏纳/误纳）。
CREATE SCHEMA IF NOT EXISTS final_szlm;

CREATE TABLE IF NOT EXISTS final_szlm.dwd_device_history_track_di (
  did VARCHAR,
  lat DOUBLE,
  lon DOUBLE,
  ts TIMESTAMP,
  accuracy DOUBLE,
  type VARCHAR,
  ip VARCHAR,
  aoi_id BIGINT,
  country VARCHAR,
  province VARCHAR,
  city VARCHAR,
  dt VARCHAR,
  ip_accuracy VARCHAR
);

CREATE TABLE IF NOT EXISTS final_szlm.dwd_szlm_did_ip_di (
  did VARCHAR,
  ip VARCHAR,
  scene VARCHAR,
  time_period VARCHAR,
  active_cnt BIGINT,
  update_time VARCHAR,
  dt VARCHAR
);

CREATE TABLE IF NOT EXISTS final_szlm.dim_cell_info (
  channel_number BIGINT,
  ci BIGINT,
  lac BIGINT,
  lat DOUBLE,
  lon DOUBLE,
  mcc VARCHAR,
  mnc VARCHAR,
  nci BIGINT,
  network_type VARCHAR,
  pci BIGINT,
  radius BIGINT,
  tac DOUBLE,
  update_time VARCHAR
);

CREATE TABLE IF NOT EXISTS final_szlm.dim_did_info_kudu (
  did VARCHAR,
  device_vendor VARCHAR,
  device_model VARCHAR,
  device_manufacturer VARCHAR,
  os VARCHAR,
  idfa VARCHAR,
  mac VARCHAR,
  oaid VARCHAR,
  google_ads_id BIGINT,
  imei1 VARCHAR,
  imei2 VARCHAR,
  imsi1 VARCHAR,
  imsi2 VARCHAR,
  id BIGINT,
  update_time VARCHAR,
  os_version VARCHAR
);

CREATE TABLE IF NOT EXISTS final_szlm.dim_app_id_info (
  id BIGINT,
  p_apk VARCHAR,
  p_name VARCHAR,
  install_users BIGINT,
  install_ratio DOUBLE,
  update_time VARCHAR,
  show_name VARCHAR,
  category VARCHAR,
  sec_category VARCHAR,
  developer VARCHAR,
  country VARCHAR,
  flag VARCHAR,
  category_update_time VARCHAR,
  day VARCHAR
);

CREATE TABLE IF NOT EXISTS final_szlm.dwd_device_app_all (
  did VARCHAR,
  id INT,
  first_install_time BIGINT,
  last_install_time BIGINT,
  app_version VARCHAR,
  update_dt VARCHAR
);
```

- [x] **Step 2: 写 6 个 CSV**（内容逐字节如下；`\N` 表示 NULL，空字段表示空串）

`exec_lab/data/final_szlm/dwd_device_history_track_di.csv`：
```csv
did,lat,lon,ts,accuracy,type,ip,aoi_id,country,province,city,dt,ip_accuracy
d1,51.121,71.434,2026-10-05 08:00:00,5,gps,1.1.1.1,100,中国,西藏自治区,拉萨,20261005,h
d1,51.1209,71.4339,2026-10-06 09:00:00,5,gps,1.1.1.2,100,中国,西藏自治区,拉萨,20261006,h
d2,20.0,77.0,2026-10-02 08:00:00,5,gps,1.1.1.3,101,印度,,,20261002,h
d2,30.0,91.0,2026-10-10 08:00:00,5,gps,1.1.1.4,101,中国,西藏自治区,拉萨,20261010,h
d3,19.0,72.0,2026-10-01 07:00:00,5,gps,1.1.1.5,102,印度,,,20261001,h
d3,39.9,116.4,2026-10-20 07:00:00,5,gps,1.1.1.6,102,中国,北京市,北京,20261020,h
d4,40.0,-74.0,2026-09-15 08:00:00,5,gps,1.1.1.7,103,美国,加州,,20260915,h
d5,\N,\N,2026-10-05 08:00:00,5,gps,1.1.1.8,104,\N,\N,\N,20261005,h
d6,25.0,80.0,2026-10-05 08:00:00,5,wifi,1.1.1.9,105,俄罗斯,,,20261005,h
d7,51.1205,71.4339,2026-10-23 08:00:00,5,gps,1.1.1.10,106,中国,西藏自治区,拉萨,20261023,h
d8,19.5,73.5,2026-08-01 00:00:00,5,gps,1.1.1.11,107,印度,,,20260801,h
d9,39.0,117.0,2026-10-30 23:00:00,5,gps,1.1.1.12,108,中国,天津市,天津,20261030,h
d10,41.0,-73.0,2026-07-31 23:00:00,5,gps,1.1.1.13,109,美国,纽约,,20260731,h
d11,52.5,13.4,2026-10-31 00:00:00,5,gps,1.1.1.14,110,德国,,,20261031,h
d12,51.12,71.433,2026-10-29 08:00:00,5,gps,1.1.1.15,111,中国,西藏自治区,拉萨,20261029,h
```

`exec_lab/data/final_szlm/dwd_szlm_did_ip_di.csv`：
```csv
did,ip,scene,time_period,active_cnt,update_time,dt
d1,1.1.1.1,社区,00:00-05:59,10,\N,20260731
d1,1.1.1.2,社区,06:00-11:59,5,\N,20260806
d2,1.1.1.3,写字楼,00:00-05:59,3,\N,20260801
d2,1.1.1.4,写字楼,06:00-11:59,7,\N,20260806
d3,1.1.1.5,社区,12:00-17:59,100,\N,20260730
d3,1.1.1.6,商场,12:00-17:59,2,\N,20260807
d4,1.1.1.7,社区,18:00-23:59,1,\N,20260803
```

`exec_lab/data/final_szlm/dim_cell_info.csv`：
```csv
channel_number,ci,lac,lat,lon,mcc,mnc,nci,network_type,pci,radius,tac,update_time
\N,\N,\N,30.0,120.0,\N,\N,\N,4G,\N,\N,\N,\N
\N,\N,\N,0.0,120.0,\N,\N,\N,4G,\N,\N,\N,\N
\N,\N,\N,\N,\N,\N,\N,\N,4G,\N,\N,\N,\N
\N,\N,\N,31.0,121.0,\N,\N,\N,4G,\N,\N,\N,\N
\N,\N,\N,\N,\N,\N,\N,\N,3G,\N,\N,\N,\N
\N,\N,\N,0.0,0.0,\N,\N,\N,3G,\N,\N,\N,\N
\N,\N,\N,40.0,116.0,\N,\N,\N,5G,\N,\N,\N,\N
\N,\N,\N,41.0,117.0,\N,\N,\N,5G,\N,\N,\N,\N
\N,\N,\N,\N,\N,\N,\N,\N,2G,\N,\N,\N,\N
\N,\N,\N,35.0,110.0,\N,\N,\N,2G,\N,\N,\N,\N
```

`exec_lab/data/final_szlm/dim_did_info_kudu.csv`：
```csv
did,device_vendor,device_model,device_manufacturer,os,idfa,mac,oaid,google_ads_id,imei1,imei2,imsi1,imsi2,id,update_time,os_version
d3,小米,13,\N,Android,\N,\N,\N,\N,\N,\N,\N,\N,\N,\N,\N
d7,华为,P50,\N,Android,\N,\N,\N,\N,\N,\N,\N,\N,\N,\N,\N
d1,苹果,15,\N,iOS,\N,\N,\N,\N,\N,\N,\N,\N,\N,\N,\N
```

`exec_lab/data/final_szlm/dim_app_id_info.csv`：
```csv
id,p_apk,p_name,install_users,install_ratio,update_time,show_name,category,sec_category,developer,country,flag,category_update_time,day
1,\N,\N,\N,\N,\N,\N,\N,\N,\N,中国,\N,\N,\N
2,\N,\N,\N,\N,\N,\N,\N,\N,\N,美国,\N,\N,\N
```

`exec_lab/data/final_szlm/dwd_device_app_all.csv`：
```csv
did,id,first_install_time,last_install_time,app_version,update_dt
d1,1,\N,\N,\N,\N
d7,1,\N,\N,\N,\N
d3,2,\N,\N,\N,\N
d12,1,\N,\N,\N,\N
d99,3,\N,\N,\N,\N
```

- [x] **Step 3: 提交数据**

```bash
git add exec_lab/data
git commit -m "feat(exec_lab): 人造迷你样本库 schema 与 6 张 CSV（埋五类区分特征）"
```

---

### Task 3: `store.py` —— 建内存 DuckDB + UDF

**Files:**
- Create: `exec_lab/store.py`
- Test: `tests/test_exec_equiv_store.py`

- [x] **Step 1: 写失败测试**

`tests/test_exec_equiv_store.py`：
```python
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
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_store.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'exec_lab.store'`

- [x] **Step 3: 写 `exec_lab/store.py`**

```python
"""建人工迷你库并灌数：默认内存，用完即弃；不提交任何 .duckdb 文件。

名字解析：`ATTACH ':memory:' AS aw_hive` + `USE aw_hive` + `set search_path='final_szlm'`
后，一段名 `t`、两段名 `final_szlm.t`、三段名 `aw_hive.final_szlm.t` 都能解析。
"""
from __future__ import annotations

import csv
import math
from pathlib import Path

import duckdb

from . import config


def _st_distance_sphere(lon, lat, x, y):
    """Hive 内置的球面距离（米）。DuckDB 无此函数，这里用 haversine 等价替代，
    地球半径取 6371000 m。精度：与 Hive 实现同为球面近似，差异在亚米级。"""
    if None in (lon, lat, x, y):
        return None
    p1, p2 = math.radians(lat), math.radians(y)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(x - lon) / 2) ** 2)
    return 6371000 * 2 * math.asin(math.sqrt(a))


def connect(db_path: str | None = None) -> duckdb.DuckDBPyConnection:
    """建连接。db_path=None → 内存（默认）；给定路径 → ATTACH 该文件（人工排查用）。

    已存在的库文件一律拒：build() 会先 DELETE 再灌数，挂在别人的文件上等于改写它。
    """
    if db_path and Path(db_path).exists():
        raise ValueError(f'--db 指向已存在的库文件，拒绝改写：{db_path}')
    source = db_path if db_path else ':memory:'
    escaped = source.replace("'", "''")  # ATTACH 不能参数化；路径里的单引号按 SQL 规则转义
    con = duckdb.connect(':memory:')
    con.execute(f"ATTACH '{escaped}' AS {config.CATALOG}")
    con.execute(f"USE {config.CATALOG}")
    con.create_function('st_distance_sphere', _st_distance_sphere,
                        [duckdb.sqltypes.DOUBLE] * 4, duckdb.sqltypes.DOUBLE)
    return con


def _check_header(con: duckdb.DuckDBPyConnection, table: str, path) -> None:
    """按列名与顺序核对 CSV 表头同建表语句一致。

    INSERT ... SELECT * 是按位置绑定的，read_csv 的列名会被忽略；表头错了不会报错，
    只会静默错列。这里挡在灌数之前，把「补数据时改错列」变成显式失败。
    """
    with path.open(encoding='utf-8', newline='') as f:
        header = next(csv.reader(f))
    columns = [row[0] for row in con.execute(f'DESCRIBE {table}').fetchall()]
    if header != columns:
        raise ValueError(
            f'{path.name} 表头与 {table} 列不一致：\n  csv: {header}\n  db : {columns}')


def build(con: duckdb.DuckDBPyConnection) -> dict:
    """执行 schema.sql，再把 data/final_szlm/*.csv 灌进去；返回每表行数。"""
    con.execute(config.SCHEMA_SQL.read_text(encoding='utf-8'))
    # schema.sql 建出 final_szlm 之后才 SET search_path：DuckDB 2.0.1 在 SET 当场就校验 schema 存在，
    # 放在 connect() 里会先于任何 build() 报 CatalogException。
    con.execute(f"SET search_path='{config.SCHEMA}'")
    counts: dict[str, int] = {}
    for path in sorted(config.CSV_DIR.glob('*.csv')):
        table = f'{config.SCHEMA}.{path.stem}'
        _check_header(con, table, path)
        con.execute(f'DELETE FROM {table}')
        posix = path.as_posix()
        con.execute(
            f"INSERT INTO {table} SELECT * FROM read_csv('{posix}', "
            f"header=true, nullstr='{config.NULL_SENTINEL}')")
        counts[table] = con.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
    return counts
```

- [x] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_store.py`
Expected: PASS（9 passed）

- [x] **Step 5: 提交**

```bash
git add exec_lab/store.py tests/test_exec_equiv_store.py
git commit -m "feat(exec_lab): store 建内存 DuckDB 与 st_distance_sphere UDF"
```

---

### Task 4: `translate.py` —— Hive → DuckDB

**Files:**
- Create: `exec_lab/translate.py`
- Test: `tests/test_exec_equiv_translate.py`

- [x] **Step 1: 写失败测试**

`tests/test_exec_equiv_translate.py`：
```python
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
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_translate.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'exec_lab.translate'`

- [x] **Step 3: 写 `exec_lab/translate.py`**

```python
"""Hive → DuckDB 的语法适配。只改语法、不改语义；拿不准就抛 CannotTranslate。

- 反引号标识符：sqlglot 自动转双引号。
- 三段表名：原样保留（DuckDB 用 ATTACH 的 catalog 解析）。
- 字面 `\n`（两字符反斜杠+n，清单原始缺陷，见 S2-01 broken）：替换成真换行。
- st_distance_sphere：DuckDB 无此函数，原样透传，由 store 注册的同名 UDF 兜底。

只放行**单条只读查询**：多语句、空语句（`;`、纯注释）与 DDL/DML（DROP/DELETE/INSERT/
UPDATE/CREATE…）一律抛 CannotTranslate。判据在同一个连接上先跑 gold、再逐档跑生成 SQL，
放行 DML 会改库、把后续观测悄悄变成假 match/mismatch。

已知粗糙处：`\n`→换行是**全语句文本替换**，不认引号。对字符串字面量里的两字符 `\n`，
sqlglot 本就按 Hive 语义转成真换行，结果一致；只有 `\\n` 这类才可能被过度替换（本语料无此情况）。
"""
from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import ErrorLevel

NOTE_LITERAL_NEWLINE = 'literal_newline'
NOTE_UDF_ST_DISTANCE = 'udf:st_distance_sphere'

_LITERAL_NL = re.compile(r'\\n')       # 两字符：反斜杠 + n
_ST_DISTANCE = re.compile(r'st_distance_sphere', re.I)


class CannotTranslate(Exception):
    """方言适配失败：空 SQL、语法错误、多语句、非只读查询等。"""


def translate(sql: str) -> tuple[str, list[str]]:
    """返回 (duckdb_sql, notes)。失败抛 CannotTranslate。"""
    if not isinstance(sql, str):
        raise CannotTranslate('invalid_type')
    if not sql.strip():
        raise CannotTranslate('empty_sql')

    notes: list[str] = []
    cleaned = sql
    if _LITERAL_NL.search(sql):
        cleaned = _LITERAL_NL.sub('\n', sql)
        notes.append(NOTE_LITERAL_NEWLINE)

    try:
        asts = sqlglot.parse(cleaned, read='hive', error_level=ErrorLevel.RAISE)
    except Exception as exc:  # noqa: BLE001
        raise CannotTranslate(f'parse_error:{type(exc).__name__}') from exc

    if len(asts) != 1:
        raise CannotTranslate(f'statement_count:{len(asts)}')
    root = asts[0]
    if root is None:
        raise CannotTranslate('empty_statement')
    if not isinstance(root, exp.Query):
        raise CannotTranslate(f'not_a_query:{type(root).__name__}')

    duck = root.sql(dialect='duckdb')
    if _ST_DISTANCE.search(duck):
        notes.append(NOTE_UDF_ST_DISTANCE)
    return duck, notes
```

- [x] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_translate.py`
Expected: PASS（19 passed）

- [x] **Step 5: 提交**

```bash
git add exec_lab/translate.py tests/test_exec_equiv_translate.py
git commit -m "feat(exec_lab): Hive→DuckDB 翻译层"
```

---

### Task 5: `judge.py` —— 执行与比较口径

**Files:**
- Create: `exec_lab/judge.py`
- Test: `tests/test_exec_equiv_judge.py`

- [x] **Step 1: 写失败测试**

`tests/test_exec_equiv_judge.py`：
```python
from exec_lab import judge


def test_row_multiset_ignores_row_order():
    v = judge.compare([(1,), (2,), (1,)], 1, [(2,), (1,), (1,)], 1)
    assert v['status'] == 'match'


def test_duplicate_rows_matter():
    v = judge.compare([(1,), (1,)], 1, [(1,)], 1)
    assert v['status'] == 'mismatch'


def test_column_count_mismatch():
    v = judge.compare([(1, 2)], 2, [(1,)], 1)
    assert v['status'] == 'mismatch'
    assert v['reason'].startswith('column_count')


def test_numeric_types_unified_and_tolerance():
    import decimal
    v = judge.compare([(4,)], 1, [(decimal.Decimal('4.0'),)], 1)
    assert v['status'] == 'match'


def test_null_is_a_sentinel_not_equal_to_empty_string():
    v = judge.compare([(None,)], 1, [('',)], 1)
    assert v['status'] == 'mismatch'


def test_run_one_exec_error_is_cannot_run():
    from exec_lab import store
    con = store.connect(); store.build(con)
    r = judge.run_one(con, 'SELECT no_such_col FROM dwd_device_history_track_di')
    assert r['status'] == 'cannot_run'
    assert r['reason'].startswith('exec_error')


def test_run_one_translate_error_is_cannot_run():
    from exec_lab import store
    con = store.connect(); store.build(con)
    r = judge.run_one(con, 'SELECT FROM WHERE (')
    assert r['status'] == 'cannot_run'
    assert r['reason'].startswith('parse_error')


def test_judge_case_matches_identical_sql():
    from exec_lab import store
    con = store.connect(); store.build(con)
    sql = "SELECT COUNT(DISTINCT country) FROM dwd_device_history_track_di WHERE country IS NOT NULL AND dt BETWEEN '20260801' AND '20261030'"
    r = judge.judge_case(con, sql, sql)
    assert r['status'] == 'match'
    assert r['rows'] == 1


def test_nine_decimal_rounding_masks_only_sub_9_decimal_noise():
    assert judge.compare([(1.0000000001,)], 1, [(1.0,)], 1)['status'] == 'match'
    assert judge.compare([(1.00000001,)], 1, [(1.0,)], 1)['status'] == 'mismatch'


def test_identical_nan_results_match():
    nan = float('nan')
    assert judge.compare([(nan,)], 1, [(nan,)], 1)['status'] == 'match'
    assert judge.compare([(float('inf'),)], 1, [(float('inf'),)], 1)['status'] == 'match'


def test_huge_decimals_do_not_collapse_to_inf():
    import decimal
    a, b = decimal.Decimal('1e999'), decimal.Decimal('2e999')
    assert judge.compare([(a,)], 1, [(a,)], 1)['status'] == 'match'
    assert judge.compare([(a,)], 1, [(b,)], 1)['status'] == 'mismatch'


def test_judge_case_mismatch_and_cannot_run():
    from exec_lab import store
    con = store.connect(); store.build(con)
    gold = 'SELECT COUNT(*) FROM dwd_device_history_track_di'
    assert judge.judge_case(con, gold, 'SELECT 1')['status'] == 'mismatch'
    bad = judge.judge_case(con, gold, 'SELECT no_such_col FROM dwd_device_history_track_di')
    assert bad['status'] == 'cannot_run'
    assert bad['reason'].startswith('final:exec_error')
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_judge.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'exec_lab.judge'`

- [x] **Step 3: 写 `exec_lab/judge.py`**

```python
"""执行两条 SQL 并按钉死口径比结果。

口径：列数不等即 mismatch；否则每行当值元组、按位置对齐列、忽略列名/别名、
忽略行序、数值归一（round(float,9)）、NULL 用哨兵 → 行多重集相等才 match。
"""
from __future__ import annotations

import datetime
import decimal
import math
from collections import Counter

from .translate import CannotTranslate, translate


def _canon_cell(value):
    if value is None:
        return ('null',)
    if isinstance(value, bool):
        return ('bool', value)
    if isinstance(value, (int, float, decimal.Decimal)):
        # 非有限值不能进 round()：NaN 自不相等会把两边同样的结果判成 mismatch，
        # 超大 Decimal 转 float 变 inf 会把真实差异抹平。
        if isinstance(value, decimal.Decimal) and not value.is_finite():
            return ('dec', str(value))
        try:
            number = float(value)
        except (OverflowError, ValueError):
            return ('dec', str(value))
        if not math.isfinite(number):
            return ('dec', str(value)) if isinstance(value, decimal.Decimal) else ('num', str(number))
        return ('num', round(number, 9))
    if isinstance(value, (datetime.date, datetime.datetime)):
        return ('str', value.isoformat())
    if isinstance(value, bytes):
        return ('bytes', value)
    return ('str', str(value))


def _canon_rows(rows) -> Counter:
    return Counter(tuple(_canon_cell(c) for c in row) for row in rows)


def compare(gold_rows, gold_cols, model_rows, model_cols) -> dict:
    """两条已取出的结果做口径比较，返回 status/reason/rows/cols。"""
    if gold_cols != model_cols:
        return {'status': 'mismatch',
                'reason': f'column_count:{gold_cols}!={model_cols}',
                'rows': len(gold_rows), 'cols': gold_cols}
    gold, model = _canon_rows(gold_rows), _canon_rows(model_rows)
    if gold == model:
        return {'status': 'match', 'reason': 'rows_equal',
                'rows': len(gold_rows), 'cols': gold_cols}
    missing = sum((gold - model).values())
    extra = sum((model - gold).values())
    return {'status': 'mismatch',
            'reason': f'rowset_diff:missing={missing},extra={extra}',
            'rows': len(gold_rows), 'cols': gold_cols,
            'golden_rows': sum(gold.values()), 'model_rows': sum(model.values())}


def run_one(con, sql: str) -> dict:
    """翻译 + 执行一条 SQL。翻译/执行失败一律 cannot_run，不伪造结果。"""
    try:
        duck, notes = translate(sql)
    except CannotTranslate as exc:
        return {'status': 'cannot_run', 'reason': str(exc)}
    try:
        cur = con.execute(duck)
        rows = cur.fetchall()
        ncol = len(cur.description or ())
    except Exception as exc:  # noqa: BLE001
        return {'status': 'cannot_run',
                'reason': f'exec_error:{type(exc).__name__}:{str(exc)[:120]}'}
    return {'status': 'ran', 'rows': rows, 'cols': ncol, 'duck_sql': duck, 'notes': notes}


def judge_case(con, golden_sql: str, final_sql: str) -> dict:
    """一题一条观测的裁决：match / mismatch / cannot_run。"""
    gold = run_one(con, golden_sql)
    model = run_one(con, final_sql)
    if gold['status'] != 'ran' or model['status'] != 'ran':
        failed = 'golden' if gold['status'] != 'ran' else 'final'
        reason = (gold if gold['status'] != 'ran' else model)['reason']
        return {'status': 'cannot_run', 'reason': f'{failed}:{reason}',
                'golden_status': gold['status'], 'final_status': model['status']}
    verdict = compare(gold['rows'], gold['cols'], model['rows'], model['cols'])
    return {**verdict, 'golden_status': 'ran', 'final_status': 'ran'}
```

- [x] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_judge.py`
Expected: PASS（12 passed）

- [x] **Step 5: 提交**

```bash
git add exec_lab/judge.py tests/test_exec_equiv_judge.py
git commit -m "feat(exec_lab): 执行与行多重集比较口径"
```

---

### Task 6: `probes.py` —— 区分度探针

**Files:**
- Create: `exec_lab/probes.py`
- Test: `tests/test_exec_equiv_probes.py`

- [x] **Step 1: 写失败测试**

`tests/test_exec_equiv_probes.py`：
```python
from exec_lab import probes


S1 = "SELECT scene, SUM(active_cnt) FROM dwd_szlm_did_ip_di WHERE dt BETWEEN '20260731' AND '20260806' GROUP BY scene"
S3 = "SELECT COUNT(DISTINCT country) FROM dwd_device_history_track_di WHERE country IS NOT NULL AND dt BETWEEN '20260801' AND '20261030'"
S10 = "SELECT t.did FROM dwd_device_history_track_di t LEFT JOIN dim_did_info_kudu d ON t.did = d.did"


def _names(sql):
    return {name for name, _ in probes.generate_probes(sql)}


def test_date_shift_generates_two_probes():
    names = _names(S1)
    assert 'date_plus1' in names and 'date_minus1' in names


def test_count_distinct_drop():
    out = dict(probes.generate_probes(S3))
    assert 'count_distinct_drop' in out
    assert 'DISTINCT' not in out['count_distinct_drop']


def test_where_conjunct_drop():
    out = dict(probes.generate_probes(S3))
    assert 'where_drop_0' in out


def test_join_swap():
    out = dict(probes.generate_probes(S10))
    assert 'join_swap' in out
    assert 'LEFT JOIN' not in out['join_swap']


def test_discrimination_detects_planted_feature():
    from exec_lab import store
    con = store.connect(); store.build(con)
    # S2-03：COUNT(*) 里 country 有重复、且 COUNT(DISTINCT) 不同 → 有区分度
    d = probes.discrimination(con, S3, broken_sql=None)
    assert d['discriminating'] is True
    assert 'count_distinct_drop' in d['probes_hit']


def test_discrimination_reports_nondiscriminating_case():
    from exec_lab import store
    con = store.connect(); store.build(con)
    # 一条恒真的查询：任何扰动都不改结果 → 怎么写都对
    sql = 'SELECT 1'
    d = probes.discrimination(con, sql, broken_sql=None)
    assert d['discriminating'] is False
    assert d['probes_ran'] == 0  # 无法生成任何可跑探针 → 无法判定
    assert d['category'] == 'undetermined'


def test_join_swap_handles_explicit_inner():
    sql = 'SELECT t.did FROM dwd_device_history_track_di t INNER JOIN dim_did_info_kudu d ON t.did = d.did'
    out = dict(probes.generate_probes(sql))
    assert 'join_swap' in out
    assert 'LEFT INNER' not in out['join_swap']
    import sqlglot
    sqlglot.parse_one(out['join_swap'], read='hive')  # 产出必须可解析


def test_join_swap_four_common_shapes_stay_parseable():
    import sqlglot
    tpl = 'SELECT t.did FROM dwd_device_history_track_di t {j} dim_did_info_kudu d ON t.did = d.did'
    for join in ('JOIN', 'INNER JOIN', 'LEFT JOIN', 'LEFT OUTER JOIN'):
        out = dict(probes.generate_probes(tpl.format(j=join)))
        swapped = out['join_swap']
        assert 'LEFT INNER' not in swapped, (join, swapped)
        sqlglot.parse_one(swapped, read='hive')  # 四种常见形态都要能解析回去


def test_join_swap_cross_is_skipped():
    sql = 'SELECT t.did FROM dwd_device_history_track_di t CROSS JOIN dim_did_info_kudu d'
    assert 'join_swap' not in _names(sql)


def test_eight_digit_non_date_literal_does_not_raise():
    # 20260230 是合法 8 位串但不是合法日期：此前 ValueError 打破 generate_probes 不抛异常契约
    assert probes.generate_probes("SELECT '20260230'") == []


def test_discrimination_nondiscriminating_category():
    from exec_lab import store
    con = store.connect(); store.build(con)
    # 日期窗极宽、两个谓词恒真：丢哪个 conjunct、挪哪天结果都不变 → 怎么写都对
    sql = "SELECT COUNT(*) FROM dwd_device_history_track_di WHERE dt > '20000101' AND dt < '29990101'"
    d = probes.discrimination(con, sql, broken_sql=None)
    assert d['discriminating'] is False
    assert d['category'] == 'nondiscriminating'
    assert d['probes_ran'] == 4


def test_discrimination_golden_cannot_run():
    from exec_lab import store
    con = store.connect(); store.build(con)
    d = probes.discrimination(con, 'SELECT no_such_col FROM dwd_device_history_track_di', broken_sql=None)
    assert d['discriminating'] is False
    assert d['category'] == 'golden_cannot_run'
    assert d['golden_reason'].startswith('exec_error')


def test_discrimination_broken_sql_and_probes_cannot():
    from exec_lab import store
    con = store.connect(); store.build(con)
    # broken_sql 跑不动记进 probes_cannot；其余 AST 探针照跑、判定照出
    d = probes.discrimination(con, S3, broken_sql='SELECT FROM WHERE (')
    assert d['probes_cannot'][0][0] == 'broken'
    assert d['probes_cannot'][0][1].startswith('parse_error')
    assert d['discriminating'] is True
    assert 'count_distinct_drop' in d['probes_hit']
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_probes.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'exec_lab.probes'`

- [x] **Step 3: 写 `exec_lab/probes.py`**

```python
"""区分度探针：对 gold 做故意改语义的小扰动（探针结果理应与 gold 不同），看结果是否真的变化。

有区分度 = 至少一个探针（含 case 的 broken_sql）跑出的结果 ≠ gold；
怎么写都对 = 没有一个探针改结果，但至少一个探针能跑；
无法判定 = 一个探针都跑不动。
"""
from __future__ import annotations

import datetime
import re

import sqlglot
from sqlglot import exp

from .judge import compare, run_one

_DIGITS8 = re.compile(r'^\d{8}$')


def _shift_dates(sql: str, days: int):
    try:
        ast = sqlglot.parse_one(sql, read='hive')
    except Exception:  # noqa: BLE001
        return None
    hit = False
    for lit in ast.find_all(exp.Literal):
        value = lit.this
        if lit.is_string and isinstance(value, str) and _DIGITS8.match(value):
            try:
                d = datetime.datetime.strptime(value, '%Y%m%d') + datetime.timedelta(days=days)
            except (ValueError, OverflowError):  # 8 位串未必是合法日期（如 20260230），跳过该字面量
                continue
            lit.replace(exp.Literal.string(d.strftime('%Y%m%d')))
            hit = True
    return ast.sql(dialect='hive') if hit else None


def _drop_count_distinct(sql: str):
    try:
        ast = sqlglot.parse_one(sql, read='hive')
    except Exception:  # noqa: BLE001
        return None
    hit = False
    for count in ast.find_all(exp.Count):
        if isinstance(count.this, exp.Distinct) and count.this.expressions:
            count.set('this', count.this.expressions[0].copy())
            hit = True
    return ast.sql(dialect='hive') if hit else None


def _drop_where_conjuncts(sql: str):
    try:
        ast = sqlglot.parse_one(sql, read='hive')
    except Exception:  # noqa: BLE001
        return []
    where = list(ast.find_all(exp.Where))
    if not where:
        return []
    parts: list = []

    def flat(node):
        if isinstance(node, exp.And):
            flat(node.this)
            flat(node.expression)
        else:
            parts.append(node)

    flat(where[0].this)
    if len(parts) < 2:
        return []
    out = []
    for idx in range(len(parts)):
        keep = [p for i, p in enumerate(parts) if i != idx]
        merged = keep[0]
        for p in keep[1:]:
            merged = exp.And(this=merged, expression=p)
        clone = sqlglot.parse_one(sql, read='hive')
        target = list(clone.find_all(exp.Where))[0]
        target.set('this', merged.copy())
        out.append((f'where_drop_{idx}', clone.sql(dialect='hive')))
    return out


def _swap_join(sql: str):
    try:
        ast = sqlglot.parse_one(sql, read='hive')
    except Exception:  # noqa: BLE001
        return None
    hit = False
    for join in ast.find_all(exp.Join):
        side = join.args.get('side')
        kind = join.args.get('kind')
        if side == 'LEFT':
            join.set('side', None)
            if kind == 'OUTER':  # LEFT OUTER JOIN → 清 kind，否则剩 OUTER JOIN 不合法
                join.set('kind', None)
            hit = True
        elif side is None and kind == 'INNER':  # 显式 INNER JOIN → LEFT JOIN（不能剩 LEFT INNER）
            join.set('side', 'LEFT')
            join.set('kind', None)
            hit = True
        elif side is None and kind is None:  # 裸 JOIN → LEFT JOIN
            join.set('side', 'LEFT')
            hit = True
        # CROSS / RIGHT / FULL 等其余形态跳过：换边要么无意义要么翻语义
    return ast.sql(dialect='hive') if hit else None


def generate_probes(sql: str) -> list[tuple[str, str]]:
    """生成 (探针名, 探针 SQL) 列表；生成不了的跳过。不抛异常。"""
    out: list[tuple[str, str]] = []
    if _shift := _shift_dates(sql, 1):
        out.append(('date_plus1', _shift))
    if _shift := _shift_dates(sql, -1):
        out.append(('date_minus1', _shift))
    if _distinct := _drop_count_distinct(sql):
        out.append(('count_distinct_drop', _distinct))
    out.extend(_drop_where_conjuncts(sql))
    if _join := _swap_join(sql):
        out.append(('join_swap', _join))
    return out


def discrimination(con, golden_sql: str, broken_sql: str | None = None) -> dict:
    """跑探针，判定题目数据的区分度。"""
    gold = run_one(con, golden_sql)
    if gold['status'] != 'ran':
        return {'discriminating': False, 'category': 'golden_cannot_run',
                'probes_hit': [], 'probes_ran': 0, 'probes_cannot': [],
                'golden_reason': gold['reason']}

    probes = []
    if broken_sql:
        probes.append(('broken', broken_sql))
    probes.extend(generate_probes(golden_sql))

    hits, ran, cannot = [], 0, []
    for name, psql in probes:
        result = run_one(con, psql)
        if result['status'] != 'ran':
            cannot.append([name, result['reason']])
            continue
        ran += 1
        if compare(gold['rows'], gold['cols'], result['rows'], result['cols'])['status'] == 'mismatch':
            hits.append(name)

    if hits:
        category = 'discriminating'
    elif ran > 0:
        category = 'nondiscriminating'
    else:
        category = 'undetermined'
    return {'discriminating': bool(hits), 'category': category,
            'probes_hit': hits, 'probes_ran': ran, 'probes_cannot': cannot}
```

- [x] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_probes.py`
Expected: PASS（13 passed）

- [x] **Step 5: 提交**

```bash
git add exec_lab/probes.py tests/test_exec_equiv_probes.py
git commit -m "feat(exec_lab): 区分度探针与判定"
```

---

### Task 7: `report.py` + `cli.py` + `__main__.py` —— 端到端

**Files:**
- Create: `exec_lab/report.py`
- Create: `exec_lab/cli.py`
- Create: `exec_lab/__main__.py`
- Test: `tests/test_exec_equiv_cases.py`

- [x] **Step 1: 写失败测试**

`tests/test_exec_equiv_cases.py`：
```python
import json
from pathlib import Path

import pytest

from exec_lab import cli


CASES = Path('cases/s2gs_official.json')
RUN = Path('traces/official-2026-12-10-fair-names')


def test_check_without_runs_produces_golden_and_discrimination():
    result = cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-03',))
    case = result['cases'][0]
    assert case['case_id'] == 'S2-03'
    assert case['golden']['status'] == 'ran'
    assert case['discrimination']['discriminating'] is True


def test_check_marks_cannot_run_for_unmodeled_column():
    result = cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-03',),
                           _inject_final={'S2-03': 'SELECT no_col FROM dwd_device_history_track_di'})
    case = result['cases'][0]
    assert case['observations'][0]['exec_equiv']['status'] == 'cannot_run'


def test_report_mentions_three_tiers_and_counts():
    result = cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01', 'S2-03'))
    text = cli.render(result)
    assert 'match' in text and 'mismatch' in text and 'cannot_run' in text
    assert '有区分度' in text
    # 不能只靠 §1 的静态口径行：断言 §2 逐题行与 §3 的精确计数行
    rows = [line for line in text.splitlines() if line.startswith('| `S2-')]
    assert len(rows) == 2
    assert rows[0].startswith('| `S2-01` | ran | — | 有区分度 |')
    assert rows[1].startswith('| `S2-03` | ran | — | 有区分度 |')
    assert '## 3. 计数' in text
    s = result['summary']
    assert (f'- 三档：match {s["match"]} / mismatch {s["mismatch"]} / '
            f'cannot_run {s["cannot_run"]}（共 {s["observations"]} 观测）') in text


def test_guard_existing_artifacts_unchanged(tmp_path):
    before = Path('cases/s2gs_official.json').read_bytes()
    cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01',))
    cli.render(cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01',)))
    assert Path('cases/s2gs_official.json').read_bytes() == before


def _synthetic_result(verdicts, category='nondiscriminating', probes_cannot=()):
    return {
        'run_id': None, 'scope': ['X'], 'cases': [{
            'case_id': 'X', 'golden': {'status': 'ran'},
            'observations': [{'config': cfg, 'final_sql': '', 'exec_equiv': v}
                             for cfg, v in verdicts],
            'discrimination': {'category': category, 'probes_hit': [],
                               'probes_cannot': list(probes_cannot)},
        }],
        'summary': {'observations': len(verdicts),
                    'match': sum(v['status'] == 'match' for _, v in verdicts),
                    'mismatch': sum(v['status'] == 'mismatch' for _, v in verdicts),
                    'cannot_run': sum(v['status'] == 'cannot_run' for _, v in verdicts),
                    'discriminating': 0, 'nondiscriminating': 1, 'undetermined': 0},
    }


def test_report_counts_reflect_synthetic_result():
    result = _synthetic_result([
        ('A', {'status': 'match', 'reason': 'rows_equal'}),
        ('B', {'status': 'mismatch', 'reason': 'column_count:3!=4'}),
    ])
    text = cli.render(result)
    assert '| `X` | ran | A:match；B:mismatch | 怎么写都对 | — |' in text
    assert '- 三档：match 1 / mismatch 1 / cannot_run 0（共 2 观测）' in text
    assert '- 数据有区分度 0 题；怎么写都对 1 题；无法判定 0 题' in text


def test_example_rows_show_both_sides():
    sql = ("SELECT COUNT(DISTINCT country) AS other_name FROM dwd_device_history_track_di "
           "WHERE country IS NOT NULL AND dt BETWEEN '20260801' AND '20261030'")
    result = cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-03',),
                           _inject_final={'S2-03': sql})
    rows = result['example_rows']
    assert rows['cap'] == 10
    assert rows['gold'] == rows['model'] == ['(4,)']
    section = cli.render(result).split('## 4. ')[1].split('## 5. ')[0]
    assert 'country_cnt' in section and 'other_name' in section
    assert '`(4,)`' in section
    assert '行多重集' in section and '忽略行序' in section
    assert '截断说明' in section


def test_example_rows_truncation_note():
    sql = ("SELECT COUNT(DISTINCT country) AS other_name FROM dwd_device_history_track_di "
           "WHERE country IS NOT NULL AND dt BETWEEN '20260801' AND '20261030'")
    result = cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-03',),
                           _inject_final={'S2-03': sql})
    rows = result['example_rows']
    rows['gold'] = rows['model'] = [f'({i},)' for i in range(10)]
    rows['gold_total'] = rows['model_total'] = 15
    section = cli.render(result).split('## 4. ')[1].split('## 5. ')[0]
    assert '（已截断）' in section
    assert 'gold 10/15' in section and '模型 10/15' in section


def test_report_example_fallback_is_truthful_with_run():
    result = cli.run_check(cases_path=str(CASES), runs=[str(RUN)], scope=('S2-01',))
    text = cli.render(result)
    assert '（本轮没有命中样例；见 §2）' in text
    assert '未给 run，或本轮没有命中样例' not in text


def test_report_lists_cannot_run_reasons():
    result = cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01',),
                           _inject_final={'S2-01': 'SELECT no_col FROM dwd_device_history_track_di'})
    text = cli.render(result)
    assert '## 6. cannot_run 清单与原因' in text
    assert '- `S2-01` / `A`：' in text
    assert 'no_col' in text
    assert '\nLINE 1:' not in text


def test_report_escapes_cannot_run_reasons():
    result = _synthetic_result(
        [('A', {'status': 'cannot_run', 'reason': 'exec_error:X:line1\nLINE 2: a|b`c'})],
        probes_cannot=[('broken', 'bad\nwith|pipe')])
    text = cli.render(result)
    assert '## 6. cannot_run 清单与原因' in text
    assert "- `X` / `A`：exec_error:X:line1 LINE 2: a\\|b'c" in text
    assert '- `X` / 探针 `broken`：bad with\\|pipe' in text
    assert '\nLINE 2' not in text and '\nwith|pipe' not in text


def test_report_lists_no_cannot_run_when_clean():
    text = cli.render(_synthetic_result([('A', {'status': 'match', 'reason': 'rows_equal'})]))
    assert '（本轮无 cannot_run；gold、观测与探针全部跑通。）' in text


def test_report_no_run_fallback_names_only_gold_and_probes():
    text = cli.render(cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01',)))
    assert '（本轮无 cannot_run；未给 run，仅 gold 与探针已跑。）' in text
    assert '条目数不等于 §3 的观测计数' in text


def test_report_is_gbk_encodable():
    text = cli.render(cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01',)))
    text.encode('gbk')
    assert '«' not in text and '»' not in text


def test_check_rejects_multiple_runs():
    with pytest.raises(ValueError, match='只支持一个 --run；当前给了 2 个'):
        cli.run_check(cases_path=str(CASES), runs=[str(RUN), str(RUN)], scope=('S2-01',))


def test_check_rejects_unknown_scope():
    with pytest.raises(ValueError, match='未知题号：NO-SUCH-CASE'):
        cli.run_check(cases_path=str(CASES), runs=[], scope=('S2-01', 'NO-SUCH-CASE'))


def test_check_counts_missing_artifact_as_cannot_run(tmp_path):
    (tmp_path / 'manifest.json').write_text(json.dumps({'run_id': 'partial-run'}), encoding='utf-8')
    (tmp_path / 'A').mkdir()
    (tmp_path / 'A' / 'S2-01.json').write_text(
        json.dumps({'rounds': [{'sql': 'SELECT 1'}]}), encoding='utf-8')
    result = cli.run_check(cases_path=str(CASES), runs=[str(tmp_path)], scope=('S2-01',))
    verdicts = [o['exec_equiv'] for o in result['cases'][0]['observations']]
    assert len(verdicts) == 3
    assert [v['reason'] for v in verdicts[1:]] == ['artifact_missing:B', 'artifact_missing:C']
    assert result['summary']['observations'] == 3
    assert result['summary']['cannot_run'] == 2
    assert 'artifact_missing:B' in cli.render(result)


def test_check_degrades_on_bad_artifact(tmp_path):
    (tmp_path / 'manifest.json').write_text(json.dumps({'run_id': 'fake-run'}), encoding='utf-8')
    (tmp_path / 'A').mkdir()
    (tmp_path / 'A' / 'S2-01.json').write_text(json.dumps({'rounds': []}), encoding='utf-8')
    result = cli.run_check(cases_path=str(CASES), runs=[str(tmp_path)], scope=('S2-01',))
    verdict = result['cases'][0]['observations'][0]['exec_equiv']
    assert verdict['status'] == 'cannot_run'
    assert verdict['reason'].startswith('artifact_unreadable:IndexError')
    assert result['summary']['observations'] == 3
    assert result['summary']['cannot_run'] == 3  # A 不可读 + B/C 缺失，分母不缩水
    assert 'artifact_unreadable' in cli.render(result)
```

- [x] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_cases.py`
Expected: FAIL — `ModuleNotFoundError: No module named 'exec_lab.cli'`

- [x] **Step 3: 写 `exec_lab/report.py`**

```python
"""把 run_check 的结果渲染成按题组织的 markdown 说明。"""
from __future__ import annotations

_DISC = {'discriminating': '有区分度', 'nondiscriminating': '怎么写都对',
         'undetermined': '无法判定', 'golden_cannot_run': 'gold 跑不动'}


def _safe(value) -> str:
    """把可能含换行 / `|` / 反引号的原因压成一行 markdown 安全文本。"""
    return ' '.join(str(value).split()).replace('`', "'").replace('|', '\\|')


def _example_lines(result: dict) -> list[str]:
    if not result.get('example_md'):
        return ['（本轮没有命中样例；见 §2）' if result.get('run_id')
                else '（未给 run，仅 gold + 区分度；见 §2）']
    rows = result.get('example_rows') or {}
    cap = rows.get('cap', 10)
    gold, model = rows.get('gold') or [], rows.get('model') or []
    gold_total, model_total = rows.get('gold_total', len(gold)), rows.get('model_total', len(model))
    lines = [result['example_md'], '',
             f'两边结果（原始值 repr、按 repr 排序后展示，最多 {cap} 行；判定口径见下行）：',
             '口径：比的是行多重集，忽略行序与列名/别名；按位置对齐列、数值归一、NULL 用哨兵。']
    if gold == model and not rows.get('gold_error') and not rows.get('model_error'):
        lines.append(f'- 两边展示值一致（共 {gold_total} 行，展示 {len(gold)} 行）：')
        lines += [f'  - `{_safe(r)}`' for r in gold] or ['  - （无行）']
    else:
        for label, items, total, err in (('gold', gold, gold_total, rows.get('gold_error')),
                                         ('模型', model, model_total, rows.get('model_error'))):
            lines.append(f'- {label}（共 {total} 行，展示 {len(items)} 行）：')
            lines += [f'  - `{_safe(r)}`' for r in items] or ['  - （无行）']
            if err:
                lines.append(f'  - 结果读取失败：{_safe(err)}')
    truncated = gold_total > len(gold) or model_total > len(model)
    lines.append(f'- 截断说明：上限 {cap} 行/侧；gold {len(gold)}/{gold_total}、'
                 f'模型 {len(model)}/{model_total}'
                 + ('（已截断）' if truncated else '（未截断）'))
    return lines


def _cannot_run_lines(result: dict) -> list[str]:
    lines = []
    for case in result['cases']:
        cid = case['case_id']
        if case['golden']['status'] == 'cannot_run':
            lines.append(f'- `{cid}` / gold：{_safe(case["golden"].get("reason", ""))}')
        for obs in case['observations']:
            verdict = obs['exec_equiv']
            if verdict['status'] == 'cannot_run':
                lines.append(f'- `{cid}` / `{obs["config"]}`：{_safe(verdict.get("reason", ""))}')
        for name, reason in case['discrimination'].get('probes_cannot', []):
            lines.append(f'- `{cid}` / 探针 `{name}`：{_safe(reason)}')
    if lines:
        return lines
    if any(c['observations'] for c in result['cases']):
        return ['（本轮无 cannot_run；gold、观测与探针全部跑通。）']
    return ['（本轮无 cannot_run；未给 run，仅 gold 与探针已跑。）']


def build_report(result: dict) -> str:
    cases = result['cases']
    summary = result['summary']
    lines = [
        '# 执行等价判据说明（exec_equiv）',
        '',
        f'> 题数：{len(cases)}（首批范围：{", ".join(result["scope"])}）；'
        f'run：{result.get("run_id") or "（未给 run，仅 gold + 区分度）"}',
        '> 纯离线：跑 DuckDB 不调 LLM，不进 prompt / 磁带 key / trace；'
        '不改 gold / prompt / 检索，不覆盖 t3.judge() 与 key_elements。',
        '',
        '## 1. 口径',
        '',
        '| 项 | 裁定 |',
        '| --- | --- |',
        '| 三档 | `match` / `mismatch` / `cannot_run` |',
        '| 比什么 | 列数不等即 mismatch；否则行多重集 + 位置对齐列，忽略列名/别名、忽略行序、'
        '数值归一（round(float,9)）、NULL 用哨兵 |',
        '| 区分度 | 探针（broken_sql + AST 扰动）任一结果 ≠ gold → 有区分度；'
        '全相等 → 怎么写都对；全跑不动 → 无法判定 |',
        '',
        '## 2. 逐题结果',
        '',
        '| 题 | gold | 观测（config: exec_equiv） | 区分度 | 命中探针 |',
        '| --- | --- | --- | --- | --- |',
    ]
    for case in cases:
        obs = '；'.join(f'{o["config"]}:{o["exec_equiv"]["status"]}'
                        for o in case['observations']) or '—'
        disc = case['discrimination']
        lines.append(
            f'| `{case["case_id"]}` | {case["golden"]["status"]} | {obs} | '
            f'{_DISC.get(disc["category"], disc["category"])} | '
            f'{", ".join(disc["probes_hit"]) or "—"} |')
    lines += [
        '',
        '## 3. 计数',
        '',
        f'- 三档：match {summary["match"]} / mismatch {summary["mismatch"]} / '
        f'cannot_run {summary["cannot_run"]}（共 {summary["observations"]} 观测）',
        f'- 数据有区分度 {summary["discriminating"]} 题；'
        f'怎么写都对 {summary["nondiscriminating"]} 题；'
        f'无法判定 {summary["undetermined"]} 题',
        '',
        '## 4. 「写法不同、结果一致」的实例',
        '',
    ]
    lines += _example_lines(result)
    lines += [
        '',
        '## 5. 边界',
        '',
        '- 解决「写法不同但结果同」的假阴性；解决不了 gold 本身选错表/写错逻辑'
        '（gold 与模型都错时仍会 match）。',
        '- 样本是人造的，不等于生产库真实分布；据此的等价率只在「这套数据上」成立。',
        '- 不替代人工校验，只把「跑一下看看」自动化；人工盯 mismatch 与 cannot_run。',
        '',
        '## 6. cannot_run 清单与原因',
        '',
        '本节列出 gold、各配置观测与区分度探针的跑不动原因；条目数不等于 §3 的观测计数。',
        '',
    ]
    lines += _cannot_run_lines(result)
    lines += ['']
    return '\n'.join(lines)
```

- [x] **Step 4: 写 `exec_lab/cli.py`**

```python
"""命令行：build 建库自检；check 对若干题跑判据并出报告。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import config, judge, probes, store
from .report import build_report


EXAMPLE_CAP = 10


def _load_json(path):
    return json.loads(Path(path).read_bytes())


def _final_sql_from_run(run_dir: Path, config_name: str, case_id: str):
    path = run_dir / config_name / f'{case_id}.json'
    if not path.is_file():
        return None
    return _load_json(path)['rounds'][-1]['sql']


def _rows_for_example(con, sql: str, cap: int = EXAMPLE_CAP):
    """取一侧结果，按 repr 排序后截到 cap 行；markdown 不友好字符就地压平。"""
    out = judge.run_one(con, sql)
    if out['status'] != 'ran':
        return [], 0, out['reason']
    rows = sorted(str(tuple(r)) for r in out['rows'])
    safe = [' '.join(r.split()).replace('`', "'") for r in rows]
    return safe[:cap], len(safe), None


def run_check(cases_path, runs, scope=None, _inject_final=None, db_path=None) -> dict:
    cases = {c['id']: c for c in _load_json(cases_path)}
    scope = tuple(scope) if scope else config.SCOPE
    unknown = [cid for cid in scope if cid not in cases]
    if unknown:
        raise ValueError(f'--scope 含未知题号：{", ".join(unknown)}')
    run_list = [Path(r) for r in runs]
    if len(run_list) > 1:
        raise ValueError(f'只支持一个 --run；当前给了 {len(run_list)} 个')
    run_id = _load_json(run_list[0] / 'manifest.json')['run_id'] if run_list else None

    con = store.connect(db_path)
    store.build(con)

    out_cases, observations = [], []
    example = None
    for cid in scope:
        case = cases[cid]
        golden = judge.run_one(con, case['fixed_sql'])
        obs = []
        for cfg in config.CONFIGS:
            final_sql = None
            artifact_error = None
            if _inject_final is not None:
                final_sql = _inject_final.get(cid)
            elif run_list:
                try:
                    final_sql = _final_sql_from_run(run_list[0], cfg, cid)
                except Exception as exc:  # noqa: BLE001
                    artifact_error = exc
            if artifact_error is not None:
                verdict = {'status': 'cannot_run',
                           'reason': f'artifact_unreadable:{type(artifact_error).__name__}:'
                                     f'{str(artifact_error)[:120]}'}
                obs.append({'config': cfg, 'final_sql': None, 'exec_equiv': verdict})
                observations.append(verdict['status'])
                continue
            if final_sql is None:
                if _inject_final is not None or not run_list:
                    continue  # 测试注入/无 run：本就没有该配置的观测
                verdict = {'status': 'cannot_run', 'reason': f'artifact_missing:{cfg}'}
                obs.append({'config': cfg, 'final_sql': None, 'exec_equiv': verdict})
                observations.append(verdict['status'])
                continue
            verdict = judge.judge_case(con, case['fixed_sql'], final_sql)
            obs.append({'config': cfg, 'final_sql': final_sql, 'exec_equiv': verdict})
            observations.append(verdict['status'])
            if (verdict['status'] == 'match' and example is None
                    and final_sql.strip() != case['fixed_sql'].strip()):
                example = {'case_id': cid, 'final_sql': final_sql,
                           'golden_sql': case['fixed_sql'], 'verdict': verdict}
        disc = probes.discrimination(con, case['fixed_sql'], case.get('broken_sql'))
        out_cases.append({'case_id': cid, 'golden': golden, 'observations': obs,
                          'discrimination': disc})

    disc_cats = [c['discrimination']['category'] for c in out_cases]
    summary = {
        'observations': len(observations),
        'match': observations.count('match'),
        'mismatch': observations.count('mismatch'),
        'cannot_run': observations.count('cannot_run'),
        'discriminating': disc_cats.count('discriminating'),
        'nondiscriminating': disc_cats.count('nondiscriminating'),
        'undetermined': sum(c in ('undetermined', 'golden_cannot_run') for c in disc_cats),
    }
    result = {'run_id': run_id, 'scope': list(scope), 'cases': out_cases, 'summary': summary}
    if example:
        result['example_md'] = (
            f'题目 `{example["case_id"]}`：gold 与模型最终 SQL 写法不同，执行结果一致。\n\n'
            f'gold：\n```sql\n{example["golden_sql"].strip()}\n```\n'
            f'模型：\n```sql\n{example["final_sql"].strip()}\n```\n'
            f'裁决：`{example["verdict"]["status"]}`（{example["verdict"]["reason"]}）')
        gold_rows, gold_total, gold_error = _rows_for_example(con, example['golden_sql'])
        model_rows, model_total, model_error = _rows_for_example(con, example['final_sql'])
        result['example_rows'] = {'cap': EXAMPLE_CAP, 'gold': gold_rows, 'model': model_rows,
                                 'gold_total': gold_total, 'model_total': model_total,
                                 'gold_error': gold_error, 'model_error': model_error}
    return result


def render(result: dict) -> str:
    return build_report(result)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='执行等价判据（exec_lab）')
    sub = parser.add_subparsers(dest='cmd', required=True)

    sub.add_parser('build', help='建内存库并打印每表行数')

    check = sub.add_parser('check', help='对若干题跑判据并出报告')
    check.add_argument('--cases', default=str(config.DEFAULT_CASES))
    check.add_argument('--run', action='append', default=[], help='run 目录（只支持一个）')
    check.add_argument('--scope', nargs='*', default=None, help='题号，默认首批 5 题')
    check.add_argument('--db', default=None, help='可选：落一个临时 duckdb 文件')
    check.add_argument('--out', default=None)

    args = parser.parse_args(argv)
    if args.cmd == 'build':
        con = store.connect()
        for table, count in store.build(con).items():
            print(table, count)
        return 0

    result = run_check(args.cases, args.run, scope=args.scope, db_path=args.db)
    text = render(result)
    if args.out:
        Path(args.out).write_bytes(text.encode('utf-8'))
        print('WROTE', args.out)
    else:
        print(text)
    for key in ('observations', 'match', 'mismatch', 'cannot_run',
                'discriminating', 'nondiscriminating', 'undetermined'):
        print(key, result['summary'][key])
    return 0
```

`exec_lab/__main__.py`：
```python
from .cli import main

if __name__ == '__main__':
    raise SystemExit(main())
```

- [x] **Step 5: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_cases.py`
Expected: PASS（17 passed）

- [x] **Step 6: 手动跑通首批 5 题（内存库 + 一条真实 run 只读）**

Run:
```bash
.venv/Scripts/python.exe -m exec_lab check \
  --cases cases/s2gs_official.json \
  --run traces/official-2026-12-10-fair-names \
  --scope S2-01 S2-03 S2-10 S2-25 S2-28 \
  --out /e/tmp/exec_check.md
```
Expected: 打印 7 个计数；`/e/tmp/exec_check.md` 里 §2 逐题表齐全。若某题模型 SQL 用了未建模的列 → 该观测 `cannot_run`，如实记录。

- [x] **Step 7: 提交**

```bash
git add exec_lab/report.py exec_lab/cli.py exec_lab/__main__.py tests/test_exec_equiv_cases.py
git commit -m "feat(exec_lab): CLI 与按题报告，端到端跑通首批 5 题"
```

---

### Task 8: 文档 + 报告 + 全套回归

**Files:**
- Create: `exec_lab/README.md`
- Create: `docs/迭代3执行等价判据说明.md`

- [x] **Step 1: 写 `exec_lab/README.md`**

内容须含：定位与边界（独立新增、不覆盖现有判据、不注入 trace）；依赖与安装（`pip install -e .[exec]`）；数据设计依据（6 表各几行、五类特征埋在哪、为什么）；连接方式（`ATTACH ':memory:' AS aw_hive` + `USE` + `search_path`，一段/两段/三段名都解析；`dt` 为 VARCHAR 的理由）；`st_distance_sphere` 用例程替代的精度说明（球面近似、R=6371000）；复现命令（§Task7 Step6 那条）；局限（人造≠生产分布；只用于两条 SQL 同库对拍；判据解决假阴性、不解决 gold 本身错误）。写法比照 `sample_lab/README.md` 的表格 + 分节。

- [x] **Step 2: 生成报告**

Run:
```bash
.venv/Scripts/python.exe -m exec_lab check \
  --cases cases/s2gs_official.json \
  --run traces/official-2026-12-10-fair-rich \
  --scope S2-01 S2-03 S2-10 S2-25 S2-28 \
  --out docs/迭代3执行等价判据说明.md
```
Expected: 生成报告且可逐字节复现。人工核对：§3 为 match 6 / mismatch 3 / cannot_run 6（共 15 观测），有区分度 4 题、怎么写都对 1 题、无法判定 0 题；§4 命中 S2-03 的「写法不同、结果一致」实例（gold 与模型两侧结果均为 `(4,)`）；§6 列出 9 条 cannot_run 原因。曾用 fair-names 一轮 §4 为空（0 match、12 cannot_run，多为未建模表），据实换成 fair-rich，不伪造实例。

- [x] **Step 3: 全套回归**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: `tests/test_exec_equiv_*.py` 共 74 测试全绿；整套回归 `445 passed / 7 failed`（294.28s），7 个失败在 `test_fair_context.py`（2）、`test_holdout.py`（1）、`test_recall.py`（2）、`test_retrieval_index.py`（1）、`test_thinking_ab.py`（1），起因是同期 es2 提交与既有 repair_lab 脏工作树的基线树哈希 / 198-vs-200 题单 / 交付物复算不一致，与本判据无关。故 finishing-a-development-branch 的合并/PR 选项不开放。

- [x] **Step 4: 守护断言：现有产物逐字节未改**

Run:
```bash
git status --short cases/s2gs_official.json traces/ prompts/ retrieval/ semantic_schema/ sql_compiler/
```
Expected: 除了本轮新加的 `exec_lab/`、`docs/迭代3执行等价判据说明.md`、`tests/test_exec_equiv_*`、`pyproject.toml` 之外，**无改动**。`cases/s2gs_official.json` 必须不出现。

补充（实际采用的守护）：`cases/`、`traces/` 等在本分支多为未跟踪路径，`git status --short` 对它们不敏感，不足以证明逐字节未改。本轮改用全树哈希快照（排除 `.git/`、`.venv/`，逐文件记 sha256 / size / mtime_ns），开工前后比对：3193 个受保护文件（cases / traces / prompts / cassettes / retrieval / semantic_schema / sample_lab）0 新增 / 0 删除 / 0 改动（sha256、size、mtime_ns 全同）；最终整体复审另见全树 4010 个文件字节与 mtime 全同。`cases/s2gs_official.json` 的 sha256 始终 `55377149606a225591e4099f8462d512aa7cc4b96990502d5a766f4823b83925`。

- [x] **Step 5: 提交**

```bash
git add exec_lab/README.md "docs/迭代3执行等价判据说明.md"
git commit -m "docs(exec_lab): 数据设计说明与执行等价判据报告"
```

---

## Self-Review

**Spec coverage：**
- §3 组件 → Task 1–7 逐文件覆盖。
- §4 人造数据五类特征 → Task 2 数据 + 各表设计依据；`test_exec_equiv_store.py` 断言 NULL/空串/三表名解析。
- §5 翻译层（反引号/三段名/字面 `\n`/`st_distance_sphere`）→ Task 4 六个测试。
- §6 三档口径 → Task 5 `compare`/`judge_case` 八测试。
- §7 区分度 → Task 6 十三测试。
- §8 产物/报告/测试/依赖 → Task 7/8 + pyproject。
- §9 分步（先 5 题）→ `config.SCOPE` 固定 5 题；扩 31 题只改 `--scope`。
- §11 边界如实说 → 报告 §5 边界 + §6 `cannot_run` 清单与原因。

**Placeholder scan：** 无 TBD/TODO；每个代码步含完整代码。

**Type consistency：** `run_one` 返回 `{status,rows,cols,...}`；`compare(gold_rows, gold_cols, model_rows, model_cols)` 到处一致；`judge_case(con, golden_sql, final_sql)`；`probes.discrimination(con, golden_sql, broken_sql=None)` 返回 `{discriminating,category,probes_hit,probes_ran,probes_cannot}`；报告读 `case['discrimination']['category']` 与 `summary[...]` 键名与 `cli.run_check` 一致。

**已知取舍（写进报告）：** CSV 用 `\N` 表 NULL、空串表空串——否则 `country IS NOT NULL` 会翻。翻译层的字面 `\n→换行` 是全局替换，对含反斜杠字符串字面量的 SQL 可能过度替换；本语料无此情况，已在 `translate.py` 注明。

**修订（2026-12-14）：** Task 6 代码评审后修订两处缺陷并补分支测试（已同步上方 Task 6 代码块与测试块）：
1. `_swap_join`：sqlglot 把显式 `INNER JOIN` 存成 `kind='INNER', side=None`，原 `side is None → set('side','LEFT')` 会产出 `LEFT INNER JOIN`（ParserException，探针必死；S2-15/18/20/21/27/28 六个官方题含显式 INNER JOIN）。改为按 side/kind 分派：LEFT→清 side（连带清 OUTER）、INNER→side=LEFT 且清 kind、裸 JOIN→side=LEFT、CROSS/RIGHT/FULL 跳过。
2. `_shift_dates`：8 位数字串未必是合法日期（如 `20260230`），`strptime` 抛 ValueError 打破 `generate_probes` 不抛异常契约，能炸掉 Task 7 整个报告循环。改为逐字面量 try/except 跳过，合法日期照常平移。
3. 分支测试从 6 补到 13（显式 INNER 形态、四种常见 JOIN 产出可解析、CROSS 跳过、非法日期字面量不抛、nondiscriminating / golden_cannot_run / broken_sql+probes_cannot 三档分支）。

**修订（2026-12-14，Task 7 代码评审后）：** 逐字实现的代码不变口径，但补 spec §8 要求的如实报能力与本机 Windows 缺陷（上方 Task 7 代码块已同步）：
1. §4 实例补「两边结果」：`run_check` 为命中样例额外取两侧 `run_one` 结果，按 repr 排序、截断 10 行，`report._example_lines` 渲染并声明行多重集口径；有 run 却没命中样例时不再说「未给 run」。
2. 新增 §6 `cannot_run` 清单与原因：逐题列 gold / 各配置观测 / 探针跑不动的原因，`_safe` 压平换行与 `|`、反引号，避免破格。
3. `«»` 改「」：U+00AB/U+00BB 在 GBK 控制台下会让默认 stdout 打印抛 `UnicodeEncodeError`；加 gbk 可编码回归测试。
4. `--run` 不再宣称可重复：多个 run 直接报错；`--scope` 未知题号 fail-fast，不再静默跳过却在表头冒充范围。
5. 逐题 trace 工件不可读时降级为 `cannot_run` + `artifact_unreadable:...` 观测并计入 §6，不再让单个坏工件中止整轮报告。
6. `test_report_mentions_three_tiers_and_counts` 不再靠 §1 静态行假阳性通过，改断言 §2 逐题行与 §3 精确计数行；删掉未用的 `_TIER`/`_pct`；测试从 4 补到 15。

**修订（2026-12-14，Task 8 收口前小修）：** 按 Task 7 复评的 Minor 建议补三处措辞（上方 Task 7 代码块已同步，测试从 15 到 16）：§4 标注展示的是原始值 repr、判定按行多重集归一口径，标题改「两边展示值一致」；§6 标题下注明条目数不等于 §3 观测计数；无 run 时「本轮无 cannot_run」不再声称观测全部跑通。均为措辞与可读性，未改三档口径、计数与隔离约束。

**修订（2026-12-14，最终整体复审收口）：** 22 个代码块与最终落盘文件逐字节对齐；上方勾选全部完成，并补三处边界修复（代码/测试块已同步）：
1. `--db` 指向已存在的库文件一律 `ValueError` 拒绝，`ATTACH` 路径里的单引号按 SQL 规则转义——`build()` 会先 `DELETE` 再灌数，挂在别人的文件上等于改写它。
2. 给了 `--run` 但某配置的逐题工件缺失时，记 `cannot_run` + `artifact_missing:<cfg>` 并计入观测，分母不悄悄缩水；测试从 16 补到 17。
3. `_canon_cell` 对 NaN / inf / 超大 `Decimal` 单独归一：`round()` 会抛或转 `inf` 抹平真实差异，NaN 自不相等会把两边同样的结果判成 `mismatch`。
4. 计划文本同步：Task 1 Step 5 的 pytest 命令换成现存测试名；Task 3/5/7 的 PASS 计数改为 9/12/17；Task 8 Step 2 改为实际生成报告的 fair-rich 并写明实测计数；Step 3 如实写整套回归 7 个与本判据无关的失败；Step 4 补哈希快照证据。
5. spec §6 的「浮点按相对容差 `1e-9`」改为实现的绝对 `round(float(v), 9)` 及非有限值处理；§7 / D7 的「任一条 `cannot_run` → 无法判定」改为实现与报告用的四类语义（有区分度 / 怎么写都对 / 无法判定 / gold 跑不动）。口径本身与隔离约束未变。

# exec_lab — 执行等价判据与自造迷你库

把 gold SQL 与模型最终 SQL 都在同一个**内存 DuckDB** 上真跑一遍，按钉死口径比较结果，
产出 `match` / `mismatch` / `cannot_run` 三档。本包是**独立新增的离线判据**：
不调 LLM、不进 prompt / 磁带 key / trace，不改 gold / prompt / 检索，
不覆盖 `t3.judge()`、`grading.grade_case()` 与 `key_elements`，也不碰 `sample_lab/` 的真实抽样链路。

## 依赖

```bash
.venv/Scripts/python.exe -m pip install -e '.[exec]'   # duckdb==2.0.1
```

（`sqlglot==29.0.1` 仓库已有。不选 `[exec]` 的人不受影响。）

## 用法

```bash
# 建内存库并打印每表行数
.venv/Scripts/python.exe -m exec_lab build

# 首批 5 题跑三档 + 区分度，生成说明报告（--out 省略时打到 stdout）
.venv/Scripts/python.exe -m exec_lab check \
  --cases cases/s2gs_official.json \
  --run traces/official-2026-12-10-fair-rich \
  --scope S2-01 S2-03 S2-10 S2-25 S2-28 \
  --out docs/迭代3执行等价判据说明.md
```

`--run` 只支持一个目录（给了多个会明确报错）；`--scope` 里的题号必须在 cases 里；
`--db <path>` 可选，落一个临时 duckdb 文件供人工排查，默认 `:memory:` 用完即弃，
仓库里不提交任何 `.duckdb`。run 目录只读 `manifest.json` 与 `<cfg>/<题号>.json` 的 `rounds[-1]['sql']`。

## 连接方式与名字解析

`store.connect()`：`duckdb.connect(':memory:')` → `ATTACH ':memory:' AS aw_hive` → `USE aw_hive`；
`store.build()` 执行 `data/schema.sql` 建 `final_szlm` 后再 `SET search_path='final_szlm'`
（DuckDB 2.0.1 在 `SET` 当场就校验 schema 存在，所以不能提前到 `connect()`）。

| 写法 | 例子 | 靠什么解析 |
| --- | --- | --- |
| 一段名 | `FROM dwd_device_history_track_di` | `search_path='final_szlm'` |
| 两段名 | `FROM final_szlm.dwd_device_history_track_di` | `CREATE SCHEMA final_szlm` |
| 三段名 | `FROM aw_hive.final_szlm.dwd_device_history_track_di` | catalog 名 `ATTACH ... AS aw_hive` |

`dt` 用 **VARCHAR 而非 DATE**：清单 SQL 用的是 `'20260801'` 这类字符串比较，
保留 Hive 的字符串语义才能让「日期格式带横杠」或「端点错一位」立刻漏纳/误纳、结果跟着变；
换成 DATE 会把这类错误自动抹平。

CSV 用 `\N` 表 NULL（`read_csv(nullstr='\N')`），空字段表空串。两者必须分开：
`country IS NOT NULL` 不该把空串算成 NULL。`_check_header()` 逐表核对 CSV 表头与 DDL 列序，
因为 `INSERT ... SELECT *` 按位置绑定，表头错了只会静默错列。`build()` 先 `DELETE` 再灌数，可重复执行。

## 数据与区分度设计

`data/schema.sql` + `data/final_szlm/*.csv`，6 张表共 42 行；列定义取自 `semantic_schema/models/`，
表名列名与真实库一致，保证 gold SQL 原样可跑。数据**人造**，目标是「能分辨」，不是「像生产」：

| 表 | 行数 | 埋了什么 / 为什么 |
| --- | --- | --- |
| `dwd_device_history_track_di` | 15 | 重复 `did`（d1/d2/d3 各 2 行）、`country` 有重复与 `\N`；`country='中国'` 里既有西藏也有北京市/天津市（漏写 `province` 条件必翻）；`dt` 覆盖端点 `20260801`/`20261001`/`20261023`/`20261029`/`20261030`/`20261031` 与窗口外 `20260731`/`20260915`；d5 的 `lat`/`lon` 为 NULL；其余有 `province`/`city` 空串 |
| `dwd_szlm_did_ip_di` | 7 | `scene` 社区/写字楼/商场有重复，让 `GROUP BY scene` 出多行；`dt` 恰好落在 `20260731`、`20260801`、`20260806` 与紧邻窗口外的 `20260730`、`20260807`；`active_cnt` 跨度 1–100，漏 `dt` 条件会改 `SUM` |
| `dim_cell_info` | 10 | `network_type` 铺满 `2G/3G/4G/5G`；`lat`/`lon` 有 `\N`、`0.0` 与真实坐标，使 S2-25 的 `has_coord_pct` 落在非平凡比例（既非 0% 也非 100%），且漏 `GROUP BY` 或只取一类都会改分组 |
| `dim_did_info_kudu` | 3 | 只有 d3/d7/d1，**故意缺 d2**（轨迹表里有 d2）→ `LEFT JOIN` 与 `INNER JOIN` 出不同分组；`device_vendor` 取真实值（小米/华为/苹果） |
| `dim_app_id_info` | 2 | 只有 `id=1(中国)`、`id=2(美国)`，供 S2-28 的 `country` 关联与不成对外键 |
| `dwd_device_app_all` | 5 | `did` 含 d12、d99，`id` 含 3：指向 `dim_did_info_kudu` / `dim_app_id_info` 里不存在的行，让 JOIN 不成对暴露写法差异 |

五类特征对应到探针（`probes.py`）：重复值 → `COUNT(DISTINCT)` 与 `GROUP BY`；边界日期 → `date_plus1` / `date_minus1`；
条件反例 → `where_drop_N`；空值/非空 → 同上加 `IS NOT NULL` 类条件；JOIN 不成对 → `join_swap`。
`discrimination()` 把 case 自带的 `broken_sql` 与这些 AST 扰动一起跑：任一结果 ≠ gold 记「有区分度」，
全相等记「怎么写都对」，一个探针都跑不动记「无法判定」，`gold` 跑不动单列一类。

## 方言适配

| 差异 | 处理 | 位置 |
| --- | --- | --- |
| 反引号 `` `type` `` | `sqlglot` `read='hive' → write='duckdb'` 自动转双引号 | `translate.py` |
| 三段名 `aw_hive.<schema>.<table>` | DuckDB catalog 原生支持，靠建库侧命名/挂载对齐 | `store.connect()` |
| 字面 `\n`（反斜杠 + n，不是换行） | 清成真实换行；**全局替换**，含反斜杠字符串字面量的 SQL 可能过度替换（本语料无此情况） | `translate.py` 已注明 |
| `ST_DISTANCE_SPHERE(lon, lat, x, y)` | DuckDB 无此函数，注册 UDF：haversine 球面近似，地球半径 `R=6371000 m`，返回米；任一入参 NULL 返回 NULL | `store._st_distance_sphere` |

精度说明：UDF 与 Hive 内置同为**球面近似**（非椭球/WGS84 大地线），差异在亚米级；
它是让 S2-28 这类题能在 DuckDB 上跑起来的替代实现，不是精测基线。
`translate()` 只放行单条只读查询根（`exp.Query` 全族），空语句/多语句/DML 一律拒；
翻译或执行失败一律 `cannot_run` 并附 `reason`，不伪造结果。

## 复现步骤

```bash
.venv/Scripts/python.exe -m pytest -q tests/test_exec_equiv_*.py
.venv/Scripts/python.exe -m exec_lab check \
  --cases cases/s2gs_official.json \
  --run traces/official-2026-12-10-fair-rich \
  --scope S2-01 S2-03 S2-10 S2-25 S2-28 \
  --out docs/迭代3执行等价判据说明.md
```

报告 §1 口径、§2 逐题结果、§3 计数、§4「写法不同、结果一致」实例（两条 SQL 原文 + 两边结果）、
§5 边界、§6 `cannot_run` 清单与原因。`--run` 未给时只跑 gold 与区分度，§4 会如实说明没命中样例。

## 局限

- 人造样本 ≠ 生产库真实分布；据此的等价率只在这套 42 行数据上成立，不是「在真库上等价」。
- 只用于**两条 SQL 在同一库对拍**：解决「写法不同但结果同」的假阴性；
  解决不了 gold 本身选错表 / 写错逻辑（gold 与模型都错时仍会 `match`）。
- `cannot_run` 只说明这条 SQL 在这套迷你库/翻译层上跑不动，**不等于模型答错**；
  6 张表只覆盖首批 5 题用到的数据，扩到 31 题要按题补数据（判据代码不动）。
- 比较口径忽略列名/别名与行序、按位置对齐列、数值归一、NULL 用哨兵；列名语义差异不在判据射程内。
- 不替代人工校验，只把「跑一下看看」自动化；人工盯 `mismatch` 与 `cannot_run`。

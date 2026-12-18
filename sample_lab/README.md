# sample_lab — 本地小样本库

把语义层覆盖的表（`semantic_schema/models` + 清单里额外两张）各抽一小撮**真实样本**，
从 StarRocks 只读抽出来，落到一个以 `aw_hive` 命名的 **DuckDB** 文件里。此后 gold SQL
和编译器产物里的 `aw_hive.<schema>.<table>` 三段名都能**原样在这个库里跑**，不再连原库。

## 依赖

```bash
.venv/Scripts/python.exe -m pip install duckdb     # 唯一新增依赖
```
（`pymysql` / `PyYAML` 仓库已有。）

## 用法

```bash
# 1) 只看目标表分类，不拉数（快，169 张表 DESC）
python -m sample_lab plan

# 2) 抽样并落 CSV
python -m sample_lab extract

# 3) 给 0 行表补测试数据（结构照抄源端，见下）
python -m sample_lab fill

# 4) 给"空结果题"涉及的表追加测试数据（did 取自现有样本集，可重复执行）
python -m sample_lab topup

# 5) 从 CSV 建 DuckDB
python -m sample_lab load

# 或一步到位（extract + fill + load）
python -m sample_lab all

# 6) 在本地样本库上跑一条 SQL
python -m sample_lab run "SELECT COUNT(DISTINCT did) FROM aw_hive.final_szlm.dwd_device_history_track_di WHERE country='中国'"
python -m sample_lab run --file some_query.sql
```

## 抽样口径（"仅跑通"最小档）

| 参数 | 值 | 位置 |
| --- | --- | --- |
| dt 窗口 | `20261023`–`20261029` | `config.WINDOW` |
| 全局设备集 | 500 个 did | `config.N_DID` |
| did 键表行数上限 | 20000 | `config.PER_TABLE_LIMIT` |
| 无法 FK 补全的表 | 随机 2000 行 | `config.DIM_RANDOM_LIMIT` |
| 0 行表测试数据 | 每表 2000 行 | `config.SYNTH_ROWS` |

**为什么窗口选 10/23–10/29**：清单 200 题的 `dt BETWEEN` 区间里，38 题用 `20261023-20261029`、
29 题用 `20260901-20261030`、26 题用 `20261001-20261030`……把 7 天样本放进这个最密集的区间，
100+ 道题在样本上都能查到非空结果；否则题目窗口与样本窗口不相交、一律返回 0，对拍没意义。

策略：先从轨迹表取 500 个 did 作全局设备集 → 所有带 `did`/`deviceifa` 的表按它过滤 →
顺带采集外键取值 → 其余表优先按外键 `IN(...)` 补全（保证 JOIN 命中），补不上就随机取几行。

## 测试数据（`sample_lab fill` + `sample_lab topup`）

源端读不出/0 行的表（Kudu 读不了、`MaxMessageSize` 超限、查询超时等，约 30 张），
以及"能跑通但查出来是空"的题所涉及的表，都会补一批**测试数据**：

- **`fill`**：只给 0 行表生成，**结构照抄源端**（列名/类型直接取 manifest 里的
  `duck_columns`，即原表 DESC 结果，**不增不删列**）。覆盖表标 `synthetic: true`、`mode: synth`。
- **`topup`**：给"空结果题"涉及的表**追加**，did 取自现有样本集。**可重复执行**——先丢掉上次
  追加的那 `synthetic_rows` 行再写，不会越跑越长。覆盖表标 `mode: topup`。

值按「列名语义 → 类型」生成，并把题目用到的**过滤域铺开**（池子全部从清单 md 里反推）：

- `dt` 覆盖清单里出现过的**全部 104 天**（含 `20260501`、`20251023` 等非样本窗口），不是只铺样本 7 天；
  `mt` 覆盖清单里出现过的月份；`ts` 是 ISO 时间戳。
- `lat`/`lon` 按「日期块」索引取清单距离题（`ST_DISTANCE_SPHERE(lon,lat,X,Y)`）的**圆心**，
  抖动 ±0.0008°（≈90m）内，使 `<= 500/1000 米` 的距离题能命中；同块 lat/lon 同点。
- `country`/`province`/`city`/`type`/`mnc`/`mcc` 覆盖中国+西藏+印度等、gps/wifi/cell、`460/00/01/11`。
- `industry`/`scene`/`category` 等分类列取清单里的**中文短语**（含 `政府`/`军事`/`社交`）；
  包名类列（`pkg`/`p_apk`）取清单 `REGEXP 'a|b|c'` 的**候选词** + APP 包名。
- 分类列用「日期块」索引（`i // len(dates)`）递进：保证「同一天配不同国家/类型/点位」的组合都出现，
  且 `dt` 与在**同一题里同时过滤**的列（如 `type`）周期互不整除，避免「某天永远配不到 gps」。
- **join 主键回填**（`config.SYNTH_KEY_HARVEST`）：合成维表的主键要用真实取值，否则 join 恒空。
  例：`dwd_aoi_info.id`（源端 INT）回填真实 `dwd_device_history_track_di.aoi_id`，并**顺带把类型
  改成 VARCHAR** ——真实 aoi_id 是字符串且含脏值（如 `860822,425294`），DuckDB 拿 INT 侧去 cast
  会直接报错（Hive 是静默转 NULL）。

> 这些行**数值无业务含义**，只为让相关查询有非空结果、能对拍。真实表下 `synthetic` 缺省为 false。

## 方言兼容（Hive/StarRocks → DuckDB）

清单里的 SQL 是 Hive/StarRocks 方言，DuckDB 直接跑会缺函数/更严格。`load.run_sql()` 统一处理：

1. **`norm_hive()`** 预处理：清掉清单 md 里字面 `\n` 笔误；把 `TIMESTAMPDIFF(SECOND, …)`
   的关键字单位换成字符串字面量（DuckDB 里单位是参数不是关键字）。
2. **`lenient()`** 补 Hive 的隐式转换：`SUBSTR(<时间戳>, …)` 补 `CAST(... AS VARCHAR)`、
   字符串列与数字字面量比较（`text_col >= 100`）补 `TRY_CAST(... AS DOUBLE)`。
   对已经是字符串/数字的列是恒等变换，不改变能跑通查询的结果。
3. **`sqlglot` 转译**：`read='hive', write='duckdb'`，能自动转换 `REGEXP`→`REGEXP_MATCHES`、
   `percentile_approx`→`approx_quantile`、`STR_TO_DATE`→`strptime`、`TRUNCATE`→`trunc`、
   `DATEDIFF`→`date_diff` 等。转译版跑不通时**自动退回原始 SQL**。
4. **宏兜底**（`_install_hive_shims`）：转译覆盖不到的用 DuckDB 宏补齐 ——
   `timestampdiff`、`unix_timestamp`、`inet_aton`、`st_distance_sphere`（哈弗辛公式，米）。

> gold SQL 与编译器产物都过同一层，所以这层宽松对拍不会引入偏差。

## 自检：清单 200 题

```bash
python -m sample_lab check        # 把 200 道题的 gold SQL 全跑一遍，统计成败
```

当前结果（清单 198 题）：**成功(有结果) 197 | 成功(空) 0 | 失败 0 | 已知差异 1**。

**唯一 1 条不计入失败的题**：Q185 里 `SELECT did, ts, SUM(...)` 没有 `GROUP BY`，
Hive 非严格模式放行、DuckDB 报错（原意应是 `SUM(...) OVER (ORDER BY ts)` 的累计编号）。
清单没错，是引擎严格性差异，记在 `config.CHECK_KNOWN_FAIL`。

**没有空结果题了**：能跑通但查出来是空的题，靠 `topup` 补测试数据消灭了（详见上一节）。
补的是**合成行**，只为让这些题有结果、能对拍，**不代表真实分布**。

## 产物

| 路径 | 说明 |
| --- | --- |
| `data/local_sample/aw_hive.duckdb` | **主产物**，文件名即 catalog 名 |
| `data/local_sample/csv/<schema>/<table>.csv` | 中间件，utf-8，可重建 |
| `data/local_sample/manifest.json` | 每表行数、参数、did 集、SQL —— 可复现 |

## 关键设计点

- **`aw_hive` catalog 回退**：部分表是 Kudu 格式，`aw_hive` catalog 读不了（`KuduInputFormat`），
  自动回退到 `internal` catalog 的同步副本。
- **类型映射**：`typemap.py` 保守映射，拿不准一律 `VARCHAR`。**`dt` 保持字符串**，
  才能和 Hive 的 `dt BETWEEN '20260801' AND ...` 字符串比较语义一致。
- **三段名可跑**：DuckDB 文件命名为 `aw_hive.duckdb`，`run` 里 `ATTACH ... AS aw_hive`，
  使 `aw_hive.final_szlm.t` 与 `final_szlm.t` 都能解析。

## 局限

- 样本不代表全量分布：只用于**两条 SQL 在同一份数据上对拍**，不对拍生产绝对值。
- 源端缺失（如 `dwd_school_app_install_list`）与读不了的表会记进 manifest 并跳过，不中断。
- 33 张表含**合成测试数据**（`mode: synth` 29 张整表、`mode: topup` 4 张真实表追加合成行），
  只为让相关查询有非空结果，**其数值无业务含义**；对拍时若涉及这些表要留意。真实表下 `synthetic` 缺省为 false。

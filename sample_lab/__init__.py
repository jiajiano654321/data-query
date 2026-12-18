"""sample_lab —— 从 StarRocks 只读抽小样本，落到本地 DuckDB，供离线跑 SQL。

目标：把语义层 `semantic_schema/models` 覆盖的表（+清单里额外的两张）各抽一小撮
真实样本，装进一个以 `aw_hive` 命名的 DuckDB 文件。这样 gold SQL 与编译器产物里的
`aw_hive.<schema>.<table>` 三段名都能原样执行，不再连原库。

模块边界：
  config      —— 抽样参数、路径、源库连接配置的读取
  typemap     —— StarRocks 类型 -> DuckDB 类型 映射
  source      —— StarRocks 只读连接（pymysql）、DESC、流式查询
  inventory   —— 解析语义层 + 清单 -> 目标表清单
  extract     —— 按抽样计划拉数 -> 每表一个 CSV（utf-8）
  load        —— 建 DuckDB：建 schema/表 + 从 CSV 灌数
  cli         —— plan / extract / load / all / run 子命令
"""

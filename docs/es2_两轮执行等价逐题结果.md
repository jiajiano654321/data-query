# ES2 两轮生成执行等价逐题结果

> 现役臂：`official-2026-12-14-es2-20261214-list-top20-r03-nothink-select-r1`；两轮臂：`official-2026-12-15-es2-20261214-list-top20-r03-nothink-select-r1-two-round`；题数 198；实际档集合 `C`（1 档，两臂 `manifest.configs` 交集）× 两臂 = 396 观测。
> 纯离线跑本地 DuckDB，不调 LLM；判据结果进本新报告作为并列列，不写回 `trace["grade"]`、不进 prompt / 磁带 key，不替代既有判据。

## 1. 口径

复用 `exec_lab.judge.judge_case()`：列数不等即 `mismatch`；否则按位置对齐列、忽略列名/别名与行序、数值归一、NULL 用哨兵，行多重集相等才 `match`；翻译或执行失败为 `cannot_run`。方言适配只做语法（`exec_lab.translate` 与 `sample_lab` 既有转译 / Hive 宏），不新增等价归一判据。
档集合由两臂 `manifest.configs` 交集决定（`C`，1 档）；不存在的档目录不参与读数，不当成空结果计入。

## 2. 逐题结果

| 题 | 现役 C | 本轮 C | 现役计数 | 本轮计数 | cannot_run 原因摘要 |
|---|---|---|---|---|---|
| E2-01 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-02 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-03 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-04 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-05 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-06 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-07 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-08 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-09 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-10 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-11 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-12 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-13 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-14 | C:match | C:mismatch | 1/0/0 | 0/1/0 | — |
| E2-15 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-16 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-17 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-18 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-19 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-20 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-21 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-22 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-23 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-24 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-25 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-26 | C:match | C:mismatch | 1/0/0 | 0/1/0 | — |
| E2-27 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-28 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-29 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-30 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-31 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-32 | C:cannot_run | C:mismatch | 0/0/1 | 0/1/0 | 现役/C:final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee |
| E2-33 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-34 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-35 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-36 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-37 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-38 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-39 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee; 本轮/C:final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee |
| E2-40 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-41 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-42 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee; 本轮/C:final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee |
| E2-43 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-44 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-45 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-46 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-47 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-48 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-49 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-50 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20260902", expected format is (YYYY-MM-DD) when casting from source column; 本轮/C:golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20260910", expected format is (YYYY-MM-DD) when casting from source column |
| E2-51 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20261022", expected format is (YYYY-MM-DD) when casting from source column; 本轮/C:golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20261022", expected format is (YYYY-MM-DD) when casting from source column |
| E2-52 | C:cannot_run | C:match | 0/0/1 | 1/0/0 | 现役/C:final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'avg(VARCHAR)'. You might need to add explicit type |
| E2-53 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee; 本轮/C:final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee |
| E2-54 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:golden:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'substring(TIMESTAMP, INTEGER_LITERAL, INTEGER_LITER; 本轮/C:golden:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'substring(TIMESTAMP, INTEGER_LITERAL, INTEGER_LITER |
| E2-55 | C:mismatch | C:cannot_run | 0/1/0 | 0/0/1 | 本轮/C:final:exec_error:BinderException:Binder Error: column "country" must appear in the GROUP BY clause or must be part of an aggregate function. Either add i |
| E2-56 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-57 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-58 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-59 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-60 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-61 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-62 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-63 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-64 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-65 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-66 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:final:exec_error:BinderException:Binder Error: Table "a" does not have a column named "update_dt" Candidate bindings: : "dt" LINE 1: ... AS d ON a.did; 本轮/C:final:exec_error:BinderException:Binder Error: Table "a" does not have a column named "update_dt" Candidate bindings: : "dt" LINE 1: ... AS d ON a.did |
| E2-67 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-68 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-69 | C:mismatch | C:cannot_run | 0/1/0 | 0/0/1 | 本轮/C:final:parse_error:ParseError |
| E2-70 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-71 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-72 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-73 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-74 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-75 | C:mismatch | C:cannot_run | 0/1/0 | 0/0/1 | 本轮/C:final:exec_error:BinderException:Binder Error: aggregate function calls cannot be nested LINE 1: ...ELECT ROUND(COUNT(DISTINCT CASE WHEN DATE_DIFF('DAY' |
| E2-76 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-77 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-78 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-79 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:final:parse_error:ParseError; 本轮/C:final:parse_error:ParseError |
| E2-80 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-81 | C:match | C:mismatch | 1/0/0 | 0/1/0 | — |
| E2-82 | C:match | C:mismatch | 1/0/0 | 0/1/0 | — |
| E2-83 | C:match | C:mismatch | 1/0/0 | 0/1/0 | — |
| E2-84 | C:match | C:mismatch | 1/0/0 | 0/1/0 | — |
| E2-85 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-86 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-87 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-88 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-89 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee; 本轮/C:final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee |
| E2-90 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-91 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-92 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-93 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-94 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-95 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-96 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-97 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-98 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-99 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:final:exec_error:BinderException:Binder Error: UNNEST requires a single list or array as input LINE 1: SELECT day, (SELECT COUNT(*) FROM UNNEST(install_; 本轮/C:final:exec_error:BinderException:Binder Error: No function matches the given name and argument types '-(VARCHAR, VARCHAR)'. You might need to add explici |
| E2-100 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-101 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-102 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-103 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-104 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-105 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-106 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-107 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-108 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-109 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-110 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-111 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-112 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-113 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-114 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-115 | C:match | C:mismatch | 1/0/0 | 0/1/0 | — |
| E2-116 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-117 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-118 | C:match | C:mismatch | 1/0/0 | 0/1/0 | — |
| E2-119 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-120 | C:mismatch | C:cannot_run | 0/1/0 | 0/0/1 | 本轮/C:final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'hour(VARCHAR)'. You might need to add explicit type |
| E2-121 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-122 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:golden:exec_error:BinderException:Binder Error: Cannot compare values of type VARCHAR and type INTEGER_LITERAL - an explicit cast is required LINE 1: SEL; 本轮/C:golden:exec_error:BinderException:Binder Error: Cannot compare values of type VARCHAR and type INTEGER_LITERAL - an explicit cast is required LINE 1: SEL |
| E2-123 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-124 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-125 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-126 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-127 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-128 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-129 | C:cannot_run | C:match | 0/0/1 | 1/0/0 | 现役/C:final:exec_error:BinderException:Binder Error: Referenced column "ip" not found in FROM clause! Candidate bindings: "minip", "risk_tag", "risk_score" LI |
| E2-130 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-131 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-132 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-133 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-134 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-135 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-136 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-137 | C:cannot_run | C:mismatch | 0/0/1 | 0/1/0 | 现役/C:final:exec_error:BinderException:Binder Error: Referenced column "hour" not found in FROM clause! Candidate bindings: "country", "accuracy", "ip_accuracy |
| E2-138 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-139 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-140 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-141 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-142 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-143 | C:match | C:mismatch | 1/0/0 | 0/1/0 | — |
| E2-144 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-145 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-146 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-147 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-148 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-149 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-150 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-151 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-152 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-153 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:golden:exec_error:BinderException:Binder Error: Referenced column "crawl_time" not found in FROM clause! Candidate bindings: "lat", "aoi_id", "city", "pro; 本轮/C:golden:exec_error:BinderException:Binder Error: Referenced column "crawl_time" not found in FROM clause! Candidate bindings: "lat", "aoi_id", "city", "pro |
| E2-154 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:golden:exec_error:BinderException:Binder Error: Referenced column "crawl_time" not found in FROM clause! Candidate bindings: "lat", "aoi_id", "city", "pro; 本轮/C:golden:exec_error:BinderException:Binder Error: Referenced column "crawl_time" not found in FROM clause! Candidate bindings: "lat", "aoi_id", "city", "pro |
| E2-155 | C:cannot_run | C:match | 0/0/1 | 1/0/0 | 现役/C:final:exec_error:ConversionException:Conversion Error: Could not convert string 'wifi' to INT32 LINE 1: ....99) AS p99 FROM dwd_high_school_device_clusters |
| E2-156 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-157 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-158 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-159 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-160 | C:match | C:mismatch | 1/0/0 | 0/1/0 | — |
| E2-161 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-162 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-163 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-164 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-165 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-166 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-167 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-168 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-169 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-170 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:final:exec_error:BinderException:Binder Error: column "android_daa_cnt" must appear in the GROUP BY clause or must be part of an aggregate function. Eith; 本轮/C:final:exec_error:BinderException:Binder Error: column "android_did_cnt" must appear in the GROUP BY clause or must be part of an aggregate function. Eith |
| E2-171 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-172 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-173 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-174 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-175 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-176 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-177 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-178 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-179 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-180 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-181 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-182 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-183 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:golden:exec_error:BinderException:Binder Error: column "did" must appear in the GROUP BY clause or must be part of an aggregate function. Either add it to; 本轮/C:golden:exec_error:BinderException:Binder Error: column "did" must appear in the GROUP BY clause or must be part of an aggregate function. Either add it to |
| E2-184 | C:match | C:match | 1/0/0 | 1/0/0 | — |
| E2-185 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-186 | C:match | C:mismatch | 1/0/0 | 0/1/0 | — |
| E2-187 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-188 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-189 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-190 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-191 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-192 | C:mismatch | C:cannot_run | 0/1/0 | 0/0/1 | 本轮/C:final:exec_error:BinderException:Binder Error: Referenced column "did" not found in FROM clause! Candidate bindings: "all_did_cnt", "android_daa_cnt", "a |
| E2-193 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:golden:exec_error:BinderException:Binder Error: Referenced column "SECOND" not found in FROM clause! Candidate bindings: "accuracy" LINE 1: ... (PARTITIO; 本轮/C:golden:exec_error:BinderException:Binder Error: Referenced column "SECOND" not found in FROM clause! Candidate bindings: "accuracy" LINE 1: ... (PARTITIO |
| E2-194 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |
| E2-195 | C:mismatch | C:match | 0/1/0 | 1/0/0 | — |
| E2-196 | C:cannot_run | C:cannot_run | 0/0/1 | 0/0/1 | 现役/C:golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20261023", expected format is (YYYY-MM-DD) when casting from source column; 本轮/C:golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20261007", expected format is (YYYY-MM-DD) when casting from source column |
| E2-197 | C:match | C:mismatch | 1/0/0 | 0/1/0 | — |
| E2-198 | C:mismatch | C:mismatch | 0/1/0 | 0/1/0 | — |

计数列顺序恒为 `match/mismatch/cannot_run`（每臂 1 档）。

## 3. 计数

- 观测总数 396；全档合计 match 103 / mismatch 249 / cannot_run 44（三者之和 = 396）。
- 两臂在实际档集合内全 match 的题：35/198（事实计数，不是达标线）。

| 臂 / 档 | match | mismatch | cannot_run |
|---|---|---|---|
| active 合计 | 47 | 129 | 22 |
| active/C | 47 | 129 | 22 |
| current 合计 | 56 | 120 | 22 |
| current/C | 56 | 120 | 22 |

## 4. cannot_run 清单与原因

- `E2-32` / 现役 / C：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-39` / 现役 / C：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-39` / 本轮 / C：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-42` / 现役 / C：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-42` / 本轮 / C：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-50` / 现役 / C：golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20260902", expected format is (YYYY-MM-DD) when casting from source column
- `E2-50` / 本轮 / C：golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20260910", expected format is (YYYY-MM-DD) when casting from source column
- `E2-51` / 现役 / C：golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20261022", expected format is (YYYY-MM-DD) when casting from source column
- `E2-51` / 本轮 / C：golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20261022", expected format is (YYYY-MM-DD) when casting from source column
- `E2-52` / 现役 / C：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'avg(VARCHAR)'. You might need to add explicit type
- `E2-53` / 现役 / C：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-53` / 本轮 / C：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-54` / 现役 / C：golden:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'substring(TIMESTAMP, INTEGER_LITERAL, INTEGER_LITER
- `E2-54` / 本轮 / C：golden:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'substring(TIMESTAMP, INTEGER_LITERAL, INTEGER_LITER
- `E2-55` / 本轮 / C：final:exec_error:BinderException:Binder Error: column "country" must appear in the GROUP BY clause or must be part of an aggregate function. Either add i
- `E2-66` / 现役 / C：final:exec_error:BinderException:Binder Error: Table "a" does not have a column named "update_dt" Candidate bindings: : "dt" LINE 1: ... AS d ON a.did
- `E2-66` / 本轮 / C：final:exec_error:BinderException:Binder Error: Table "a" does not have a column named "update_dt" Candidate bindings: : "dt" LINE 1: ... AS d ON a.did
- `E2-69` / 本轮 / C：final:parse_error:ParseError
- `E2-75` / 本轮 / C：final:exec_error:BinderException:Binder Error: aggregate function calls cannot be nested LINE 1: ...ELECT ROUND(COUNT(DISTINCT CASE WHEN DATE_DIFF('DAY'
- `E2-79` / 现役 / C：final:parse_error:ParseError
- `E2-79` / 本轮 / C：final:parse_error:ParseError
- `E2-89` / 现役 / C：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-89` / 本轮 / C：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'date_trunc(STRING_LITERAL, VARCHAR)'. You might nee
- `E2-99` / 现役 / C：final:exec_error:BinderException:Binder Error: UNNEST requires a single list or array as input LINE 1: SELECT day, (SELECT COUNT(*) FROM UNNEST(install_
- `E2-99` / 本轮 / C：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types '-(VARCHAR, VARCHAR)'. You might need to add explici
- `E2-120` / 本轮 / C：final:exec_error:BinderException:Binder Error: No function matches the given name and argument types 'hour(VARCHAR)'. You might need to add explicit type
- `E2-122` / 现役 / C：golden:exec_error:BinderException:Binder Error: Cannot compare values of type VARCHAR and type INTEGER_LITERAL - an explicit cast is required LINE 1: SEL
- `E2-122` / 本轮 / C：golden:exec_error:BinderException:Binder Error: Cannot compare values of type VARCHAR and type INTEGER_LITERAL - an explicit cast is required LINE 1: SEL
- `E2-129` / 现役 / C：final:exec_error:BinderException:Binder Error: Referenced column "ip" not found in FROM clause! Candidate bindings: "minip", "risk_tag", "risk_score" LI
- `E2-137` / 现役 / C：final:exec_error:BinderException:Binder Error: Referenced column "hour" not found in FROM clause! Candidate bindings: "country", "accuracy", "ip_accuracy
- `E2-153` / 现役 / C：golden:exec_error:BinderException:Binder Error: Referenced column "crawl_time" not found in FROM clause! Candidate bindings: "lat", "aoi_id", "city", "pro
- `E2-153` / 本轮 / C：golden:exec_error:BinderException:Binder Error: Referenced column "crawl_time" not found in FROM clause! Candidate bindings: "lat", "aoi_id", "city", "pro
- `E2-154` / 现役 / C：golden:exec_error:BinderException:Binder Error: Referenced column "crawl_time" not found in FROM clause! Candidate bindings: "lat", "aoi_id", "city", "pro
- `E2-154` / 本轮 / C：golden:exec_error:BinderException:Binder Error: Referenced column "crawl_time" not found in FROM clause! Candidate bindings: "lat", "aoi_id", "city", "pro
- `E2-155` / 现役 / C：final:exec_error:ConversionException:Conversion Error: Could not convert string 'wifi' to INT32 LINE 1: ....99) AS p99 FROM dwd_high_school_device_clusters
- `E2-170` / 现役 / C：final:exec_error:BinderException:Binder Error: column "android_daa_cnt" must appear in the GROUP BY clause or must be part of an aggregate function. Eith
- `E2-170` / 本轮 / C：final:exec_error:BinderException:Binder Error: column "android_did_cnt" must appear in the GROUP BY clause or must be part of an aggregate function. Eith
- `E2-183` / 现役 / C：golden:exec_error:BinderException:Binder Error: column "did" must appear in the GROUP BY clause or must be part of an aggregate function. Either add it to
- `E2-183` / 本轮 / C：golden:exec_error:BinderException:Binder Error: column "did" must appear in the GROUP BY clause or must be part of an aggregate function. Either add it to
- `E2-192` / 本轮 / C：final:exec_error:BinderException:Binder Error: Referenced column "did" not found in FROM clause! Candidate bindings: "all_did_cnt", "android_daa_cnt", "a
- `E2-193` / 现役 / C：golden:exec_error:BinderException:Binder Error: Referenced column "SECOND" not found in FROM clause! Candidate bindings: "accuracy" LINE 1: ... (PARTITIO
- `E2-193` / 本轮 / C：golden:exec_error:BinderException:Binder Error: Referenced column "SECOND" not found in FROM clause! Candidate bindings: "accuracy" LINE 1: ... (PARTITIO
- `E2-196` / 现役 / C：golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20261023", expected format is (YYYY-MM-DD) when casting from source column
- `E2-196` / 本轮 / C：golden:exec_error:ConversionException:Conversion Error: invalid date field format: "20261007", expected format is (YYYY-MM-DD) when casting from source column

## 5. 边界

- `cannot_run` 不等于模型答错：gold 本身跑不动、产物读不出来、翻译或执行失败都落这一档，原因逐条列在 §4。
- 本地库是 `sample_lab` 建的抽样/合成数据，不代表生产库真实分布；据此的执行等价读数只在这套数据上成立。
- `exec_lab` 自带的人工迷你库只有 6 表 / 42 行、只覆盖 5 道 S2 题，不能覆盖 198 题；本报告用已建好的本地抽样库，但**不新增数据 / cubes**。
- 结果按题并列陈列，不注入 `trace["grade"]`、不进 prompt / 磁带 key、不替换既有判据、不新增等价归一判据或统计装置、不自动判分、不出总分。
- 档集合取两臂 `manifest.configs` 交集；select / generate 的 Call 与档无关，396 次调用不随档数变化，档数只影响修复轮（repair 按档分 key）。
- 连接为 READ_ONLY ATTACH + `USE aw_hive` + `SET search_path`；库文件 `E:\trae_projects\data-query\data\local_sample\aw_hive.duckdb` 与敏感配置不提交进仓库。
- 与成对复核表 / 对照报告一样，这是单次成对的原始材料；不作因果结论。

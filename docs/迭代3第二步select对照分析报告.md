# 迭代 3 第二步对照分析报告：`--context select` 录制与判读

> 面向读者：迭代 3 的评审者与后续接手者（读过 [从问题到 SQL 对照分析报告](迭代3从问题到SQL对照分析报告.md)、[检索分析报告](迭代3第二步检索分析报告.md) 的人）
> 数据版本：2026-12-10，新录制 `official-2026-12-10-gen-select`；对照组 `official-2026-12-08-gen-names` / `official-2026-12-08-gen-rich`
> 数据来源：[cases/s2gs_official.json](../cases/s2gs_official.json)（31 题 × A/B/C 三档 = 93 观测）、真实 `semantic_schema/`、`retrieval/index.json`（`04d5f0a2c77e`）、内部 OpenAI 兼容端点
> 配套资料：[用法说明](../repair_lab/README.md)、[召回评测](迭代3第二步召回评测.md)、[独立验收](迭代3第二步独立验收.md)、[代码讲解](迭代3第二步代码讲解.md)、[对照脚本](../repair_lab/compare.py)

**一句话结论：`--context select` 已按单独确认完成一次全新真实录制，但结果是负向的 —— 关键要素总分 208/372，比 `names` 的 219 低 11 分、比 `rich` 的 255 低 47 分；四项全中 24/93（介于 12 与 27 之间），`final_ok` 88/93（另两组都是 93/93），第 1 轮凭题干选表命中 21/31（另两组 25/31、29/31），而 prompt 总字符 923,887 是 `names` 的 23.2 倍、`rich` 的 1.59 倍。检索侧 29/31 = 93.5% 的召回门槛**没有**转化成生成质量；本轮只录制与判读，不改检索代码、不写「select 更好」的结论。**

---

## 0. 一页结论

| 组 | 观测数 | 四项全中 | 总分 / 满分 | tables | aggregates | group_by | filters | final_ok | 第 1 轮选表命中（31 条独立生成） | 调用次数 | 磁带 prompt 总字符 | 磁带字节 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `generate` + `names`（对照） | 93 | 12 | 219 / 372 | 81 | 57 | 60 | 21 | 93 | 25 / 31 | 40 | 39,847 | 76,072 |
| `generate` + `rich`（对照） | 93 | 27 | 255 / 372 | 87 | 63 | 72 | 33 | 93 | 29 / 31 | 43 | 579,934 | 919,690 |
| **`generate` + `select`（本次）** | **93** | **24** | **208 / 372** | **63** | **54** | **64** | **27** | **88** | **21 / 31** | **59** | **923,887** | **1,441,207** |

- **比 `rich` 全面退步**：总分 −47（−12.6 个百分点）、四项全中 −3，四项命中数全部下降（tables −24、aggregates −9、group_by −8、filters −6）；93 个观测里 35 个负向、58 个持平、**0 个正向**，塌缩到题目级别是 13 题退步、18 题持平、0 题改善。
- **比 `names` 略差但形态不同**：总分 −11，四项全中却 +12（12 → 24）。`filters` +6、`group_by` +4，但 `tables` −18 把总分拖下去了。93 个观测里 16 正 / 24 负 / 53 平，题目级别 7 改善 / 9 退步 / 15 持平，三档 A −3 / B −3 / C −5。
- **召回达标 ≠ 生成达标**：当前缓存下 `select_models()` 对 31 题的 gold 表覆盖是 29/31 = 93.5%（过 90% 门槛，[召回评测](迭代3第二步召回评测.md)），但模型第 1 轮生成的 SQL 只有 21/31 用对了表集合，最终 SQL 的 `tables` 命中 63/93（`names` 81、`rich` 87）。检索把表放进上下文，不等于模型会用它。
- **成本反而最高**：`select` 的 `{schema_context}` 在 31 题上中位数 14,076 字符（12–13 张表），高于 `rich` 的 11,513；这次录制用的是 12-10 去重后的渲染（非富信息列不再重复成行），旧口径会更长。加上 28 次修复调用，prompt 总字符 923,887、磁带 1.44 MB，都是三组里最大。
- **本轮没有改任何代码**：录制、离线回放、对照判读与本报告；`sql_compiler/`、`semantic_schema/`、四份 `prompts/`、`retrieval/index.json`、旧磁带与旧 `traces/` 一字未动。

## 1. 录制与复核

### 1.1 命令与口径

按「门槛通过且单独确认后才录制」执行，换了新的 `--run-id`，没有覆盖任何旧磁带 / trace：

```bash
LLM_MAX_TOKENS=2048 LLM_DISABLE_THINKING=true \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id official-2026-12-10-gen-select --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes \
  --out traces --semantic-root semantic_schema --dialect hive --emit catalog \
  --start generate --grade --rounds 4 --context select \
  --retrieval-index retrieval/index.json --top-n 12 --rerank-weight 0.5 \
  --prior-weight 1.0 --prior-questions 200道问题SQL清单-修订.md \
  --column-desc-budget 800
```

与两份对照录制除了 `--context` 及 select 专用参数外完全一致：31 题、A/B/C 三档、`--grade --rounds 4`、hive / catalog、`Qwen3-32B-GPTQ-Int4`、`temperature 0.0`、`max_tokens 2048`、`disable_thinking True`。命令里显式写了 `--start generate`（默认值，两份对照没写但等价）。**起点用 `generate` 而不是 `broken`**，是为了和 `gen-names` / `gen-rich` 两条基线可比；历史 broken 起点磁带的回放仍必须原样带 `--start broken --grade --rounds 4`。本次离线回放相应地按同参数带 `--start generate --grade --rounds 4`，不带 `broken`。

| 项 | 本次 `select` | 两份对照 |
| --- | --- | --- |
| run-id | `official-2026-12-10-gen-select` | `official-2026-12-08-gen-names` / `official-2026-12-08-gen-rich` |
| cassette sha256 | `85290511b187…` | `b9515862…7a` / `9756e71b…7f` |
| 磁带行数 / 字节 | 59 / 1,441,207 | 40 / 76,072 与 43 / 919,690 |
| 调用构成 | 31 generate + 28 repair（A 10 / B 10 / C 8） | 31 + 9（3/3/3）、31 + 12（4/4/4） |
| `manifest.options` | dialect hive、emit catalog、grade true、max_rounds 4、`context: select`、`retrieval_index_sha256: 04d5f0a2…`、`prior_questions_sha256: 4157c4c2…` | 前者无 `context`，后者多 `context: rich`；其余相同 |
| `cases_sha256` / `semantic_root_sha256` / `prompts_sha256` | `a5169b19…fa` / `5aef8f24…dc` / `849e3a09…25` | 三项完全相同 |
| `grade.schema` / `key_elements` | 3 / 93 份全有 | 3 / 93 份全有 |

- 三份 manifest 的 options 里都**没有** `start`（`generate` 是默认值）；`top_n` / 两个权重 / 语料预算都是默认值，按既有规则不写进 options。
- 59 条磁带记录的 `response: null` 为 0；`prompt_sha256` 去重 41 个（修复轮里同一 prompt 会重复问）。93 份 trace 的 `rounds[0]['llm']['role']` 全为 `generate`；磁带 prompt 全部含「检索式上下文」，旧两组磁带 0 条。
- 磁带与 95 份 trace 全文扫描 `api_key` / `Bearer` / `LLM_API_KEY` / `Authorization` / `SR_CONFIG` / `http://` / `https://` 均为 0 次（本行里的 `api_key` / `http://` 等是扫描模式名，不是实际端点或凭据）；凭据只在进程内存与 HTTP 头里出现，对外只报变量名。产物无运行时间戳。
- 离线回放退出码 0：95 份 JSON 里 94 份逐字节相同，唯一差异是 `manifest.json` 的 `mode`（record vs replay），去掉 `mode` 后完全相等；`summary.json` 逐字节一致。
- 录制后全套 `pytest -q` **271 passed**；cassettes 10 → 11、traces 9 → 10（只新增本次 run），`retrieval/index.json` sha `04d5f0a2c77e` 不变；零新依赖、不连数据库、不执行 SQL。
- `expected_physical_sql` 只随 trace 记下来供人工对照，不参与自动判定（D5）；本报告所有得分只吃 `case['fixed_sql']` 与最终 / 第 1 轮 SQL。

### 1.2 本次上下文是哪一版

录制用的是 2026-12-10 去重后的 [render_retrieved_context()](../repair_lab/retrieval.py#L304)：所有列名仍在一行 `columns:` 清单里，非富信息列不再单独写一行 `列 <名>`；主键 / JOIN 键 / 题中提到列仍带完整说明，不附 20 条规则全文。31 道官方题上 `{schema_context}` 字符数 min 8,765 / 中位 14,076 / 均值 13,720.8 / max 17,926，每题 12–13 张表；231 题（31 官方 + 200 复核）的中位数是 13,464，比去重前 17,767 少 24.2%，但仍高于 `rich` 的 11,513。数字与诊断见 [检索分析报告](迭代3第二步检索分析报告.md) 的 12-10 横幅。

## 2. 结果：关键要素

### 2.1 汇总与四项命中

| 组 | 观测数 | 四项全中 | 总分 | 满分 | tables | aggregates | group_by | filters |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `names` | 93 | 12 | 219 | 372 | 81 | 57 | 60 | 21 |
| `rich` | 93 | 27 | 255 | 372 | 87 | 63 | 72 | 33 |
| **`select`** | **93** | **24** | **208** | **372** | **63** | **54** | **64** | **27** |

四项命中率：`names` 87.1% / 61.3% / 64.5% / 22.6%，`rich` 93.5% / 67.7% / 77.4% / 35.5%，`select` 67.7% / 58.1% / 68.8% / 29.0%。未过项计数里 `tables` 从 12（`names`）/ 6（`rich`）涨到 **30**，是总分掉下去的主要来源；`filters` 仍是最弱项（27/93）。

### 2.2 按 A/B/C 分档

| 配置 | `names` 总分 / 四项全中 | `rich` 总分 / 四项全中 | `select` 总分 / 四项全中 | 对 `names` | 对 `rich` |
| --- | --- | --- | --- | --- | --- |
| A | 74 / 4 | 85 / 9 | 71 / 8 | −3 | −14 |
| B | 71 / 4 | 85 / 9 | 68 / 8 | −3 | −17 |
| C | 74 / 4 | 85 / 9 | 69 / 8 | −5 | −16 |

三档方向一致，没有哪一档靠反馈配置翻盘。`t1` / `t2` / `targeted_ok` 以 `broken_sql` 为锚点，在 `generate` 起点下不是有效判据（与上一份报告同理），只作记录：`select` 三档各 9 / 5 / 5，`rich` 各 14 / 7 / 7。

### 2.3 逐观测与逐题差值

| 对照 | 正 / 平 / 负（93 观测） | 观测差值分布 | 改善 / 持平 / 退步（31 题） | 三档合计差 |
| --- | --- | --- | --- | --- |
| `names` → `select` | 16 / 53 / 24 | +1×16、−1×21、−2×3 | 7 / 15 / 9 | −11 |
| `rich` → `select` | **0** / 58 / 35 | −1×29、−2×3、−4×3 | **0** / 18 / 13 | −47 |

对 `rich` 差值最大的题目：S2-01 −12、S2-28 −6、S2-10 / 11 / 14 / 17 / 18 / 25 / 27 / 30 各 −3；对 `names` 改善最大的是 S2-04 / 06 / 12 / 19 各 +3、S2-29 +2，退步最大的是 S2-01 −6、S2-11 / 18 / 25 / 28 / 30 各 −3。逐 case × 配置明细由 `repair_lab.compare` 现场复算（§7）。

## 3. 闭环指标与失败形态

| 项 | `names` | `rich` | `select` |
| --- | --- | --- | --- |
| `final_ok` / `stop_reason=ok` | 93 / 93 | 93 / 93 | **88 / 93** |
| `rounds_used` 分布 | {1: 84, 2: 9} | {1: 81, 2: 12} | {1: 81, 2: 4, 3: 0, 4: 3} |
| 第 1 轮编译成功（`ok_at_round=1`） | 84 | 81 | 81 |
| repair 调用 | 9 | 12 | **28** |
| 第 1 轮选表命中（31 条独立生成 / 93 观测） | 25 / 31、75 / 93 | 29 / 31、87 / 93 | **21 / 31、63 / 93** |

5 条失败 trace 是 B 档 S2-23 / S2-26 / S2-29 与 C 档 S2-23 / S2-26，全部 `stop_reason=max_rounds`、末轮 `phase=validation` / `error=unsupported_syntax`，报错「同一 model 在同一作用域出现多个别名(self-join)」：模型对 `dwd_device_history_track_di` 写了自连接（编译器不支持），4 轮反馈都没改掉。**同样的 generate 起始 SQL 在 A 档第 4 轮修好了**，所以这不是「select 上下文必然导致编译失败」，而是起点 SQL 与反馈配置共同作用的结果；`names` 用标量子查询、`rich` 用条件聚合，都绕开了自连接。

### 3.1 检索给了表，模型没用对

把「上下文里有没有 gold 表」与「第 1 轮 SQL 表集合是否等于标准答案」交叉：

| gold 表全在选中集 | 第 1 轮表集合命中 | 题数 |
| --- | --- | --- |
| ✓ | ✓ | 21 |
| ✓ | ✗ | 8 |
| ✗ | ✓ | 0 |
| ✗ | ✗ | 2 |

10 道第 1 轮未命中的题里，**7 道带了 gold 之外的表**，其中 6 道是换了名字相近的表：S2-01 把 `dwd_szlm_did_ip_di` 写成 `dwd_device_network_record_di`；S2-10 / 14 / 17 把 `dim_did_info_parquet` + `dwd_device_history_track_di` 写成 `dim_did_info_kudu` + `dwd_szlm_trace_did_di`；S2-11 把 `dwd_ios_daa_bhv_hi` 写成 `dwd_ios_dna_info_hi`；S2-28 三张 gold 一张没用、改用了 `dwd_device_history_track_di`。第 7 道（S2-30）只在 gold 之外多带了 `dim_overseas_did`。另 3 道只少表、不多表：S2-18 少 `dim_app_id_info`，S2-20 / 21 少 `dwd_trace_di`。全部 10 道都没有解析失败（`parse_ok` 全为 True）。

**结构性原因（观察，不是因果证明）**：两份对照的 `{schema_context}` 只列 `case['models']` 点名的 1–3 张表，模型没有机会选错表；`select` 一次给 12–13 张同域、名字相近的表，选错的空间大得多。所以这不是「同一候选集合换信息量」的干净对照，而是**检索臂自己的候选集合口径**带来的差异。

## 4. 成本

| 项 | `names` | `rich` | `select` | `select` / `rich` |
| --- | --- | --- | --- | --- |
| 磁带 prompt 总字符 | 39,847 | 579,934 | **923,887** | 1.59× |
| 单次 prompt（min / 中位 / max） | 352 / 558.5 / 4,283 | 11,022 / 12,381 / 25,862 | 8,975 / **16,515** / 19,220 | 中位 1.33× |
| generate prompt 总字符 / 中位 | 16,864 / 397 | 413,567 / 11,741 | 431,994 / **14,287** | 中位 1.22× |
| repair prompt 总字符 | 22,983 | 166,367 | **491,893** | 2.96× |
| 磁带字节 | 76,072 | 919,690 | **1,441,207** | 1.57× |
| 调用次数 | 40 | 43 | **59** | +16 |

`select` 的 `{schema_context}` 中位 14,076（31 官方题）已高于 `rich` 的 11,513；再加 28 次修复调用把修复 prompt 拉到 491,893 字符，总成本因此是三组最高。**第二步原本要解决的「token 爆炸」在这次录制里没有解决**：去重渲染比旧口径省了 24.2%，但仍没把 select 压到 `rich` 以下，生成质量还退步了。

## 5. 明确的「非结论」

- ❌ 「`select` 更好 / 更差是因果结论」——单模型（Qwen3-32B-GPTQ-Int4）、单温度 0.0、每组一次录制、无重复抽样与置信区间；离线回放逐字节一致只证明装置确定，**不证明模型确定**。没有做「同候选集合只换上下文」「带 / 不带规则全文」「top-N 扫描后再录制」这类消融臂，不能把 −47 分归因到某一类信息。
- ❌ 「93 个观测是 93 个独立样本」——generate 磁带 key 不含 `config`，31 条生成 SQL 被 A/B/C 共用；有效独立样本仍按 31 题塌缩（§2.3）。
- ❌ 「90% 召回门槛过了就说明选表对生成有用」——29/31 = 93.5% 是 `select_models()` 的 gold 覆盖；[独立验收](迭代3第二步独立验收.md) 的 38/40 = 95.0% 是闭卷合成留出集、不是外部人工标注基准，且先验来自 200 题清单、与复核集同源。两者都是**检索指标**，不是 SQL 生成正确率。
- ❌ 「`key_elements` 4/4 = 答对了」——四要素比对不是 SQL 等价判定，不检查 JOIN `ON`、SELECT 表达式语义、子查询作用域；`filters` 命中只到 27/93。
- ❌ 「`final_ok` 88/93 全怪 select 上下文」——5 条失败都是自连接且 A 档修好了；起点 SQL 与反馈配置共同作用（§3）。
- ❌ 「`t1/t2/targeted_ok` 的 9/5/5 有判读价值」——这些判据锚在 `broken_sql` 上，在 `generate` 起点下失去意义，仅作记录。
- ❌ 「结论可泛化到其它模型 / 语义层 / 评测集」——同一内部端点、同一份 `semantic_schema/`、同一 31 题、同一份缓存。
- ❌ 「这次录制改了检索口径」——`top-n 12`、`rerank-weight 0.5`、`prior-weight 1.0`、`column-desc-budget 800` 与当前召回评测完全一致；没有重建缓存、没有调权重。

## 6. 复核方式

```bash
# 1) 全套回归（不要设置 PYTHONIOENCODING）
.venv/Scripts/python.exe -m pytest -q
# 271 passed

# 2) 本报告 §0 / §2 的汇总与逐 case × 配置得分：对 names
.venv/Scripts/python.exe -m repair_lab.compare \
  --control traces/official-2026-12-08-gen-names \
  --experiment traces/official-2026-12-10-gen-select \
  --cases cases/s2gs_official.json

# 3) 同上：对 rich
.venv/Scripts/python.exe -m repair_lab.compare \
  --control traces/official-2026-12-08-gen-rich \
  --experiment traces/official-2026-12-10-gen-select \
  --cases cases/s2gs_official.json

# 4) 本次录制离线回放（generate 起点；--start generate --grade --rounds 4 与录制一致）
.venv/Scripts/python.exe -m repair_lab.cli \
  --mode replay --run-id official-2026-12-10-gen-select --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes \
  --out <任一临时目录> --semantic-root semantic_schema --dialect hive --emit catalog \
  --start generate --grade --rounds 4 --context select \
  --retrieval-index retrieval/index.json --top-n 12 --rerank-weight 0.5 \
  --prior-weight 1.0 --prior-questions 200道问题SQL清单-修订.md \
  --column-desc-budget 800

# 5) 纯读盘召回评测（本次录制用的缓存与权重）
.venv/Scripts/python.exe -m repair_lab.recall \
  --index retrieval/index.json --cases cases/s2gs_official.json \
  --questions 200道问题SQL清单-修订.md --semantic-root semantic_schema \
  --top-n 12 --rerank-weight 0.5 --prior-weight 1.0 \
  --prior-questions 200道问题SQL清单-修订.md --column-desc-budget 800 \
  --out docs/迭代3第二步召回评测.md
```

本报告数字全部来自上述产物、`cases/s2gs_official.json` 与 `repair_lab.grading.compare_elements()` 的现场重算；第 1 轮选表用 `compare_elements(case['fixed_sql'], trace['rounds'][0]['sql'])['elements']['tables']`，上下文 gold 覆盖用 `repair_lab.retrieval.select_models()` 在**同一份缓存与权重**上重算。没有引入外部数据。

## 7. 结论与待决事项

按本次录制，三组里 `select` 是**最贵且生成质量比 `rich` 明显差**的一臂：总分 208/372、四项全中 24/93、`final_ok` 88/93、第 1 轮选表 21/31，prompt 总字符 923,887。比 `names` 只赢在四项全中（+12）与 `group_by` / `filters`，输在 `tables`（−18）与总成本（23.2 倍）。因此**不写「select 更好」**，也不把 90% 召回门槛当成第二步完成的证据。

已经能看出的方向（**本轮未实施，需单独确认设计**）：候选集合口径（12–13 张同域近名表是否要在 prompt 里显式标注「哪些是检索候选、哪些是题目点名」）、规则全文是否随 select 带上、`top-N` 与压缩预算在 LLM 侧再扫一遍、以及 [检索分析报告](迭代3第二步检索分析报告.md) §6 方向 1 的业务规则硬先验与独立验收里两道业务转述漏项。任何一项都会改 `{schema_context}` 或改 prompt，按既有约束都要换 `--run-id` 重新录制；四份 `prompts/` 模板一个字都没改。

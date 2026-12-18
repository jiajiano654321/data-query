# 迭代 3 补录报告：从问题到 SQL 起点的富上下文对照

> 面向读者：迭代 3 的评审者与后续接手者（读过 [迭代 3 富上下文关键要素分析报告](迭代3富上下文关键要素分析报告.md) 的人）
> 数据版本：2026-12-08，对照组 `official-2026-12-08-gen-names`、实验组 `official-2026-12-08-gen-rich`（两次全新真实录制）
> 数据来源：[cases/s2gs_official.json](../cases/s2gs_official.json)（31 例）、真实 `semantic_schema/`、内部 OpenAI 兼容端点
> 配套资料：[用法说明](../repair_lab/README.md)、[设计 spec](superpowers/specs/2026-12-08-iteration3-rich-context-key-elements-design.md)、[对照脚本](../repair_lab/compare.py)

**一句话结论：改用 `--start generate`（从问题到 SQL）重录后，富上下文组明显更好——关键要素总分 219/372 → 255/372（+36）、四项全中 12/93 → 27/93、13/31 题改善且 0 题退步，第 1 轮选表命中 25/31 → 29/31；按用户预设的停止规则，第二步检索工程的门槛已经达到。原「到此为止」结论只适用于 `--start broken` 的定点修复任务。**

---

## 0. 一页结论

| 组 | 观测数 | 四项全中 | 总分 / 满分 | tables | aggregates | group_by | filters | final_ok | 第 1 轮选表命中 | prompt 总字符 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 对照组（generate + names） | 93 | 12 | 219 / 372 | 81 | 57 | 60 | 21 | 93 | 25 / 31 | 39,847 |
| 实验组（generate + rich） | 93 | 27 | 255 / 372 | 87 | 63 | 72 | 33 | 93 | 29 / 31 | 579,934 |
| 差值 | 0 | +15 | +36 | +6 | +6 | +12 | +12 | 0 | +4 | 14.6× |

- **这次是「明显更好」**：+36/372 = **+9.7 个百分点**（相对对照组 +16.4%），四项全中 **2.25 倍**；A/B/C 三档各 +11 / +14 / +11 分，方向一致。
- **33 个有分差观测全部为正**（30 个 +1、3 个 +2），**0 个负向**；塌缩到题目级别是 **13/31 题改善、18 题持平、0 题退步**，符号检验单侧 p ≈ 0.00012。
- **选表逻辑确实被测到了**：`names` 组在第 1 轮凭题干生成时只有 12/93 观测四项全中、总分 219/372，而 broken 起点是 75/93、351/372；起点里给破损 SQL 会把生成难度盖住。富信息把第 1 轮「表集合与标准答案一致」从 25/31 提到 29/31。
- **判分升级的价值在这里才显出来**：两组 `final_ok` 都是 93/93（全部可编译），但关键要素只有 12/93 与 27/93 四项全中。只看 `compile_sql()['ok']` 完全看不出差异（§3）。
- **代价**：prompt 总字符 39,847 → 579,934（14.6 倍），磁带 76 KB → 920 KB；`final_ok` 没变，多出的 3 次修复轮（9 → 12）也是噪声级。
- **结论变更**：按用户的停止规则「如果实验组明显更好，进第二步」，现在应进入第二步（挑 10~15 张表 / 列裁剪 / 桥接表 / 90% 召回）。**本轮只完成补录与判读，第二步一行代码都没写**，设计需单独确认。

## 1. 为什么要重录

### 1.1 原实验的起点把选表逻辑淹没了

两份 12-08 manifest 都带 `options.start = 'broken'`，`--grade --rounds 4`。[repair_lab/loop.py](../repair_lab/loop.py) 在 `start='broken'` 时把 `rounds[0]['sql']` 直接设成 `case['broken_sql']`、`rounds[0]['llm']=None`，不调 generate；模型看到的是一条已经写好了表名 / 列名 / JOIN 结构、只被注入一处缺陷的 SQL。于是 31 题的 `names` 对照组一开始就拿到 351/372，只剩 21 分空间，富信息能发挥的只有「改哪个字面量」「保不保留某个条件」这类细节 —— 上一份报告据此判「差不多」，只对**定点修复任务**成立。

### 1.2 新起点的实际行为

`--start generate`（CLI 默认值）下第 1 轮走 [prompts/generate.txt](../prompts/generate.txt)：`你是一个 NL→SQL 生成器… 列名必须来自下面的清单… 可用语义对象: {schema_context} … 问题: {question}`，模型必须自己选出表、列、聚合、分组与过滤；失败才进原来的 `compile_sql → feedback → repair` 闭环。两臂除了 `--context` 之外参数完全相同（当前 `prompts/`、31 题、`--grade --rounds 4`、hive / catalog、同一模型与温度）。

**边界**：`{schema_context}` 仍只列 `case['models']` 点名的 1~3 个 model（22 例 1 个、6 例 2 个、3 例 3 个）。所以新对照测的是「给定候选时选表选列 / 用什么字面值」，**不是**从 170 个 model 里检索；`generate` 调用的磁带 key 不含 `config`，A/B/C 共用同一条生成 SQL，有效独立样本是 31 道题而不是 93 个观测（§5）。

## 2. 录制与复核

两条命令（均为真实 LLM 调用，退出码 0；新 run-id，未覆盖任何旧磁带 / trace）：

```bash
LLM_MAX_TOKENS=2048 LLM_DISABLE_THINKING=true \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id official-2026-12-08-gen-names --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes \
  --out traces --semantic-root semantic_schema --dialect hive --emit catalog \
  --grade --rounds 4

LLM_MAX_TOKENS=2048 LLM_DISABLE_THINKING=true \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id official-2026-12-08-gen-rich --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes \
  --out traces --semantic-root semantic_schema --dialect hive --emit catalog \
  --grade --rounds 4 --context rich
```

| 项 | 对照组 | 实验组 |
| --- | --- | --- |
| run-id | `official-2026-12-08-gen-names` | `official-2026-12-08-gen-rich` |
| cassette sha256 | `b9515862…7a` | `9756e71b…7f` |
| 磁带行数 / 字节 | 40 / 76,072 | 43 / 919,690 |
| 调用构成 | 31 generate + 9 repair | 31 generate + 12 repair |
| `manifest.options` | dialect hive, emit catalog, grade true, max_rounds 4 | 同上 + `context: rich` |
| `cases_sha256` / `semantic_root_sha256` / `prompts_sha256` | `a5169b19…fa` / `5aef8f24…dc` / `849e3a09…25` | 三项完全相同 |
| 模型参数 | `Qwen3-32B-GPTQ-Int4`、`temperature 0.0`、`max_tokens 2048`、`disable_thinking True` | 同左 |
| `grade.schema` / `key_elements` | 3 / 93 份全有 | 3 / 93 份全有 |

- 两份 manifest 的 options 里都**没有** `start`（`generate` 是默认值，`cli.py` 只在非默认时写入），与 12-08 两份 `start: broken` 的 manifest 直接可区分。
- 93 份 trace 的 `rounds[0]['llm']['role']` 全为 `generate`；`prompt_sha256` 各磁带内无重复；rich 磁带 43 条 prompt 全部含富信息段与 `R-020`，names 磁带 0 条。
- `response: null` 0 条；两份磁带全文扫描 `api_key` / `Bearer` / `LLM_API_KEY` / `Authorization` 均为 0 次；凭据只在进程内存与 HTTP 头里出现。
- 两份离线 replay 退出码 0：各 95 份 JSON 里 94 份逐字节相同，唯一差异是 `manifest.json` 的 `mode`（record vs replay，本就不同），去掉 `mode` 后 manifest 完全相等；`summary.json` 逐字节一致。
- `sql_compiler/`、`semantic_schema/`、四份 `prompts/`、评测集、全部旧磁带与旧 `traces/` 一字未改；零新依赖。

## 3. 结果

### 3.1 汇总与四项命中

| 组 | 观测数 | 四项全中 | 总分 | 满分 | tables | aggregates | group_by | filters |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 对照组 | 93 | 12 | 219 | 372 | 81 | 57 | 60 | 21 |
| 实验组 | 93 | 27 | 255 | 372 | 87 | 63 | 72 | 33 |
| 差值 | 0 | +15 | +36 | — | +6 | +6 | +12 | +12 |

四项命中率：对照组 87.1% / 61.3% / 64.5% / 22.6%，实验组 93.5% / 67.7% / 77.4% / 35.5%。**`filters` 仍是最弱项**（21 → 33，也只到 35.5%），`group_by` 与 `filters` 各贡献 12 分，是 +36 的主要来源；`tables` / `aggregates` 各 +6。

### 3.2 按 A/B/C 分档与闭环指标

| 配置 | 对照 总分 / 四项全中 | 实验 总分 / 四项全中 | 差值 |
| --- | --- | --- | --- |
| A | 74 / 4 | 85 / 9 | +11 |
| B | 71 / 4 | 85 / 9 | +14 |
| C | 74 / 4 | 85 / 9 | +11 |

| 项 | 对照组 | 实验组 |
| --- | --- | --- |
| `final_ok` / `stop_reason=ok` | 93 / 93 | 93 / 93 |
| `rounds_used` 分布 | {1: 84, 2: 9} | {1: 81, 2: 12} |
| 第 1 轮编译成功 | 84 | 81 |
| `t1` / `t2` / `targeted_ok`（旧口径，仅记录） | 33 / 3 / 3 | 42 / 21 / 21 |

`--grade` 保留是为了拿到 `grade['key_elements']` 与 `summary` 计数（判分纯离线、不进磁带 key）。但 **T1 / T2 / `targeted_ok` 以 `broken_sql` 为锚点**，在 generate 起点下不是有效判据（起点从来不是那条破损 SQL），不要拿 3 → 21 当结论；判「对上了多少」只用 `key_elements`。

### 3.3 逐 case 差值：只有正向变化

93 个观测里 33 个有分差（30 个 +1、3 个 +2），**没有 −1**；按题目塌缩后 13 题改善、18 题持平、0 题退步：

| case | 三档合计差值 | 备注 |
| --- | --- | --- |
| S2-01 | +6 | 三档各 +2（唯一单次 +2 的题） |
| S2-04、S2-06、S2-12、S2-19、S2-23、S2-26、S2-27、S2-28、S2-29 | 各 +3 | 三档各 +1 |
| S2-10、S2-14、S2-17 | 各 +1 | 只在 B 档 +1 |

- S2-04 / S2-06 与 [上一份报告 §2.3](迭代3富上下文关键要素分析报告.md) 的形态一致：`dwd_aoi_info.industry` 的 `sample_values` 是 `('企业', '政府', '其他')`，rich 组把 `industry = '政府机关'` / `'ZF'` 写成 `'政府'`。在这次不再被天花板压住的起点里，这类字面值收益能真正计到分。
- 31 题里 28 题（`names`）与 30 题（`rich`）的 A/B/C 最终 SQL 完全相同 —— generate 调用共用磁带 key，且大多数题第 1 轮就编译通过，所以三档不是三份独立样本（§5）。
- 未满分观测从 81/93 降到 66/93；按未过项计数 `filters` 72→60、`aggregates` 36→30、`group_by` 33→21、`tables` 12→6，每一项都在减少。

### 3.4 选表口径：第 1 轮凭题干生成

用 `extract_elements()` 只比第 1 轮生成 SQL 与 `fixed_sql` 的**表集合**，不涉及修复轮：

| 组 | 31 条独立生成 SQL 命中 | 93 观测命中 | 解析失败 | 未命中的 case |
| --- | --- | --- | --- | --- |
| 对照组 | 25 / 31 | 75 / 93 | 0 | S2-10、S2-14、S2-17、S2-20、S2-21、S2-28 |
| 实验组 | 29 / 31 | 87 / 93 | 0 | S2-20、S2-21 |

对照组漏掉的形态有两类：只用了 `dim_did_info_parquet` 而少了 `dwd_device_history_track_di`（S2-10 / 14 / 17），以及少了桥接 / 中间 JOIN 表（S2-20 / 21 少 `dwd_trace_di`、S2-28 少 `dim_app_id_info`）。rich 组把前两类里的 4 题补回来了，**只剩 S2-20 / S2-21 这组三表 JOIN 仍少 `dwd_trace_di`** —— 而这两题 `case['models']` 里本来就列了它，属于「信息已在上下文里、模型仍没用上」，正好是第二步桥接表补全要处理的问题。

### 3.5 成本

| 项 | 对照组 | 实验组 | 倍数 |
| --- | --- | --- | --- |
| 磁带 prompt 总字符 | 39,847 | 579,934 | 14.6× |
| 磁带字节 | 76,072 | 919,690 | 12.1× |
| 单次 prompt 字符（min / 中位数 / max） | 352 / 558.5 / 4,283 | 11,022 / 12,381 / 25,862 | 中位数 22.2× |
| 调用次数 | 40 | 43 | +3 |

`schema_context` 本身仍是 `names` 129~1059 字符 vs `rich` 10,799~25,660 字符（中位数 169 → 11,513）；rich 的代价与上份报告同量级。两组 `final_ok` 都是 93/93，所以多花的输入不是买「能不能编译」，而是买「关键零件对不对」。

## 4. 结论：停止规则判定改为「进第二步」

用户的停止规则是「如果实验组跟对照组差不多…那就到此为止…如果实验组明显更好，进第二步」。在更合适的「从问题到 SQL」起点上：

| 判据 | 结果 |
| --- | --- |
| 关键要素总分 | 219 → 255（+36/372、+9.7 个百分点、相对 +16.4%） |
| 四项全中 | 12 → 27（+15，2.25 倍） |
| 有分差观测 | 33 个全正、0 个负；13/31 题改善、0 题退步 |
| 三档方向 | A +11 / B +14 / C +11，一致 |
| 第 1 轮选表 | 25/31 → 29/31（观测 75/93 → 87/93） |
| 输入成本 | prompt 总字符 14.6 倍 |

判定为**明显更好**，按规则应进入第二步：字面 + 向量检索挑 10~15 张表（宁可多挑几张，别漏）、列裁剪（主键与 JOIN 键无条件带上、其他列只在被问题提及时带说明）、桥接表补全、以 `case['models']` 为标准答案验证 90% 召回率。`MetadataIndex` 已经是检索语料底座，`key_elements` 判分与 `compare.py` 可直接复用。

**但本轮没有实施第二步**：它涉及新的设计决策（向量相似度在「零新依赖」约束下怎么落地、召回口径与验证集、是否新开配置臂），需要单独过设计确认；本轮工作范围只到「重录 + 判读 + 修正结论」。原报告里「到此为止」的说法已按 [§7](#7-与上一份报告的关系) 收窄。

## 5. 明确的「非结论」

- ❌ 「业务信息能帮模型从 170 张表里检索」——两臂的候选都是 case 点名的 1~3 个 model；本次测的是**给定候选后**的选表选列，不是检索。90% 召回率是第二步的指标，本次未测。
- ❌ 「93 个观测是 93 个独立样本」——generate 磁带 key 不含 `config`，31 条生成 SQL 被 A/B/C 共用；28/31（`names`）与 30/31（`rich`）题的三档最终 SQL 逐字相同。塌缩到 31 道题后是 13 改善 / 18 持平 / 0 退步，符号检验单侧 p ≈ 0.00012 只是方向性检查，不是配对置信区间。
- ❌ 「+36 可以逐分归因于样本值 / 枚举值 / 规则中的某一类」——rich 是整包注入（说明 + 样本值 + 枚举值 + 库内取值 + 主键 / 分区标记 + 20 条规则全文），没有消融臂；S2-04 / S2-06 的形态与 `sample_values` 吻合只是人工复核观察。
- ❌ 「`key_elements` 4/4 = 答对了」——四要素比对不是 SQL 等价判定，不检查 JOIN `ON`、SELECT 表达式语义、子查询作用域；27/93 不能读成正确率，`filters` 命中也只到 33/93。
- ❌ 「`final_ok` 93/93 说明生成没有差别」——恰恰相反，两组全部可编译但关键要素差 36 分；`compile_sql()['ok']` 只判编译，不判答案。
- ❌ 「`t1/t2/targeted_ok` 3 → 21 是判分升级的收益」——这些判据锚在 `broken_sql` 上，在 generate 起点下失去意义，仅作记录（§3.2）。
- ❌ 「单次录制、单模型、单温度可以给出因果结论」——`Qwen3-32B-GPTQ-Int4` / `temperature 0.0` / 每组一次录制、无重复抽样、无置信区间；未做同参数重复录制对照，回放读磁带不等于模型确定性。
- ❌ 「结论可泛化到其它模型 / 语义层 / 评测集」——同一端点、同一份 `semantic_schema/`、同一 31 题。
- ❌ 「代价可以忽略」——prompt 字符 14.6 倍、磁带 12.1 倍；第二步本来就是为了解决 token 爆炸。

## 6. 复核方式

```bash
# 1) 全套回归（不要设置 PYTHONIOENCODING）
.venv/Scripts/python.exe -m pytest -q
# 本轮实现未变，仍为 222 passed

# 2) 本报告 §0 / §3.1 / §3.3 的汇总与逐 case × 配置得分
.venv/Scripts/python.exe -m repair_lab.compare \
  --control traces/official-2026-12-08-gen-names \
  --experiment traces/official-2026-12-08-gen-rich \
  --cases cases/s2gs_official.json

# 3) 对照组离线回放（不带 --start broken，不带 --context）
.venv/Scripts/python.exe -m repair_lab.cli --mode replay --run-id official-2026-12-08-gen-names --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes --out <任一临时目录> \
  --semantic-root semantic_schema --dialect hive --emit catalog --grade --rounds 4

# 4) 实验组离线回放（必须带 --context rich）
.venv/Scripts/python.exe -m repair_lab.cli --mode replay --run-id official-2026-12-08-gen-rich --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes --out <任一临时目录> \
  --semantic-root semantic_schema --dialect hive --emit catalog --grade --rounds 4 --context rich

# 5) 旧 broken 起点两臂的对照（上一份报告的数字，仍可复算）
.venv/Scripts/python.exe -m repair_lab.compare \
  --control traces/official-2026-12-08-unified \
  --experiment traces/official-2026-12-08-rich \
  --cases cases/s2gs_official.json
```

本报告数字全部来自上述产物与 `cases/s2gs_official.json`，未引入外部数据；`missing` / `extra` 明细可用 `repair_lab.grading.compare_elements(case['fixed_sql'], trace['rounds'][-1]['sql'])` 现场重算，第 1 轮选表用 `extract_elements(trace['rounds'][0]['sql'])`。

## 7. 与上一份报告的关系

[迭代 3 富上下文关键要素分析报告](迭代3富上下文关键要素分析报告.md) 的全部数字仍然正确、产物仍可回放，但它的停止结论建立在 `--start broken` 的定点修复任务上：起点自带表名与结构、对照组 351/372 已近饱和、只有 21 分空间，因此「+2/372、四项全中不变」只能说明**在给定破损 SQL 时追加业务信息帮助不大**。本报告改用从问题到 SQL 的起点后，同一套 `--context names|rich` 与同一套 `key_elements` 判分给出相反方向的判读（+36/372、四项全中 +15、13 题改善 0 题退步），因此：

- 保留上一份报告，作为「定点修复」这一子任务的历史记录；
- **当前生效的停止规则判定是「明显更好，进第二步」**，见 §4；
- 第二步尚未实施，也未开始设计。

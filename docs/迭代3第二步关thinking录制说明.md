# 关 thinking 单次录制说明（官方 31 题 / select 档）

> **这是单次录制的原始材料，供人工阅卷，不含任何测评结论。**
> 不含判分结果、不含汇总数字（通过率 / 四项全中 / TDA / T3 等价率之类），不与任何历史批次对比。

## 1. 这次录了什么

- **run-id**：`official-2026-12-11-nothink-select-r1`
- **磁带**：`cassettes/official-2026-12-11-nothink-select-r1.jsonl`
  （全新空文件起录，未复制、未预置、未复用任何旧磁带内容）
- **trace**：`traces/official-2026-12-11-nothink-select-r1/{A,B,C}/<题号>.json`
  （31 题 × A/B/C 三个配置全部录制）
- **人工对照表**：`docs/迭代3第二步关thinking人工对照表.xlsx`
  （「对照表」页 31 行；「说明」页为参数与口径）

## 2. 固定参数（可复现）

- 评测集：`cases/s2gs_official.json`
  `cases_sha256 = 55377149606a225591e4099f8462d512aa7cc4b96990502d5a766f4823b83925`
- 模型：`Qwen3-32B-GPTQ-Int4`，temperature `0.0`（现役 select 档口径）
- 上下文档位：`--context select`
- `--fair-context`（公平对照：三档共用同一批检索表；规则全文不注入）
- `--value-domain-columns`（值域锚列开关，现役 select 档口径）
- `--rounds 4`（轮数上限）、`--start generate`（起点方式）
- **未加 `--grade`**（本轮不跑判分）
- `max_tokens` 沿用现状（`config.local.md` 的 `LLM_MAX_TOKENS=8192`），未为这轮调整

关 thinking 通过**环境变量 `LLM_DISABLE_THINKING=1` 显式设置**（代码里 `disable_thinking` 默认 `False`，即默认不关；不显式设置就会录成开 thinking）。

## 3. 机器证据：开关真的关了

- 磁带每行的 `call.disable_thinking` 取值分布：**`{"True": 61}`**
  （共 61 次 LLM 调用，**全部为 True**）
- manifest（`traces/official-2026-12-11-nothink-select-r1/manifest.json`）的 `options`：
  `context=select`、`fair_context=true`、`value_domain_columns=true`、`max_rounds=4`、
  含 `retrieval_index_sha256` 与 `prior_questions_sha256`，**无 `grade` 项**。
- `manifest.cases_sha256` 与当前 `cases/s2gs_official.json` 一致（见上）。

## 4. 对照表怎么读

- **按题组织，共 31 行**（不是 93 条独立结果）。A/B/C 三档共用同一条 generate 磁带记录
  （调用身份里 `config` 恒为 `None`），所以**每题「首轮生成 SQL」三档逐字相同**，只列一次。
- 三档只在修复轮（第 2 轮起）按各自反馈分叉：**末轮 SQL / 用了几轮 / 末轮编译是否通过**
  若不一致，表内按 `A: … / B: … / C: …` 分行列出；一致时写单值。
- **「末轮编译是否通过」= `trace.final_ok` = 最后一轮 `compile_sql()` 是否编译通过**，
  不是判分通过，也不代表模型 SQL 与标准答案等价，**不可当得分读**。
- 表内只摆事实（题干 / 标准答案 SQL / 模型生成 SQL / 轮数 / 末轮编译是否通过），
  不打勾叉、不写「等价 / 不等价」；末尾两列「人工判断」「备注」留白待填。

## 5. 异常

- 本次未出现 `content=null`、抛错或输出截断，31 题全程正常落到 trace，备注列留空。
- 若日后复核发现某题异常，按「如实记录、不丢样本、不重试到成功」的原则补进备注列。

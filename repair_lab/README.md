# repair_lab — 迭代 2 离线闭环实验装置

验证「编译器返回的结构化错误 JSON 能否让 LLM 定向修复错误 SQL」。

闭环是 `generate → compile_sql → 失败则把错误喂回 LLM → 再 compile`，默认最多
3 次 `compile_sql()` 尝试 = 1 次生成 + 最多 2 次修复。同一批 case 分别在 A/B/C
三种反馈配置下跑，产出可逐字节对比的 trace。

> 想从头学这套代码：看 [迭代 2 代码讲解](../docs/迭代2代码讲解.md)，按「一条命令 → 逐模块 → 关键机制 → 真实 demo 走读」的顺序讲业务流程与代码逻辑。
> 想看迭代 3 第二步检索代码怎么跑：看 [迭代 3 第二步代码讲解](../docs/迭代3第二步代码讲解.md)（170 份语料 → 两路 top-40 并集 → rerank → 12 张表 → 列裁剪 → prompt，含 S2-01 的真实数字走读）。
> 想看正式集跑完的结论与局限：看 [迭代 2 结论分析报告](../docs/迭代2结论分析报告.md)。
> 想看固定起点 + T1/T2 判分补录后的结论：看 [迭代 2 固定起点判分分析报告](../docs/迭代2固定起点判分分析报告.md)。
> 想看统一三份 repair 模板后重录的 A/B/C 结论：看 [迭代 2 统一模板判分分析报告](../docs/迭代2统一模板判分分析报告.md)。
> 想看迭代 3 富上下文对照与关键要素判分的结论：看 [迭代 3 富上下文关键要素分析报告](../docs/迭代3富上下文关键要素分析报告.md)（`--start broken` 定点修复起点）。
> **当前生效的结论**：看 [迭代 3 从问题到 SQL 对照分析报告](../docs/迭代3从问题到SQL对照分析报告.md)（`--start generate` 起点重录，判定「明显更好，进第二步」）。
> 想看第二步真端点重跑的结果与诊断：看 [迭代 3 第二步检索分析报告](../docs/迭代3第二步检索分析报告.md)（12-09 覆盖口径下的历史诊断 14/31 = 45.2%）。改成三路归一化加权后是 24/31 = 77.4%；再加可开关的清单频次先验（alpha=1.0），旧截断语料缓存上是 28/31 = 90.3%。**当前生效**：语料按可开关的宽表压缩（`--column-desc-budget 800`）重建真缓存后，最新 [召回评测](../docs/迭代3第二步召回评测.md) 实测官方集 **29/31 = 93.5%（过 90% 门槛）**、200 题复核 179/200 = 89.5%（复核与先验同源，不构成独立验证）。没写「select 更好 / 更差」的结论，也**没录制 `--context select` 的 LLM**（录制仍需单独确认）。
> **当前生效的第二步效果结论（2026-12-10 补录）**：`--context select` 已按单独确认用新 `--run-id official-2026-12-10-gen-select` 真实录制一次，见 [select 对照分析报告](../docs/迭代3第二步select对照分析报告.md)。**结果是负向的**：关键要素 208/372（`names` 219 / `rich` 255）、四项全中 24/93（12 / 27）、`final_ok` 88/93、第 1 轮选表 21/31（25 / 29），prompt 总字符 923,887 为 `rich` 的 1.59 倍；对 `rich` 0 正 / 35 负 / 58 平。29/31 = 93.5% 的召回门槛没转化成生成质量，不能写「select 更好」；单模型单次录制、无消融臂，不是因果结论。上面那行「没录制 / 仍需单独确认」是 12-09 当时的状态记录。
> **开 thinking 单变量对照（2026-12-11）**：复用历史关-thinking 臂 `official-2026-12-10-vd-select-r1`（trace + 磁带 + manifest），用新 `--run-id official-2026-12-11-think-select-r1` 空磁带新录开-thinking 臂，唯一变量是生成时 `disable_thinking`（`max_tokens` 随 thinking 放大到 8192，历史 58 条回答最长 518 字符、0 条触及上限，不构成第二变量），见 [开 thinking 对照报告](../docs/迭代3第二步开thinking对照报告.md)。**结论：不值得** —— 四项全中 18/93 → 6/93、`key_elements` 总分 210/372 → 198/372、`final_ok` 93/93 → 91/93、T3 12/93 → 6/91，仅 T1 / `group_by` 在噪声内持平。单模型单次录制、独立单位是题（31），不是因果结论。

约束：**不改 `sql_compiler/` 与 `semantic_schema/`、不连数据库、不执行 SQL、
不引入 Agent 框架、零新依赖**（LLM 调用用标准库 `urllib`）。

## 目录

| 路径 | 职责 |
| --- | --- |
| `repair_lab/cases.py` | 加载评测 case；只渲染 case 选中的模型/视图/关系作为 schema 上下文 |
| `repair_lab/feedback.py` | A/B/C 三套反馈文本 |
| `repair_lab/llm.py` | `complete(prompt) -> str` 单点缝 + JSONL 磁带 + HTTP 适配器 |
| `repair_lab/loop.py` | 单 case 闭环；`compile_sql()['ok']` 是唯一成功判据 |
| `repair_lab/trace.py` | trace / manifest / 纯计数 summary 落盘 |
| `repair_lab/cli.py` | 命令行入口 |
| `repair_lab/grading.py` | 纯离线判分 T1 定位准 / T2 关键条件保留 / T4 可编译；不进 prompt、不进磁带 key |
| `repair_lab/analyze.py` | 纯读盘，把一次 run 的判分结果打成复核用 Markdown 表 |
| `repair_lab/metadata.py` | 只读加载语义层 YAML 的富信息与业务规则（迭代 3 新增，也是第二步的检索语料底座） |
| `repair_lab/compare.py` | 纯读盘，对照两组 run 的关键要素得分（迭代 3 新增） |
| `repair_lab/endpoints.py` | 端点客户端：`EndpointConfig.from_env()` 读 6 个 `LLM_EMBED_*` / `LLM_RERANK_*`；`embed()` / `rerank()` 用标准库 `urllib`，可注入 `poster` 离线测试 |
| `repair_lab/retrieval_index.py` | 170 份语料文档（超长宽表可按 `--column-desc-budget` 压缩列说明）、float32 向量与逐题 rerank 分的确定性缓存；`--mode index` 是唯一联网步骤 |
| `repair_lab/retrieval.py` | 字面 / 向量 / rerank / 可开关的清单频次先验选表、≤2 跳桥接、列裁剪与 `render_retrieved_context()` |
| `repair_lab/recall.py` | 纯读盘召回评测：从 200 题清单 gold 算频次先验、31 题门槛、200 题复核、top-N / 阶段 / alpha 消融、漏项清单、语料压缩预算核对 |
| `repair_lab/holdout.py` | 新题独立验收：文本独立性比对、只为新题在内存里补端点分、完整 5 阶段评测与确定性报告；不写缓存 / 磁带 / trace，见 [独立验收](../docs/迭代3第二步独立验收.md) |
| `repair_lab/thinking_ab.py` | 「开 thinking vs 关 thinking」单变量对照（迭代 3，纯离线）：报告路径在读时用**当前** gold 重判两臂、按题塌缩 + bootstrap 区间 + 精确符号检验，S2-28 单列；`--regrade` 才显式回写（默认不回写，历史基线保持可复现）。见 [开 thinking 对照报告](../docs/迭代3第二步开thinking对照报告.md) |
| `repair_lab/run_with_readme.py` | record / index 模式入口：从仓库根 `config.local.md`（本地配置，已 gitignore）读**所有** `LLM_*` 注入环境变量后转调 CLI |
| `prompts/*.txt` | 4 个模板（已审定；改任何字符都要重录磁带） |
| `cases/example.json` | 1 条基于真实 `semantic_schema` 的冒烟 case |
| `cases/s2gs_official.json` | 31 条正式评测集（使用者提供，附 s2gs 锚点元数据） |
| `cassettes/demo.jsonl` | **合成演示磁带**，不是真实 LLM 输出 |
| `traces/demo/` | 该磁带的一次离线回放产物 |
| `cassettes/official-2026-12-07-nothink.jsonl` | 31 条正式集的真实录制磁带 |
| `traces/official-2026-12-07-nothink/` | 该磁带的离线回放产物（A/B/C 各 31 份 trace） |
| `cassettes/official-2026-12-07-nothink-r2.jsonl`、`traces/official-2026-12-07-nothink-r2/` | 同配置第二次录制（磁带与首次逐字节相同） |
| `cassettes/official-2026-12-07-fixed.jsonl`、`traces/official-2026-12-07-fixed/` | 固定起点（`--start broken --grade --rounds 4`）新录的磁带与 A/B/C 各 31 份带 `grade` 的 trace（判分字段于 12-08 离线重算） |
| `docs/archive/prompts-2026-12-07/` | 12-07 两次 run 录制时的四份模板快照；当前 `prompts/` 首句已统一，回放历史 run 必须指向这里 |
| `cassettes/official-2026-12-08-unified.jsonl`、`traces/official-2026-12-08-unified/` | 三份 repair 模板逐字相同后全量重录的磁带与 A/B/C 各 31 份带 `grade` 的 trace（迭代 3 对照组） |
| `cassettes/official-2026-12-08-rich.jsonl`、`traces/official-2026-12-08-rich/` | `--context rich` 全量注入富信息后新录的 93 行磁带与 A/B/C 各 31 份带 `grade.key_elements` 的 trace（迭代 3 实验组） |
| `cassettes/official-2026-12-08-gen-names.jsonl`、`traces/official-2026-12-08-gen-names/` | `--start generate`（从问题到 SQL）重录的对照组，40 行磁带 + 93 份 trace |
| `cassettes/official-2026-12-08-gen-rich.jsonl`、`traces/official-2026-12-08-gen-rich/` | 同起点的 `--context rich` 实验组，43 行磁带 + 93 份 trace |
| `retrieval/index.json` | `--mode index` 产出、所有 run / replay / 召回评测只读的确定性缓存；不含端点 URL、密钥、运行时间戳。2026-12-09 用真端点 `bge-m3` 按 `--column-desc-budget 800` 重建（170 份语料 / 1024 维 / 200 题 / 12121 个 rerank 分；`corpus_sha256` `edf9b91f…`，最长文档 5496 字符），与当前语义层指纹一致。重建前的 `1935643…` 旧缓存已备份到 `E:/tmp/iter3-index-1935643-backup.json` |
| `cases/iter3_holdout_questions.json` | 2026-12-09 按语义层元数据新写的 40 道验收题（逐题 gold / 依据 / 理由 / 难度层级），没参与补写与频次先验 |
| `docs/迭代3第二步独立验收.md` | `holdout.py` 自动生成的确定性报告：独立性证据、补分口径、完整链路 / 先验开关 / 消融 / 逐题结果与边界 |
| `cassettes/official-2026-12-10-gen-select.jsonl`、`traces/official-2026-12-10-gen-select/` | 2026-12-10 `--start generate --grade --rounds 4 --context select` 的真实录制（59 行磁带 + A/B/C 各 31 份带 `grade.key_elements` 的 trace），新 run-id、未覆盖任何旧产物 |
| `docs/迭代3第二步select对照分析报告.md` | 这次录制对 `gen-names` / `gen-rich` 的对照判读：录制复核、关键要素 / 闭环 / 成本、召回与生成的关系、非结论与复核命令 |
| `cassettes/official-2026-12-11-think-select-r1.jsonl`、`traces/official-2026-12-11-think-select-r1/` | 2026-12-11 **开 thinking** 单变量臂的真实录制（50 行磁带 + A/B/C 各 31 份 `grade` trace）：与历史关-thinking 臂 `official-2026-12-10-vd-select-r1` 逐参数对齐，唯一变量是 `disable_thinking`（历史臂 `true` / 本臂 `false`，代码默认即开）+ `max_tokens`（2048 / 8192，给 thinking 留额度）；全新 run-id + 空磁带起步，未命中任何旧回答（`disable_thinking`/`max_tokens` 不进磁带 key） |
| `docs/迭代3第二步开thinking对照报告.md` | 两臂的 manifest 逐项对比、磁带机器证据（开关字段 / prompt 逐字节相同）、题级指标 + 按题 bootstrap 区间 + 符号检验、S2-28 单列与结论：**开 thinking 不值得**（四项全中 18/93 → 6/93、`key_elements` 总分 210/372 → 198/372、`final_ok` 93/93 → 91/93、T3 12/93 → 6/91；仅 T1 / `group_by` 在噪声内持平） |

## 固定起点与判分（迭代 2 补录）

默认行为仍是 `generate → compile → repair`，下面两个开关都不开时，manifest /
summary / 逐 case trace 与旧版本逐字节一致，旧磁带与旧报告可直接回放复核。

```bash
# A/B/C 一次跑完，第 1 轮直接用 case['broken_sql']，并对每条 trace 判分
LLM_MAX_TOKENS=2048 LLM_DISABLE_THINKING=true \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id official-2026-12-08-unified --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes \
  --out traces --semantic-root semantic_schema --dialect hive --emit catalog \
  --start broken --grade --rounds 4
```

- `--start generate|broken`：默认 `generate`。`broken` 时第 1 轮不调
  `generate`、不往磁带写 generate 记录，`rounds[0]['llm']` 为 `null`；第 2 轮起
  仍是原来的 repair 流程，反馈来自 `compile_sql(broken_sql)` 的实测结果。
  评测集必须带 `broken_sql`，否则报「运行失败」且不落任何产物。
- `--grade`：给每条带 `broken_sql` / `fixed_sql` 的 case 挂 `grade` 字段
  （`t1` / `t2` / `t4` / `targeted_ok`），并在 `summary.json` 每档追加
  `grade: {t1_pass, t2_pass, targeted_ok}` 三个计数。判分是纯离线计算，
  **不进 prompt、不进磁带 key**：规则调整后用同一份磁带 replay 即可重算，不必重录
  （12-07 那份磁带就是这么重算的）。当前 `grade.schema = 2`：`no_rewrite` 用顺序
  不敏感的多重集相似度，WHERE 条件重排不算整条重写；`sequence_similarity` 只作复核。
- 固定起点下 31 条 `broken_sql` 必然编译失败，所以 `first_round_errors` 恒等于
  case 总数；`ok_at_round` 才是有信息量的指标。`--rounds 4` = 1 次起点编译 +
  最多 3 次修复，用来覆盖 S2-27 的 3 步错误链。
- 判分口径：T1 = 改动落在标准答案的修复区（≒ 报错指出的位置）且没有整条重写；
  T2 = `broken_sql ∩ fixed_sql` 的关键 token（日期窗口、国家省份过滤、
  `COUNT(DISTINCT ...)`、`HAVING` / `LIMIT` / `ORDER BY` 等）在最终 SQL 里一个不少；
  T4 = `compile_sql()['ok']`。**没有 T3（AST 等价）**，`targeted_ok` 不能读成「答对了」。
- 当前 `prompts/` 里三份 repair 模板**逐字相同**，A/B/C 只靠 `{feedback}` 区分；
  `repair_lab/feedback.py` 的反馈阶梯、`prompts/generate.txt` 与评测集一字未改。
  固定起点时 repair 模板仍称「你上一轮写的模型 SQL」，三档一致。
- 12-07 两次历史 run 用的是首句各不相同的旧模板，四份原样封存在
  [docs/archive/prompts-2026-12-07/](../docs/archive/prompts-2026-12-07/)；
  `sha256_tree` 按相对路径算，封存目录仍给出原来的 `prompts_sha256`。
  **回放历史 run 要加 `--prompts docs/archive/prompts-2026-12-07`**，用当前
  `prompts/` 会 `CassetteMiss`。
- 换起点或改模板都会改变 repair prompt → 磁带 key 全变 → 必须用新 `--run-id` 录制
  （12-07 用 `official-2026-12-07-fixed`、统一模板后用 `official-2026-12-08-unified`）。
  **重放必须原样带上 `--start broken --grade --rounds 4`**，否则 prompt / 产物形状
  不一致会抛 `CassetteMiss`。
- 复核表格与数字：

```bash
.venv/Scripts/python.exe -m repair_lab.analyze \
  --run-id official-2026-12-08-unified --cases cases/s2gs_official.json
# 历史 run 同理换成 --run-id official-2026-12-07-fixed
```

## 三种反馈

- **A**：只说「编译失败，请重写」，不给错误细节。
- **B**：`compile_sql()` 的原始错误 dict，`json.dumps(ensure_ascii=False, indent=2, sort_keys=True)`。
- **C**：B 的原始 JSON + 按 `hints` 从 `SemanticLayer` 反查出的相关模型列清单、关系。

generate prompt 三份完全一致；三份 repair 模板也**逐字相同**，渲染后的 A/B/C
只差 `{feedback}` 一段，是严格单变量对照（旧版 C 模板首句里的「请只修改被指出的位置,
保持其余部分不变」最小改动指令已随统一首句一起删除）。`generate` 调用的磁带 key
不含 `config`，所以三种配置一定从同一条 SQL 起步。

## 运行

```bash
# 离线回放（不需要任何环境变量、不联网）
.venv/Scripts/python.exe -m repair_lab.cli --mode replay --run-id demo

# 用自己的 case / 语义层 / 输出目录回放
.venv/Scripts/python.exe -m repair_lab.cli \
  --mode replay --run-id my-run --config all \
  --cases cases/my_cases.json --prompts prompts \
  --cassettes cassettes --out traces \
  --semantic-root semantic_schema --emit catalog --rounds 3
```

**录制（会真的调用内部 LLM，需单独确认后执行）：** 推荐走 `run_with_readme`，
它会从仓库根 `config.local.md` 读**所有** `LLM_*=值` 行注入本进程环境变量，再转调 CLI；
真实配置只在本地，版本库里是脱敏模板 `config.example.md`：

```bash
.venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id my-run --config all --cases cases/s2gs_official.json
```

`SR_CONFIG` 等非 `LLM_` 配置一律跳过；值只在进程内存与 HTTP 头里出现，不打印、
不写文件、不进磁带 / trace / manifest。shell 里已有的同名环境变量默认优先
（便于一次实验临时改某一项），要强制 readme.md 生效可给 `inject(..., override=True)`。
`replay` 不需要凭据，直接用上面的 `python -m repair_lab.cli`。

也可以完全自己设环境变量、绕过 runner：

```bash
export LLM_BASE_URL=...     # OpenAI 兼容端点，脚本会拼 /chat/completions
export LLM_API_KEY=...      # 只进 HTTP 头，绝不写入磁带 / trace / 日志
export LLM_MODEL=...
.venv/Scripts/python.exe -m repair_lab.cli --mode record --run-id my-run --config all
```

可选 `LLM_TEMPERATURE`（默认 `0.0`）、`LLM_MAX_TOKENS`（默认 `1024`）、
`LLM_DISABLE_THINKING`（默认关，`1`/`true`/`yes`/`on` 开）。后两项是「本次怎么问
模型」的参数：vLLM 上的 Qwen3 默认开 thinking，reasoning 可能把 `max_tokens`
吃光、使 `message.content` 返回 `null`；开 `LLM_DISABLE_THINKING` 会在请求体加
`chat_template_kwargs: {"enable_thinking": false}`。它们不进磁带 key，但会记进
磁带的 `call` 字段，所以换配置要换 `run-id` 重新录制。`http_complete()` 遇到
空 `content` 会当场报错，不会把 `null` 写进磁带。

走 `run_with_readme` 时 `LLM_MAX_TOKENS` 由 readme.md 里的 `LLM_MAX_TOKENS=8192`
提供；绕过 runner 直接调 CLI 仍用代码默认值 `1024`。`LLM_DISABLE_THINKING` 目前
不在 readme.md 里，所以默认不主动关 thinking —— 端点（vLLM 上的 Qwen3）默认开
thinking，8192 就是给「开 thinking 又不吃光 token」留的预算。以后在 readme.md
里加任意 `LLM_*` 行都会被 runner 自动读到，不用改代码。

`--mode replay` 的 model / temperature 从磁带恢复，因此回放既不读环境变量也不
打开网络。

## 磁带与可复现性

`cassettes/<run_id>.jsonl` 每行一条：

```json
{"key": "<sha256>", "call": {"role": "generate|repair", "config": null|"A"|"B"|"C", "case_id": "...", "round": 1, "model": "...", "temperature": 0.0, "top_p": 1.0, "max_tokens": 2048, "disable_thinking": true, "prompt_sha256": "...", "prompt": "..."}, "response": "..."}
```

`key = sha256(role, config, case_id, round, prompt, model, temperature)`（canonical JSON）。
改了 prompt 措辞、case 内容、模型或温度 → key 变化 → 回放抛 `CassetteMiss` 并以退出码 1
报「回放失败」，必须重新录制，不会悄悄复用旧答案。磁带是纯文本，可以人工审阅/改写。
凭据、端点、时间戳一律不落盘。

`traces/<run_id>/` 产出：

- `manifest.json`：`run_id`、`mode`、model/temperature、options、configs、case_ids，
  以及 `semantic_root` / cases / prompts / cassette 四份输入指纹；无时间戳。
- `summary.json`：每个配置只有 `cases`、`final_ok`、`ok_at_round`、
  `first_round_errors`、`failed_cases` 这些计数，**不含实验结论**。
- `grade`（`--grade` 时）：每档多 `t1_pass` / `t2_pass` / `targeted_ok` 三个计数；逐 case trace 里多一个 `grade` 对象（`schema: 2`），含每个判据的 bool、`similarity` / `sequence_similarity` / `threshold` 与复核明细。
- `A/`、`B/`、`C/` 下各一个 `<case_id>.json`：每轮 SQL、LLM 原始回答、喂回去的反馈、
  完整的 `compile_sql()` 结果、`final_ok`、`rounds_used`、`stop_reason`。

`expected_physical_sql` 只随 trace 记下来供人工对照，不参与自动判定（D5）。

## 注意

- `prompts/` 四份模板已审定；改任何字符都会改变磁带 key，必须换 `--run-id`
  重新录制。2026-12-08 起三份 repair 模板首句统一，历史 run 的回放请用
  `docs/archive/prompts-2026-12-07/` 里的旧模板。
- `cassettes/demo.jsonl` 的 `model` 是 `demo-scripted`，回答由脚本伪造，只用来证明
  record/replay 链路。正式集已用真实端点录制（见 `official-2026-12-07-nothink`），
  凭据只在运行进程的环境变量与 HTTP 头里出现，从不落盘。
- `sql_compiler/` 与 `semantic_schema/` 全程只读；`s2gs.md` 定义的 golden set 与
  判分协议可作为评测集内容来源，但本装置按已确认的 A/B/C 方案运行。
- 换 `--emit` / `--dialect` / `--rounds` 也会改变 trace 内容，对比实验请固定这些参数。
- 改 readme.md 里的 `LLM_*`（含 `LLM_MAX_TOKENS` / `LLM_DISABLE_THINKING`）也要换
  `--run-id` 重新录制：这些参数不进磁带 key，复用旧 run-id 会直接命中旧回答。

## 迭代 3 第一步 + 第三步（已实现）

新增 `--context names|rich`（默认 `names`，与迭代 2 逐字节一致）：

- `repair_lab/metadata.py` 把 170 个 model 的说明 / 样本值 / 枚举值 / 库内取值 /
  主键与分区标记，以及 `knowledge/rules/business_rules.md` 的 20 条规则读进只读
  `MetadataIndex`；**不检索、不裁剪**。
- `rich` 时 `render_rich_context()` 在原来那份 `{schema_context}` 后面追加 case 点名
  model 的完整业务信息 + 规则全文；四份 prompt 模板没动。实测 `names` 上下文
  129~1059 字符、`rich` 上下文 10799~25660 字符（中位数 11513），真录制前请确认
  端点上下文长度够。
- 判分新增 `grade['key_elements']`（`schema: 3`）：从最终 SQL 抠出 `tables` /
  `aggregates` / `group_by` / `filters` 四项，与 `case['fixed_sql']` 逐项比，给 0~4 分
  与 `missing` / `extra` 明细。表与分组用集合、聚合与过滤用多重集；AND 重排、
  `!=` 与 `<>`、表别名差异被归一化吸收，但 `COUNT(DISTINCT did)` 换成 `COUNT(*)`、
  多一个分组列、删掉日期窗口或换表都会掉分。`t1` / `t2` / `t4` / `targeted_ok`
  语义不变；`summary` 每档多一个 `key_elements: {pass, score}`。判分仍是纯离线，
  不进 prompt、不进磁带 key；SQL 解析不了时记 `parse_ok=false` 且不得分，不崩。
- `repair_lab/analyze.py` 与迭代 2 的报告不读这些新字段，历史数字口径不变。

第一组对照：`--start broken` 定点修复（真实录制已于 2026-12-08 单独确认后执行）：

```bash
# 对照组：迭代 2 已有的 A/B/C trace，无需重录
#   traces/official-2026-12-08-unified（--start broken --grade --rounds 4）

# 实验组：rich 上下文必然改变 prompt → 磁带 key 全变 → 必须换 run-id 录制
LLM_MAX_TOKENS=2048 LLM_DISABLE_THINKING=true \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id official-2026-12-08-rich --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes \
  --out traces --semantic-root semantic_schema --dialect hive --emit catalog \
  --start broken --grade --rounds 4 --context rich

# 判「对上了多少」：纯读盘，历史 trace 也能直接算
.venv/Scripts/python.exe -m repair_lab.compare \
  --control traces/official-2026-12-08-unified \
  --experiment traces/official-2026-12-08-rich \
  --cases cases/s2gs_official.json
```

`compare.py` 输出两组总分 / 四项各自命中数 / 逐 case × 配置差值。这组实测对照组
351/372、实验组 353/372（+2），四项全中 75/93 两组相同 →「差不多」；但起点自带
表名与结构，选表逻辑被淹没，**该判定只覆盖定点修复任务**。完整数字见
[迭代 3 富上下文关键要素分析报告](../docs/迭代3富上下文关键要素分析报告.md)。
实验组离线回放要额外带 `--context rich`，其余参数与对照组一致。

第二组对照：`--start generate` 从问题到 SQL（2026-12-08 补录，两臂都重录）：

```bash
LLM_MAX_TOKENS=2048 LLM_DISABLE_THINKING=true \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id official-2026-12-08-gen-names --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes \
  --out traces --semantic-root semantic_schema --dialect hive --emit catalog \
  --grade --rounds 4

# 实验组只多 --context rich
LLM_MAX_TOKENS=2048 LLM_DISABLE_THINKING=true \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id official-2026-12-08-gen-rich --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes \
  --out traces --semantic-root semantic_schema --dialect hive --emit catalog \
  --grade --rounds 4 --context rich

.venv/Scripts/python.exe -m repair_lab.compare \
  --control traces/official-2026-12-08-gen-names \
  --experiment traces/official-2026-12-08-gen-rich \
  --cases cases/s2gs_official.json
```

这组实测 219/372 → 255/372（+36）、四项全中 12/93 → 27/93、13/31 题改善且
0 题退步、第 1 轮选表 25/31 → 29/31，按用户停止规则**判定「明显更好，应进第二步」**；
完整数字、逐 case 复盘与非结论见
[迭代 3 从问题到 SQL 对照分析报告](../docs/迭代3从问题到SQL对照分析报告.md)。
`generate` 起点的离线回放不要带 `--start broken`，实验组仍需带 `--context rich`。

## 迭代 3 第二步（已实现；2026-12-09 压缩语料缓存重建后官方集门槛通过，未录制 select LLM）

> **后续状态（2026-12-10 select 录制完成后）**：本节标题与下面第 3 步的「门槛通过且单独确认后才录制」是 12-09 当时的状态记录；录制已按单独确认完成，用新 `--run-id official-2026-12-10-gen-select`、`--start generate --grade --rounds 4 --context select`、与召回评测一致的权重 / 语料预算，31 题 × A/B/C = 93 观测、59 次调用，离线回放除 manifest `mode` 外逐字节一致，全套 `pytest` 271 passed、缓存 sha 未变、旧磁带 / trace 未覆盖、新产物不含凭据 / 端点 / 时间戳。结果**负向**：关键要素 208/372（`names` 219、`rich` 255）、四项全中 24/93（12 / 27）、`final_ok` 88/93、第 1 轮选表 21/31（25 / 29）、prompt 总字符 923,887（`rich` 的 1.59 倍）；对 `rich` 0 正 / 35 负 / 58 平、13 题退步 0 题改善。检索侧 29/31 = 93.5% 的召回门槛没转化成生成质量，10 道第 1 轮漏表里 7 道带了名字相近的非 gold 表（对照两臂只给 1–3 张点名表）。**不写「select 更好」**，单模型单次录制、无消融臂，不是因果结论。详见 [select 对照分析报告](../docs/迭代3第二步select对照分析报告.md)；本轮没改检索代码 / 缓存 / `prompts/`。

端点配置写在仓库根 `config.local.md` 的 6 行 `LLM_EMBED_*` / `LLM_RERANK_*` 里，
`run_with_readme.inject()` 按行首 `LLM_` 前缀自动注入；对外只报变量名，不打印值。
当前 `LLM_EMBED_MODEL=bge-m3`（1024 维）、`LLM_RERANK_MODEL=reranker-v2-m3`。
端点调用**只在 `--mode index`**，缓存、run / replay、召回评测都不联网。

```bash
# 1) 建检索缓存（唯一联网步骤；语料 / 端点 / 压缩预算未变时不必重建）
.venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode index --cases cases/s2gs_official.json \
  --questions 200道问题SQL清单-修订.md --semantic-root semantic_schema \
  --index-out retrieval/index.json --candidate-k 40 --column-desc-budget 800

# 2) 纯读盘召回评测；压缩预算必须与建缓存那次一致
.venv/Scripts/python.exe -m repair_lab.recall \
  --index retrieval/index.json --cases cases/s2gs_official.json \
  --questions 200道问题SQL清单-修订.md --semantic-root semantic_schema \
  --top-n 12 --rerank-weight 0.5 --prior-weight 1.0 \
  --prior-questions 200道问题SQL清单-修订.md --column-desc-budget 800 \
  --out docs/迭代3第二步召回评测.md

# 3) 门槛通过且单独确认后才录制：必须换新的 --run-id（已于 2026-12-10 用 official-2026-12-10-gen-select 执行过一次）
LLM_MAX_TOKENS=2048 LLM_DISABLE_THINKING=true \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id <新-run-id> --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes \
  --out traces --semantic-root semantic_schema --dialect hive --emit catalog \
  --start generate --grade --rounds 4 --context select \
  --retrieval-index retrieval/index.json --top-n 12 --rerank-weight 0.5 \
  --prior-weight 1.0 --prior-questions 200道问题SQL清单-修订.md \
  --column-desc-budget 800

# 对应离线回放（不联网、不需要凭据）
.venv/Scripts/python.exe -m repair_lab.cli \
  --mode replay --run-id <新-run-id> --config all \
  --cases cases/s2gs_official.json --prompts prompts \
  --cassettes cassettes --out <临时目录> \
  --semantic-root semantic_schema --dialect hive --emit catalog \
  --start generate --grade --rounds 4 --context select \
  --retrieval-index retrieval/index.json --top-n 12 --rerank-weight 0.5 \
  --prior-weight 1.0 --prior-questions 200道问题SQL清单-修订.md \
  --column-desc-budget 800
```

- `--mode index` 用 170 份模型说明建语料（宽表压缩见下一条），按中文二元组 /
  IDF 字面分与 `bge-m3` 余弦各取 top-40 候选并集，逐题调 `reranker-v2-m3`，
  把 float32 向量与 rerank 分写成确定性 JSON；`corpus_sha256`、模型名、
  `candidate_k` 可核对版本，缓存不含端点 URL / 密钥 / 运行时间戳。换
  `--index-out` 或 `--candidate-k` 不影响 run 的磁带 key。
- `--context select` 默认 top-N=20（2026-12-14 起，可用 `--top-n` 调）；上面第 2/3 步
  与「独立验收」的命令仍显式写 `--top-n 12`，是为了复现当时已归档的报告 / 磁带口径，
  不带这个参数就是新默认 20。同分按 model 名；排序分是
  **字面归一化 + 向量归一化 + `rerank_weight`（默认 0.3，2026-12-14 起；历史复现命令仍显式写 0.5）× 候选内归一化的 rerank 分
  + `prior_weight`（默认 1.0）× 清单频次先验**，多路加权相加，精排不覆盖融合分
  （先验这一路见下一条，可整路关掉）。按 11 条 `RelationshipEdge` 补 ≤2 跳桥接表
  （总数上限 `effective_max_tables(top_n) = max(15, top_n + 3)`；默认 20 对应 23，
  桥接固定留 3 张额度），主键 / JOIN 键与题目提及列带富信息、其余列只留列名，
  `render_retrieved_context()` 不附 20 条规则全文。缺缓存或语料指纹不符会在创建
  磁带之前退出码 1 且不落任何产物；manifest 的 `options` 多 `context: select`
  与 `retrieval_index_sha256`，先验开着还多 `prior_questions_sha256`
  （非默认 `top_n` / `rerank_weight` / `prior_weight` / `column_desc_budget` 也记）。
- **公平对照模式（可开关，2026-12-10 新增）**：`--fair-context` 默认**关**，显式打开后
  `names` / `rich` / `select` 三档在同一道题上共用 `select_models()` 选出的同一批表
  （含桥接表），不再用 `case['models']`；三档只差信息详略（只列名字 / 全量说明 /
  检索式裁剪说明），`rich` 只去掉 20 条规则全文、不裁任何 model / 列的富信息，
  规则策略与另外两档对齐；A/B/C 修复反馈里的「定向语义对象」也改用这批表。
  这批表名写进每条 trace 的 `context_models`，manifest 的 `options` 多
  `fair_context: true`（以及读缓存那次 run 记下的 `retrieval_index_sha256` /
  `prior_questions_sha256`），便于自动核对三档是否真的一致；缺缓存时同样在创建
  磁带之前退出码 1。**不加开关的默认值一个字节都没变**：prompt / trace / manifest
  与改动前逐字节一致、历史磁带照常回放。打开开关后三档 prompt 都会变，正式录制
  必须各自换新 `--run-id`，且仍需单独确认；本轮只实现开关与离线测试，没有录制。
- **值域锚列（可开关，2026-12-10 新增，`--value-domain-columns`）**：默认**关**。
  `select` 档原先只有四条保留列的富信息的理由（JOIN 键 / 表级主键 / 列级主键 /
  题目提及），**没有「分区列」这一条**，于是正确表的 `dt` / `country` 富信息（尤其
  样本值）常常进不了 prompt，而 `dt` 恰好是主键的干扰表反而把样例值带了进来。
  打开开关后 `column_decisions()` 多一条保留理由：**值域锚列 = 分区列
  （`is_partition`）∪ 描述里带地理行政层级标记的列**（`地域:国家级 / 省级 / 市级 /
  区县级 / 城市线级 / 街道级 / 乡镇级`；`地域:未明确` 这个 226 列的噪声标记、
  坐标点 / POI / 网格都不算）。**只改 select 档渲染、不改选表**：候选、排序分、
  top-N、桥接、先验一律不动，开关前后每题的选表集合逐题相同（`tests/test_delivery.py`
  与 `tests/test_value_domain_context.py` 守着）。默认关时渲染逐字节不变、历史磁带
  照常回放；打开后 select 档 prompt 变化，录制必须换新 `--run-id`，manifest 的
  `options` 多 `value_domain_columns: true`。它也不是 `rich` 档那种「选中表全量富信息」
  口径（已知倒 U 型低效，体积约为本档 4 倍）。逐题核验见
  [阶段 A 值域送达核验](../docs/迭代3第二步值域送达核验.md)（离线重算，31/31 题无缺口）。
- **清单频次先验（可开关，2026-12-09 新增）**：`recall.gold_frequency_prior()` 用
  `parse_question_sql_list()` 解析 200 题清单，统计 gold 表频次并归一为
  `prior = freq / max(freq)`（TOP5：68 → 1.0、14/14 → 0.2059、13 → 0.1912、
  9 → 0.1324）；`select_models()` 在候选集内用
  `融合分 + 0.3×归一化 rerank 分 + alpha×prior` 打分（rerank 权重 2026-12-14 起默认 0.3），alpha 默认 1.0，
  `--prior-weight 0` 或 stages 去掉 `'prior'` 可整路关掉；`--prior-questions`
  指明先验来源清单（默认与复核同一份 200 题清单），CLI 会把它的内容指纹
  `prior_questions_sha256` 记进 select 的 manifest options。这是「用已有标注
  调检索」，**不是新模型**、不联网、不进缓存；代价是 200 题复核的 gold 与
  先验同源，打开先验后**不构成独立验证**，代码注释与召回报告 §7 都注明。
  alpha / 权重都只改排序，不必重建缓存；改语料（取消截断 / 改压缩预算）则要重建。
- **宽表语料压缩（可开关，2026-12-09 新增）**：`--column-desc-budget`（默认 800）
  是语料口径开关，不是排序权重。只对超过 2000 字符的宽表生效：列名一个不丢，
  列说明按**全文语料的 IDF 价值**排序后挑进预算（同分按列名，token 集合先排序
  再求和，跨进程逐字节稳定），其余 165 份文档一字不动。真实语料实测最长文档
  `ods_harmony_dna_1h` 8235 → 5496、全语料 103333 → 94898 字符，字面 top-40
  的 gold 覆盖仍是官方 27/31、复核 183/200；`0` 是列说明一条不留、`-1` 是
  完全不压缩的全文语料。它只改检索语料（embed / 字面 IDF / rerank 的输入），
  **不改** `render_retrieved_context()` 给 LLM 的上下文，也不改列裁剪判定。
  改预算就是改语料：`corpus_sha256` 会变、必须 `--mode index` 重建，且建缓存 /
  `recall` / `--context select` 必须带同一个值（`load_index()` 的指纹关卡会挡住
  不一致）。报告 §7 记下这个值。
- `recall.py`：31 题官方集以 `case['models']` 作 90% 门槛，200 题清单以 gold SQL
  的物理表映射回语义 model 作复核；报告含逐题全命中率 / micro、选表数分布、
  top-N / 阶段 / alpha 消融、漏项清单、缓存身份与 `rerank_weight` /
  `prior_weight` / `column_desc_budget`。`--rerank-weight` / `--prior-weight` 只换
  排序权重、不重建缓存也不联网，可以直接扫档位；`--column-desc-budget` 则要
  与建缓存那次一致。注入式假缓存要用 `--provisional`，报告会把门槛写成
  「未判定」，不会伪报 90%。
- **当前状态（2026-12-09，改成归一化加权后）**：配置迁到 `config.local.md`，
  第一次建索引因 `LLM_EMBED_MODEL` 与新服务不符报 HTTP 404（`/v1/models` 只列
  `bge-m3`），对齐模型名后真实 `--mode index` 成功；缓存后来一直没重建
  （语料与端点没变，`corpus_sha256` 不变）。此前 rerank 分**覆盖**融合分，
  实测 14/31 = 45.2%；现在 [retrieval.py](retrieval.py) 把字面 / 向量各自归一化
  后相加，再叠加 0.5 × 候选内归一化的 rerank 分，`recall.py --rerank-weight 0.5`
  重跑：**31 题 24/31 = 77.4%，仍不通过 90% 门槛**；200 题复核
  157/200 = 78.5%（原 131/200 = 65.5%）；model micro 34/43 = 79.1% 与
  181/232 = 78.0%。权重扫描 0~3.0 显示 0.25~0.5 是平台区（官方都 77.4%），
  再往上加权反而掉到 64.5% 以下；粗召回上限 29/31 = 93.5% 没变，漏项仍
  集中在 `dwd_device_history_track_di` 等少数表，瓶颈还是「把候选压到 12 张」
  的排序信息。历史诊断见 [迭代 3 第二步检索分析报告](../docs/迭代3第二步检索分析报告.md)，
  最新数字见 [迭代 3 第二步召回评测](../docs/迭代3第二步召回评测.md)。
  按「召回率不够就调检索，别急着往下走」：调排序不必重建缓存，改完直接重跑
  上面第 2 步；**门槛不过不录制 `--context select` 的 LLM**，也没有写
  「select 更好 / 更差」的结论。
- **当前状态（2026-12-09 清单频次先验后）**：用同一份**旧截断语料的真缓存**
  （`1935643…`，纯读盘复算、没联网）扫描 alpha：0 / 0.25 / 0.5 / 1.0 / 2.0 / 3.0
  对应官方 77.4% / 80.6% / 90.3% / 90.3% / 93.5% / 93.5%，复核
  78.5% / 83.5% / 85.5% / 86.5% / 91.0% / 93.5%（复核与先验同源，只作同分布
  参考）。默认 alpha=1.0 下官方 28/31 = 90.3%（首次触到门槛）、复核
  173/200 = 86.5%，阶段消融 `+rerank` 77.4% → `+频次先验` 90.3%，官方漏项
  9 → 5 条且 `dwd_device_history_track_di` 不再漏；alpha≥2 到粗召回上限
  29/31 = 93.5%，但更偏高频表、过拟合标注风险更大，故默认仍取 1.0 作起点。
  全套 `pytest -q` 259 passed；没有录制 LLM、没有新增磁带 / trace。
- **当前状态（2026-12-09 宽表语料压缩 + 缓存重建后）**：备份旧真缓存到
  `E:/tmp/iter3-index-1935643-backup.json` 后，用 `--mode index --column-desc-budget 800`
  （唯一联网步骤，经单独确认执行）重建 `retrieval/index.json`：170 份语料 /
  1024 维 / 200 题 / 12121 个 rerank 分，最长文档 5496，
  `corpus_sha256` `edf9b91f…`，与当前语义层重算一致；缓存不含端点 URL / 密钥 /
  时间戳。`--rerank-weight 0.5 --prior-weight 1.0 --column-desc-budget 800`
  重跑第 2 步后，[召回评测](../docs/迭代3第二步召回评测.md) 实测**官方集
  29/31 = 93.5%（过 90% 门槛）**、model micro 40/43 = 93.0%；200 题复核
  179/200 = 89.5%（209/232 = 90.1%），但复核与先验同源**不构成独立验证**。
  阶段消融 `+rerank` 64.5% → `+频次先验` 90.3% → `+桥接` 93.5%，官方漏项
  3 条（`dim_app_id_info` 2、`dwd_device_app_all` 1）；alpha 消融 0 → 67.7%、
  0.5/1.0 → 93.5%、2.0/3.0 → 96.8%（默认仍取 1.0 作起点）。报告逐字节稳定；
  全套 `pytest -q` 264 passed；`cassettes` 10 份、`traces` 9 个 run 一个未动。
  门槛过了但**没有录制 `--context select` 的 LLM**、没有写「select 更好 / 更差」
  的结论；要录制仍需新的 `--run-id` 并单独确认（上面的第 3 步命令已带
  `--column-desc-budget 800`）。
- **当前状态（2026-12-09 新题独立验收后）**：新增 [40 道文本新题](../cases/iter3_holdout_questions.json)
  （24 直述 / 4 转述 / 4 多表 / 8 业务转述）与逐题 gold、依据、理由，题目没参与
  语义层补写也没参与先验统计；用中文二元组 Jaccard / 包含率对 200 题清单、31 题
  官方集、s2gs 源问题、缓存题目比对：完全相同 0、子串 0、超阈值重合 0，最高
  Jaccard 0.2353。新题不在缓存里会静默降级，故经单独确认**只为这 40 道题**调内部
  embed（2 批）/ rerank（40 次）补分，在内存里扩 `question_vectors` /
  `rerank_scores`，`retrieval/index.json`、磁带、trace 一个字节没动。完整 5 阶段
  链路 **38/40 = 95.0%（过 90% 参考线）**、micro 42/44 = 95.5%，先验关同为
  95.0%，粗召回上限 40/40；业务转述 6/8 = 75.0% 是短板，涉及先验外的 26 题
  24/26 = 92.3%，alpha 3.0 退化到 92.5%。**口径边界**：gold 与语料同为语义层
  元数据，是闭卷合成留出集而非外部人工标注基准；直述题偏易，95% 主要证明链路
  可用且没因先验退化。新增 `repair_lab/holdout.py` + 6 条离线测试，全套
  `pytest -q` **270 passed**；cassettes 10 / traces 9 未动，新产物不含 URL / 密钥 /
  时间戳。**仍未录制 `--context select` 的 LLM**，录制需新 `--run-id` 并单独确认。
  完整数字见 [独立验收报告](../docs/迭代3第二步独立验收.md)。
- **当前状态（2026-12-10 select 上下文去重后）**：纯离线重测当前 800 预算真缓存上
  231 题（31 官方 + 200 复核）的 `--context select` 上下文：`render_retrieved_context()`
  原来把每个列名写两遍（`columns:` 清单 + 每个非富信息列一行 `列 <名>`），中位数
  **17,767** 字符、select/rich = 1.543。本轮只删掉后一类重复行：列名全留在清单里，
  「其余列除非问题里提到，否则只留列名」不变，主键 / JOIN 键 / 题中提到列的完整说明
  不变；改完中位数 **13,464**（−24.2%）、均值 13,640.2、最小 5,616、最大 30,711、
  select/rich = **1.169**，仍高于 rich 的 11,513（231 题里只有 86 题比 rich 短），
  「省 token」目标**未完全达成**。剩余成本是每题 12.4 张表的 model 级说明（约 3,562
  字符）、413 个列名（约 4,792）与 47.8 个富信息列（约 4,724）；再压要动选表数或
  说明字段，与「宁可多挑几张，别漏」冲突，本轮没动。改动只在
  `repair_lab/retrieval.py` 的渲染函数与 1 条新增离线测试（锁住「非富信息列只出现
  一次」），召回逻辑 / `retrieval/index.json` / 磁带 / trace / `prompts/` 模板一字未
  动，全套 `pytest -q` **271 passed**、[召回评测](../docs/迭代3第二步召回评测.md)
  重跑逐字节一致（4,798 字节 / `a6fa83f3d17a`）。**这改变了 `--context select` 的
  prompt 文本**，未来录制仍需新 `--run-id`；LLM 录制按原约束仍需单独确认，本轮没
  调用任何 LLM，也没有「select 更好 / 更差」的结论。详见
  [检索分析报告](../docs/迭代3第二步检索分析报告.md) 与
  [代码讲解](../docs/迭代3第二步代码讲解.md) 的 12-10 横幅。
- **当前状态（2026-12-10 select 录制完成后）**：按用户「录制 --context select 并生成报告」，用新
  `--run-id official-2026-12-10-gen-select` 真实录制一次（参数与上面第 3 步一致），59 行磁带
  `85290511b187…` / 1,441,207 字节、95 份 trace，离线回放除 manifest `mode` 外逐字节一致。
  新增 [select 对照分析报告](../docs/迭代3第二步select对照分析报告.md)：对 `gen-names` /
  `gen-rich` 两组基线做关键要素、闭环、成本与差额判读，结论**负向** —— 208/372（219 / 255）、
  四项全中 24/93（12 / 27）、`final_ok` 88/93、第 1 轮选表 21/31（25 / 29）、prompt 总字符
  923,887（`rich` 的 1.59 倍）；对 `rich` 0 正 / 35 负 / 58 平，29/31 = 93.5% 的召回门槛没
  转化成生成质量，10 道第 1 轮漏表里 7 道带了名字相近的非 gold 表。5 条失败 trace 全是自连接
  `validation/unsupported_syntax`（A 档修好、B/C 没修好）。**不写「select 更好」**，也不是
  因果结论；`retrieval/index.json`、`prompts/`、检索代码、旧磁带 / trace 一字未动，
  全套 `pytest -q` **271 passed**，cassettes 11 / traces 10（只新增本次 run）。
- **当前状态（2026-12-10 公平模式三档重录完成后）**：按单独确认，用三个新 `--run-id`
  `official-2026-12-10-fair-{names,rich,select}` 各真实录制一次（命令同第 3 步，只加
  `--fair-context`），三档共用 12–13 张检索表、都不带规则全文、反馈同口径，只差信息详略；
  三条磁带 `c12328c52846…` / `23d45af4626f…` / `2c962f052dee…`，各 95 份 trace，离线回放
  除 manifest `mode` 外逐字节一致。新增 [公平对照分析报告](../docs/迭代3第二步公平对照分析报告.md)：
  关键要素 182 / 198 / **211** / 372，四项全中 9 / 15 / 24，`final_ok` 83 / 91 / 88，第 1 轮
  选表 16 / 20 / 22（每题 31），`rich` 的 prompt 总字符 3,471,207 是 `select` 的 3.73 倍。
  这是 31 题塌缩后的一次观测对比，**不写因果或优劣定论**（重复录制 / 统计检验留给后续轮次）；
  代码、`prompts/`、`semantic_schema/`、`retrieval/index.json`、旧磁带 / trace 一字未动，
  全套 `pytest -q` **276 passed**，cassettes 14 / traces 13，召回评测重跑逐字节一致。
- **当前状态（2026-12-10/11 阶段 A + B + C：值域送达 + 三档重录 + 把尺子补齐）**：
  按「先修信息送达、再一起重录、最后补统计」三段执行，每段独立记录、**判据口径一字未改**。
  阶段 A（纯离线）加了 `--value-domain-columns` 开关（上面那条），逐题核验报告
  [值域送达核验](../docs/迭代3第二步值域送达核验.md) 实测 **31/31 题无缺口**（已选中的
  正确表，其分区列 / 地理层级列富信息一律进了 select 上下文；用户点名的 `dt` /
  `country` / `province` 三列口径应送达 26 题、缺口 0），同时如实披露 31/31 题里
  仍有干扰表带上了值域样例、体积 14,373 → 16,709 字符（同表集合的 `rich` 中位 66,147）。
  阶段 B（真调内部 LLM，单独确认后执行）三档各换 3 个新 `--run-id` 独立重录
  `official-2026-12-10-vd-{names,rich,select}-r{1,2,3}`，共 9 份磁带 / 9 个 trace 目录
  （95 份 trace / run），逐份离线回放除 manifest `mode` 外逐字节一致；旧 6 条磁带
  （含 12-08 两条、`gen-select`、公平三条）指纹一个未变。记录下来的事实是
  **同档三次重复之间 prompt 与回答逐字节相同**，且 `names` / `rich` 两档的磁带与
  12-10 公平批次**逐字节相同**（`c12328c5…` / `23d45af4…`）—— 即该开关确实只动
  `select` 档。阶段 C（纯离线）新增 `repair_lab/paired_stats.py` 与报告
  [阶段 C 尺子补齐](../docs/迭代3第二步阶段C尺子补齐.md)：独立单位是**题**（31）
  而不是观测（93），比例给 Wilson 95%、题级均值与成对差给按题 bootstrap 95%
  （B=10000，种子 20261210），三档两两做**成对**比较 + 精确符号检验，负向对照做了
  注入缺陷的 `broken_sql`（28 对判等价 0）与跨题互判（910 对真对照判等价 0）；
  「干扰题漂移」需要 `distractor_sql`，官方集**没有这个字段**，按约定标**未实现**，
  不造题、不拼接。`select` 档本轮关键要素 201/372（四项全中 18/93、`final_ok` 93/93、
  T3 3/93 → 12/93），与旧 `fair-select` 的 211 / 24 / 88 / 9 是**一次确定性对照、
  不是因果结论**，不写「值域锚列更好或更差」。**本轮之前的历史数字不可直接比**：
  200 题清单版本不同（`gen-select` 是 `4157c4c1…`，本轮 `5ded2394…`）、select 档
  上下文不同、且当时 `cases/s2gs_official.json` 与 `s2gs.md` 正处在一次未记录的
  修订状态。这一条**在下面「R-018 收口」一节里已经澄清**：那次修订被显式重做，
  收口前的版本冻结成了归档快照。
  `sql_compiler/`、`semantic_schema/`、四份 `prompts/`、`retrieval/index.json`
  与检索参数一字未动，全套 `pytest -q` **333 passed**。
- **当前状态（2026-12-11 R-018 收口：把标准答案对齐业务规则）**：语义层规则 R-018 写明
  `dwd_trace_di`「已停止更新」、与 `dwd_device_history_track_di` 加 `type='gps'` 等价、
  「不应再作为默认选表」且没有 `ts` 列，而官方 31 例里 **S2-20 / S2-21 / S2-28** 的
  `fixed_sql` 仍在用它 —— 判分锚点与业务规则互相矛盾，也是历轮报告里反复标注的
  「R-018 口径冲突」。当前 [200 题清单](<../200道问题SQL清单-修订.md>) 已把这 14 道 SQL
  改成主力表（`dwd_trace_di` 出现 **0** 次），**权威标准答案这一侧本来就是自洽的**。
  本轮按显式一轮把这 3 例对齐到清单口径 Q15 / Q16 / Q49：S2-20 / S2-21 去掉那个
  `g` 从头到尾没被引用的 `JOIN dwd_trace_di g ON t.aoi_id = g.aoi_id`，S2-28 改用主力表
  并加 `` `type`='gps' ``；因为 `fixed_sql` 变化幅度大，`broken_sql` / `feedback_json` /
  `expected_physical_sql` / `repair_zone` / `hint_targets` / `invariants` / `trap`
  **一并重造**（feedback 与 physical 都由编译器实测生成，不是手写），即「重造这 3 道题」
  而不是只换表名。**收口前的标准答案逐字节冻结**在
  `cases/archive/s2gs_official.r018-unclosed.json`（指纹 `a5169b19…`，等于 21 个
  `official-*` run 的 `cases_sha256`）—— 于是**历史一条都不用重录**：历史回放与冻结
  守护改读快照（`--cases cases/archive/…`），`--start broken` 那条磁带不会 CassetteMiss，
  四份冻结指纹（`BASELINE_TREES` / `GRADE_DIGEST` / `VERDICT_DIGEST` / T3 元组）一个不改；
  另加一代新基线 `POST_R018_TREES` 守新标准答案。**判据一字未改**：`t3.judge()` 的
  归一规则、三条 `status`、等价率定义、≥80% 线全不动 —— **收口改的是标准答案，不是尺子**
  （`GRADE_DIGEST` / `VERDICT_DIGEST` 仍然逐值相等就是机器证据）。离线实测的影响：
  拿新标准答案判这三条磁带末轮 SQL，**T3 裁决一条都没翻转**（0/108 → 0/108），
  四要素分 120 → 204 / 432（旧标准答案其实一直在扣规则正确写法的分 —— 这是
  **披露出来的后果，不是收口的理由**）；官方集检索全命中 **29/31 不变**，
  首轮选表命中 16 → 18（`names`）。顺带发现并如实记下：官方 31 题的 `fixed_sql` 去重后
  只有 23 段（6 组题共享同一段 gold）。诊断层把 `R018_CASES` 从手写常量改成**由 cases
  现推**（`t3_diagnosis.r018_cases()`），收口后对新标准答案自然是空集、对快照仍是那 3 题。
  报告口径分两代：**对已录制批次的重算**（T3 说明 / T3 扣分归类 / 阶段 C）读快照，
  避免「四要素分用旧答案、T3 裁决用新答案」的混基线；**对当前标准答案的判断**
  （值域送达核验 / 召回评测）读新 cases。收口前的一切数字统称
  **「R-018 未收口基线」**，不与收口后的数字直接比。`cases/` 两个文件、`s2gs.md`、
  `t3.py` / `t3_diagnosis.py` 的报告文字与新增守护之外，`sql_compiler/`、
  `semantic_schema/`、`prompts/`、`retrieval/index.json`、检索参数一字未动；
  全套 `pytest -q` **342 passed**。
- **当前状态（2026-12-11 清单二次更新后：同步 + 重建缓存 + 语义层按代归档）**：
  这一天清单被改了两次。第二次（15:1x）改到的题：**S2-01 题面与 SQL 的 `ip_scene` → `scene`**、
  **S2-11 题面**、**Q11 的 `dim_did_info_parquet` → `dim_did_info_kudu`**（S2-10 / S2-14 / S2-17
  三例的标准答案随之换表名；两张表**列清单逐列相同**，只换名字；三例各自注入的错误类型
  一个没变，`expected_physical_sql` 由编译器重出；S2-17 的 `feedback_json` 变了 ——
  `available_relationships` 从空变成列出 `dwd_trace_di_dim_did_info_kudu` 那条边，
  它的两条锚点原文断言的是「parquet 没有登记关系边」、已成假命题，按新 hints 原文改写）、
  **Q30 的 gold**（`dim_did_info_parquet` → `dim_did_info_kudu`，`_parquet` 从此不再出现在
  任何 gold SQL 里 → 频次先验支持表 **48 → 47**）。`_kudu` 在语义层里有登记关系边、metrics
  文档也登记它，`_parquet` 一条边都没有 —— 与 R-018 同类，以清单为准收口。
  `cases/s2gs_official.json` 与 `s2gs.md` 三段案例、§1.3 与附录 A 统计已同步（200 题编译基线
  仍是 **176/24**，Q30 修好后不再多出拒绝项）。**检索缓存已重建**（唯一联网步骤）：
  `corpus_sha256` `edf9b91f…` → `b9e5606d…`、缓存指纹 `04d5f0a2…` → `f6b6c1e5…`，
  旧缓存归档到 `docs/archive/retrieval-index-2026-12-09.json`（历史磁带记的就是它）。
  **语义层也按代归档**到 `docs/archive/semantic_schema-2026-12-11/`（`ea41b75c…`）——
  教训是：那一刻之前的那代层（`5aef8f24…`）**被就地改掉且没有留档，已不可复现**。
  两代渲染基线 `BASELINE_TREES` / `POST_R018_TREES` 改按**归档层**重算（值已更新），
  它们守的「开关默认关时默认路径逐字节稳定」从此与活层怎么改无关。历史回放的现状被
  显式断言在 `tests/test_semantic_equivalence.py`：`official-2026-12-08-unified`
  （`--start broken`、`--context names`）**仍能回放**，只差 manifest 的 `semantic_root_sha256`
  （输入指纹）；`fair-*` / `vd-*` 那批 `--fair-context` 的**不可回放**（选表由缓存决定，
  缓存与层都换过 → `CassetteMiss`），没有假装通过。报告重跑：[值域送达核验](../docs/迭代3第二步值域送达核验.md)
  （31/31 不变，S2-10/14/17 的 gold 表已换成 kudu）、[召回评测](../docs/迭代3第二步召回评测.md)
  （官方集 29/31 不变、复核 178/200）；T3 说明 / T3 扣分归类 / 阶段 C 读快照重算，不受影响。
  全套 `pytest -q` **350 passed / 1 failed** —— 唯一那条红是并行那一轮
  `tests/test_thinking_ab.py::test_deliverable_report_matches_regeneration`（它的报告要按新基线重跑）。

新题验收的用法（补分只为新题调用内部端点，其余纯读盘；报告不带时间戳）：

```bash
.venv/Scripts/python.exe -m repair_lab.holdout \
  --holdout cases/iter3_holdout_questions.json \
  --index retrieval/index.json --cases cases/s2gs_official.json \
  --questions 200道问题SQL清单-修订.md --semantic-root semantic_schema \
  --top-n 12 --rerank-weight 0.5 --prior-weight 1.0 \
  --column-desc-budget 800 --out docs/迭代3第二步独立验收.md
```

## 两轮生成与规则全文（两个默认关开关，2026-12-15）

- `--two-round`：默认**关**。打开后一次 run 分两轮：第一轮把现役 generate prompt 的
  末句任务指令换成显式选表措辞（前文逐字节不变），只输出 `- <语义表名>: <一句理由>`，
  白名单只取该题 prompt 的 `- model <name>` 行；第二轮只给选中表的完整富信息再写 SQL，
  编译失败仍走原有反馈配置闭环。第一轮事实记在**新字段** `trace['table_selection']`
  （含 `call_status` / `status` / `invalid` / `malformed`），`context_models` 仍是送达集合、
  `rounds` / `final_ok` / 既有判分含义不变；磁带多一个 `select` 角色（Call 与档无关，
  各档共享）。
- `--rules-full`：默认**关**，与 `--two-round` 相互独立。打开后第二轮（或普通路径）
  附整篇 20 条业务规则全文，不做按题检索或裁剪；本轮录制不打开、也不做规则开/关对照。
- **档集合可配置，复核侧自动适配**：`--config` 给哪个档（或 `all`）就录哪个档，
  `cli.py` 把档列表传给 `write_run()` 并写进 `manifest.configs`；本次录制用 `--config C`，
  换档只改 `--config`，无需改代码/复核口径。复核表 / 两份报告 / 录制后自检的「按档」
  循环、计数、塌缩、表头与观测数都取**两臂 manifest.configs 的交集**（主档有 'C' 取 C，
  否则取第一个档），不存在于 manifest 的档目录不参与读数，不写死档数。
  select / generate 的 Call 的 config 恒为 None、round 恒为 1、磁带 key 不含 config，
  录 1 档还是全档这 198 + 198 = 396 次调用都不变；档数只影响 repair（按档分 key）。
- **默认关路径逐字节不变**：prompt / trace / manifest / 既有判分数字 / 历史磁带回放都与
  开关加入前一致（`two_round_selfcheck` 现场重算 198 题首轮 prompt、六个指纹、
  现役磁带 384 行参数唯一性、默认关 replay 596 份产物、历史臂回放）。
  打开开关会改 prompt，正式录制必须换新 `--run-id` 且单独确认；`top_p` /
  `max_tokens` / `disable_thinking` 不进磁带 key，不能复用现役磁带。

离线自检与产物入口（纯读盘，不联网、不判分）：

```bash
.venv/Scripts/python.exe -m repair_lab.two_round_selfcheck \
  --cases cases/es2_official.20261214.json \
  --active-run traces/official-2026-12-14-es2-20261214-list-top20-r03-nothink-select-r1 \
  --prior-questions '200道问题SQL清单-20261214.md' --replay-out <项目外临时目录>
.venv/Scripts/python.exe -m repair_lab.es2_paired_review \
  --active-run <现役 run 目录> --current-run <两轮 run 目录>       # 复核表 + 成对报告
.venv/Scripts/python.exe -m repair_lab.es2_exec_review \
  --active-run <现役 run 目录> --current-run <两轮 run 目录>       # 执行等价逐题结果
```

详见 [两轮生成录制说明](../docs/es2_两轮录制说明.md)；这份说明登记固定参数、
放行清单与异常原则，**录制本身尚未执行**。

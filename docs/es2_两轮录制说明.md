# 两轮生成（显式选表 → 写 SQL）录制说明

> **状态：放行前。尚未录制，没有新磁带 / 新 trace / 新复核表。**
> 本文是单次录制的参数与产物口径登记，不是测评结论；录制须单独确认再跑。
> 不含端点、密钥或凭据取值，不写运行时间戳。

## 1. 这次要录什么

- **run-id**：`official-2026-12-15-es2-20261214-list-top20-r03-nothink-select-r1-two-round`
  （全新 run-id，不与现役臂共用）
- **磁带**：`cassettes/official-2026-12-15-es2-20261214-list-top20-r03-nothink-select-r1-two-round.jsonl`
  （确认不存在 / 为空才起录；不复制、不预置、不复用 `cassettes/official-2026-12-14-es2-20261214-list-top20-r03-nothink-select-r1.jsonl`）
- **trace**：`traces/<新 run-id>/<档>/<题号>.json`（本次 `--config C` → C 档 198 份；
  档集合以 `manifest.configs` 为准，装置可跑任意档 / `--config all`）
- **复核表与报告**：`docs/es2_两轮成对复核表.xlsx`、`docs/es2_两轮成对对照报告.md`、
  `docs/es2_两轮执行等价逐题结果.md`（复核表按惯例落 `docs/`，不另起外挂目录）
- **现役对照臂**：`official-2026-12-14-es2-20261214-list-top20-r03-nothink-select-r1`，
  `manifest.configs == ['A','B','C']`（594 份 trace + manifest + summary = 596 产物），
  磁带 384 行 = 198 generate + 186 repair，round 分布 1:198 / 2:105 / 3:45 / 4:36。
- **档集合可配置**：`--config` 给哪个档（或 `all`）就录哪个档，`cli.py` 把档列表传给
  `write_run()` 并写进 `manifest.configs`；本次录制用 `--config C`。复核 / 自检侧按
  **两臂 manifest.configs 交集**自动适配，换档只改 `--config`，无需改代码/复核口径。

## 2. 固定参数（与现役臂逐项一致）

- 评测集：`cases/es2_official.20261214.json`（198 题，`cases_sha256=74c356c1…`，
  归档快照 `cases/archive/es2_official.20261214.json` 已登记）
- 模型 `Qwen3-32B-GPTQ-Int4`、temperature `0.0`、top_p `1.0`、max_tokens `8192`、
  `top_p` / `max_tokens` / `disable_thinking` 不进磁带 key
- 关 thinking 由 shell 显式设 `LLM_DISABLE_THINKING=1`；代码默认 `disable_thinking=False`
- 端点凭据按项目惯例从两个 `LLM_*` 环境变量读，由
  `repair_lab.run_with_readme.inject()` 注入，只走 HTTP 头、不进任何产物
- `--context select --fair-context --value-domain-columns --rounds 4 --start generate`
  `--dialect hive --emit catalog`，**未加 `--grade`**
- 检索参数：`--top-n 20 --rerank-weight 0.3 --prior-weight 1.0 --column-desc-budget 800`
  （默认值，不进 manifest options）；`--prior-questions '200道问题SQL清单-20261214.md'`
  （`prior_questions_sha256=a9c6f7d5…`）；缓存 `retrieval/index.json`（`retrieval_index_sha256=0f746eaf…`）
- **唯一新增开关 `--two-round`**；`--rules-full` 保持默认关、本轮不开。
  规则全文一律不进 prompt；不做规则开/关对照。

**除「一轮生成 vs 两轮生成」外不得有第二个差异**：不换模型、不换端点、不改温度、
不改 gold / cases / 语义层 / 检索参数 / 缓存 / prompts / 编译器 / 既有判据。

## 3. 两轮臂的口径

1. 第一轮：把现役 generate prompt 的**末句任务指令**换成显式选表措辞，前文逐字节不变；
   模型只输出 `- <语义表名>: <一句理由>`，不写 SQL。白名单只取该题 prompt 的
   `- model <name>` 行，白名单外的表名排除并记录。首段仍写「请只输出一条 Hive SELECT
   语句」——这是「只改末句」硬约束的必然结果，不为此微调 prompt。
2. 第二轮：只给第一轮选中表的完整上下文（列清单、列说明、样本值、分区列、值域信息）
   再让它写 SQL；末轮 SQL 仍在 `rounds[-1]`，修复轮次沿用现有反馈配置（按实际档名取）。
3. 第一轮事实记在**新 trace 字段 `table_selection`**（`models/reasons/status/invalid/
   malformed/lines/allowed_count/llm/call_status`），不改写 `rounds` / `final_ok` /
   `context_models` / 既有判分字段含义。`--fair-context` 下 `context_models` 仍是**送达集合**，
   不是第一轮选中的表。
4. 磁带新增 `select` 角色：`Call('select', None, case_id, 1, first_prompt)`；两次调用的
   `config` 都是 `None`、`round` 都是 1、`role` 不同，故 key 不撞且各档共享前两次调用
   （是复用，不是同题同 prompt 跑第二遍；录 1 档还是全档，这 396 次调用都不变）。
   档集合只影响 `Call('repair', config, ...)`（按档分 key）。`llm.py` / 磁带语义未改。

## 4. 放行清单与调用量

录前确认（实现与离线自检已完成）：`python -m repair_lab.cli --help` 两个开关存在且默认关；
`two_round_selfcheck` 九项 PASS；`pytest -q` 的既有红灯如实列出、无新增红灯；
`git status --short` 里没有 gold / 语义层 / 检索 / prompts / 历史磁带的本轮改动。

**真调用量**：≥396 次（198 select + 198 generate）+ 修复轮按现有逻辑走。
396 次与档集合无关（select / generate 的 Call 与档无关、磁带 key 不含 config），
档数只影响修复轮（现役臂三档合计 186 次；理论上限 396 + 198 题 × 档数 × 3 轮，
本次单档 C = 990）。不把跨档共享的 select/generate 当成可省的多余调用。
录完以磁带实际行数与角色分布如实报，不重试、不补样本、不重复录制。

```bash
cd /e/trae_projects/data-query
LLM_DISABLE_THINKING=1 PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record \
  --run-id official-2026-12-15-es2-20261214-list-top20-r03-nothink-select-r1-two-round \
  --config C --cases cases/es2_official.20261214.json --prompts prompts \
  --cassettes cassettes --out traces --semantic-root semantic_schema \
  --dialect hive --emit catalog --start generate --rounds 4 \
  --context select --fair-context --value-domain-columns \
  --top-n 20 --rerank-weight 0.3 --prior-weight 1.0 \
  --prior-questions '200道问题SQL清单-20261214.md' --column-desc-budget 800 \
  --two-round
```

换成 `--config A` / `--config B` / `--config all` 时录制与复核链路无需再改代码：
档集合由 manifest 记录，复核 / 自检按两臂交集自动适配。本次命令是 `--config C`。

## 5. 录完要补记的机器证据（当前为空，不预填数字）

- 新 manifest 的六个输入指纹与现役逐项相同；`options` 只多 `two_round: true`、无 `rules_full`；
  `case_ids` 顺序 198 题一致。
- 新磁带 `model/temperature/top_p/max_tokens/disable_thinking` 唯一值，
  `disable_thinking` 分布全 True；`select` / `generate`(round 1) 每题各一次；
  `round` 与 `role` 分布如实列出。
- 本次 `traces/<新 run-id>/C` 198 份，`manifest.configs == ['C']`（若换档或
  `--config all`，则 `manifest.configs` 里每个档各 198 份），`table_selection` 齐全；
  复核 / 自检只比两臂 `manifest.configs` 的**交集**档，不存在的档目录不参与读数；
  复核表 `对照表` 页 `max_row == 199`（按题 198 行 + 表头 1 行，不因档数变化）、
  留白「人工判断」「备注」；
  执行等价逐题表按题 198 行、`match/mismatch/cannot_run` 计数之和 == 观测数。
- 成对报告 §1 两臂 manifest 逐项对比、`net = 救回 − 修坏`、分层表现与漏/错表 Top10；
  两份报告的「按档」表头 / 计数 / 塌缩段按实际档集合动态生成，单档时明写无跨档塌缩；
  **不许只报救回数**；单次成对描述性对照，不作因果结论。

## 6. 异常原则与已知边界

- 异常 / 截断 / 解析失败 / 抛错如实记题号、按未命中入分母，不重试、不补样本；
  `_safe_complete()` 只记异常类名，端点 URL 之类的字符串不进 trace / 磁带。
- 已知边界（不补救）：record 模式真调用抛错时 `Cassette.complete()` 不落磁带行，
  该臂自身 replay 会对该 key 报 `CassetteMiss`；不改 `llm.py` / 磁带语义，按题号如实记录。
- 两轮臂 trace 体量随档数线性变化（第一轮 24.7k 字符 + 第二轮 rich 上下文 × 档数 ×
  198 份），不优化落盘口径；本轮不因分数好看或难看调 prompt / 检索 / 达标线。
- 执行等价判据复用 `exec_lab.judge.judge_case()`，结果进**新报告的并列列**，
  不写回 `trace['grade']`、不进 prompt / 磁带 key、不替换既有判据；
  本地库 `data/local_sample/aw_hive.duckdb` 只读挂载，库文件与敏感配置不提交进仓库。

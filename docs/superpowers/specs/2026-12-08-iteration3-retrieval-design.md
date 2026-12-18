# 迭代 3 第二步设计：检索式上下文与 90% 召回验证

> 日期：2026-12-08
> 状态：用户已确认关键设计选择（验证集、端点不可用时的推进方式、端点配置位置）；代码与离线链路已实现并验证，真实索引因 bgem3 返回 HTTP 502 未建成，召回门槛未判定
> 来源：用户「开始第二步吧」及端点信息、[迭代 3 从问题到 SQL 对照分析报告](../../迭代3从问题到SQL对照分析报告.md)、
> [第一步 + 第三步设计](2026-12-08-iteration3-rich-context-key-elements-design.md)、
> [repair_lab/README.md](../../../repair_lab/README.md)、[200道问题SQL清单-修订.md](../../../200道问题SQL清单-修订.md)。
> 提交：本仓库不是 git repo，跳过（与前三份 spec 一致）。
> **后续状态（2026-12-09）**：配置迁到 `config.local.md`、`LLM_EMBED_MODEL` 对齐成 `bge-m3` 后真索引已建成；31 题门槛实测 14/31 = 45.2% 不通过、200 题复核 65.5%，按停止规则停在调检索。真结果与诊断见 [迭代 3 第二步检索分析报告](../../迭代3第二步检索分析报告.md)。本文件正文的「502 / 未建成 / 未判定」是 12-08 当时的状态记录。
> **后续状态（2026-12-09 归一化加权改动后）**：按用户「不让 rerank 覆盖融合分」，`select_models()` 改成字面 / 向量各自归一化后相加，再叠加 `rerank_weight`（默认 0.5）× 归一化的 rerank 分；`--rerank-weight` 从 CLI 与 `recall.py` 透传。同一份缓存重跑 [召回评测](../../迭代3第二步召回评测.md)：24/31 = 77.4%、200 题 78.5%，门槛仍未通过，继续停在调检索、未录制 LLM。本文件正文的精排细则（D6）是改动前的口径记录。
> **后续状态（2026-12-09 取消语料截断后）**：`build_documents()` 不再截 800 字符，19 份长语料保留全文（最长 8235 字符），`corpus_sha256` 变为 `046a5d4…`；现有缓存指纹不符，需 `--mode index` 重建后重跑评测。本文件 §5「语料文档…定长上限」是改动前的设计记录。
> **后续状态（2026-12-09 清单频次先验后）**：新增可开关的 `'prior'` stage 与 `prior_weight`（alpha，默认 1.0），把 200 题清单 gold 表频次归一成 `prior = freq / max(freq)` 后在候选集内按 `融合分 + 0.5×归一化 rerank 分 + alpha×prior` 打分；`--prior-weight 0` 或去掉 stage 可关，`--prior-questions` 指明来源清单。这是「用已有标注调检索」，不是新模型，不新增端点或依赖；**200 题复核的 gold 与先验同源，打开先验后不构成独立验证**（代码注释、[召回评测](../../迭代3第二步召回评测.md) §7、报告均注明）。同一份旧缓存上 alpha=1.0 得官方 28/31 = 90.3%、复核 86.5%（仅同分布参考），alpha≥2 到 93.5% 粗召回上限；缓存仍与当前语料指纹不符，需 `--mode index` 重建再评测，未录制 LLM。本文件 §2 D6 / §5「精排」描述的是改动前口径。
> **后续状态（2026-12-09 宽表语料压缩 + 缓存重建后）**：新增**语料口径开关** `--column-desc-budget`（默认 800、`WIDE_DOC_THRESHOLD=2000`、`-1` = 不压缩全文、`0` = 不留宽表列说明）：只对 5 份 >2000 字符的宽表，按未压缩全文语料的 IDF 价值挑列说明装进预算，列名全留、其余 165 份一字不动；最长 8235 → 5496、全语料 103333 → 94898，字面 top-40 gold 覆盖不变。它**只改检索语料与 `corpus_sha256`**，不改 `render_retrieved_context()` / 列裁剪 / 四份 prompt；改预算等于改语料，必须重建缓存，`--mode index` / `recall` / `--context select` / `load_index()` 第二道指纹关卡要用同一个预算，[召回评测](../../迭代3第二步召回评测.md) §7 记下 `column_desc_budget`。token 集合先 `sorted()` 再求和以消除 `PYTHONHASHSEED` 影响（跨进程语料逐字节一致，新增子进程测试锁住）；不新增端点、模型或依赖。旧真缓存已备份到 `E:/tmp/iter3-index-1935643-backup.json`，按单独确认执行唯一联网步骤 `--mode index --column-desc-budget 800`（第一次重建因确定性缺陷作废，修复后重建第二次），新缓存 `corpus_sha256=edf9b91f0251…`、170 文档 / 1024 维 / 200 题 / 12121 个 rerank 分。当前口径实测官方 **29/31 = 93.5%（首次过 90% 门槛）**、复核 179/200 = 89.5%（与频次先验同源，不构成独立验证；见 [检索分析报告](../../迭代3第二步检索分析报告.md) 顶部横幅与[召回评测](../../迭代3第二步召回评测.md)）；阶段消融 `+rerank` 64.5% → `+频次先验` 90.3% → `+桥接` 93.5%，alpha 2.0/3.0 到 96.8% 但默认仍 1.0，官方漏项 3 条。报告逐字节稳定、全套 `pytest` **264 passed**、cassettes 与 traces 未动、新缓存与自动生成的召回评测不含 URL / 密钥 / 时间戳；门槛虽过，**仍未录制 `--context select` 的 LLM**、未写效果结论，录制需新 `--run-id` 并单独确认。本文件 §5「语料文档…定长上限」、§7「253 passed / 502 / 未判定」都是改动前的记录，不覆盖本横幅。

> **后续状态（2026-12-09 新题独立验收后）**：按「用一批没参与补写/先验构造的新题验收」，新写 [40 道新题](../../../cases/iter3_holdout_questions.json)（24 直述 / 4 转述 / 4 多表 / 8 业务转述），gold 由 `semantic_schema/` 元数据现写现标并附依据与理由；与 200 题清单 / 31 题官方集 / s2gs 源问题 / 缓存题目做中文二元组 Jaccard 与包含率核对：完全相同 0、子串 0、超阈值重合 0，最高 Jaccard 0.2353。新题不在缓存里会静默降级（零向量 + 跳过 rerank），故按单独确认**只为这 40 道题**调内部 embed（2 批）/ rerank（40 次）补分，在内存里扩 `question_vectors` / `rerank_scores`，**没覆盖 `retrieval/index.json`**、没写磁带 / trace。完整 5 阶段链路 **38/40 = 95.0%（过 90% 参考线）**、micro 42/44 = 95.5%，先验关同为 95.0%，粗召回上限 40/40；业务转述层 6/8 = 75.0% 是短板（漏 `ads_szlm_statis_install_app_mi`、`bds_device_work_residence_final_m`），涉及先验外的 26 题 24/26 = 92.3%，alpha 3.0 退化到 92.5%。**口径边界**：gold 与检索语料同为语义层元数据，属闭卷合成留出集，不是外部人工标注基准；直述题点名中文表名 / 特有列名偏易，95% 主要证明链路可用且没有因先验退化。新增 `repair_lab/holdout.py` 与 6 条离线测试，全套 `pytest` 270 passed、cassettes 10 / traces 9 未动、新产物不含 URL / 密钥 / 时间戳；**仍未录制 `--context select` 的 LLM**，录制需新 `--run-id` 并单独确认。详见 [独立验收报告](../../迭代3第二步独立验收.md)。 本文件 §2 D1 的 31 题门槛口径不变，新题的 90% 只是参考线。
> **后续状态（2026-12-10 select 上下文去重后）**：纯离线重测当前 800 预算真缓存上 231 题（31 官方 + 200 复核），`render_retrieved_context()` 的旧渲染把每个列名写两遍（`columns:` 清单 + 每个非富信息列一行 `列 <名>`），select 上下文中位数 17,767 字符、select/rich = 1.543。本轮只删掉后一类重复行，列名全留在清单里；**§5「渲染」里「否则只 `列 <名>`」是改动前的实现记录**，D8 / D9 的「其余只留列名」「逐字节稳定」不变，主键 / JOIN 键 / 题中提到列的完整说明不变。改完中位数 13,464（−24.2%）、select/rich = 1.169，仍高于 rich 的 11,513（231 题里只有 86 题比 rich 短），「省 token」目标未完全达成；剩余成本来自每题 12.4 张表的 model 级说明、413 个列名与 47.8 个富信息列，再压就要动选表数或说明字段，与「宁可多挑几张，别漏」冲突，本轮没动。召回逻辑 / 缓存 / 磁带 / trace / `prompts/` 模板一字未动，新增 1 条离线测试，全套 `pytest` 271 passed、**仍未录制 `--context select` 的 LLM**；这次改动改变了 `{schema_context}` 文本，录制仍需新 `--run-id` 并单独确认。见 [检索分析报告](../../迭代3第二步检索分析报告.md) 与 [代码讲解](../../迭代3第二步代码讲解.md) 的 12-10 横幅。

> **后续状态（2026-12-10 `--context select` 录制完成后）**：按单独确认用新 `--run-id official-2026-12-10-gen-select` 完成一次真实 LLM 录制 （`--start generate --grade --rounds 4`、`--column-desc-budget 800`，权重与召回评测一致），31 题 × A/B/C = 93 观测、59 次调用（31 generate + 28 repair）、磁带 `85290511b187…` / 1,441,207 字节；离线回放 95 份 JSON 除 manifest `mode` 外逐字节一致，全套 `pytest` 271 passed、缓存 sha 未变、旧磁带 / trace 未覆盖、新产物不含凭据 / 端点 / 时间戳。**结果是负向的**：关键要素 208/372（`names` 219、`rich` 255）、四项全中 24/93（12 / 27）、`final_ok` 88/93、第 1 轮选表 21/31（25 / 29），prompt 总字符 923,887 是 `rich` 的 1.59 倍；对 `rich` 0 正 / 35 负 / 58 平、13 题退步 0 题改善。检索侧 29/31 = 93.5% 的召回门槛没转化成生成质量，10 道第 1 轮漏表里 7 道带了名字相近的非 gold 表（对照两臂只给 1–3 张点名表，没有选错空间）。5 条失败 trace 全是自连接 `validation/unsupported_syntax`，A 档能修好、B/C 不能。**不写「select 更好」**、不把 90% 召回当第二步完成；单模型单次录制、无消融臂、不是因果结论。详见 [select 对照分析报告](../../迭代3第二步select对照分析报告.md)。 本文件 §2 D1 的 31 题门槛口径、D8 / D9 的列裁剪与渲染约定都不变。

用户诉求原文（要点）：

1. 第二步：「解决'token 爆炸'，只给该给的那一小块」；「字面匹配 + 向量相似度对着说明挑 10–15 张表，宁可多挑几张，别漏」。
2. 列裁剪：「只带可能用到的列（主键和 JOIN 键无条件带；其他列除非问题里提到，否则只留列名）」。
3. 桥接表：「为 A→B→C 的 JOIN 把中间那张表也带上」。
4. 门槛：「召回率，要保证 90% 以上」，以 `case['models']` 为标准答案，「召回率不够就调检索，别急着往下走」。
5. 端点（用户 2026-12-08 提供）：`BAAI/bgem3` @ `http://192.168.9.210:9097/v1`、`reranker-v2-m3` @ `http://192.168.9.204:8103/v1`，密钥字面量 `empty`。

---

## 1. 目标与非目标

**目标**：

- G1 在 `repair_lab/` 内实现可离线重放的两段式检索：字面匹配 + bgem3 向量余弦粗召回 → bge-rerank 精排 → top 10–15 张表；用 `layer.relationships` 补 A→B→C 桥接表。
- G2 实现列裁剪：主键 / JOIN 键无条件带富信息，其他列只留列名，问题提及的列才带富信息；渲染成新的 `--context select` 上下文。
- G3 实现纯读盘的召回率评测：官方集 31 题（`case['models']`）作 90% 门槛，200 题清单（gold SQL 表名映射语义名）作泛化复核，输出逐题命中 / 漏项 / 选表数分布 / top-N 与分阶段消融。
- G4 保持装置原有的可复现性与隔离：run 只读一份确定性索引缓存，离线 replay 不联网、不改旧产物；端点与凭据只在进程内存与 HTTP 头。

**非目标**：

- 不做真实 LLM 录制（`--context select` 的 A/B 录制要等召回率过门槛并单独确认）。
- 不改 `sql_compiler/`、`semantic_schema/`、四份 `prompts/`、A/B/C 反馈、`cases/s2gs_official.json`、已有磁带与已有 `traces/`；不改 `render_context()` / `render_rich_context()` 一个字符。
- 不连数据库、不执行 SQL、不引入 Agent 框架、零新依赖；两个新端点也只用标准库 `urllib`。
- 不追求「两条 SQL 完全等价」；不改 T1/T2/T4/`targeted_ok` 或 `key_elements` 判分口径。
- 不做规则检索：`select` 上下文不注入 20 条规则全文（第一步已验证其效果，本步专测表 / 列裁剪），留作后续消融。

## 2. 已确认的决策

| # | 议题 | 结论 |
| --- | --- | --- |
| D1 | 召回门槛口径 | **31 题官方集 `case['models']` 为 90% 门槛 + 200 题清单复核**；两套都报逐题全命中率与 model 级 micro 召回 |
| D2 | bgem3 当前 502 | **先实现 + 离线验证**：按 bgem3 + reranker 两段式写完代码，用注入式假向量跑通测试与链路；真索引等端点恢复后再建，期间明确报「真召回率未测」 |
| D3 | 端点配置 | 写到仓库根 `readme.md` 的新 `LLM_*` 行，由 `run_with_readme.inject()` 自动注入；只报变量名，不打印值 |
| D4 | 检索调用时机 | run 与 replay **不联网**：端点调用集中在 `--mode index` 建缓存；缓存含语料指纹、模型名、float32 向量与逐题 rerank 分，无 URL / 密钥 / 时间戳 |
| D5 | 粗召回 | 字面（中文二元组 + 名称 / 主题）+ 向量余弦各取 top-K 候选**并集**（默认 K=40，宁可多挑），再对候选 rerank；候选与打分全部可离线复算 |
| D6 | 精排与选表 | 有 rerank 分用它排序，无则退化为「字面 + 余弦」融合分；取 top-N（默认 12，可调 10–15），同分按 model 名排序保证确定 |
| D7 | 桥接表 | 在选中集合上按 11 条 `RelationshipEdge` 做最多 2 跳 BFS，把中间 model 补进集合并标记为 `bridges`；补表可让总数略超 top-N |
| D8 | 列裁剪 | 主键（`is_primary_key` / model 级 `primary_key`）、JOIN 键（该 model 出现在 relationship 里的列）无条件带富信息；被问题提及的列带富信息；其余只留列名 |
| D9 | 上下文渲染 | 新增 `render_retrieved_context()`，只输出选中 model 的 model 级说明 + 裁剪后的列 + 两端都在集合内的 relationship；排序固定、逐字节稳定 |
| D10 | 录制门槛 | 召回率未达 90% 之前不录制 LLM、不写「select 更好/更差」结论；`--context select` 只提供可运行的渲染路径与离线链路验证 |

## 3. 现状与可行性实测（2026-12-08，只读探查）

- `MetadataIndex`：170 个 model 全部有 `description` / `cn_name` / `topic`，158 个有 `core_scene`；列级有说明 / 样本值 / 枚举值 / 主键 / 分区标记，可直接当检索语料与裁剪依据。
- `load_layer()`：170 个 model、11 条 `RelationshipEdge`（`model_a` / `column_a` / `model_b` / `column_b` / `condition`），足够做桥接 BFS 与 JOIN 键识别。
- [200道问题SQL清单-修订.md](../../../200道问题SQL清单-修订.md)：按 `^\*\*(Q\d+)\s+` 段配一段 fenced SQL 代码块解析出 **200 题 / 200 段 SQL**，gold SQL 的 FROM/JOIN 共 49 张物理表，**49 张全部能按 `Model.physical.table` 映射到语义 model**；每题 1/2/3/4 张表分布 177/13/8/1（Q192 的清单原文把换行写成字面量 `\n`，解析时先还原）。31 题官方集只覆盖 11 个 model，故 D1 用两套互补。
- 端点实测（只读探查）：`192.168.9.204:8103/v1/models` 返回 `reranker-v2-m3`；`POST /v1/rerank` 收 `{model, query, documents}` 返回 `results[{index, relevance_score}]`，中文 query 实测有效。`192.168.9.210:9097/v1/models` 经代理返回 502、直连拒绝连接 → bgem3 暂不可用（D2）。实现完成后尝试过一次真实 `--mode index`，第一步 embedding 即报「端点返回 HTTP 502」、退出码 1、无半份缓存落盘。
- `repair_lab/run_with_readme.py` 的 `inject()` 认行首 `LLM_*` 并把**所有**这类变量注入进程环境；`cli.main(argv)` 被其直接转调，所以 `--mode index` 可以复用同一入口。
- `repair_lab/trace.py` 的 `write_json()`（sort_keys / LF / UTF-8 / indent=2）与 `sha256_tree()` 可直接复用，保证缓存与产物逐字节稳定。
- 既有 `--context names|rich` 与 `grade['key_elements']` 保持不变；`prompts/` 四份模板与旧磁带不动，新增 `select` 必然改变 prompt → 未来录制须换 `--run-id`。

## 4. 架构与组件

| 组件 | 职责 | 依赖 |
| --- | --- | --- |
| `repair_lab/endpoints.py`（新） | `EndpointConfig.from_env()` 读 6 个 `LLM_*`；`embed()` / `rerank()` 用标准库 `urllib` 调 `/v1/embeddings`、`/v1/rerank`；可注入 `poster` 便于离线测试 | 标准库 |
| `repair_lab/retrieval_index.py`（新） | 由 `MetadataIndex` 构造 170 份定长语料文档；`build_index()` 批处理调 embed，按字面 + 向量取候选并集调 rerank；`write_index()` / `load_index()` 用 base64(float32 LE) 存向量，JSON 无 URL / 密钥 / 时间戳 | `endpoints.py`、`trace.write_json` |
| `repair_lab/retrieval.py`（新） | 字面二元组打分、余弦、候选并集、精排 top-N、桥接 BFS、列裁剪，`Selection` 记录模型 / 分数 / 桥接表 / 列明细；`render_retrieved_context()` 渲染稳定文本 | `retrieval_index.py`、`metadata.py`、`sql_compiler` 只读 |
| `repair_lab/recall.py`（新） | 纯读盘：解析官方集与 200 题清单得到 gold，算逐题全命中 / micro / 选表数分布 / top-N 与阶段消融，输出 Markdown | `retrieval.py`、标准库 |
| `repair_lab/cli.py` / `loop.py`（小改） | `--mode index` 建缓存；`--context` 增加 `select` 与 `--retrieval-index`；`run_case()` 在 select 时按题目算 `Selection` 并渲染 | 上述新模块 |
| `readme.md`（小改） | 新增 6 行 `LLM_EMBED_*` / `LLM_RERANK_*` | — |

**数据流**：`--mode index`（唯一联网步骤）→ 缓存 `retrieval/index.json` → `recall.py` 纯读盘算召回率 → 过门槛后才考虑 `--context select` 的录制 → `run_case()` 读缓存渲染 `{schema_context}` → 判分仍走 `key_elements`。缓存用 `corpus_sha256` 与 model 名标识版本；换语料 / 换模型要重建。

**不变式**：所有排序键固定（model 名、列名、分数相同按名字）；`--context names` / `rich` 的产物形状与字节不变；`--mode replay` 与 `--mode index` 之外的任何路径都不打开网络；凭据与端点不进缓存 / trace / manifest / 磁带。

## 5. 检索与裁剪细则

**语料文档**（每个 model 一份，按 model 名排序）：`cn_name` + `description` + `topic` / `sub_topic` / `granularity` / `core_scene` + 列名与列说明，压成单行、定长上限；`corpus_sha256` 取全部文档按序拼接的摘要。

**粗召回**：`_tokens()` 把中文切二元组、拉丁串切小写词；`literal_scores()` 用语料 IDF 加权重合度；`cosine()` 用 float32 向量；各取 top-K（默认 40）后取并集（按名字排序）。

**精排**：`rerank(question, candidate_docs)` 一次调用返回候选分数；按 `(-score, name)` 排，取 top-N（默认 12，允许 10–15）。缓存里没有 rerank 分（离线降级）时用字面 + 余弦的归一化融合分。

**桥接**：以 `layer.relationships` 建邻接表，对选中集合内任两点找 ≤2 跳路径，把路径上的中间 model 补入并标记 `bridges`；补表不超过总数上限（宁可多挑），并在召回报告里单列「桥接补中数」。

**列裁剪**：`Selection.columns[model][col] = bool(带富信息)`。无条件带：`col.is_primary_key`、`col.name == model.primary_key`、该列出现在集合内任一 relationship 的 `column_a` / `column_b`。提及判定：列名 / 样本值 / 枚举值 / 说明里的短词出现在题目里，或说明与题目二元组重合过阈值。其余列只写列名。

**渲染**：`- model <名>` + model 级说明字段；裁剪后的列（带富信息则沿用第一步的列段落格式，否则只 `列 <名>`）；两端都在集合内的 relationship；**不附规则全文**（非目标）。

## 6. 召回验证口径

- 官方集门槛：31 题，gold = `case['models']`；主指标 **逐题全命中率**（`gold ⊆ selection.models`）必须 ≥ 90%，另报 model 级 micro 命中数 / 总数。
- 200 题复核：200 题，gold = SQL 的 FROM/JOIN 物理表短名映射到语义 model；同口径报全命中率与 micro，不作门槛但必须写进报告。
- 消融：top-N = 10 / 12 / 15；阶段 = 仅字面 / +向量 / +rerank / +桥接，看每一步贡献与漏项。
- 报告必含：选表数分布、漏掉的 (题, model) 清单、缓存的 `corpus_sha256` 与 model 名；**召回率不够就调检索，不进入录制**（D10）。

## 7. 错误处理与测试

**错误处理**：YAML 缺字段 → 空文档不崩；`--context select` 缺缓存 → CLI 退出码 1 且不落任何产物；缓存 `corpus_sha256` 与当前语料不符 → 明确报错要求重建；端点不可达 / 返回体缺字段 → 明确报错，不静默降级、不写半份缓存；缓存文件不写 URL / 密钥 / 时间戳；向量维度不一致直接报错。

**测试**（全离线、不联网、不碰真实 LLM / 端点）：

- `endpoints`：6 个环境变量解析、payload 形状、`Authorization` 头、注入式 `poster`、返回体缺字段报错、repr 不含密钥。
- `retrieval_index`：170 份语料确定性、假向量 + 假 rerank 建索引、缓存 round-trip 逐字节一致、float32 往返、无 URL / 密钥 / 时间戳。
- `retrieval`：中文二元组打分、候选并集确定性、top-N 同分按名字、桥接 BFS（用真实 11 条边）、主键 / JOIN 键 / 提及列的裁剪、渲染稳定性与只含选中 model。
- `recall`：200 题解析与 49 张表映射、全命中率 / micro 口径、top-N 与阶段消融报告、官方集门槛判定。
- CLI：`--mode index` 注入式离线建缓存；`--context select` 用脚本回答跑完整 record/replay；非法 context 报错；旧磁带 `official-2026-12-08-unified` 回放除 `grade` / `key_elements`（判分升级）与 `manifest.mode` 外与已提交产物一致；`pytest` 全量 253 通过。

**完成标志（本轮已达成）**：全套测试绿（253 passed）；`--mode index` 能在注入式假端点下产出确定性缓存；`recall.py` 能对两套题产出报告；`--context select` 能跑完整条 record/replay 链路；README 写清端点配置 / 建索引 / 召回验证 / 录制的顺序与命令。真实 `--mode index` 尝试因 bgem3 HTTP 502 失败、未写缓存，故明确标注「真召回率未测，门槛未判定」，不伪报 90%，也未录制 `--context select` 的 LLM。

## 8. 与第一步 / 第三步的接口

- `MetadataIndex` 是检索语料与列裁剪的唯一来源，不重复解析 YAML。
- `layer.relationships` 是桥接与 JOIN 键的唯一来源，不复制关系表。
- `grade['key_elements']` 与 `compare.py` 原样可复用；`--context select` 未来录制后可直接与 `gen-names` / `gen-rich` 对照。
- 缓存是第五类「输入」，但本轮不改 `write_run()` 的 manifest 结构，只在 `options` 里给 select 加 `retrieval_index_sha256`；缓存自带 `corpus_sha256` 供核对。

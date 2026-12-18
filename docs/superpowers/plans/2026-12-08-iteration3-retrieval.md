# 迭代 3 第二步 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 实现字面 + bgem3 向量 + bge-rerank 的检索式上下文（10–15 张表、列裁剪、桥接表），并用纯读盘评测在 31 题门槛 / 200 题复核上验证召回率。

**Architecture:** `--mode index` 是唯一联网步骤，把 170 份语料文档、float32 向量与逐题 rerank 分写成确定性缓存；`retrieval.py` 只读缓存算 `Selection` 并渲染 `--context select`；`recall.py` 纯读盘算召回率。旧 `names` / `rich` 路径一字不改。

**Tech Stack:** Python 3.11 标准库（urllib / json / re / struct / base64 / hashlib / dataclasses）、PyYAML、sqlglot、pytest；零新依赖。

> **后续状态（2026-12-09）**：端点配置迁到 `config.local.md`，`LLM_EMBED_MODEL` 对齐成 `bge-m3` 后真索引建成；`recall` 不带 `--provisional` 实测 31 题 14/31 = 45.2%（门槛不通过）、200 题 65.5%，按停止规则停在调检索、未录制 LLM。详见 [迭代 3 第二步检索分析报告](../../迭代3第二步检索分析报告.md)。下方 Task 6 Step 4 的「502 / 未建成 / 未判定」是 12-08 当时的记录。
> **后续状态（2026-12-09 归一化加权改动后）**：rerank 分不再覆盖融合分，改成字面 / 向量各自归一化后相加再加 0.5 × 归一化 rerank 分（可配 `--rerank-weight`）；同一份缓存重跑 [召回评测](../../迭代3第二步召回评测.md) 得 24/31 = 77.4%、200 题 78.5%，门槛仍未通过，未录制 LLM。
> **后续状态（2026-12-09 取消语料截断后）**：`build_documents()` 去掉 800 字符上限（19 份长文档保留全文、最长 8235），`corpus_sha256` 变为 `046a5d4…`，现有缓存需 `--mode index` 重建；上方 Task 2 Step 3 的「截到 800 字符」是改动前的实施记录。
> **后续状态（2026-12-09 清单频次先验后）**：按用户「清单表频次作为打分先验」新增可开关的 `'prior'` stage 与 `prior_weight`（alpha，默认 1.0）；`recall.gold_frequency_prior()` 用 `parse_question_sql_list()` 统计 200 题清单 gold 表频次并归一为 `freq / max(freq)`，`select_models()` 在候选集内按 `融合分 + 0.5×归一化 rerank 分 + alpha×prior` 打分，`--prior-weight 0` / 去掉 stage 可关，`--prior-questions` 指明来源清单；CLI / recall / loop 同一口径，manifest 记 `prior_questions_sha256`。这是「用已有标注调检索」，不是新模型；200 题复核的 gold 与先验同源，**不构成独立验证**（代码注释与[召回评测](../../迭代3第二步召回评测.md) §7 注明）。同一份旧缓存上 alpha=1.0 得官方 28/31 = 90.3%、复核 86.5%，alpha≥2 到 93.5% 上限；缓存指纹仍不符，需 `--mode index` 重建后重跑评测，未录制 LLM。上方 Task 3/4/5 的签名与 `_STAGES` 四阶段是改动前的实施记录。
> **后续状态（2026-12-09 宽表语料压缩 + 缓存重建后）**：按用户「把 B 实现成一个开关并补齐测试/文档注释（纯离线），然后连同待确认的那次缓存重建一起做」，新增 `--column-desc-budget`（默认 800、`WIDE_DOC_THRESHOLD=2000`、`-1` 全文、`0` 不留宽表列说明）：`build_documents(metadata, layer, desc_budget)` 先造全文，再只对 5 份 >2000 字符宽表按全文语料 IDF 价值挑列说明，列名全留、其余 165 份不变，最长 8235 → 5496、全语料 103333 → 94898；`load_index()` 第二道指纹关卡、`--mode index`、`recall`、`--context select` 全部带同一预算，非默认值进 manifest，[召回评测](../../迭代3第二步召回评测.md) §7 记 `column_desc_budget`。压缩只改检索语料与 `corpus_sha256`，不改渲染上下文与列裁剪；token 集合先 `sorted()` 再求和，消除 `PYTHONHASHSEED` 导致的跨进程指纹抖动（第一次重建的缓存因此作废，修复后重建第二次），新增子进程确定性测试。旧真缓存备份到 `E:/tmp/iter3-index-1935643-backup.json` 后，按单独确认执行唯一联网步骤 `--mode index --column-desc-budget 800`：新缓存 `corpus_sha256=edf9b91f0251…`、170 文档 / 1024 维 / 200 题 / 12121 个 rerank 分。用 `--rerank-weight 0.5 --prior-weight 1.0 --column-desc-budget 800` 重跑评测：官方 **29/31 = 93.5%（首次在当前口径过 90% 门槛）**、micro 40/43 = 93.0%、复核 179/200 = 89.5%（209/232 = 90.1%，不构成独立验证）；阶段消融 `+rerank` 64.5% → `+频次先验` 90.3% → `+桥接` 93.5%，alpha 0/0.5/1.0/2.0/3.0 = 67.7%/93.5%/93.5%/96.8%/96.8%（默认仍 1.0）；报告逐字节稳定、全套 `pytest` **264 passed**、cassettes 10 / traces 9 未动、新缓存与自动生成的召回评测不含 URL / 密钥 / 时间戳。门槛过了但**没有录制 `--context select` 的 LLM**、没写效果结论（录制仍需新 `--run-id` 并单独确认）；上方 Task 2 Step 3 的「截到 800 字符」、Task 6 Step 4 的「502 / 253 passed」等均为改动前的实施记录。用法与新口径见 [repair_lab/README.md](../../../repair_lab/README.md) 与 [检索分析报告](../../迭代3第二步检索分析报告.md) 顶部横幅。

> **后续状态（2026-12-09 新题独立验收后）**：按「用一批没参与补写/先验构造的新题验收」，新写 [40 道新题](../../../cases/iter3_holdout_questions.json)（24 直述 / 4 转述 / 4 多表 / 8 业务转述），gold 由 `semantic_schema/` 元数据现写现标并附依据与理由；与 200 题清单 / 31 题官方集 / s2gs 源问题 / 缓存题目做中文二元组 Jaccard 与包含率核对：完全相同 0、子串 0、超阈值重合 0，最高 Jaccard 0.2353。新题不在缓存里会静默降级（零向量 + 跳过 rerank），故按单独确认**只为这 40 道题**调内部 embed（2 批）/ rerank（40 次）补分，在内存里扩 `question_vectors` / `rerank_scores`，**没覆盖 `retrieval/index.json`**、没写磁带 / trace。完整 5 阶段链路 **38/40 = 95.0%（过 90% 参考线）**、micro 42/44 = 95.5%，先验关同为 95.0%，粗召回上限 40/40；业务转述层 6/8 = 75.0% 是短板（漏 `ads_szlm_statis_install_app_mi`、`bds_device_work_residence_final_m`），涉及先验外的 26 题 24/26 = 92.3%，alpha 3.0 退化到 92.5%。**口径边界**：gold 与检索语料同为语义层元数据，属闭卷合成留出集，不是外部人工标注基准；直述题点名中文表名 / 特有列名偏易，95% 主要证明链路可用且没有因先验退化。新增 `repair_lab/holdout.py` 与 6 条离线测试，全套 `pytest` 270 passed、cassettes 10 / traces 9 未动、新产物不含 URL / 密钥 / 时间戳；**仍未录制 `--context select` 的 LLM**，录制需新 `--run-id` 并单独确认。详见 [独立验收报告](../../迭代3第二步独立验收.md)。 上方 Task 1–6 的实现记录不覆盖本横幅。
> **后续状态（2026-12-10 select 上下文去重后）**：纯离线重测当前 800 预算真缓存上 231 题（31 官方 + 200 复核）的 `--context select` 上下文，发现 `render_retrieved_context()` 把每个列名写两遍（`columns:` 清单 + 每个非富信息列一行 `列 <名>`），中位数 17,767 字符、select/rich = 1.543。本轮只删掉后一类重复行：列名全留在清单里，「其余列除非问题里提到，否则只留列名」与主键 / JOIN 键 / 题中提到列的完整说明不变，上方 Task 3 Step 3 描述的「否则只 `列 <名>`」是改动前的实施记录。改完中位数 **13,464**（−24.2%）、均值 13,640.2、最大 30,711、select/rich = **1.169**，仍高于 rich 的 11,513（231 题里只有 86 题比 rich 短），「省 token」目标未完全达成；剩余成本是每题 12.4 张表的 model 级说明（约 3,562 字符）、413 个列名（约 4,792）与 47.8 个富信息列（约 4,724），再压要动选表数或说明字段，与「宁可多挑几张，别漏」冲突，本轮没动。召回逻辑 / 缓存 / 磁带 / trace / `prompts/` 模板一字未动，新增 1 条离线测试锁住「非富信息列只出现一次」，全套 `pytest` **271 passed**、[召回评测](../../迭代3第二步召回评测.md) 重跑逐字节一致。**这次改动改变了 `{schema_context}` 文本**，未来录制仍需新 `--run-id`；LLM 录制按原约束仍需单独确认，本轮没调用任何 LLM。见 [检索分析报告](../../迭代3第二步检索分析报告.md) 与 [代码讲解](../../迭代3第二步代码讲解.md) 的 12-10 横幅。
> **后续状态（2026-12-10 `--context select` 录制完成后）**：按单独确认用新 `--run-id official-2026-12-10-gen-select` 完成一次真实 LLM 录制 （`--start generate --grade --rounds 4`、`--column-desc-budget 800`，权重与召回评测一致），31 题 × A/B/C = 93 观测、59 次调用（31 generate + 28 repair）、磁带 `85290511b187…` / 1,441,207 字节；离线回放 95 份 JSON 除 manifest `mode` 外逐字节一致，全套 `pytest` 271 passed、缓存 sha 未变、旧磁带 / trace 未覆盖、新产物不含凭据 / 端点 / 时间戳。**结果是负向的**：关键要素 208/372（`names` 219、`rich` 255）、四项全中 24/93（12 / 27）、`final_ok` 88/93、第 1 轮选表 21/31（25 / 29），prompt 总字符 923,887 是 `rich` 的 1.59 倍；对 `rich` 0 正 / 35 负 / 58 平、13 题退步 0 题改善。检索侧 29/31 = 93.5% 的召回门槛没转化成生成质量，10 道第 1 轮漏表里 7 道带了名字相近的非 gold 表（对照两臂只给 1–3 张点名表，没有选错空间）。5 条失败 trace 全是自连接 `validation/unsupported_syntax`，A 档能修好、B/C 不能。**不写「select 更好」**、不把 90% 召回当第二步完成；单模型单次录制、无消融臂、不是因果结论。详见 [select 对照分析报告](../../迭代3第二步select对照分析报告.md)。 上方 Task 1–6 的实现记录不覆盖本横幅。

---

### Task 1: 端点客户端 `repair_lab/endpoints.py`

**Files:**
- Create: `repair_lab/endpoints.py`
- Test: `tests/test_endpoints.py`

- [x] **Step 1: 写失败测试**

```python
import pytest
from repair_lab.endpoints import EndpointConfig, embed, rerank, http_post

ENV = {'LLM_EMBED_BASE_URL': 'http://embed.test/v1', 'LLM_EMBED_MODEL': 'BAAI/bgem3',
       'LLM_EMBED_API_KEY': 'empty', 'LLM_RERANK_BASE_URL': 'http://rerank.test/v1',
       'LLM_RERANK_MODEL': 'reranker-v2-m3', 'LLM_RERANK_API_KEY': 'empty'}

def test_config_from_env():
    c = EndpointConfig.from_env(ENV)
    assert (c.embed_base, c.rerank_model) == ('http://embed.test/v1', 'reranker-v2-m3')
    assert 'empty' not in repr(c)
    with pytest.raises(ValueError):
        EndpointConfig.from_env({})

def test_embed_and_rerank_payloads():
    c, calls = EndpointConfig.from_env(ENV), []
    def poster(url, payload, api_key, timeout):
        calls.append((url, payload, api_key))
        if url.endswith('/embeddings'):
            return {'data': [{'embedding': [1.0, 0.0]}, {'embedding': [0.0, 1.0]}]}
        return {'results': [{'index': 0, 'relevance_score': 0.9},
                            {'index': 1, 'relevance_score': 0.1}]}
    assert embed(c, ['a', 'b'], poster=poster) == ((1.0, 0.0), (0.0, 1.0))
    assert rerank(c, 'q', ['x', 'y'], poster=poster) == (0.9, 0.1)
    assert calls[0][0] == 'http://embed.test/v1/embeddings'
    assert calls[1][1]['documents'] == ['x', 'y']
    with pytest.raises(ValueError):
        embed(c, ['a'], poster=lambda *a: {'data': []})
```

- [x] **Step 2: 跑测试确认红** — `pytest tests/test_endpoints.py -q` → `ModuleNotFoundError`。
- [x] **Step 3: 实现** — `EndpointConfig.from_env(env=None)` 读 `LLM_EMBED_BASE_URL` / `LLM_EMBED_MODEL` / `LLM_EMBED_API_KEY` / `LLM_RERANK_BASE_URL` / `LLM_RERANK_MODEL` / `LLM_RERANK_API_KEY`，缺任一抛 `ValueError` 且只报变量名；`http_post(url, payload, api_key, timeout=60)` 用 `urllib.request.Request(url, data=body, method='POST', headers={'Content-Type':'application/json','Authorization': f'Bearer {api_key}'})`，`json.loads` 返回 dict；`embed(config, texts, poster=http_post)` POST `<embed_base>/embeddings` 取 `data[i]['embedding']` 转 tuple，条数不符报错；`rerank(config, query, documents, poster=http_post)` POST `<rerank_base>/rerank` 按 `index` 回填 `relevance_score`，缺项报错。无日志、无落盘、repr 不含密钥（`dataclass(frozen=True, repr=False)` + 自定义 `__repr__` 只报 model 名）。
- [x] **Step 4: 跑测试确认绿** — `pytest tests/test_endpoints.py -q`。

### Task 2: 确定性检索缓存 `repair_lab/retrieval_index.py`

**Files:**
- Create: `repair_lab/retrieval_index.py`
- Test: `tests/test_retrieval_index.py`

- [x] **Step 1: 写失败测试** — 覆盖：`build_documents(metadata, layer)` 返回按名字排序的 170 个 model 与 170 份定长单行文档、`corpus_sha256` 稳定；`pack_floats` / `unpack_floats` 往返；`build_index(metadata, layer, config, questions, poster=fake)` 在假 embed/rerank 下产出 `RetrievalIndex` 且 `questions` 覆盖给定题目；`write_index` + `load_index` round-trip，`write_index` 两次字节相同，缓存文本不含 `http` / `api_key` / 时间戳；`load_index` 遇到 `corpus_sha256` 不符报错。
- [x] **Step 2: 跑测试确认红**。
- [x] **Step 3: 实现**：

```python
@dataclass(frozen=True)
class RetrievalIndex:
    models: tuple[str, ...]
    documents: tuple[str, ...]
    vectors: tuple[tuple[float, ...], ...]
    question_vectors: dict[str, tuple[float, ...]]
    rerank_scores: dict[str, dict[str, float]]
    embed_model: str
    rerank_model: str
    corpus_sha256: str
```
`build_documents()`：每个 model 拼名字、物理表名、`cn_name / description / topic / sub_topic / granularity / core_scene / primary_key` 与列名、列说明，压平空白、截到 800 字符；`_corpus_sha256()` 对按序拼接的 `(name, document)` 取摘要。`tokenize()` 切中文二元组与拉丁小写词，`_corpus_profile()` 用 `lru_cache` 缓存语料分词与 IDF，`literal_scores()` / `cosine()` / `candidate_models()` 都落在本模块，供 `retrieval.py` 复用。`build_index(metadata, layer, config, questions, candidate_k=40, poster=http_post)`：批量（32）调 `embed()` 得语料向量与题目向量，逐题用字面 + 向量取 top-K 并集后调 `rerank()` 存分数，任何一步失败都不写文件。`write_index()` 用 `trace.write_json` 写 `schema` / `corpus_sha256` / 两个模型名 / `candidate_k` / `dimension` / `models` / `documents` / `vectors_b64` / `questions`；`pack_floats()` 用 `struct.pack` 的小端 float32 加 `base64.b64encode`，空向量写空串。`load_index()` 校验 schema、内部与当前语料指纹、向量维度、rerank 未知 model，`build_index_command()` 是 CLI 的实现并在全部端点调用成功后才落盘。
- [x] **Step 4: 跑测试确认绿**。

### Task 3: 检索、桥接、列裁剪与渲染 `repair_lab/retrieval.py`

**Files:**
- Create: `repair_lab/retrieval.py`
- Test: `tests/test_retrieval.py`

- [x] **Step 1: 写失败测试** — `tests/test_retrieval.py` 的 6 个用例覆盖：rerank 分驱动的 top-N 且输出按名字排序、同分按名字、阶段消融确定性、真实 11 条 `layer.relationships` 上的桥接 BFS（`dwd_trace_di` ↔ `dwd_device_history_track_di` 经 `dwd_aoi_info`；`dim_did_info_kudu` ↔ `dwd_aoi_info` 经 `dwd_trace_di`；`max_hops=1` 不补表）、`column_decisions()` 的主键 / JOIN 键 / 提及列、`render_retrieved_context()` 只含选中 model、不含规则全文且排序稳定。中文二元组打分与 `cosine()` 的用例在 `tests/test_retrieval_index.py`。
- [x] **Step 2: 跑测试确认红**。
- [x] **Step 3: 实现**：

```python
DEFAULT_TOP_N = 12
MAX_TABLES = 15
_STAGES = ('literal', 'embed', 'rerank', 'bridge')

@dataclass(frozen=True)
class Selection:
    models: tuple[str, ...]
    scores: dict[str, float]
    bridges: tuple[str, ...]
    columns: dict[str, dict[str, bool]]
    candidates: tuple[str, ...]
```

公开函数签名（实现已落在 `repair_lab/retrieval.py`）：

```text
bridge_models(selected, layer, max_hops=2, limit=None) -> tuple[str, ...]
column_decisions(question, layer, metadata, selected) -> dict[str, dict[str, bool]]
select_models(question, index, layer, metadata, top_n=DEFAULT_TOP_N, stages=_STAGES) -> Selection
render_retrieved_context(layer, metadata, selection) -> str
```

`retrieval_index.tokenize()` 切 CJK 二元组 + 拉丁小写词，`literal_scores()` / `cosine()` / `candidate_models()` 由 `retrieval_index.py` 提供；`_fused_scores()` 把字面与向量各归一化后相加，缓存 rerank 分不全时用它离线降级。`select_models()` 按 `(-score, name)` 取 top-N，再用 `_adjacency()` 上的 `bridge_models()` 找两端都已选中的 A→B→C 路径、`MAX_TABLES` 封顶，最后调 `column_decisions()` 做主键 / JOIN 键 / `_mentioned()` 提及判定。`render_retrieved_context()` 按固定顺序写 model 级说明、裁剪后的列行与两端都在集合内的 relationship 行，**不附规则全文**。
- [x] **Step 4: 跑测试确认绿**。

### Task 4: 召回评测 `repair_lab/recall.py`

**Files:**
- Create: `repair_lab/recall.py`
- Test: `tests/test_recall.py`

- [x] **Step 1: 写失败测试** — `tests/test_recall.py` 的 7 个用例：真实清单解析出 200 题 / 49 个 gold model，Q192 的字面量 `\n` 还原后能取到 FROM；`official_gold()` 读 31 题；`evaluate()` / `summarize()` / `topn_ablation()` / `stage_ablation()` 的全命中与 micro 口径；`gate_pass()` 9/10 通过、8/10 不通过；`build_recall_report()` 含 31 题门槛、200 题复核、top-N 消融、阶段消融、漏项清单、缓存身份与「未判定」；`main()` 用注入式假缓存写 `--provisional` 报告、缺缓存返回 1。
- [x] **Step 2: 跑测试确认红** — `pytest tests/test_recall.py -q` → `ModuleNotFoundError: No module named 'repair_lab.recall'`。
- [x] **Step 3: 实现** — `repair_lab/recall.py` 的关键常量与公开函数：

```python
_TABLE = re.compile(r'\b(?:FROM|JOIN)\s+([A-Za-z_][\w.]*)', re.IGNORECASE)
FULL_STAGES = ('literal', 'embed', 'rerank', 'bridge')
GATE = 0.90
```

```text
parse_question_sql_list(path, layer) -> list[dict]
official_gold(path) -> list[dict]
evaluate(questions, index, layer, metadata, top_n=12, stages=FULL_STAGES) -> list[dict]
summarize(items) -> dict
gate_pass(summary, threshold=0.90) -> bool
topn_ablation(questions, index, layer, metadata, top_ns=(10, 12, 15), stages=FULL_STAGES) -> dict
stage_ablation(questions, index, layer, metadata, top_n=12) -> dict
build_recall_report(official, review, topn, stages, index, threshold=0.90, provisional=False) -> str
main(argv=None) -> int
```

`parse_question_sql_list()` 复用 `retrieval_index.parse_questions()` 的段解析，把 gold SQL 的 FROM/JOIN 物理表短名按 `Model.physical.table` 映射回语义名；`official_gold()` 直接用 `case['models']`；`evaluate()` 逐题调 `select_models()` 记录 `hit` / `missing` / `selected_count` / `bridges_hit`；`build_recall_report()` 输出六节 Markdown；`main()` 支持 `--index --cases --questions --semantic-root --top-n --out --provisional`，纯读盘、不碰磁带。
- [x] **Step 4: 跑测试确认绿** — `pytest tests/test_recall.py -q` → 7 passed；`test_recall_main_writes_offline_report_with_fake_index` 已验证注入式假缓存的报告形状。

### Task 5: CLI / loop 接入 `--mode index` 与 `--context select`

**Files:**
- Modify: `repair_lab/cli.py`, `repair_lab/loop.py`
- Test: `tests/test_iter3_select_cli.py`

- [x] **Step 1: 写失败测试** — 5 个用例：`test_mode_index_builds_cache_offline_without_run_id` 用 `poster` / `endpoint_config` 注入式建缓存；`test_select_without_cache_fails_before_writing_artifacts` 断言退出码 1 且没有磁带与 out 目录；`test_select_record_replay_is_byte_identical` 用 1 条合成 case、脚本 `live` 跑 A 档 record/replay，逐 case trace 与 summary 逐字节一致、manifest 只差 `mode`；`test_invalid_context_is_rejected` 断言 `SystemExit(2)`；`test_historical_control_replay_does_not_regress` 归一化 `grade` / `key_elements` / `manifest.mode` 后与 `traces/official-2026-12-08-unified` 全量比对。
- [x] **Step 2: 跑测试确认红** — `pytest tests/test_iter3_select_cli.py -q` → 3 failed（`main()` 无 `poster` 参数、`--context select` 不在 choices）、2 passed。
- [x] **Step 3: 实现** — `cli._parser()` 的 `--mode` 加 `index` 并把 `--run-id` 改成 record/replay 手工必填；`--context` 加 `select`；新增 `--index-out`、`--retrieval-index`、`--questions`、`--candidate-k`、`--top-n`。`cli.main()` 增加 `poster` / `endpoint_config` 注入口、对 index 打印 `index 完成: <index-out>`；`cli._run()` 早分派 `build_index_command(args, poster=poster, config=endpoint_config)` 后 return，select 时先 `load_index()` + `load_metadata()` 再创建 Cassette，`run_options` 加 `context: select`、`retrieval_index_sha256`，非默认 `top_n` 也记。`loop.run_case()` 扩 `index` / `top_n` 参数与 context 校验，select 时 `select_models(case['question'], index, layer, metadata, top_n=top_n)` → `render_retrieved_context()`；`names` / `rich` 分支保持原样。
- [x] **Step 4: 跑测试确认绿** — CLI 相关 5 个测试文件 32 passed；全套 `pytest -q` 253 passed。

### Task 6: 端点配置、文档与最终验证

**Files:**
- Modify: `readme.md`, `repair_lab/README.md`, `docs/superpowers/specs/2026-12-08-iteration3-retrieval-design.md`（状态、实测口径、完成标志）
- Test: 全套回归 + 旧 run 回放

- [x] **Step 1: 给 readme.md 追加 6 行**（只写变量名与用户给定值）：

```
LLM_EMBED_BASE_URL=http://192.168.9.210:9097/v1
LLM_EMBED_MODEL=BAAI/bgem3
LLM_EMBED_API_KEY=empty
LLM_RERANK_BASE_URL=http://192.168.9.204:8103/v1
LLM_RERANK_MODEL=reranker-v2-m3
LLM_RERANK_API_KEY=empty
```

- [x] **Step 2: 更新文档** — `repair_lab/README.md` 目录表补 4 个新模块与缓存路径，新增「第二步（已实现；真召回率未判定）」节写清「建索引（唯一联网步骤）→ 召回评测 → 过门槛才录制」三步命令与 `--context select` 的回放参数；spec 把 197 题修正为 200 题、49 张表、1/2/3/4 张表分布 177/13/8/1，并写明实测状态；本计划按实现结果补齐签名、勾选全部步骤。
- [x] **Step 3: 全套回归与旧 run 回放**

```bash
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m repair_lab.cli --mode replay --run-id official-2026-12-08-unified --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes --out E:/tmp/iter3-select-old-replay \
  --semantic-root semantic_schema --dialect hive --emit catalog --start broken --grade --rounds 4
```

结果：253 passed；旧 run 回放 95 份 JSON 文件名一致、manifest 除 `mode` 外相等，逐 case 差异只在 `grade`（`schema 2` → `schema 3` 的判分升级），`summary.json` 只多 `key_elements` 计数；与 `test_historical_control_replay_does_not_regress` 的归一化口径一致。

- [x] **Step 4: 尝试一次真实 `--mode index`** — 经 `run_with_readme` 注入 6 个端点变量后，第一步 embedding 报「端点返回 HTTP 502」、退出码 1、`retrieval/index.json` 未生成，没有半份缓存；只打印注入的变量名。如实标注「真召回率未测、门槛未判定」，**不伪报 90%**、不录制 LLM、`--context select` 未产生任何真实磁带。

## 配套代码讲解

[迭代 3 第二步代码讲解](../../迭代3第二步代码讲解.md)：从 `--mode index` 三条命令开始，逐个函数讲 170 份语料、两路候选、rerank 分、桥接与列裁剪，并用 S2-01 的 71 张候选 / 12 张选中表 / 7854 字符上下文做完整走读。

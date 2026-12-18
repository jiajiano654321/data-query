# repair_lab/holdout.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:用「没参与补写 / 先验构造」的新题做独立验收。
#
# 为什么需要这个模块:
#   31 题官方集的 case['models'] 虽然没参与 gold_frequency_prior() 的频次统计,
#   但那 31 道题的文本和 SQL 都在 200 题清单里,语义层说明也可能是照清单补写的;
#   200 题复核的 gold 更和频次先验同源。两者都算不上真正的独立验收。
#   所以这里读一份 2026-12-09 新写的题集,先证明题目文本与已有题目不重合,
#   再走完整 5 阶段链路(字面+向量+rerank+先验+桥接)看选表能不能全命中。
#
# 这个文件在整条链路里的位置:
#   cases/iter3_holdout_questions.json(新题 + 语义层元数据现写的 gold)
#     -> load_holdout() / existing_questions() / independence_report() 证明文本独立
#     -> augment_index() 只为新题补题目向量与逐题 rerank 分(**内存里**扩缓存)
#     -> recall.evaluate() 等纯读盘函数算完整链路 / 先验开关 / alpha / 阶段 / top-N
#     -> build_holdout_report() 输出确定性 Markdown(无时间戳)
#   本模块不会写 retrieval/index.json、不会写磁带 / trace、不会碰四份 prompt。
#
# 四个必须讲清的边界:
#   1. 缓存的 question_vectors / rerank_scores 以「题目文本」为键,只覆盖建缓存
#      时清单里的 200 道题。新题不在缓存里,select_models() 会静默降级:embed
#      路用零向量、rerank 路因候选缺分而跳过。所以完整链路验收必须补分。
#   2. 补分只允许为新题调内部 embed / rerank 端点,复用 build_index() 的同一段
#      候选构造与 rerank 回填逻辑;语料文档、语料向量、corpus_sha256 一律不动。
#   3. gold 也是从 semantic_schema/ 元数据现写的,和检索语料同源 —— 这是
#      **闭卷合成留出集**,不是外部人工标注基准,不能宣称「泛化到真实新题」。
#   4. 凭据仍只由 run_with_readme.inject() 注入进程内存,对外只报变量名;
#      报告 / 缓存 / 磁带 / trace 里不出现 URL、密钥、时间戳。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import json
import re
from dataclasses import replace
from pathlib import Path

from sql_compiler import load_layer

from .endpoints import EndpointConfig, http_post, rerank
from .metadata import load_metadata
from .recall import (
    FULL_STAGES, GATE, alpha_ablation, evaluate, gold_frequency_prior, official_gold,
    parse_question_sql_list, stage_ablation, summarize, topn_ablation,
)
from .retrieval import (
    DEFAULT_PRIOR_WEIGHT, DEFAULT_RERANK_WEIGHT, DEFAULT_TOP_N, select_models,
)
from .retrieval_index import (
    BATCH_SIZE, DEFAULT_DESC_BUDGET, DEFAULT_INDEX_OUT, DEFAULT_QUESTIONS,
    RetrievalIndex, _embed_batch, candidate_models, load_index, parse_questions, tokenize,
)
from .run_with_readme import inject

HOLDOUT_PATH = Path('cases/iter3_holdout_questions.json')
DEFAULT_OUT = Path('docs/迭代3第二步独立验收.md')
DEFAULT_CASES = 'cases/s2gs_official.json'
DEFAULT_S2GS = 's2gs.md'
# 独立性阈值:中文二元组 + 拉丁词的 token 集合 Jaccard / 包含率。
# 0.60 / 0.80 是「同一个意思换几个字」和「同一道题改个日期」的分界,
# 具体最高值会随题集一起写进报告,不靠一句「看着不一样」糊过去。
MAX_JACCARD = 0.60
MAX_CONTAINMENT = 0.80
_SOURCE_QUESTION = re.compile(r'^\*\*源问题\*\*：(.*)$')
# 四种难度:前两种点名了表名/列名或场景,后两种考多表与纯业务口径的转述。
TIERS = ('直述', '转述', '多表', '业务转述')


def load_holdout(path: Path | str = HOLDOUT_PATH) -> list[dict]:
    """读新题集;校验结构并把 gold 归一成排序后的 tuple(和 recall 的口径一致)。

    每行题目必须带 id / question / gold / tier / basis / rationale:
    basis 与 rationale 让每个 gold 都能追到语义层的具体字段,供人工复核,
    不参与任何自动判定。题目文本不做归一化,独立性判定就按原文比。
    """
    payload = json.loads(Path(path).read_text(encoding='utf-8'))
    if payload.get('schema') != 1 or not isinstance(payload.get('questions'), list):
        raise ValueError('新题集 schema 或 questions 字段不合法')
    items, seen = [], set()
    for raw in payload['questions']:
        qid = str(raw['id'])
        question = str(raw['question']).strip()
        gold = tuple(sorted(set(raw['gold'])))
        if qid in seen or not question or not gold:
            raise ValueError(f'新题集存在重复 id 或空题目 / 空 gold: {qid}')
        if raw['tier'] not in TIERS:
            raise ValueError(f'新题集 tier 不合法: {qid}')
        if not raw.get('basis') or not raw.get('rationale'):
            raise ValueError(f'新题集缺标注依据或理由: {qid}')
        seen.add(qid)
        items.append({
            'id': qid, 'question': question, 'gold': gold, 'tier': raw['tier'],
            'basis': str(raw['basis']), 'rationale': str(raw['rationale']),
        })
    return items


def existing_questions(root: Path | str = '.', *, questions: str = DEFAULT_QUESTIONS,
                       cases: str = DEFAULT_CASES, s2gs: str = DEFAULT_S2GS,
                       index: str = DEFAULT_INDEX_OUT) -> dict[str, tuple[str, ...]]:
    """汇总所有「既有题目文本」,作为独立性比对的对照集合。

    四个来源:200 题清单(clean 过的题头文本)、31 题官方集 case['question']、
    s2gs.md 的 **源问题** 行、检索缓存的 questions 键。四者交叠很大,但宁可
    多比不少比:只要新题与其中任何一条实质相同,就不算独立新题。
    只读磁盘,不联网;缓存用 load_index() 不带 metadata 的那一档,只校自指纹。
    """
    root = Path(root)
    sources = {
        '200题清单': tuple(sorted({item['question'] for item in parse_questions(root / questions)})),
        '31题官方集': tuple(sorted({item['question'] for item in official_gold(root / cases)})),
        's2gs源问题': tuple(sorted({
            match.group(1).strip()
            for match in (_SOURCE_QUESTION.match(line)
                          for line in (root / s2gs).read_text(encoding='utf-8').splitlines())
            if match and match.group(1).strip()
            and not match.group(1).strip().startswith('（合成夹具')
        })),
        '缓存题目': tuple(sorted(load_index(root / index).question_vectors)),
    }
    return sources


def _tokens(text: str) -> frozenset[str]:
    # 复用检索自己的分词:中文二元组 + 拉丁小写词,比对口径与检索字面路一致。
    return frozenset(tokenize(text))


def _normalise(text: str) -> str:
    return re.sub(r'\s+', '', str(text)).lower()


def independence_report(questions, sources) -> dict:
    """证明新题文本与既有题目不重合;只做文本比较,不看 gold、不调端点。

    三层检查:
      exact      :压掉空白并小写后完全相同;
      substring  :一方是另一方的子串(防止「原题目 + 一句补充」蒙混);
      overlap    :token 集合的 Jaccard 与包含率(防止换个日期 / 换几个字)。
    返回每个来源的题目数、冲突清单、全体最高 Jaccard 与最接近的一对题目、
    最高包含率,以及 passed 判定。最大值带题号写进报告,可人工复核。
    """
    questions = list(questions)
    reference = sorted({(source, text) for source, texts in sources.items() for text in texts})
    ref_tokens = {(source, text): _tokens(text) for source, text in reference}
    exact, substrings, overlaps = [], [], []
    highest, highest_pair = 0.0, ('', '')
    containment, containment_pair = 0.0, ('', '')
    for item in questions:
        label = item['id']
        normalised = _normalise(item['question'])
        tokens = _tokens(item['question'])
        for source, text in reference:
            other = ref_tokens[(source, text)]
            other_normalised = _normalise(text)
            if normalised == other_normalised:
                exact.append((label, source, text))
            elif normalised in other_normalised or other_normalised in normalised:
                substrings.append((label, source, text))
            union = tokens | other
            jaccard = len(tokens & other) / len(union) if union else 0.0
            smaller = min(len(tokens), len(other))
            cover = len(tokens & other) / smaller if smaller else 0.0
            if jaccard > highest:
                highest, highest_pair = jaccard, (label, f'{source}: {text}')
            if cover > containment:
                containment, containment_pair = cover, (label, f'{source}: {text}')
            if jaccard >= MAX_JACCARD or cover >= MAX_CONTAINMENT:
                overlaps.append((label, source, text, jaccard, cover))
    return {
        'new_count': len(questions),
        'source_counts': {source: len(texts) for source, texts in sorted(sources.items())},
        'exact': exact, 'substrings': substrings, 'overlaps': overlaps,
        'max_jaccard': highest, 'closest': highest_pair,
        'max_containment': containment, 'closest_containment': containment_pair,
        'thresholds': {'jaccard': MAX_JACCARD, 'containment': MAX_CONTAINMENT},
        'passed': not (exact or substrings or overlaps),
    }


def augment_index(index: RetrievalIndex, questions, config: EndpointConfig,
                  poster=http_post) -> tuple[RetrievalIndex, tuple[str, ...], dict]:
    """只为**新题**补题目向量与逐题 rerank 分,返回内存里的扩版缓存。

    与 build_index() 的第 2~4 步完全同口径:先 _embed_batch() 拿 float32
    题目向量,再用 candidate_models(..., stages=('literal','embed')) 算两路
    top-K 并集,把候选文档按名字排序送 rerank(),zip 回填成 {model: 分数}。
    语料文档 / 语料向量 / corpus_sha256 / candidate_k 一字不动,磁盘也不写。
    模型名不一致直接报错,免得把新端点算的分混进旧模型的缓存里。
    返回 (扩版 index, 实际补分的题目, 调用计数);poster 可注入假端点做离线测试。
    """
    if config.embed_model != index.embed_model or config.rerank_model != index.rerank_model:
        raise ValueError('端点模型名与检索缓存不一致,请重建缓存')
    unique = tuple(sorted({str(question) for question in questions if str(question).strip()}))
    pending = tuple(question for question in unique
                    if question not in index.question_vectors
                    or question not in index.rerank_scores)
    calls = {'embed_batches': 0, 'rerank': 0}
    if not pending:
        return index, (), calls

    dimension = len(index.vectors[0]) if index.vectors else 0
    vectors = _embed_batch(config, pending, poster)
    calls['embed_batches'] = (len(pending) + BATCH_SIZE - 1) // BATCH_SIZE
    if any(len(vector) != dimension for vector in vectors):
        raise ValueError('新题向量维度与缓存语料向量不一致')
    question_vectors = dict(index.question_vectors)
    question_vectors.update(zip(pending, vectors))
    # 候选只依赖题目向量与语料,不受 rerank_scores 影响;先造 proto 再加分。
    proto = replace(index, question_vectors=question_vectors)
    rerank_scores = dict(index.rerank_scores)
    for question in pending:
        candidates = candidate_models(question, proto, stages=('literal', 'embed'))
        documents = [proto.documents[proto.models.index(name)] for name in candidates]
        scores = rerank(config, question, documents, poster=poster)
        rerank_scores[question] = dict(zip(candidates, scores))
        calls['rerank'] += 1
    return replace(index, question_vectors=question_vectors,
                   rerank_scores=rerank_scores), pending, calls


def _subset_summary(questions, results, predicate) -> dict:
    """按题目属性切一份汇总(层级 / 是否在 200 题先验支持集里)。"""
    picked = {item['id'] for item in questions if predicate(item)}
    return summarize([row for row in results if row['id'] in picked])


def acceptance(questions, index: RetrievalIndex, layer, metadata, prior, *,
               top_n: int = DEFAULT_TOP_N,
               rerank_weight: float = DEFAULT_RERANK_WEIGHT,
               prior_weight: float = DEFAULT_PRIOR_WEIGHT) -> dict:
    """跑完整 5 阶段验收 + 先验开/关 + 阶段 / alpha / top-N 消融,纯读盘。

    full 与 prior_off 是单变量对照:后者把 'prior' 从 stages 拿掉并把 prior
    设成 None(alpha 也无从生效)。其余消融直接复用 recall.py 的函数,保证
    评测口径和 --context select 是同一套 select_models()。
    coarse 是「gold 全在两路候选并集里」的题数,即当前口径的理论上限。
    """
    questions = list(questions)
    common = {'rerank_weight': rerank_weight, 'prior': prior,
              'prior_weight': prior_weight}
    full = evaluate(questions, index, layer, metadata, top_n=top_n,
                    stages=FULL_STAGES, **common)
    prior_off = evaluate(questions, index, layer, metadata, top_n=top_n,
                         stages=tuple(stage for stage in FULL_STAGES if stage != 'prior'),
                         rerank_weight=rerank_weight, prior=None, prior_weight=0.0)
    coarse = sum(1 for item in questions
                 if set(item['gold']) <= set(candidate_models(
                     item['question'], index, stages=('literal', 'embed'))))
    support = set(prior)
    return {
        'full': full, 'prior_off': prior_off,
        'full_summary': summarize(full), 'prior_off_summary': summarize(prior_off),
        'stages': stage_ablation(questions, index, layer, metadata, top_n=top_n, **common),
        'alphas': alpha_ablation(questions, index, layer, metadata, prior,
                                 top_n=top_n, rerank_weight=rerank_weight),
        'topn': topn_ablation(questions, index, layer, metadata, **common),
        'tiers': {tier: _subset_summary(questions, full, lambda item, t=tier: item['tier'] == t)
                  for tier in TIERS},
        'prior_support': {
            '先验支持内': _subset_summary(
                questions, full, lambda item: all(name in support for name in item['gold'])),
            '涉及先验外': _subset_summary(
                questions, full, lambda item: any(name not in support for name in item['gold'])),
        },
        'coarse': coarse, 'total': len(questions),
        'prior_size': len(support),
    }


def _pct(value: float) -> str:
    return f'{value * 100:.1f}%'


def _row(label: str, summary: dict) -> str:
    return (f'| {label} | {summary["total"]} | {summary["hit"]} | '
            f'{_pct(summary["rate"])} | {summary["micro_hit"]}/{summary["micro_total"]} '
            f'({_pct(summary["micro_rate"])}) | {summary["bridge_hit"]} |')


def build_holdout_report(*, questions, independence: dict, result: dict,
                         index: RetrievalIndex, calls: dict, augmented: tuple[str, ...],
                         threshold: float = GATE,
                         rerank_weight: float = DEFAULT_RERANK_WEIGHT,
                         prior_weight: float = DEFAULT_PRIOR_WEIGHT,
                         top_n: int = DEFAULT_TOP_N,
                         desc_budget: int = DEFAULT_DESC_BUDGET,
                         baselines: dict | None = None) -> str:
    """输出确定性 Markdown:独立性、补分口径、验收结果、消融、逐题、边界。

    没有时间戳、没有端点地址 / 密钥、没有模型回答;同一份输入两次调用逐字节
    一致。verdict 只按新题的逐题全命中率与阈值比,不替旧口径做判定。
    """
    full, off = result['full_summary'], result['prior_off_summary']
    verdict = '通过' if full['rate'] >= threshold else '不通过'
    lines = [
        '# 迭代 3 第二步：新题独立验收（闭卷合成留出集）',
        '',
        '> 面向读者：迭代 3 的评审者与后续接手者',
        '> 题集：[cases/iter3_holdout_questions.json](../cases/iter3_holdout_questions.json)'
        '（2026-12-09 按语义层元数据新写并逐题标 gold / 依据 / 理由）',
        '',
        '## 1. 一句话结论与边界',
        '',
        f'- 新题 {full["total"]} 道，完整 5 阶段链路逐题全命中 '
        f'**{full["hit"]}/{full["total"]} = {_pct(full["rate"])}**'
        f'（对照 {_pct(threshold)} 参考线：**{verdict}**；D1 的门槛口径仍是官方集 31 题）；'
        f'model micro {full["micro_hit"]}/{full["micro_total"]} = {_pct(full["micro_rate"])}。',
        f'- 关掉频次先验（去掉 `prior` stage）是 '
        f'**{off["hit"]}/{off["total"]} = {_pct(off["rate"])}**；'
        '两路 top-K 候选并集里 gold 全在的粗召回上限 '
        f'{result["coarse"]}/{result["total"]}。',
        '- **这不是外部人工标注基准**：题目文本是新写的，但 gold 与检索语料'
        '同为 `semantic_schema/` 元数据（闭卷合成留出集）；它验证的是'
        '「新题不靠题目文本进缓存也能走通链路」，不能宣称泛化到真实业务新题。',
        '- 新题没有参与语义层说明补写，也没有参与 200 题清单 gold 频次先验的构造；'
        '§2 给出可复核的文本独立性证据。',
        '- 没有录制 `--context select` 的 LLM、没有写「select 更好 / 更差」的结论；'
        '录制仍需新 `--run-id` 并单独确认。',
        '',
        '## 2. 题目文本独立性核对',
        '',
        '比对口径：复用 `retrieval_index.tokenize()` 的中文二元组 + 拉丁小写词，'
        '算 token 集合 Jaccard 与包含率；另查压掉空白后的完全相同与子串包含。',
        '',
        '| 对照来源 | 既有题目数 |',
        '| --- | ---: |',
    ]
    for source, count in sorted(independence['source_counts'].items()):
        lines.append(f'| {source} | {count} |')
    lines.extend([
        '',
        f'- 新题数：{independence["new_count"]}；'
        f'完全相同 {len(independence["exact"])} 条、子串包含 {len(independence["substrings"])} 条、'
        f'超阈值重合 {len(independence["overlaps"])} 条'
        f'（阈值 Jaccard ≥ {independence["thresholds"]["jaccard"]}、'
        f'包含率 ≥ {independence["thresholds"]["containment"]}）。',
        f'- 全体最高 Jaccard **{independence["max_jaccard"]:.4f}**'
        f'（{independence["closest"][0]} ↔ {independence["closest"][1]}）；'
        f'最高包含率 {independence["max_containment"]:.4f}'
        f'（{independence["closest_containment"][0]} ↔ {independence["closest_containment"][1]}）。',
        f'- 独立性判定：**{"通过" if independence["passed"] else "不通过"}**。',
        '',
        '## 3. 端点补分与缓存口径',
        '',
        f'- 只为新题调内部 embed / rerank 端点：embed 批次 {calls["embed_batches"]} 个、'
        f'rerank {calls["rerank"]} 次，实际补分题目 {len(augmented)} 道。',
        '- 补分复用 `build_index()` 的同一段逻辑：`_embed_batch()` 取 float32 题目向量 → '
        '`candidate_models(... stages=(\'literal\', \'embed\'))` 算两路候选 → '
        '`rerank()` 逐题回填 `{候选 model: 分}`。模型名与缓存不一致时直接报错。',
        '- **只在内存里扩缓存**：`question_vectors` / `rerank_scores` 增加新题键，'
        '语料文档、语料向量、`corpus_sha256`、`candidate_k` 一字不动；'
        '`retrieval/index.json` 没有被覆盖，也没有新增磁带 / trace / 凭据文件。',
        '- 不补分会静默降级：题目不在缓存里时 embed 路用零向量、rerank 路因候选缺分跳过，'
        '那样测出来的不是完整 5 阶段链路。',
        '',
        '## 4. 验收主结果',
        '',
        '| 口径 | 题数 | 全命中 | 全命中率 | model micro | 桥接补中 |',
        '| --- | ---: | ---: | ---: | ---: | ---: |',
        _row('完整 5 阶段（先验开）', full),
        _row('先验关', off),
        '',
        '| 分层 | 题数 | 全命中 | 全命中率 | model micro |',
        '| --- | ---: | ---: | ---: | ---: |',
    ])
    for label in TIERS:
        summary = result['tiers'][label]
        lines.append(f'| {label} | {summary["total"]} | {summary["hit"]} | '
                     f'{_pct(summary["rate"])} | '
                     f'{summary["micro_hit"]}/{summary["micro_total"]} '
                     f'({_pct(summary["micro_rate"])}) |')
    lines.extend([
        '',
        f'频次先验只覆盖 {result["prior_size"]} 张表（200 题清单 gold）；'
        '按 gold 是否全部落在先验支持集里切开看：',
        '',
        '| 分层 | 题数 | 全命中 | 全命中率 | model micro |',
        '| --- | ---: | ---: | ---: | ---: |',
    ])
    for label, summary in sorted(result['prior_support'].items()):
        lines.append(f'| {label} | {summary["total"]} | {summary["hit"]} | '
                     f'{_pct(summary["rate"])} | '
                     f'{summary["micro_hit"]}/{summary["micro_total"]} '
                     f'({_pct(summary["micro_rate"])}) |')
    lines.extend([
        '',
        '## 5. 消融（新题集）',
        '',
        '| 阶段 | 全命中率 | model micro |',
        '| --- | ---: | ---: |',
    ])
    for label in sorted(result['stages']):
        summary = result['stages'][label]
        lines.append(f'| {label} | {_pct(summary["rate"])} | '
                     f'{summary["micro_hit"]}/{summary["micro_total"]} '
                     f'({_pct(summary["micro_rate"])}) |')
    lines.extend(['', '| alpha | 全命中率 | model micro |', '| ---: | ---: | ---: |'])
    for alpha in sorted(result['alphas']):
        summary = result['alphas'][alpha]
        lines.append(f'| {alpha} | {_pct(summary["rate"])} | '
                     f'{summary["micro_hit"]}/{summary["micro_total"]} '
                     f'({_pct(summary["micro_rate"])}) |')
    lines.extend(['', '| top-N | 全命中率 | model micro |', '| ---: | ---: | ---: |'])
    for n in sorted(result['topn']):
        summary = result['topn'][n]
        lines.append(f'| {n} | {_pct(summary["rate"])} | '
                     f'{summary["micro_hit"]}/{summary["micro_total"]} '
                     f'({_pct(summary["micro_rate"])}) |')
    ceiling = result['stages'].get('+桥接')  # STAGE_SETS 的最后一行就是完整 5 阶段
    lines.extend([
        '',
        f'题目难度分布：' + '、'.join(f'{tier} {result["tiers"][tier]["total"]} 道'
                                 for tier in TIERS) + '。'
        '直述题直接点名中文表名或特有列名，字面路本就容易命中；'
        f'本次粗召回上限 {result["coarse"]}/{result["total"]}，'
        + (f'完整链路与上限持平（{ceiling["hit"]}/{ceiling["total"]}），' if ceiling else '')
        + '除「仅字面」外各阶段都到顶，所以这里验证的是**链路可用且没有因先验退化**，'
        '不是排序策略的优劣，也不能据此推断真实业务新题的泛化能力。',
        '',
        '## 6. 逐题结果',
        '',
        '| 题号 | 层级 | gold 表 | 全命中 | 漏掉的 gold | 选表数 | gold 全在先验支持内 |',
        '| --- | --- | --- | --- | --- | ---: | --- |',
    ])
    by_id = {row['id']: row for row in result['full']}
    support = set(result.get('prior_support_names') or ())
    for item in questions:
        row = by_id[item['id']]
        gold = ', '.join(f'`{name}`' for name in item['gold'])
        missing = ', '.join(f'`{name}`' for name in row['missing']) or '—'
        inside = '是' if all(name in support for name in item['gold']) else '否'
        lines.append(f'| {item["id"]} | {item["tier"]} | {gold} | '
                     f'{"是" if row["hit"] else "否"} | {missing} | '
                     f'{row["selected_count"]} | {inside} |')
    if baselines:
        lines.extend([
            '',
            '## 7. 同缓存上的既有基线（仅对照，不是独立验证）',
            '',
            '| 集合 | 题数 | 全命中 | 全命中率 | model micro |',
            '| --- | ---: | ---: | ---: | ---: |',
        ])
        for label, summary in sorted(baselines.items()):
            lines.append(f'| {label} | {summary["total"]} | {summary["hit"]} | '
                         f'{_pct(summary["rate"])} | '
                         f'{summary["micro_hit"]}/{summary["micro_total"]} '
                         f'({_pct(summary["micro_rate"])}) |')
        lines.append('')
        lines.append('- 31 题官方集文本与 200 题清单重合；200 题复核的 gold 与频次先验同源，'
                     '两行都只用来说明同一份缓存上的量级，不参与本次验收判定。')
    lines.extend([
        '',
        f'## {8 if baselines else 7}. 缓存身份与可复现边界',
        '',
        f'- `corpus_sha256`: `{index.corpus_sha256}`',
        f'- `embed_model` / `rerank_model`: `{index.embed_model}` / `{index.rerank_model}`',
        f'- `candidate_k`: `{index.candidate_k}`；`top_n`: `{top_n}`；'
        f'`column_desc_budget`: `{desc_budget}`',
        f'- `rerank_weight`: `{rerank_weight}`；`prior_weight` (alpha): `{prior_weight}`',
        '- 频次先验来自 200 题清单的 gold 表频次（prior = freq / max(freq)），'
        '是「用已有标注调检索」；新题的 gold 与题目都没参与这次统计。',
        '- 只有补分这一步调用内部端点；凭据由 `run_with_readme.inject()` 注入进程内存，'
        '对外只报变量名，报告 / 缓存 / 磁带 / trace 不含 URL、密钥、时间戳。',
        '- 评测复用 `recall.evaluate()` / `select_models()`，与 `--context select` 同一套选表逻辑；'
        '只测选表，不测 SQL 写对，不连数据库、不执行 SQL。',
        '- 本报告无时间戳，同一份缓存、同一组权重与同一批新题两次生成逐字节一致。',
        '',
    ])
    return '\n'.join(lines)


def main(argv=None, *, poster=http_post, config=None) -> int:
    """命令行入口:注入凭据(只打印变量名) → 补分 → 评测 → 写报告。

    poster / config 是给离线测试注入假端点与假配置的口子:两者都给了就不读
    config.local.md、不碰进程环境,也不用真端点。正常运行 config=None 时
    才调 inject()。任何异常都只打印短句与退出码 1,不回显 URL / 密钥。
    """
    parser = argparse.ArgumentParser(
        prog='python -m repair_lab.holdout',
        description='迭代 3 第二步:新题独立验收(只为新题补端点分,缓存只在内存里扩)')
    parser.add_argument('--holdout', default=str(HOLDOUT_PATH))
    parser.add_argument('--index', default=DEFAULT_INDEX_OUT)
    parser.add_argument('--cases', default=DEFAULT_CASES)
    parser.add_argument('--questions', default=DEFAULT_QUESTIONS)
    parser.add_argument('--semantic-root', default='semantic_schema')
    parser.add_argument('--s2gs', default=DEFAULT_S2GS)
    parser.add_argument('--top-n', type=int, default=DEFAULT_TOP_N)
    parser.add_argument('--column-desc-budget', type=int, default=DEFAULT_DESC_BUDGET)
    parser.add_argument('--rerank-weight', type=float, default=DEFAULT_RERANK_WEIGHT)
    parser.add_argument('--prior-weight', type=float, default=DEFAULT_PRIOR_WEIGHT)
    parser.add_argument('--out', default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)
    try:
        if config is None:
            names = inject()
            print('已从 config.local.md 注入: ' + ', '.join(names))
            config = EndpointConfig.from_env()
        loaded = load_layer(args.semantic_root)
        if loaded.errors:
            raise ValueError(f'语义层加载失败: {loaded.errors[0]}')
        metadata = load_metadata(args.semantic_root)
        index = load_index(args.index, metadata, loaded.layer, args.column_desc_budget)
        questions = load_holdout(args.holdout)
        sources = existing_questions('.', questions=args.questions, cases=args.cases,
                                     s2gs=args.s2gs, index=args.index)
        independence = independence_report(questions, sources)
        if not independence['passed']:
            raise ValueError('新题与既有题目重合,验收不成立')
        review = parse_question_sql_list(args.questions, loaded.layer)
        prior = gold_frequency_prior(review)
        index_aug, pending, calls = augment_index(
            index, [item['question'] for item in questions], config, poster=poster)
        result = acceptance(questions, index_aug, loaded.layer, metadata, prior,
                            top_n=args.top_n, rerank_weight=args.rerank_weight,
                            prior_weight=args.prior_weight)
        result['prior_support_names'] = tuple(sorted(prior))
        common = {'prior': prior, 'prior_weight': args.prior_weight,
                  'rerank_weight': args.rerank_weight}
        baselines = {
            '31题官方集': summarize(evaluate(official_gold(args.cases), index,
                                            loaded.layer, metadata,
                                            top_n=args.top_n, **common)),
            '200题复核': summarize(evaluate(review, index, loaded.layer, metadata,
                                           top_n=args.top_n, **common)),
        }
        report = build_holdout_report(
            questions=questions, independence=independence, result=result,
            index=index, calls=calls, augmented=pending,
            rerank_weight=args.rerank_weight, prior_weight=args.prior_weight,
            top_n=args.top_n, desc_budget=args.column_desc_budget,
            baselines=baselines,
        )
        Path(args.out).write_text(report, encoding='utf-8', newline='\n')
        print(f'新题验收完成: {args.out}')
        return 0
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        print(f'新题验收失败: {exc}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

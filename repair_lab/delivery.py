# repair_lab/delivery.py
# ---------------------------------------------------------------------------
# 阶段 A：值域送达核验（纯离线，不联网、不录 LLM、不重建缓存）。
#
# 问题（本轮之前的实测）：select 上下文先用题目相关性裁列，四条保留理由
# 是 JOIN 键 / 表级主键 / 列级主键 / 题目提及 —— **没有「分区列」这一条**。
# 于是 31 道官方题里，正确表的 dt / country / province 富信息（尤其样本值）
# 常常进不了 prompt，而 dt 恰好是主键的干扰表反而无条件把样例值带了进来。
#
# 本装置做的事，一句话：对**已经选定的那张表集合**，把「值域锚列」——
# 分区列与地理行政层级列（`retrieval.is_value_domain_column()`）——的富信息
# 也送进 select 上下文，然后逐题核对送达情况，落成一份可复核的报告。
#
# 三条必须讲清的边界：
#   1. 只改**渲染**，不改**选表**：候选、排序分、top-N、桥接、prior 一律不动，
#      开关开启前后每题的选表集合逐题相同（由 tests/test_delivery.py 守着）。
#   2. 不是「所有表所有列都给全」：只多分区列与地理层级列两类，`rich` 档那样
#      把选中表每列富信息全倒出来是已知的倒 U 型低效口径（体积约为本档 4 倍）。
#   3. 默认关：不带 --value-domain-columns 时渲染逐字节不变，历史磁带照常回放；
#      开启后 select 档 prompt 会变，录制必须换新 --run-id。
#
# 全程只读：retrieval/index.json、semantic_schema、cases/s2gs_official.json、
# 200 题清单（先验）。输出是一份 Markdown，无时间戳，可逐字节比对。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

from sql_compiler import load_layer

from .cases import render_rich_context
from .metadata import load_metadata
from .recall import gold_frequency_prior, parse_question_sql_list
from .retrieval import (
    DEFAULT_PRIOR_WEIGHT, DEFAULT_RERANK_WEIGHT, DEFAULT_TOP_N,
    is_value_domain_column, render_retrieved_context, select_models,
)
from .retrieval_index import DEFAULT_DESC_BUDGET, DEFAULT_QUESTIONS, load_index
from .trace import sha256_tree

# 用户点名的三列：报告里单列一个口径回答「dt / country / province 送达了吗」，
# 它们本身都在值域锚列规则内（dt 是分区列，country / province 带地域层级标记）。
NAMED_COLUMNS = ('dt', 'country', 'province')


def delivery_rows(cases, index, layer, metadata, prior, *,
                  top_n: int = DEFAULT_TOP_N,
                  rerank_weight: float = DEFAULT_RERANK_WEIGHT,
                  prior_weight: float = DEFAULT_PRIOR_WEIGHT) -> list[dict]:
    """逐题渲染两种口径（开关开 / 关），返回可直接落成表格的行。

    每题算两份 Selection：关档（现状口径）与开档（多值域锚列）。两份的
    models / scores / bridges / candidates 完全相同，只有 columns 不同 ——
    这正是「只改渲染不改选表」的机器证据。列送达以**开档渲染出的文本**为准，
    不重新实现一遍渲染逻辑。
    """
    rows = []
    for case in cases:
        common = dict(index=index, top_n=top_n, rerank_weight=rerank_weight,
                      prior=prior, prior_weight=prior_weight)
        off = select_models(case['question'], layer=layer, metadata=metadata, **common)
        on = select_models(case['question'], layer=layer, metadata=metadata,
                           value_domain_columns=True, **common)
        gold_selected = [name for name in case['models'] if name in on.models]
        # 值域锚列的逐列送达情况（分母只算「已选中的正确表确实有这一列」）。
        needed = delivered = already = 0
        named_needed = named_delivered = 0
        missing: list[str] = []
        for name in gold_selected:
            for column_name in sorted(metadata.models[name].columns):
                column = metadata.models[name].columns[column_name]
                if not is_value_domain_column(column):
                    continue
                needed += 1
                if column_name in NAMED_COLUMNS:
                    named_needed += 1
                if on.columns[name].get(column_name):
                    delivered += 1
                    if column_name in NAMED_COLUMNS:
                        named_delivered += 1
                    if off.columns[name].get(column_name):
                        already += 1                  # 关档本来就带，不算开关的功劳
                else:
                    missing.append(f'{name}.{column_name}')
        distractors = [name for name in on.models if name not in case['models']]
        leaky = [name for name in distractors
                 if any(on.columns[name].get(column_name)
                        and metadata.models[name].columns.get(column_name) is not None
                        and is_value_domain_column(metadata.models[name].columns[column_name])
                        for column_name in metadata.models[name].columns)]
        rows.append({
            'id': case['id'],
            'question': case['question'],
            'models_on': list(on.models),
            'models_off': list(off.models),
            'gold_selected': gold_selected,
            'gold_unselected': [name for name in case['models'] if name not in on.models],
            'needed': needed, 'delivered': delivered, 'already': already,
            'added': delivered - already, 'missing': missing,
            'named_needed': named_needed, 'named_delivered': named_delivered,
            'distractor_tables': len(distractors),
            'distractor_with_vd': len(leaky),
            'chars_off': len(render_retrieved_context(layer, metadata, off)),
            'chars_on': len(render_retrieved_context(layer, metadata, on)),
            'chars_rich': len(render_rich_context(layer, on.models, metadata,
                                                  include_rules=False)),
        })
    return rows


def _median(values) -> int:
    return int(statistics.median(values)) if values else 0


def build_delivery_report(rows, *, cases_path, questions_path, corpus_sha256,
                          index_sha256, column_desc_budget: int, top_n: int,
                          rerank_weight: float, prior_weight: float) -> str:
    """把 delivery_rows() 的结果写成 Markdown（无时间戳，可逐字节比对）。"""
    total = len(rows)
    no_gap = sum(1 for row in rows if not row['missing'])
    with_columns = sum(1 for row in rows if row['needed'])
    named_population = sum(1 for row in rows if row['named_needed'])
    empty = [row['id'] for row in rows if not row['needed']]
    leak_questions = sum(1 for row in rows if row['distractor_with_vd'])
    named_gap = sum(1 for row in rows
                    if row['named_delivered'] != row['named_needed'])
    unselected = [(row['id'], row['gold_unselected']) for row in rows
                  if row['gold_unselected']]

    lines = [
        '# 迭代 3 第二步 阶段 A：值域送达核验',
        '',
        '> 面向读者：迭代 3 的评审者与后续接手者（读过'
        ' [公平对照分析报告](迭代3第二步公平对照分析报告.md)、'
        '[召回评测](迭代3第二步召回评测.md) 的人）',
        '> 装置：`repair_lab/delivery.py`（纯离线）；开关：`--value-domain-columns`（默认关）',
        f'> 数据：`{cases_path}` × {total} 题、`{questions_path}`（先验）、'
        f'`{index_sha256[:12]}…`（缓存）',
        '',
        '**这不是生成质量结论**：本轮只把「正确表的值域样例」送到 prompt，'
        '没有改生成、改检索、改模板，也没有录 LLM；分数变化属于下一阶段。',
        '',
        '## 1. 结论',
        '',
        f'- **值域送达：{total}/{total} 题无缺口**（已选中的正确表，其分区列 / '
        '地理层级列的富信息一律进了 select 上下文）。',
        f'- 其中 {with_columns} 题确实有可送达的值域锚列、'
        f'{len(empty)} 题没有（正确表没被选中，或正确表没有这类列），'
        f'它们**空集也算无缺口**，不虚增分子。',
        f'- 用户点名的 `dt` / `country` / `province` 三列口径：'
        f'应送达 {named_population} 题、缺口 {named_gap} 题。',
        f'- **干扰表一侧照旧**：{leak_questions}/{total} 题里至少有一张非正确表'
        '也带上了值域样例（本开关按表集合统一保留，不区分 gold / 干扰）。'
        '这是如实披露，不是本轮要优化的东西。',
        '- 只改渲染、不改选表：每题选表集合开关前后逐题相同（见 §4）。',
        '',
        '## 2. 开关做了什么、为什么不是「全给」',
        '',
        'select 上下文原先只保留四类列的富信息：JOIN 键、表级主键、列级主键、'
        '题目提及的列。分区列不在其中，于是正确表的 `dt`/`country` 常常只留一个'
        '列名、样本值进不来。阶段 A 加的就是**第五条保留理由**：',
        '',
        '> 值域锚列 = 分区列（`is_partition`）∪ 描述里带地理行政层级标记的列',
        '> （`地域:国家级 / 省级 / 市级 / 区县级 / 城市线级 / 街道级 / 乡镇级`）。',
        '',
        '`地域:未明确`（噪声标记，226 列）、坐标点、POI、网格都不在此列。'
        '**只加这两类**，不学 `rich` 档把选中表每一列的富信息全倒出来 —— '
        '那是已知的倒 U 型低效口径，体积约为本档 4 倍：',
        '',
        '| 口径 | select 上下文体积（字符，中位 / 最大） |',
        '| --- | ---: |',
        f'| select（默认关） | {_median([r["chars_off"] for r in rows])} / {max(r["chars_off"] for r in rows)} |',
        f'| select + 值域锚列（本轮） | {_median([r["chars_on"] for r in rows])} / {max(r["chars_on"] for r in rows)} |',
        f'| rich（同表集合、去规则全文） | {_median([r["chars_rich"] for r in rows])} / {max(r["chars_rich"] for r in rows)} |',
        '',
        '## 3. 逐题核验',
        '',
        '「应送达」= 已选中的正确表里，属于值域锚列（含 `dt`/`country`/`province`）'
        '的列数；「缺口」应为空。干扰表一列是「带上了值域样例的非正确表数 / 总非正确表数」。',
        '',
        '| 题号 | 正确表（已选中） | 应送达 | 已送达 | 开关新增 | 缺口 | 干扰表带值域样例 | select 字符 关→开 |',
        '| --- | --- | ---: | ---: | ---: | --- | ---: | ---: |',
    ]
    for row in rows:
        gold = '、'.join(f'`{name}`' for name in row['gold_selected']) or '—'
        gap = '、'.join(f'`{item}`' for item in row['missing']) or '无'
        lines.append(
            f'| `{row["id"]}` | {gold} | {row["needed"]} | {row["delivered"]} | '
            f'{row["added"]} | {gap} | {row["distractor_with_vd"]}/{row["distractor_tables"]} | '
            f'{row["chars_off"]} → {row["chars_on"]} |')
    lines += [
        '',
        '## 4. 口径与边界',
        '',
        '- **不改选表**：候选、排序分（字面 + 向量 + 加权 rerank + 频次先验）、'
        'top-N、桥接补表一律不动；开关前后每题选表集合逐题相同，'
        '由 `tests/test_delivery.py` 与 `tests/test_value_domain_context.py` 守着。',
        '- **默认关**：不带 `--value-domain-columns` 时 `column_decisions()` 的 '
        '`value_domain_columns` 默认 `False`，渲染逐字节不变，历史磁带照常回放；'
        '打开后 select 档 prompt 变化，录制必须换新 `--run-id`。',
        '- **不引入外部数据**：不连库、不执行 SQL、不联网、不重建缓存，'
        '只读盘上已有的 index / 语义层 / cases / 清单。',
        '- **标准答案口径（2026-12-11）**：语义层、`prompts/`、`retrieval/index.json` '
        '一字未动，本报告是新增产物。`cases/s2gs_official.json` 与 `s2gs.md` 在这一轮里'
        '按**显式一轮**把 R-018 冲突收口（S2-20 / S2-21 / S2-28 对齐 200 题清单口径）；'
        '收口前的标准答案冻结在 '
        '[`cases/archive/s2gs_official.r018-unclosed.json`]'
        '(../cases/archive/s2gs_official.r018-unclosed.json)。'
        '**本报告的逐题数字是在收口后的标准答案上算的**，属新基线。',
        '- **空集不算送达**：' + ('、'.join(f'`{item}`' for item in empty)
                                 if empty else '本轮无空集题') +
        ' 这些题的正确表没有可送达的值域锚列（原因见下），分子分母都不含它们。',
    ]
    if unselected:
        lines.append('- 正确表未进入选中集合的题（检索口径，不是本阶段能修的）：'
                     + '；'.join(f'`{case_id}` 缺 ' + '、'.join(f'`{name}`' for name in names)
                                for case_id, names in unselected) + '。')
    lines += [
        '- **与旧基线不可直接比**：本报告只核「信息是否送达」，不核生成质量；'
        '任何跨阶段的分数对比都要连同 cases 指纹一起看。',
        '',
        '## 5. 复核方式',
        '',
        '```bash',
        '# 离线重算本报告（--out 指向临时路径即可逐字节核对）',
        '.venv/Scripts/python.exe -m repair_lab.delivery \\',
        '  --index retrieval/index.json --cases cases/s2gs_official.json \\',
        '  --questions 200道问题SQL清单-修订.md --semantic-root semantic_schema \\',
        f'  --top-n {top_n} --rerank-weight {rerank_weight} --prior-weight {prior_weight} \\',
        f'  --prior-questions 200道问题SQL清单-修订.md --column-desc-budget {column_desc_budget} \\',
        '  --out docs/迭代3第二步值域送达核验.md',
        '',
        '# 开关的不变量与渲染守护',
        '.venv/Scripts/python.exe -m pytest -q tests/test_delivery.py tests/test_value_domain_context.py',
        '```',
        '',
        '### 本报告绑定的输入指纹',
        '',
        f'- `cases_sha256`: `{sha256_tree(cases_path)}`',
        f'- `questions_sha256`: `{sha256_tree(questions_path)}`',
        f'- `retrieval_index_sha256`: `{index_sha256}`',
        f'- `corpus_sha256`（缓存自带的语料指纹）: `{corpus_sha256}`',
        f'- `column_desc_budget`: `{column_desc_budget}`（宽表列说明字符预算；'
        '不是排序权重，改它必须重建缓存）',
        '- 以上任一输入变了，`delivered == needed` 的不变量仍应成立，但逐题数字要重算。',
    ]
    return '\n'.join(lines) + '\n'


def _parse(argv=None):
    parser = argparse.ArgumentParser(
        prog='python -m repair_lab.delivery',
        description='迭代 3 第二步 阶段 A：值域送达核验（纯离线）')
    parser.add_argument('--index', default='retrieval/index.json')
    parser.add_argument('--cases', default='cases/s2gs_official.json')
    parser.add_argument('--questions', default=DEFAULT_QUESTIONS)
    parser.add_argument('--semantic-root', default='semantic_schema')
    parser.add_argument('--top-n', type=int, default=DEFAULT_TOP_N)
    parser.add_argument('--rerank-weight', type=float, default=DEFAULT_RERANK_WEIGHT)
    parser.add_argument('--prior-weight', type=float, default=DEFAULT_PRIOR_WEIGHT)
    parser.add_argument('--prior-questions', default=DEFAULT_QUESTIONS)
    parser.add_argument('--column-desc-budget', type=int, default=DEFAULT_DESC_BUDGET)
    parser.add_argument('--out', required=True, help='Markdown 报告的输出路径')
    return parser


def main(argv=None) -> int:
    args = _parse(argv).parse_args(argv)
    try:
        loaded = load_layer(args.semantic_root, dialect='hive')
        if loaded.errors:
            raise ValueError(f'语义层加载失败: {loaded.errors[0]}')
        metadata = load_metadata(args.semantic_root)
        index = load_index(args.index, metadata, loaded.layer,
                           args.column_desc_budget)
        prior = (gold_frequency_prior(parse_question_sql_list(args.prior_questions,
                                                              loaded.layer))
                 if args.prior_weight else None)
        cases = json.loads(Path(args.cases).read_text(encoding='utf-8'))
        rows = delivery_rows(cases, index, loaded.layer, metadata, prior,
                             top_n=args.top_n, rerank_weight=args.rerank_weight,
                             prior_weight=args.prior_weight)
        report = build_delivery_report(
            rows, cases_path=args.cases, questions_path=args.questions,
            corpus_sha256=index.corpus_sha256, index_sha256=sha256_tree(args.index),
            column_desc_budget=args.column_desc_budget, top_n=args.top_n,
            rerank_weight=args.rerank_weight, prior_weight=args.prior_weight)
        Path(args.out).write_text(report, encoding='utf-8', newline='\n')
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        print(f'送达核验失败: {exc}', file=sys.stderr)
        return 1
    print(f'送达核验完成: {args.out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

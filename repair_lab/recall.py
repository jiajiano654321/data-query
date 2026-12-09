# repair_lab/recall.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:纯读盘的选表召回评测。
# 官方集 31 题以 case['models'] 作 90% 门槛;200 题清单以 gold SQL 的物理表
# 映射回语义 model 作泛化复核。报告不替使用者判定缓存是不是真实端点产物。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from sql_compiler import load_layer

from .metadata import load_metadata
from .retrieval import DEFAULT_TOP_N, select_models
from .retrieval_index import (
    DEFAULT_INDEX_OUT, DEFAULT_QUESTIONS, RetrievalIndex, load_index, parse_questions,
)

_TABLE = re.compile(r'\b(?:FROM|JOIN)\s+([A-Za-z_][\w.]*)', re.IGNORECASE)
FULL_STAGES = ('literal', 'embed', 'rerank', 'bridge')
STAGE_SETS = (
    ('仅字面', ('literal',)),
    ('字面+向量', ('literal', 'embed')),
    ('+rerank', ('literal', 'embed', 'rerank')),
    ('+桥接', FULL_STAGES),
)
GATE = 0.90


def _physical_map(layer) -> dict[str, str]:
    """物理表短名 -> 语义 model 名;真实语义层里 170 个短名互不重复。"""
    return {model.physical.table.lower(): name
            for name, model in layer.models.items()}


def parse_question_sql_list(path: Path | str, layer) -> list[dict]:
    """解析 200 题清单,把 gold SQL 的 FROM/JOIN 物理表映射成语义 model。"""
    mapping = _physical_map(layer)
    items = []
    for item in parse_questions(path):
        # Q192 的清单原文把换行写成了字面量 '\n',不然 FROM 会漏掉。
        sql = item['sql'].replace('\\n', '\n')
        gold = set()
        for reference in _TABLE.findall(sql):
            short = reference.split('.')[-1].lower()
            if short in mapping:
                gold.add(mapping[short])
        items.append({
            'id': item['id'], 'question': item['question'],
            'gold': tuple(sorted(gold)), 'sql': item['sql'],
        })
    return items


def official_gold(path: Path | str) -> list[dict]:
    """官方集门槛的 gold 直接用 case['models'],不从 SQL 猜。"""
    cases = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(cases, list) or not cases:
        raise ValueError('cases 必须是非空数组')
    return [
        {
            'id': str(case['id']), 'question': str(case['question']),
            'gold': tuple(sorted(set(case['models']))),
            'sql': case.get('fixed_sql') or case.get('expected_physical_sql'),
        }
        for case in cases
    ]


def evaluate(questions, index: RetrievalIndex, layer, metadata,
             top_n: int = DEFAULT_TOP_N, stages=FULL_STAGES) -> list[dict]:
    """逐题跑检索,返回全命中、漏项、micro 明细与选表数。"""
    results = []
    for item in questions:
        selection = select_models(item['question'], index, layer, metadata,
                                  top_n=top_n, stages=stages)
        gold = frozenset(item['gold'])
        chosen = frozenset(selection.models)
        results.append({
            'id': item['id'], 'question': item['question'],
            'gold': tuple(sorted(gold)), 'models': selection.models,
            'missing': tuple(sorted(gold - chosen)), 'hit': gold <= chosen,
            'selected_count': len(selection.models),
            'bridges_hit': len(gold & frozenset(selection.bridges)),
        })
    return results


def summarize(items) -> dict:
    """把逐题结果汇总成逐题全命中率 + model 级 micro + 选表数分布。"""
    items = list(items)
    total = len(items)
    hit = sum(1 for item in items if item['hit'])
    micro_hit = sum(len(set(item['gold']) & set(item['models'])) for item in items)
    micro_total = sum(len(set(item['gold'])) for item in items)
    distribution = Counter(item['selected_count'] for item in items)
    misses = sorted((str(item['id']), model)
                    for item in items for model in item['missing'])
    return {
        'total': total, 'hit': hit,
        'rate': hit / total if total else 0.0,
        'micro_hit': micro_hit, 'micro_total': micro_total,
        'micro_rate': micro_hit / micro_total if micro_total else 0.0,
        'bridge_hit': sum(int(item.get('bridges_hit', 0)) for item in items),
        'selected_distribution': {str(count): distribution[count]
                                  for count in sorted(distribution)},
        'misses': misses,
    }


def gate_pass(summary: dict, threshold: float = GATE) -> bool:
    """官方集逐题全命中率是否达到门槛;只是数字判定,不鉴定缓存来源。"""
    return summary['rate'] >= threshold


def topn_ablation(questions, index: RetrievalIndex, layer, metadata,
                  top_ns=(10, 12, 15), stages=FULL_STAGES) -> dict[int, dict]:
    return {int(top_n): summarize(evaluate(questions, index, layer, metadata,
                                           top_n=int(top_n), stages=stages))
            for top_n in top_ns}


def stage_ablation(questions, index: RetrievalIndex, layer, metadata,
                   top_n: int = DEFAULT_TOP_N) -> dict[str, dict]:
    return {label: summarize(evaluate(questions, index, layer, metadata,
                                      top_n=top_n, stages=stages))
            for label, stages in STAGE_SETS}


def _pct(value: float) -> str:
    return f'{value * 100:.1f}%'


def _distribution(summary: dict) -> str:
    return ', '.join(f'{count}张×{freq}'
                     for count, freq in sorted(summary['selected_distribution'].items(),
                                              key=lambda pair: int(pair[0]))) or '—'


def _avg_selected(summary: dict) -> str:
    if not summary['total']:
        return '—'
    weighted = sum(int(count) * freq
                   for count, freq in summary['selected_distribution'].items())
    return f'{weighted / summary["total"]:.1f}'


def _summary_row(label: str, summary: dict) -> str:
    return (f'| {label} | {summary["total"]} | {summary["hit"]} | '
            f'{_pct(summary["rate"])} | '
            f'{summary["micro_hit"]}/{summary["micro_total"]} '
            f'({_pct(summary["micro_rate"])}) | {summary["bridge_hit"]} | '
            f'{_distribution(summary)} |')


def _miss_lines(label: str, summary: dict, limit: int = 30) -> list[str]:
    misses = summary['misses']
    if not misses:
        return [f'- {label}: 无漏项。']
    shown = [f'- {label}: `{case_id}` 缺 `{model}`' for case_id, model in misses[:limit]]
    if len(misses) > limit:
        shown.append(f'- {label}: …其余 {len(misses) - limit} 条见逐题结果。')
    return shown


def build_recall_report(*, official: dict, review: dict, topn: dict, stages: dict,
                        index: RetrievalIndex, threshold: float = GATE,
                        provisional: bool = False) -> str:
    """输出 Markdown:门槛 / 复核 / 消融 / 漏项 / 缓存身份,无时间戳。"""
    verdict = ('未判定（注入式缓存，仅验证链路）' if provisional
               else ('通过' if gate_pass(official, threshold) else '不通过'))
    lines = [
        '# 迭代 3 第二步：选表召回评测',
        '',
        f'## 1. {official["total"]} 题门槛（官方集）',
        '',
        '> 官方集门槛：gold = `case[\'models\']`，主指标是逐题全命中率；'
        '缓存若来自注入式假端点，下面的数字只验证链路，不构成真实召回率判定。',
        '',
        f'- 门槛判定：**{verdict}**（阈值 {_pct(threshold)}，'
        f'实测 {official["hit"]}/{official["total"]} = {_pct(official["rate"])}）',
        '',
        f'## 2. 200 题复核（本次读入 {review["total"]} 题）',
        '',
        '> 200 题复核：gold = 清单 SQL 的 FROM/JOIN 物理表映射回语义 model；'
        '此处不作门槛，只看泛化。标题里的 200 是清单名称口径。',
        '',
        '| 集合 | 题数 | 全命中 | 全命中率 | model micro | 桥接补中 | 选表数分布 |',
        '| --- | ---: | ---: | ---: | ---: | ---: | --- |',
        _summary_row('官方集', official),
        _summary_row('复核清单', review),
        '',
        '## 3. top-N 消融（官方集）',
        '',
        '| top-N | 全命中率 | model micro | 平均选表数 |',
        '| ---: | ---: | ---: | ---: |',
    ]
    for top_n in sorted(topn):
        summary = topn[top_n]
        lines.append(f'| {top_n} | {_pct(summary["rate"])} | '
                     f'{summary["micro_hit"]}/{summary["micro_total"]} '
                     f'({_pct(summary["micro_rate"])}) | {_avg_selected(summary)} |')
    lines.extend([
        '',
        '## 4. 阶段消融（官方集）',
        '',
        '| 阶段 | 全命中率 | model micro | 桥接补中 |',
        '| --- | ---: | ---: | ---: |',
    ])
    for label in sorted(stages):
        summary = stages[label]
        lines.append(f'| {label} | {_pct(summary["rate"])} | '
                     f'{summary["micro_hit"]}/{summary["micro_total"]} '
                     f'({_pct(summary["micro_rate"])}) | {summary["bridge_hit"]} |')
    lines.extend(['', '## 5. 漏项清单', ''])
    lines.extend(_miss_lines('官方集', official))
    lines.extend(_miss_lines('复核清单', review))
    lines.extend([
        '',
        '## 6. 缓存身份与边界',
        '',
        f'- `corpus_sha256`: `{index.corpus_sha256}`',
        f'- `embed_model`: `{index.embed_model}`',
        f'- `rerank_model`: `{index.rerank_model}`',
        f'- `candidate_k`: `{index.candidate_k}`',
        '- 本报告纯读盘复算；真实端点是否可用、缓存是否由真实端点生成，需由使用者核对。',
        '- 「全命中」只表示 gold 表集合被选中，不表示 SQL 写对；门槛未过时调检索，不进入 LLM 录制。',
        '',
    ])
    return '\n'.join(lines)


def main(argv=None) -> int:
    """命令行入口:读缓存 / 语义层 / 两套题,算报告;不联网、不碰 LLM 磁带。"""
    parser = argparse.ArgumentParser(
        prog='python -m repair_lab.recall',
        description='迭代 3 第二步:纯读盘的选表召回评测')
    parser.add_argument('--index', default=DEFAULT_INDEX_OUT)
    parser.add_argument('--cases', default='cases/s2gs_official.json')
    parser.add_argument('--questions', default=DEFAULT_QUESTIONS)
    parser.add_argument('--semantic-root', default='semantic_schema')
    parser.add_argument('--top-n', type=int, default=DEFAULT_TOP_N)
    parser.add_argument('--out', default=None, help='不写文件则打印到 stdout')
    parser.add_argument('--provisional', action='store_true',
                        help='标注为注入式缓存:门槛判定写「未判定」')
    args = parser.parse_args(argv)
    try:
        loaded = load_layer(args.semantic_root)
        if loaded.errors:
            raise ValueError(f'语义层加载失败: {loaded.errors[0]}')
        metadata = load_metadata(args.semantic_root)
        index = load_index(args.index, metadata, loaded.layer)
        official_questions = official_gold(args.cases)
        review_questions = parse_question_sql_list(args.questions, loaded.layer)
        official_results = evaluate(official_questions, index, loaded.layer, metadata,
                                    top_n=args.top_n)
        review_results = evaluate(review_questions, index, loaded.layer, metadata,
                                  top_n=args.top_n)
        report = build_recall_report(
            official=summarize(official_results), review=summarize(review_results),
            topn=topn_ablation(official_questions, index, loaded.layer, metadata),
            stages=stage_ablation(official_questions, index, loaded.layer, metadata,
                                  top_n=args.top_n),
            index=index, provisional=args.provisional,
        )
        if args.out:
            Path(args.out).write_text(report, encoding='utf-8', newline='\n')
        else:
            print(report)
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        print(f'召回评测失败: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

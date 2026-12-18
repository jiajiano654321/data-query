# repair_lab/recall.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:纯读盘的选表召回评测。
# 官方集 31 题以 case['models'] 作 90% 门槛;200 题清单以 gold SQL 的物理表
# 映射回语义 model 作泛化复核。报告不替使用者判定缓存是不是真实端点产物。
#
# 这个文件在整条链路里的位置:
#   retrieval/index.json + cases/s2gs_official.json + 200道问题SQL清单-修订.md
#     -> official_gold() / parse_question_sql_list() 得到两套 gold
#     -> evaluate() 逐题调 retrieval.select_models()（与 run 用的是同一实现）
#     -> summarize() / topn_ablation() / stage_ablation() 汇总
#     -> build_recall_report() 输出 Markdown（无时间戳,可逐字节比对）
#   全程只读磁盘、不联网、不碰 LLM、不执行 SQL、不连数据库。
#
# 五个必须讲清的口径:
#   1. 主指标是「逐题全命中」:gold 表集合 ⊆ 选中的表,少一张整题算失败;
#      另报「model 级 micro」(所有题的 gold 表里命中了几张)作补充。
#   2. 门槛只认官方集 31 题的 case['models'];200 题复核不作门槛,只看泛化。
#      --provisional 会强制把判定写成「未判定」,供注入式假缓存验证链路时用。
#   3. 只测选表,不测 SQL 写对。门槛不过就停在调检索,不进入 LLM 录制,
#      也不写「select 更好 / 更差」的结论。
#   4. gold_frequency_prior() 用**同一份 200 题清单的 gold** 统计表频次,
#      归一化后当打分先验(alpha 默认 1.0,可开关)。这是「用已有标注调
#      检索」,不是新模型,不需要新端点;代价是 200 题复核的 gold 与先验
#      同源,打开先验后它**不构成独立验证**,只能看同分布上的变化。
#   5. --column-desc-budget 是语料口径开关(默认 800),不是排序权重:
#      load_index() 要拿它和当前语义层重算语料指纹,必须和建缓存那次一致;
#      报告 §7 记下这个值。改它就得重建缓存,改排序权重则不必。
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
from .retrieval import (
    DEFAULT_PRIOR_WEIGHT, DEFAULT_RERANK_WEIGHT, DEFAULT_TOP_N, select_models,
)
from .retrieval_index import (
    DEFAULT_DESC_BUDGET, DEFAULT_INDEX_OUT, DEFAULT_QUESTIONS, RetrievalIndex,
    load_index, parse_questions,
)

# 从 gold SQL 里抓 FROM / JOIN 后面的表名。不用 sqlglot 解析:清单里的 SQL
# 形状很规整,正则够用且零新依赖;抓不到的表名后面静默跳过(不算 gold)。
_TABLE = re.compile(r'\b(?:FROM|JOIN)\s+([A-Za-z_][\w.]*)', re.IGNORECASE)
FULL_STAGES = ('literal', 'embed', 'rerank', 'prior', 'bridge')  # 完整链路与 select 上下文一致
STAGE_SETS = (
    ('仅字面', ('literal',)),
    ('字面+向量', ('literal', 'embed')),
    ('+rerank', ('literal', 'embed', 'rerank')),
    ('+频次先验', ('literal', 'embed', 'rerank', 'prior')),
    ('+桥接', FULL_STAGES),
)
# alpha 消融的档位:0 是「先验关掉」的对照,1.0 是默认起点,往上到 3.0 看
# 一味偏向高频表会不会把低频但必需的表挤出去。扫档位不重建缓存、不联网。
PRIOR_ALPHAS = (0.0, 0.5, 1.0, 2.0, 3.0)
GATE = 0.90  # 用户原话「召回率,要保证 90% 以上」;只对官方集生效


def _physical_map(layer) -> dict[str, str]:
    """物理表短名 -> 语义 model 名;真实语义层里 170 个短名互不重复。

    清单 SQL 写的是物理表名(可能带库前缀),而检索选出来的是语义 model 名;
    这张映射表是两者唯一的桥梁,建表依据仍是 sql_compiler 的语义层,
    不在这里另抄一份表名清单。
    """
    return {model.physical.table.lower(): name
            for name, model in layer.models.items()}


def parse_question_sql_list(path: Path | str, layer) -> list[dict]:
    """解析 200 题清单,把 gold SQL 的 FROM/JOIN 物理表映射成语义 model。

    返回 [{'id', 'question', 'gold'(排序后的语义名 tuple), 'sql'}, ...];
    'sql' 原样留着供人工对照,不参与自动判定、不执行、不连库。
    """
    mapping = _physical_map(layer)
    items = []
    for item in parse_questions(path):
        # Q192 的清单原文把换行写成了字面量 '\n',不然 FROM 会漏掉。
        sql = item['sql'].replace('\\n', '\n')
        gold = set()
        for reference in _TABLE.findall(sql):
            # 可能写成 db.table,只取最后一段短名;映射不到就跳过,
            # 免得把库名 / 别名当成一张 gold 表拉低所有题的命中率。
            short = reference.split('.')[-1].lower()
            if short in mapping:
                gold.add(mapping[short])
        items.append({
            'id': item['id'], 'question': item['question'],
            'gold': tuple(sorted(gold)), 'sql': item['sql'],
        })
    return items


def gold_frequency_prior(questions) -> dict[str, float]:
    """200 题清单的 gold 表频次 -> prior = freq / max(freq),最高频表得 1.0。

    questions 是 parse_question_sql_list() 的返回值;每题的 gold 里每张表
    计一次(同题重复表名已被 tuple(sorted(set)) 去重),按 model 名排序返回。
    2026-12-10 清单更新后实测 200 题 / 48 张 gold 表(14 道题的
    dwd_trace_di 改成 dwd_device_history_track_di),最高频
    dwd_device_history_track_di 82 次,其次 dim_app_id_info 14、
    dwd_device_app_all 13、ods_android_daa_1h 9;所以它们的 prior 依次是
    1.0、14/82、…、9/82。
    空清单 / 没有 gold 表时返回 {},调用方拿到空字典就等于先验没开。

    **这不是新模型,是「用已有标注调检索」**:数据来自清单里人工写好的 gold
    SQL,不调端点、不训练、不进检索缓存;由调用方算好字典交给
    retrieval.select_models(),后者只按 alpha 加到候选集排序分上。
    代价必须说清:200 题复核的 gold 也出自这同一份清单,打开先验后
    复核集和先验同源,**不构成独立验证**,只能看同分布上的变化;
    官方集 31 题的 case['models'] 没参与频次统计,仍是门槛口径。
    """
    counts = Counter(model for item in questions for model in item['gold'])
    highest = max(counts.values(), default=0)
    if not highest:
        return {}
    return {name: count / highest for name, count in sorted(counts.items())}


def official_gold(path: Path | str) -> list[dict]:
    """官方集门槛的 gold 直接用 case['models'],不从 SQL 猜。

    这是 D1 定下的唯一门槛口径:题目点名要用哪些表,检索就得全挑出来。
    'sql' 取 fixed_sql 或 expected_physical_sql,只是随结果记下来供人工对照,
    和 expected_physical_sql 不参与自动判定一样,这里也不拿它算 gold。
    """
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
             top_n: int = DEFAULT_TOP_N, stages=FULL_STAGES,
             rerank_weight: float = DEFAULT_RERANK_WEIGHT,
             prior: dict[str, float] | None = None,
             prior_weight: float = DEFAULT_PRIOR_WEIGHT) -> list[dict]:
    """逐题跑检索,返回全命中、漏项、micro 明细与选表数。

    直接调 retrieval.select_models(),所以消融 / 评测 / 真实 run 三处是同一套
    选表逻辑;rerank_weight 与先验的 prior / prior_weight 都原样透传,
    避免「评测用一个权重、run 用另一个」。prior 由 gold_frequency_prior()
    从 200 题清单 gold 算出,传 None 或 alpha=0 等于关掉这一路。
    每条结果含:
        gold / models:gold 表与选中表(都排序)
        missing      :gold 里没被选中的表,给报告漏项清单用
        hit          :gold <= chosen,即「逐题全命中」,门槛就数它
        selected_count:选了几张表,给选表数分布与成本口径用
        bridges_hit  :gold 里有多少张是靠桥接 BFS 补进来的
    """
    results = []
    for item in questions:
        selection = select_models(item['question'], index, layer, metadata,
                                  top_n=top_n, stages=stages,
                                  rerank_weight=rerank_weight,
                                  prior=prior, prior_weight=prior_weight)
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
    """把逐题结果汇总成逐题全命中率 + model 级 micro + 选表数分布。

    rate        = 全命中题数 / 总题数(门槛指标)
    micro_rate  = 所有题里命中的 gold 表数 / gold 表总数(不放过每张表)
    misses      = 排序后的 (题号, model) 清单,报告只展示前 30 条
    selected_distribution 的键统一转成字符串,方便写进 JSON / Markdown 时排序稳定。
    """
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
    """官方集逐题全命中率是否达到门槛;只是数字判定,不鉴定缓存来源。

    缓存是注入式假端点生成的还是真端点生成的,这里看不出来也不猜;
    由调用方通过 --provisional 明确声明,报告里才写「未判定」。
    """
    return summary['rate'] >= threshold


def topn_ablation(questions, index: RetrievalIndex, layer, metadata,
                  top_ns=(10, 12, 15), stages=FULL_STAGES,
                  rerank_weight: float = DEFAULT_RERANK_WEIGHT,
                  prior: dict[str, float] | None = None,
                  prior_weight: float = DEFAULT_PRIOR_WEIGHT) -> dict[int, dict]:
    """对 top-N = 10 / 12 / 15 各跑一遍官方集,看「多挑几张」有没有用。

    先验字典与 alpha 跟主评测用同一份,否则消融表和 §1 门槛数字不是一个口径。
    """
    return {int(top_n): summarize(evaluate(questions, index, layer, metadata,
                                           top_n=int(top_n), stages=stages,
                                           rerank_weight=rerank_weight,
                                           prior=prior, prior_weight=prior_weight))
            for top_n in top_ns}


def stage_ablation(questions, index: RetrievalIndex, layer, metadata,
                   top_n: int = DEFAULT_TOP_N,
                   rerank_weight: float = DEFAULT_RERANK_WEIGHT,
                   prior: dict[str, float] | None = None,
                   prior_weight: float = DEFAULT_PRIOR_WEIGHT) -> dict[str, dict]:
    """按 STAGE_SETS 逐层开阶段,定位是哪一步把召回率打下去的。

    12-09 改成归一化加权之前,这张表曾显示:仅字面 64.5% → 字面+向量 71.0%
    → +rerank 45.2%(当时 rerank 分直接覆盖融合分);现在 +rerank 只是把
    归一化后的精排分按权重叠加,能直接看出这一步是帮忙还是拖累。
    '+rerank' 与 '+频次先验' 两行就是先验的开/关对照(只有 'prior' stage
    差一个,alpha 相同),所以关先验不需要另跑一次完整评测。
    """
    return {label: summarize(evaluate(questions, index, layer, metadata,
                                      top_n=top_n, stages=stages,
                                      rerank_weight=rerank_weight,
                                      prior=prior, prior_weight=prior_weight))
            for label, stages in STAGE_SETS}


def alpha_ablation(questions, index: RetrievalIndex, layer, metadata,
                   prior: dict[str, float] | None = None,
                   alphas=PRIOR_ALPHAS, top_n: int = DEFAULT_TOP_N,
                   stages=FULL_STAGES,
                   rerank_weight: float = DEFAULT_RERANK_WEIGHT) -> dict[float, dict]:
    """扫 alpha 档位(默认 0 / 0.5 / 1.0 / 2.0 / 3.0),看先验给多少权重合适。

    只换 prior_weight,其余参数与主评测一致;纯读盘、不联网、不碰缓存。
    alpha=0 那一行等价于「先验关掉」,是这次加先验的单变量对照。
    注意官方集没有参与频次统计,这张表在官方集上算还算独立;
    若拿 200 题复核扫档,数字只能当同分布参考(先验与复核同源)。
    """
    return {float(alpha): summarize(evaluate(questions, index, layer, metadata,
                                             top_n=top_n, stages=stages,
                                             rerank_weight=rerank_weight,
                                             prior=prior,
                                             prior_weight=float(alpha)))
            for alpha in alphas}


def _pct(value: float) -> str:
    """报告统一用一位小数百分比,保证两次运行的 Markdown 逐字节一致。"""
    return f'{value * 100:.1f}%'


def _distribution(summary: dict) -> str:
    """把 {'12': 30, '13': 1} 写成「12张×30, 13张×1」。"""
    return ', '.join(f'{count}张×{freq}'
                     for count, freq in sorted(summary['selected_distribution'].items(),
                                              key=lambda pair: int(pair[0]))) or '—'


def _avg_selected(summary: dict) -> str:
    """从选表数分布反推平均选表数,不用再跑一遍检索。"""
    if not summary['total']:
        return '—'
    weighted = sum(int(count) * freq
                   for count, freq in summary['selected_distribution'].items())
    return f'{weighted / summary["total"]:.1f}'


def _summary_row(label: str, summary: dict) -> str:
    """§2 那张两行表格的一行;列顺序与表头必须对齐。"""
    return (f'| {label} | {summary["total"]} | {summary["hit"]} | '
            f'{_pct(summary["rate"])} | '
            f'{summary["micro_hit"]}/{summary["micro_total"]} '
            f'({_pct(summary["micro_rate"])}) | {summary["bridge_hit"]} | '
            f'{_distribution(summary)} |')


def _miss_lines(label: str, summary: dict, limit: int = 30) -> list[str]:
    """漏项清单最多 30 条;其余只报条数,免得报告随缓存变化无限膨胀。"""
    misses = summary['misses']
    if not misses:
        return [f'- {label}: 无漏项。']
    shown = [f'- {label}: `{case_id}` 缺 `{model}`' for case_id, model in misses[:limit]]
    if len(misses) > limit:
        shown.append(f'- {label}: …其余 {len(misses) - limit} 条见逐题结果。')
    return shown


def build_recall_report(*, official: dict, review: dict, topn: dict, stages: dict,
                        index: RetrievalIndex, threshold: float = GATE,
                        provisional: bool = False,
                        rerank_weight: float = DEFAULT_RERANK_WEIGHT,
                        prior_weight: float = DEFAULT_PRIOR_WEIGHT,
                        alphas: dict | None = None,
                        desc_budget: int = DEFAULT_DESC_BUDGET) -> str:
    """输出 Markdown:门槛 / 复核 / 消融 / 漏项 / 缓存身份,无时间戳。

    verdict 三种取值:provisional 为真时强制「未判定（注入式缓存，仅验证链路）」;
    否则按官方集 rate 与阈值比出「通过 / 不通过」。200 题复核只写数字不判定。
    rerank_weight / prior_weight 与 alpha 消融表写进报告,让排序口径自带;
    desc_budget 写进 §7,让语料口径自带(它是内容开关,不是排序权重)。
    同一缓存、同一组权重仍逐字节一致。§7 明确写出频次先验来自 200 题清单
    gold、属于「用已有标注调检索」,以及复核集因此不构成独立验证。
    报告里的文案、表头、标点都是产物的一部分(能被逐字节比对),不要顺手改。
    """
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
    if alphas:
        lines.extend([
            '',
            '## 5. alpha 消融（官方集；先验来自 200 题清单 gold）',
            '',
            '| alpha | 全命中率 | model micro |',
            '| ---: | ---: | ---: |',
        ])
        for alpha in sorted(alphas):
            summary = alphas[alpha]
            lines.append(f'| {alpha} | {_pct(summary["rate"])} | '
                         f'{summary["micro_hit"]}/{summary["micro_total"]} '
                         f'({_pct(summary["micro_rate"])}) |')
        lines.extend([
            '',
            '> alpha=0 等价于关掉频次先验；官方集 31 题的 gold 没参与频次统计，'
            '这张表算独立对照。200 题复核与先验同源，不拿它扫档判定。',
        ])
    lines.extend(['', '## 6. 漏项清单', ''])
    lines.extend(_miss_lines('官方集', official))
    lines.extend(_miss_lines('复核清单', review))
    lines.extend([
        '',
        '## 7. 缓存身份与边界',
        '',
        f'- `corpus_sha256`: `{index.corpus_sha256}`',
        f'- `embed_model`: `{index.embed_model}`',
        f'- `rerank_model`: `{index.rerank_model}`',
        f'- `candidate_k`: `{index.candidate_k}`',
        f'- `rerank_weight`: `{rerank_weight}`',
        f'- `prior_weight` (alpha): `{prior_weight}`',
        f'- `column_desc_budget`: `{desc_budget}`（宽表列说明字符预算；'
        '-1 = 不压缩的全文语料，0 = 不留宽表列说明；默认 800）',
        '- 语料压缩只作用于超过 2000 字符的宽表：列名全留、列说明按全语料 IDF '
        '价值挑进预算，其余文档原样；它只改检索语料，不改渲染给 LLM 的上下文。'
        '改预算等于改语料，`corpus_sha256` 会变，必须 `--mode index` 重建，'
        '且建缓存 / 评测 / `--context select` 要用同一个预算值。',
        '- 频次先验来自 200 题清单的 gold 表频次（prior = freq / max(freq)），'
        '是「用已有标注调检索」，不是新模型；200 题复核的 gold 出自同一份清单，'
        '因此打开先验后复核不构成独立验证。',
        "- 频次先验可关：stages 去掉 'prior'，或 --prior-weight 0；"
        "阶段消融里 '+rerank' 与 '+频次先验' 是它的开/关对照。",
        '- `corpus_sha256` 必须与当前语义层重算的语料指纹一致；不一致时 `load_index()` '
        '会要求 `--mode index` 重建，重建后必须重跑本报告，旧数字不能沿用。',
        '- 门槛判定只对官方集 31 题有效；是否录制 `--context select` 的 LLM 仍需单独确认。',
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
    # 语料压缩开关:必须和建缓存那次一样,load_index() 才认这份缓存。
    # -1 是全文语料,0 是宽表不留列说明;默认 800 与 --mode index 一致。
    # 它不参与排序、不联网,但改了它就得重建缓存(语料指纹会变)。
    parser.add_argument('--column-desc-budget', type=int, default=DEFAULT_DESC_BUDGET,
                        help='宽表列说明字符预算(默认 800,-1 = 不压缩,0 = 不留列说明)')
    # 调检索时扫权重用:0 = 完全不看精排,越大 rerank 在三路里占比越高。
    # 只影响排序,不改动缓存、不触发联网,所以同一份 index.json 可反复扫。
    parser.add_argument('--rerank-weight', type=float, default=DEFAULT_RERANK_WEIGHT)
    # alpha:清单频次先验的权重,默认 1.0 作起点;0 = 完全关掉这一路。
    # --prior-questions 指明先验从哪份清单统计(默认就是复核用的那一份),
    # 显式写出来是为了让「先验与复核同源」这件事在命令里看得见。
    parser.add_argument('--prior-weight', type=float, default=DEFAULT_PRIOR_WEIGHT)
    parser.add_argument('--prior-questions', default=None,
                        help='频次先验来源清单,默认与 --questions 相同')
    parser.add_argument('--out', default=None, help='不写文件则打印到 stdout')
    parser.add_argument('--provisional', action='store_true',
                        help='标注为注入式缓存:门槛判定写「未判定」')
    args = parser.parse_args(argv)
    try:
        loaded = load_layer(args.semantic_root)
        if loaded.errors:
            raise ValueError(f'语义层加载失败: {loaded.errors[0]}')
        metadata = load_metadata(args.semantic_root)
        # 传 metadata 和 layer 是为了让 load_index() 顺手核对语料指纹:
        # 语义层改过却没重建缓存时,这里直接失败,不会拿旧缓存给出假数字。
        # desc_budget 也要与建缓存时一致,同一版语料才算得出同一个指纹。
        index = load_index(args.index, metadata, loaded.layer, args.column_desc_budget)
        official_questions = official_gold(args.cases)
        review_questions = parse_question_sql_list(args.questions, loaded.layer)
        # 先验只从清单里人工写好的 gold SQL 统计,不进缓存、不联网;
        # 默认与复核用同一份清单 —— 报告 §7 会写明复核因此不独立。
        # alpha=0 时干脆不算、也不读先验清单,保证这一路真的能关干净。
        prior = None
        if args.prior_weight:
            prior = gold_frequency_prior(parse_question_sql_list(
                args.prior_questions or args.questions, loaded.layer))
        common = {'prior': prior, 'prior_weight': args.prior_weight,
                  'rerank_weight': args.rerank_weight}
        official_results = evaluate(official_questions, index, loaded.layer, metadata,
                                    top_n=args.top_n, **common)
        review_results = evaluate(review_questions, index, loaded.layer, metadata,
                                  top_n=args.top_n, **common)
        report = build_recall_report(
            official=summarize(official_results), review=summarize(review_results),
            topn=topn_ablation(official_questions, index, loaded.layer, metadata,
                               **common),
            stages=stage_ablation(official_questions, index, loaded.layer, metadata,
                                  top_n=args.top_n, **common),
            alphas=alpha_ablation(official_questions, index, loaded.layer, metadata,
                                  prior, top_n=args.top_n,
                                  rerank_weight=args.rerank_weight),
            index=index, provisional=args.provisional,
            rerank_weight=args.rerank_weight, prior_weight=args.prior_weight,
            desc_budget=args.column_desc_budget,
        )
        if args.out:
            # newline='\n' 固定 LF;报告里没有时间戳,同一缓存两次写出的字节一样。
            Path(args.out).write_text(report, encoding='utf-8', newline='\n')
        else:
            print(report)
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        # 只把异常短句打到 stderr 并返回 1;缓存 / 配置里的地址、密钥不会出现在这里。
        print(f'召回评测失败: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

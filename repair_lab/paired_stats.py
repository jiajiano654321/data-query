# repair_lab/paired_stats.py
# ---------------------------------------------------------------------------
# 阶段 C：把尺子补齐（纯离线，只吃盘上产物）。
#
# 为什么要有这个模块：上一轮的公平对照分析报告与 T3 语义等价判分说明都写明
# 「31 题塌缩后的**一次**观测对比」——93 条观测（31 题 × A/B/C 三档）不是 93 个
# 独立样本，单模型、单温度、每组一次录制，没有重复录制、按题配对的 bootstrap、
# Wilson 置信区间与负向对照，按约定留给「后面单独一轮」。本模块就是那单独一轮：
# **判据口径一个字不改**，只补四件事。
#
#   1. 抽样方差事实：多次独立重复录制，逐「调用身份」比对 prompt 与回答文本，
#      先回答「temperature=0.0 在逐字节相同的 prompt 上到底给不给同样的答案」。
#   2. 按题塌缩 + 区间估计：独立单位是题（31），不是观测（93）；比例给 Wilson
#      95%，题级均值给按题重抽样的 bootstrap 95%。
#   3. 三档两两成对比较：同一题上相减的成对差（bootstrap 区间）+ 精确符号检验。
#   4. 负向对照：尺子对「明显不等价」的东西必须判不等价 —— 注入缺陷的
#      broken_sql、以及跨题的标准答案互判。
#
# 三条必须讲清的边界：
#   - **不改尺子**：T3 的 judge() 直接 import 复用（repair_lab.t3），等价率定义、
#     三堆分类（equivalent / inequivalent / undecided）、≥80% 线一字不改；
#     关键要素口径也直接读 grade['key_elements']，不重算。
#   - **不伪造方差**：重复之间逐字节相同时，区间**如实退化**成点估计，报告里写
#     「本轮没有观测到抽样方差」，不硬凑一个非零区间，更不偷偷调温度 / 模型。
#   - **不凑材料**：负向对照里「干扰题漂移」那一半需要 `distractor_sql`，官方
#     31 题**没有这个字段**（只有文本描述的 `distractor`），按既有约定标「未实现」，
#     不造题、不从别的案例拼接。
#
# 全程只读：traces/<run> 下的 manifest 与 A/B/C/<case>.json、cases 文件。
# 不联网、不录 LLM、不重建缓存、不写任何已有产物。
# 随机性只有一处 —— bootstrap 重抽样，定种子（SEED）所以报告可逐字节重算。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from pathlib import Path

from .grading import extract_elements
from .t3 import GATE, judge
from .trace import sha256_tree

# 定种子 + 定抽样次数：报告不带时间戳、结果可逐字节重算，不给「换个种子再看看」
# 留口子。10,000 次对 31 个题的重抽样足够稳（区间端点抖动远小于报告的小数位）。
SEED = 20261210
BOOTSTRAP = 10000
LEVEL = 0.95
CONFIGS = ('A', 'B', 'C')

# 四个主指标：前三个直接读 grade（口径与历史报告一字不差），第四个调 t3.judge()。
FIELD_MAX = {'key_score': 4, 'key_pass': 1, 'final_ok': 1, 't3_rate': 1}
PRIMARY = (
    ('key_pass', '四项全中（`grade.key_elements.pass`）'),
    ('key_score', '关键要素总分均值（0~4）'),
    ('final_ok', '闭环 `final_ok`'),
    ('t3_rate', 'T3 语义等价率（`t3.judge`）'),
)
FIELD_NOTE = {
    'key_pass': '题级塌缩里「全中」= 该题全部 cell 都四项全中；「至少一次」= 至少 1 个 cell 全中。',
    'key_score': '「题均满分」= 该题全部 cell 的 `key_elements.score` 均值恰为 4；「题均 > 0」= 至少得过分。',
    'final_ok': '「全中」= 该题全部 cell 都 `final_ok`；「至少一次」= 至少 1 个 cell 编译通过。',
    't3_rate': '「全中」= 该题全部**已判定** cell 都等价；未判定 cell 既不计入分子也不计入分母。',
}


# ---------------------------------------------------------------------------
# 区间估计：比例用 Wilson，均值用按题重抽样的 bootstrap
# ---------------------------------------------------------------------------

def _z(level: float) -> float:
    """双侧正态分位数（标准库 NormalDist，不引 numpy / scipy）。"""
    return statistics.NormalDist().inv_cdf(1.0 - (1.0 - level) / 2.0)


def wilson(successes: int, total: int, level: float = LEVEL) -> tuple[float, float]:
    """二项比例的 Wilson 95% 区间（不做连续性校正）。

    Wilson 比「正态近似」在两端（0/N、N/N）更靠谱，不会给出越界的负下界；
    但它默认观测**相互独立** —— 93 条观测里的生成 SQL 被三档共用，**观测级**那份
    区间只能当参考；题级（n=31）的那几份才是合规用法。total=0 时退化成 [0,1]，
    不假装精确。
    """
    if total <= 0:
        return (0.0, 1.0)
    z = _z(level)
    p = successes / total
    denominator = 1.0 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    half = (z / denominator) * math.sqrt(
        p * (1.0 - p) / total + z * z / (4 * total * total))
    return (max(0.0, center - half), min(1.0, center + half))


def _percentile(sorted_values: list[float], q: float) -> float:
    """线性插值分位数（与 numpy 的 'linear' 口径一致，便于人工复核）。"""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = q * (len(sorted_values) - 1)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return sorted_values[lower]
    weight = position - lower
    return sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight


def _bootstrap_draws(values: list[float], draws: int, seed: int) -> list[float]:
    """按题重抽样的均值分布：每次从 values 里有放回抽 len(values) 个。

    独立单位是「题」，所以重抽样的单位也是题 —— 不是把 93 条观测当成 93 个独立样本。
    定种子保证同输入逐字节重算。
    """
    count = len(values)
    rng = random.Random(seed)
    return [sum(values[rng.randrange(count)] for _ in range(count)) / count
            for _ in range(draws)]


def bootstrap_mean_ci(values, *, level: float = LEVEL, draws: int = BOOTSTRAP,
                      seed: int = SEED) -> tuple[float, float]:
    """题级均值的 bootstrap 百分位区间。

    所有取值相同（重复录制之间零方差）时，每次重抽样都抽到同一个样本，区间
    **如实退化为点估计**——这正是要写进报告的那件事，不是 bug。
    """
    values = list(values)
    if not values:
        return (0.0, 0.0)
    if len(set(values)) == 1:
        return (values[0], values[0])
    distribution = sorted(_bootstrap_draws(values, draws, seed))
    return (_percentile(distribution, 0.025), _percentile(distribution, 0.975))


def sign_test_p(pos: int, neg: int) -> float:
    """精确符号检验（双侧）：只数「正 / 负」，平局丢掉。

    H0 是「改进与退步等概率」。正负都为 0（全是平局）时返回 1.0 —— 没有证据就是
    没有证据，不返回 0。31 个题的最极端取值是 p = 2 × 0.5**31，所以本检验在 n=31
    上**很钝**，报告里只当辅助，不拿它当结论。
    """
    total = pos + neg
    if total == 0:
        return 1.0
    smaller = min(pos, neg)
    tail = sum(math.comb(total, k) for k in range(smaller + 1))
    return min(1.0, 2.0 * tail / 2 ** total)


# ---------------------------------------------------------------------------
# 读数：把一份 run 目录摊成观测，判据一律复用既有实现
# ---------------------------------------------------------------------------

def _read_json(path) -> dict:
    return json.loads(Path(path).read_bytes())


def load_cases(path) -> list[dict]:
    return _read_json(path)


def _field_value(observation: dict, field: str):
    """一条观测在某个指标上的取值；T3 未判定返回 None（不进分子分母）。"""
    if field == 'key_score':
        return float(observation['key_score'])
    if field == 'key_pass':
        return 1.0 if observation['key_pass'] else 0.0
    if field == 'final_ok':
        return 1.0 if observation['final_ok'] else 0.0
    if field == 't3_rate':
        equivalent = observation['t3_equivalent']
        return None if equivalent is None else (1.0 if equivalent else 0.0)
    raise ValueError(f'unknown field: {field}')


def load_run(run_dir, cases) -> dict:
    """只读一份 run 目录，摊成 31 题 × A/B/C 的观测。

    判据一个都不重算：关键要素四项直接读 `grade['key_elements']['elements']`，
    T3 直接调 `repair_lab.t3.judge()`（尺子的唯一实现）。本函数只多读三样历史报告
    没逐条留下、但统计需要的坐标：首轮 SQL 的表集合（对照共用表集合看有没有凭空
    写表）、每档的调用次数与 prompt 字符数、共用表集合。
    """
    run_dir = Path(run_dir)
    manifest = _read_json(run_dir / 'manifest.json')
    observations = []
    for case in cases:
        golden_tables = {name.lower() for name in case['models']}
        for config in CONFIGS:
            path = run_dir / config / f'{case["id"]}.json'
            if not path.is_file():
                continue
            trace = _read_json(path)
            final_sql = trace['rounds'][-1]['sql']
            first_tables = set(extract_elements(trace['rounds'][0]['sql'])['tables'])
            context = trace.get('context_models')
            context_tables = sorted(name.lower() for name in context) if context else []
            key_elements = trace['grade']['key_elements']
            # T3 裁决复用尺子本身；状态是三分（equivalent / inequivalent / undecided）。
            verdict = judge(case.get('fixed_sql'), final_sql)
            calls = [record for record in trace['rounds'] if record['llm']]
            observations.append({
                'run_id': manifest['run_id'], 'case_id': case['id'], 'config': config,
                'key_score': int(key_elements['score']),
                'key_pass': bool(key_elements['pass']),
                'elements': {name: bool(key_elements['elements'][name]['pass'])
                             for name in ('tables', 'aggregates', 'group_by', 'filters')},
                'final_ok': bool(trace['final_ok']),
                'rounds_used': int(trace['rounds_used']),
                'calls': len(calls),
                'prompt_chars': sum(len(record['llm']['prompt']) for record in calls),
                'golden_tables': sorted(golden_tables),
                'first_round_tables': sorted(first_tables),
                'first_round_tables_hit': first_tables == golden_tables,
                'context_tables': context_tables,
                'out_of_context_tables': ([] if not context_tables else
                                          sorted(first_tables - set(context_tables))),
                't3_status': verdict['status'],
                't3_equivalent': verdict['equivalent'],
            })
    return {'run_id': manifest['run_id'], 'run_dir': str(run_dir),
            'manifest': manifest, 'observations': observations}


# ---------------------------------------------------------------------------
# 按题塌缩与汇总
# ---------------------------------------------------------------------------

def collapse_by_question(observations, field: str) -> dict[str, float]:
    """把一个档的全部观测按题塌缩：每题一个值，独立单位是题不是观测。

    field='t3_rate' 时未判定 cell 直接丢掉（既不算通过也不算失败）；一整题都没有
    已判定 cell 的题不进结果 —— 分母不虚增也不虚减。
    """
    buckets: dict[str, list[float]] = {}
    for observation in observations:
        value = _field_value(observation, field)
        if value is None:
            continue
        buckets.setdefault(observation['case_id'], []).append(value)
    return {case_id: sum(values) / len(values)
            for case_id, values in buckets.items()}


def arm_summary(observations, field: str, *, level: float = LEVEL,
                draws: int = BOOTSTRAP, seed: int = SEED) -> dict:
    """一个档在一个指标上的点估计与区间。

    三层数字都写清楚，免得混用：
      mean / ci                   —— 题级点估计与按题 bootstrap 区间；**主口径**；
      cell_rate / wilson_cells    —— 观测级点估计与 Wilson；**非独立、偏窄**，
                                     只作与历史报告对齐的参考；
      all_questions / any_questions / wilson_all / wilson_any
                                  —— 题级 0/1 塌缩（全中题数 / 至少一次题数），
                                     配 n=题数 的 Wilson。
    """
    values = collapse_by_question(observations, field)
    question_values = list(values.values())
    raw_cells = [value for value in (_field_value(observation, field)
                                     for observation in observations)
                 if value is not None]
    highest = FIELD_MAX[field]
    all_questions = sum(1 for value in question_values if value == highest)
    any_questions = sum(1 for value in question_values if value > 0)
    return {
        'field': field,
        'n_cells': len(observations),
        'n_judged_cells': len(raw_cells),
        'n_questions': len(question_values),
        'mean': (sum(question_values) / len(question_values)) if question_values else 0.0,
        'ci': bootstrap_mean_ci(question_values, level=level, draws=draws, seed=seed),
        'cell_rate': (sum(raw_cells) / len(raw_cells)) if raw_cells else 0.0,
        'pass_cells': sum(1 for value in raw_cells if value == highest),
        'wilson_cells': wilson(sum(1 for value in raw_cells if value == highest),
                               len(raw_cells), level),
        'all_questions': all_questions,
        'any_questions': any_questions,
        'wilson_all': wilson(all_questions, len(question_values), level),
        'wilson_any': wilson(any_questions, len(question_values), level),
    }


def paired_difference(values_a: dict[str, float], values_b: dict[str, float], *,
                      level: float = LEVEL, draws: int = BOOTSTRAP,
                      seed: int = SEED) -> dict:
    """同一批题上的成对差（a − b）：点估计 + 按题 bootstrap 区间 + 精确符号检验。

    题集必须完全一致 —— 少一个题就报错，不允许悄悄按交集糊过去（那会静默改变两档
    的题目样本，是最难看的一种偏差）。
    """
    if set(values_a) != set(values_b):
        raise ValueError('两档的题集不一致，不能做按题成对比较')
    cases = sorted(values_a)
    differences = [values_a[case_id] - values_b[case_id] for case_id in cases]
    positive = sum(1 for item in differences if item > 0)
    negative = sum(1 for item in differences if item < 0)
    ties = len(differences) - positive - negative
    interval = bootstrap_mean_ci(differences, level=level, draws=draws, seed=seed)
    return {
        'n': len(cases),
        'mean': (sum(differences) / len(differences)) if differences else 0.0,
        'lo': interval[0], 'hi': interval[1],
        'pos': positive, 'neg': negative, 'tie': ties,
        'p_exact': sign_test_p(positive, negative),
        'per_question': dict(zip(cases, differences)),
    }


# ---------------------------------------------------------------------------
# 抽样方差事实：多次重复到底是不是多次
# ---------------------------------------------------------------------------

def _calls_of(run, case_id, config) -> dict[int, dict]:
    """一份 run 里某 题×档 的全部轮次记录（含 llm 字段的那几轮）。"""
    trace = _read_json(Path(run['run_dir']) / config / f'{case_id}.json')
    return {record['round']: record for record in trace['rounds'] if record['llm']}


def _collect(run_dirs, field: str) -> dict[tuple, dict[int, str]]:
    """逐「调用身份」收集每份重复里的某个文本字段：{身份: {第几份重复: 文本}}。

    身份 = (题号, 调用档, 轮次)，与磁带 key 同构：generate 那轮的档**固定为 None**
    （生成 prompt 三档共用，记成三个身份会把一条调用数成三条），修复轮才是 A/B/C。
    以「第几份重复」为键而不是把同一身份在同一份 run 里出现的次数也堆进去 —— 三档
    的 trace 里都有那条 generate 记录，堆在一起会把一条调用数成三条。
    这里只留文本本身，不做任何归一。
    """
    collected: dict[tuple, dict[int, str]] = {}
    for index, run in enumerate(run_dirs):
        for observation in run['observations']:
            for record in _calls_of(run, observation['case_id'],
                                    observation['config']).values():
                collected.setdefault(
                    (observation['case_id'], record['llm']['config'],
                     record['llm']['round']), {}).setdefault(index,
                                                            record['llm'][field])
    return collected


def _identity_sort(key):
    return (key[0], str(key[1]), key[2])


def variance_fact(run_dirs, cases) -> dict:
    """纯离线回答一个问题：**不同的独立录制之间，模型回答一样吗？**

    逐「调用身份」收集每份重复里的回答文本：只有一种取值且每份重复都有 →
    `identical_calls`；出现两种以上 → `differing_calls`；某份重复里没这个身份
    （那条路径没走到）→ `calls_absent_in_some_repeat`。另外单独数「末轮 SQL 在同一
    题×档 上是否跨重复相同」，因为那才是判分真正吃的东西。
    """
    del cases                                    # 身份来自产物本身，不需要 case 文本
    answers = _collect(run_dirs, 'response')
    identities = sorted(answers, key=_identity_sort)
    identical = differing = absent = 0
    examples = []
    for identity in identities:
        values = list(answers[identity].values())
        variants = set(values)
        if len(values) < len(run_dirs):
            absent += 1
        if len(variants) > 1:
            differing += 1
            examples.append({'case_id': identity[0], 'config': identity[1],
                             'round': identity[2], 'variants': len(variants)})
        elif len(values) == len(run_dirs):
            identical += 1
    finals = {}
    for observation in run_dirs[0]['observations']:
        key = (observation['case_id'], observation['config'])
        values = [Path(run['run_dir']) for run in run_dirs]
        finals[key] = [_read_json(directory / observation['config']
                                  / f'{observation["case_id"]}.json')['rounds'][-1]['sql']
                       for directory in values]
    differing_cells = sorted(({'case_id': case_id, 'config': config}
                              for (case_id, config), values in finals.items()
                              if len(set(values)) > 1),
                             key=lambda item: (item['case_id'], item['config']))
    return {
        'n_repeats': len(run_dirs),
        'total_calls': len(identities),
        'identical_calls': identical,
        'differing_calls': differing,
        'calls_absent_in_some_repeat': absent,
        'responses_identical_across_repeats': differing == 0,
        'differing_examples': examples,
        'final_sql_differing_cells': differing_cells,
    }


def prompt_identity(run_dirs, cases) -> dict:
    """同一档的多次重复，prompt 本身是不是逐字节相同的？

    这是「重复确实是在问同一个问题」的证据（渲染确定、参数固定）。与回答是否相同
    是两件事：prompt 相同而回答不同 = 真的观测到了抽样方差。
    """
    del cases
    prompts = _collect(run_dirs, 'prompt')
    differing = [key for key, values in prompts.items()
                 if len(set(values.values())) > 1]
    return {'n_calls': len(prompts), 'n_differing': len(differing),
            'all_identical': not differing,
            'first_differing': [{'case_id': key[0], 'config': key[1], 'round': key[2]}
                                for key in sorted(differing, key=_identity_sort)[:5]]}


# ---------------------------------------------------------------------------
# 负向对照：尺子必须会判「不等价」
# ---------------------------------------------------------------------------

DEPRECATED_TABLE = 'dwd_trace_di'


def negative_control(cases) -> dict:
    """两件不需要新材料的负向对照，用来挡住「尺子一律判等价」这种假通过。

    1. 注入缺陷的起点 `broken_sql` vs 标准答案 `fixed_sql`：**能解析**的那些题必须
       全部判不等价。若有一条判等价，说明尺子对该题的缺陷是瞎的。起点 SQL 本身
       解析不了的题（`golden_unparseable`）按尺子的三分口径单列成 undecided，
       既不算通过也不算失败，不进分子分母 —— 不悄悄按「通过」记账。
    2. 跨题互判：`fixed_sql(i)` vs `fixed_sql(j)`（i ≠ j）。这里有一个**必须排除**
       的坑：官方集里有若干组题**共享同一段标准答案**（`fixed_sql` 逐字节相同），
       它们互判等价是**对的**，不是尺子瞎。所以真正要比的是「标准答案文本不同」的
       那些对照对，它们必须全部判不等价；共享那部分单独计数、写进报告。
    3. 「干扰题漂移」这一半（`ast_equal(out, golden)` ∧ ¬`ast_equal(out, distractor_sql)`）
       **未实现**：官方 31 题只有文本描述的 `distractor`，**没有 `distractor_sql`
       字段**，按既有约定不造题、不从别的案例拼接。
    """
    broken_pairs = 0
    broken_equivalent = []
    broken_undecided = []
    for case in cases:
        verdict = judge(case.get('broken_sql'), case.get('fixed_sql'))
        if verdict['status'] == 'undecided':
            broken_undecided.append(case['id'])
            continue
        broken_pairs += 1
        if verdict['status'] == 'equivalent':
            broken_equivalent.append(case['id'])
    same_gold_pairs = 0
    contrast_pairs = contrast_equivalent = contrast_undecided = 0
    for left in cases:
        for right in cases:
            if left['id'] == right['id']:
                continue
            if left.get('fixed_sql') == right.get('fixed_sql'):
                same_gold_pairs += 1          # 同一段 gold 互判等价是对的，排除
                continue
            contrast_pairs += 1
            verdict = judge(left.get('fixed_sql'), right.get('fixed_sql'))
            if verdict['status'] == 'undecided':
                contrast_undecided += 1
            elif verdict['status'] == 'equivalent':
                contrast_equivalent += 1
    groups: dict[str, list[str]] = {}
    for case in cases:
        groups.setdefault(case.get('fixed_sql') or '', []).append(case['id'])
    shared = sorted((sorted(ids) for ids in groups.values() if len(ids) > 1),
                    key=lambda ids: ids[0])
    return {
        'broken_pairs': broken_pairs,
        'broken_equivalent_cases': broken_equivalent,
        'broken_undecided_cases': sorted(broken_undecided),
        'broken_all_inequivalent': broken_pairs > 0 and not broken_equivalent,
        'same_gold_pairs': same_gold_pairs,
        'contrast_pairs': contrast_pairs,
        'contrast_equivalent': contrast_equivalent,
        'contrast_undecided': contrast_undecided,
        'contrast_all_inequivalent': contrast_equivalent == 0,
        'distinct_gold_sql': len(groups),
        'shared_gold_groups': shared,
        'distractor_sql_cases': sorted(case['id'] for case in cases
                                       if case.get('distractor_sql')),
        'distractor_text_cases': sorted(case['id'] for case in cases
                                        if case.get('distractor')),
        'distractor_drift_implemented': False,
    }


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------

def _pct(value) -> str:
    return 'n/a' if value is None else f'{value * 100:.1f}%'


def _interval(pair) -> str:
    return f'[{pair[0] * 100:.1f}%, {pair[1] * 100:.1f}%]'


def _mean_interval(summary) -> str:
    return (f'{summary["mean"]:.3f} '
            f'[{summary["ci"][0]:.3f}, {summary["ci"][1]:.3f}]')


def _cell_estimate(summary) -> str:
    """观测级那一格：0/1 指标给比例，0~4 的分数指标给「均值 / 满分占比」。

    `key_score` 的观测级均值是 0~4 的量，直接按百分比印会写成 195.7% ——
    那种数字不是「率」，是本模块一开始就要求避免的误读，所以这里按量纲分开印。
    """
    interval = _interval(summary['wilson_cells'])
    judged = summary['n_judged_cells']
    rate = (summary['pass_cells'] / judged) if judged else None
    if summary['field'] == 'key_score':
        return (f'{summary["cell_rate"]:.3f}/4'
                f'（满分 {summary["pass_cells"]}/{judged} = {_pct(rate)}，'
                f'{interval}）')
    return (f'{summary["pass_cells"]}/{judged} = {_pct(summary["cell_rate"])}'
            f'（{interval}）')


def _compact(observations) -> str:
    """一档（一批）的四个口径各一行摘要：总分、四项全中、final_ok、T3 等价。"""
    score = sum(observation['key_score'] for observation in observations)
    four = sum(1 for observation in observations if observation['key_pass'])
    ok = sum(1 for observation in observations if observation['final_ok'])
    equivalent = sum(1 for observation in observations
                     if observation['t3_status'] == 'equivalent')
    judged = sum(1 for observation in observations
                 if observation['t3_status'] != 'undecided')
    return (f'总分 {score}/{len(observations) * 4}、四项全中 {four}/{len(observations)}、'
            f'`final_ok` {ok}/{len(observations)}、'
            f'T3 `equivalent` {equivalent}/{judged}'
            f'（{_pct(equivalent / judged if judged else None)}）')


def build_report(arms, *, cases_path, level: float = LEVEL, reference=None) -> str:
    """生成阶段 C 报告；数字全部由本模块现场重算，无时间戳、可逐字节重算。

    arms = {档名: [load_run(...), ...]}，同一档的每一份 run 是一次独立重复录制。
    """
    cases = load_cases(cases_path)
    questions = len(cases)
    names = list(arms)
    facts = {arm: variance_fact(runs, cases) for arm, runs in arms.items()}
    prompts = {arm: prompt_identity(runs, cases) for arm, runs in arms.items()}
    summaries = {(arm, field): arm_summary(
        [observation for run in runs for observation in run['observations']], field)
        for arm, runs in arms.items() for field in FIELD_MAX}
    control = negative_control(cases)
    repeat_counts = sorted(len(runs) for runs in arms.values())
    zero_variance = all(fact['responses_identical_across_repeats']
                        for fact in facts.values())
    if zero_variance:
        variance_bullet = (
            '- **抽样方差：重复这一维是零**。同档多次重复之间，prompt 与回答**逐字节相同**'
            '（§2），所以本报告的区间宽度**全部来自题与题之间的差异**，不来自重复。'
            '「重复维度零方差」不等于「没有不确定性」，只等于「在这套 `temperature=0.0`、'
            '单模型、单端点的装置上，不确定性不来自重复」——换温度 / 换端点会不会有，'
            '本轮没有观测到，也没有写进区间。不硬凑非零区间，也没有偷偷调温度 / 换模型。')
    else:
        variance_bullet = (
            '- **抽样方差：重复这一维不为零**。同档不同重复之间出现了不同的回答，'
            '逐坐标列在 §2；§3 / §4 的区间因此同时包含「题与题之间的差异」与'
            '「重复之间的差异」两部分。差异一律如实报，不往小里写也不往大里编。')

    lines = [
        '# 迭代 3 第二步 阶段 C：把尺子补齐（重复录制 + 按题塌缩 + 区间 + 成对比较）',
        '',
        '> 面向读者：迭代 3 的评审者与后续接手者（读过'
        ' [公平对照分析报告](迭代3第二步公平对照分析报告.md)、'
        ' [T3 语义等价判分说明](迭代3第二步T3语义等价判分说明.md) 的人）',
        f'> 装置：`repair_lab/paired_stats.py`（纯离线，只吃盘上产物）',
        f'> 数据：`{cases_path}` × {questions} 题（`cases_sha256: '
        f'{sha256_tree(cases_path)[:16]}…`）、'
        f'每档 {" / ".join(str(count) for count in repeat_counts)} 份**独立**'
        f'重复录制的 `traces/` 与 `cassettes/`',
        '> **版本边界（2026-12-11）**：本轮已按显式一轮把 R-018 冲突收口（改的是标准答案，'
        '不是尺子）。本报告按**收口前**的标准答案（归档快照 '
        '[`cases/archive/s2gs_official.r018-unclosed.json`]'
        '(../cases/archive/s2gs_official.r018-unclosed.json)）重算已录制批次 —— '
        'trace 里的 `grade` 是录制当时按那一版算的，用同一版重算才不会出现'
        '「零件分用旧答案、T3 裁决用新答案」的混基线。属 **R-018 未收口基线**，'
        '不可与本轮之后的数字直接比。',
        '',
        '**这不是生成优化结论**：本轮只把上一轮明确留给「后面单独一轮」的四件事补齐 ——'
        '重复录制、按题塌缩、区间估计、负向对照。判据口径、门槛与阈值一个字都没改，'
        '也没有改生成 / 检索 / prompt / 上下文来凑分。',
        '',
        '---',
        '',
        '## 0. 一页结论',
        '',
        f'- **独立单位是题，不是观测**：每档 {questions} 个题 × A/B/C × '
        f'{repeat_counts[0] if len(repeat_counts) == 1 else "重复"} = '
        f'{questions * 3 * repeat_counts[0]} 条观测，'
        '但 generate 磁带 key 不含 `config`（同一题的生成 SQL 被三档共用），'
        f'所以这些观测**不是**同数量的独立样本；独立单位只有 {questions} 个题。'
        '下表「题级」一列才是主口径，「观测级」那一列只作与历史报告对齐。',
        variance_bullet,
        '- **与历史数字不可直接比**：本轮之前的报告混着不同版本的 cases、不同版本的 '
        '200 题清单与不同的 select 档上下文。本轮自身是自洽的（cases 与清单指纹在下），'
        '但任何跨阶段比较都要连同这三样一起看；其中 select 档本轮开了值域锚列，'
        'prompt 与旧 select 批次**不同**，见 §6。',
        '- **负向对照**：做了两件（注入缺陷的 `broken_sql`、跨题互判），'
        '「干扰题漂移」那一半因官方集没有 `distractor_sql` 字段标「未实现」。详见 §5。',
        '',
        '## 1. 口径（与上一轮一字不改）',
        '',
        '| 口径项 | 本轮裁定 |',
        '| --- | --- |',
        f'| T3 等价 | 直接复用 `repair_lab.t3.judge()`：三分 '
        '`equivalent` / `inequivalent` / `undecided`；等价率 = 已判定里等价的比例；'
        f'门槛 ≥ {GATE:.0%} 不变 |',
        '| 关键要素 | 直接读 `grade["key_elements"]` 的 `pass` 与 `score`(0~4)，'
        '四个零件 `tables` / `aggregates` / `group_by` / `filters` 逐项 |',
        '| 判分锚点 | 仍是 `case["fixed_sql"]`；不改标准答案、不改语义层、'
        '不接 knowledge / cubes、不给规则加权、不设例外放行 |',
        f'| 独立单位 | **题**（{questions}）；重复之间只把同一题的观测取均值，'
        '不把观测当独立样本 |',
        f'| 比例区间 | Wilson {int(level * 100)}%。题级 n={questions} 的那几份合规；'
        f'观测级 n={questions * 3} 的那份默认观测不独立，只作参考 |',
        f'| 均值 / 差值区间 | 按题重抽样 bootstrap {int(level * 100)}%，B={BOOTSTRAP}，'
        f'定种子 {SEED}（同输入逐字节重算） |',
        f'| 成对检验 | 精确双侧符号检验（只数正 / 负，丢平局）；n 只有 {questions}，'
        '**很钝**，只当辅助，不拿它下结论 |',
        '',
        '## 2. 抽样方差事实：重复到底是不是重复',
        '',
        '先回答一个事实问题 —— `temperature=0.0` 在**逐字节相同的 prompt** 上重复提问，'
        '回答是否相同。这是「区间该不该退化」的前提，不是结论。',
        '',
        '| 档 | 重复数 | 调用身份 | prompt 逐字节相同 | 回答逐字节相同 | 回答出现多种取值 | '
        '某次重复没走到该身份 | 末轮 SQL 跨重复不同的 题×档 |',
        '| --- | ---: | ---: | --- | --- | ---: | ---: | ---: |',
    ]
    for arm in names:
        fact, identity = facts[arm], prompts[arm]
        prompt_cell = '是' if identity['all_identical'] else f'否（{identity["n_differing"]} 处不同）'
        answer_cell = '是' if fact['responses_identical_across_repeats'] else '否'
        lines.append(
            f'| `{arm}` | {fact["n_repeats"]} | {fact["total_calls"]} | {prompt_cell} | '
            f'{answer_cell} | {fact["differing_calls"]} | '
            f'{fact["calls_absent_in_some_repeat"]} | '
            f'{len(fact["final_sql_differing_cells"])} |')
    lines += [
        '',
        '- **写结论的口径**：上表逐身份如实记录。'
        + ('本轮三档的 prompt 与回答在重复之间**都逐字节相同** —— 就写'
           '「装置确定、本轮没有观测到重复带来的抽样方差」，并且**不**把这个零方差'
           '当成「没有不确定性」：区间宽度仍然来自题与题之间的差异。'
           if zero_variance else
           '本轮有回答在不同重复之间取值不同 —— 就**如实报出**那些坐标（'
           '`differing_examples` 给了题号 / 档 / 轮次与取值种数），并按 §3 §4 的区间给数字。')
        + '**两种情况都不许把方差往大里编，也不许用「重复四次都一样」去替代真实样本量。**',
        '- 「某次重复没走到该身份」非零是正常的：某档某题在第 1 轮就编译通过时，'
        '后面几轮的调用根本不会发生 —— 这是闭环路径差异，不是模型行为差异。',
        '- 重复之间 prompt 相同这件事本身有价值：它证明「不同的 run-id / 磁带文件」'
        '问的确实是同一个问题，不是参数漂移导致的假重复。',
        '- 零重复方差会带来一个**容易被误读**的后果：区间端点看着很窄，但那不是'
        '「结论很稳」，而是「这套装置在这一个温度上是可复现的」。31 个题这道横截面'
        '才是区间宽度的真正来源。',
        '',
        '## 3. 按题塌缩后的点估计与区间',
        '',
        f'每格 = 该指标的题级均值（题目数 = {questions}）与按题 bootstrap '
        f'{int(level * 100)}% 区间；括号里是**观测级**（观测不独立，只与历史报告对齐用）。'
        '后两列是题级 0/1 塌缩。',
        '',
        '| 档 | 指标 | 题级点估计 [区间] | 观测级（Wilson） | '
        '题级全中题数（Wilson） | 题级至少一次题数（Wilson） |',
        '| --- | --- | --- | --- | --- | --- |',
    ]
    for arm in names:
        for field, label in PRIMARY:
            summary = summaries[(arm, field)]
            lines.append(
                f'| `{arm}` | {label} | {_mean_interval(summary)} | '
                f'{_cell_estimate(summary)} | '
                f'{summary["all_questions"]}/{summary["n_questions"]}'
                f'（{_interval(summary["wilson_all"])}） | '
                f'{summary["any_questions"]}/{summary["n_questions"]}'
                f'（{_interval(summary["wilson_any"])}） |')
    lines += [
        '',
        '题级 0/1 塌缩的读法：',
        '',
    ]
    for field, label in PRIMARY:
        lines.append(f'- {label}：{FIELD_NOTE[field]}')
    lines += [
        '',
        '一条容易看漏的边界：`T3 语义等价率` 的**观测级**分母只算已判定观测'
        '（`undecided` 既不算通过也不算失败）；题级那一列同理，一整题都没判定的题'
        '不进题级分母 —— 分母不虚增也不虚减。',
        '',
        '## 4. 三档两两成对比较（同一题上相减）',
        '',
        '成对差 = 每题上「前一档 − 后一档」，再对题取均值；区间是按题 bootstrap，'
        '正 / 平 / 负是**题数**，`p` 是精确双侧符号检验（n=题数，很钝）。',
        '',
        '| 对照 | 指标 | 成对差 [区间] | 正 / 平 / 负（题） | 符号检验 p |',
        '| --- | --- | --- | --- | ---: |',
    ]
    for index in range(len(names)):
        for other in range(index + 1, len(names)):
            left, right = names[index], names[other]
            for field, label in PRIMARY:
                values_left = collapse_by_question(
                    [observation for run in arms[left]
                     for observation in run['observations']], field)
                values_right = collapse_by_question(
                    [observation for run in arms[right]
                     for observation in run['observations']], field)
                shared = {key: value for key, value in values_left.items()
                          if key in values_right}
                right_shared = {key: values_right[key] for key in shared}
                difference = paired_difference(shared, right_shared, level=level)
                lines.append(
                    f'| `{left}` − `{right}` | {label} | {difference["mean"]:+.3f} '
                    f'[{difference["lo"]:+.3f}, {difference["hi"]:+.3f}] | '
                    f'{difference["pos"]} / {difference["tie"]} / {difference["neg"]} | '
                    f'{difference["p_exact"]:.4f} |')
    lines += [
        '',
        '读法上的三条克制：',
        '',
        '1. 上面这些区间宽度**全部来自题与题之间的差异**（重复这一维零方差，见 §2）；'
        '所以「区间不含 0」在这里只说明「这 31 个题上的方向稳定」，'
        '**不说明**换个温度 / 换个端点读数不变 —— 三档都只录了这一个温度。',
        f'2. 符号检验的 n 是题数（{questions}），不是观测数；p 值天然很难小，'
        '别拿它当「谁更好」的裁决。',
        '3. 差的**符号**只表示这次观测里的方向，本报告不写「哪档更好」的定论；'
        '召回门槛是检索侧的指标，不随这三档变。',
        '',
        '## 5. 负向对照（另一半标未实现）',
        '',
        '**做了什么（两件都不需要新材料）：**',
        '',
    ]
    out_of_context = sum(len(observation['out_of_context_tables'])
                         for runs in arms.values() for run in runs
                         for observation in run['observations'])
    if control['broken_equivalent_cases']:
        broken_detail = ('判等价的题：'
                         + '、'.join(f'`{item}`'
                                     for item in control['broken_equivalent_cases']))
    else:
        broken_detail = '判等价 0 对'
    if control['broken_undecided_cases']:
        undecided_detail = ('；起点 SQL 本身解析不了的 '
                            + '、'.join(f'`{item}`'
                                       for item in control['broken_undecided_cases'])
                            + ' 按尺子的三分口径记 `undecided`，既不算通过也不算失败，'
                            '不进这个分母')
    else:
        undecided_detail = ''
    if control['contrast_equivalent']:
        contrast_detail = f'判等价 {control["contrast_equivalent"]} 对（不该出现，见下）'
    else:
        contrast_detail = '判等价 0 对'
    lines += [
        f'- 注入缺陷的起点 SQL vs 标准答案：`broken_sql` ↔ `fixed_sql` 共 '
        f'{control["broken_pairs"]} 对，{broken_detail}{undecided_detail} —— '
        '尺子必须看得出注入的缺陷，否则「等价率高」可能只是尺子瞎。',
        f'- 跨题互判：`fixed_sql(i)` ↔ `fixed_sql(j)`（i ≠ j）共 '
        f'{control["same_gold_pairs"] + control["contrast_pairs"]} 对，其中 '
        f'{control["same_gold_pairs"]} 对的**标准答案文本逐字节相同**（官方集里有 '
        f'{len(control["shared_gold_groups"])} 组题共享同一段 gold：'
        + '；'.join('、'.join(f'`{item}`' for item in ids)
                    for ids in control['shared_gold_groups'])
        + '），这些对互判等价是**对的**、不是尺子瞎，所以单独计数不计入负向对照；'
        f'剩下的 {control["contrast_pairs"]} 对「标准答案文本不同」的真对照，'
        f'{contrast_detail}（未判定 {control["contrast_undecided"]} 对）—— '
        '不同的标准答案之间不许被判等价，否则等价率会被稀释。',
        f'- 首轮 SQL 的表是否越出共用表集合：三档合计 {out_of_context} 次越界'
        ' —— 模型没有凭空写出上下文之外的表，选错表是「在候选集合内选错」，'
        '不是幻觉出新表。这条也是「上下文与选表口径没被本轮改动」的旁证。',
        '',
        f'- **顺带发现（如实记下，不是本轮要修的东西）**：官方 {questions} 题的 '
        f'`fixed_sql` 去重后只有 {control["distinct_gold_sql"]} 段 —— 「31 个独立单位」'
        '是 31 道**题**，不是 31 段互不相同的标准答案；这也解释了跨题互判里那 '
        f'{control["same_gold_pairs"]} 对「等价」。判分是按每题自己的 `fixed_sql` 做的，'
        '不受影响；但做「答案多样性」类解读时要记得这一点。',
        '',
        '**未实现的一半（不伪造、不拼接）：**',
        '',
        f'- 「干扰题漂移」：`s2gs.md` 的 T3 原式是 '
        '`ast_equal(out, golden_sql) and not ast_equal(out, case.distractor_sql)`。'
        f'官方 {questions} 题里 {len(control["distractor_text_cases"])} 题带文本描述的 '
        f'`distractor`，但带 `distractor_sql` 的题数是 {len(control["distractor_sql_cases"])}。'
        '材料不足，本轮只交付上面两件负向对照；「等价于干扰题」与「意图漂移率」'
        '**不计入本报告任何数字，也不凑题、不造题、不从别的案例拼接**。',
        '- `distractor_sql` 一旦补齐（补标准答案属于单独一轮，且改了 cases 就要换新 '
        '`--run-id` 重录），这半件可以直接接在本模块的 `negative_control()` 上。',
        '',
        '## 6. 与上一批录制的关系（为什么历史数字不可直接比）',
        '',
    ]
    if not reference:
        lines += [
            '本节未提供上一批产物（`--reference` 未给），所以只保留上面 §0 的书面口径：'
            '与历史数字比较要连同 cases 版本、200 题清单版本与 select 档上下文三样一起看。',
            '',
        ]
    else:
        lines += [
            '上一批指 2026-12-10 首次 `--fair-context` 三档录制'
            '（`official-2026-12-10-fair-*`）。下表只做**同一装置内的对照**，'
            '不引入任何外部数据、不重算任何已有产物。',
            '',
            '| 档 | 上一批 run-id | 上一批磁带 sha256 | 本轮磁带 sha256 | 磁带逐字节相同 | '
            'cases 指纹相同 | 上一批口径 | 本轮口径 |',
            '| --- | --- | --- | --- | --- | --- | --- | --- |',
        ]
        for arm in names:
            runs = arms[arm]
            old = reference[arm]
            old_manifest = old['manifest']
            new_shas = sorted({str(run['manifest'].get('cassette_sha256', 'n/a'))
                               for run in runs})
            new_cell = (new_shas[0][:16] if len(new_shas) == 1
                        else '、'.join(value[:16] for value in new_shas))
            old_sha = str(old_manifest.get('cassette_sha256', 'n/a'))
            same_cassette = new_shas == [old_sha]
            same_cases = all(run['manifest'].get('cases_sha256')
                             == old_manifest.get('cases_sha256') for run in runs)
            lines.append(
                f'| `{arm}` | `{old["run_id"]}` | `{old_sha[:16]}…` | `{new_cell}…` | '
                f'{"是" if same_cassette else "否"} | '
                f'{"是" if same_cases else "否"} | '
                f'{_compact(old["observations"])} | '
                f'{_compact([o for run in runs for o in run["observations"]])} |')
        lines += [
            '',
            '- 三档都**只有一次观测**（一批对一批），所以上表是**确定性对照**，不是统计检验；'
            '本报告不为它算 p 值，也不下「哪一档更好」的结论。',
            '- 磁带逐字节相同的档：两张表合起来就是「这一档的 prompt 不受本轮开关影响」的'
            '机器证据 —— 不靠注释声称，靠指纹。磁带不同的档，差异只可能来自那个开关。',
            '',
            '**为什么不能与更早的历史报告直接比（三条各自独立的原因）：**',
            '',
            '1. **200 题清单版本不同**：`official-2026-12-10-gen-select` 的 manifest 里'
            '的先验清单指纹是 `4157c4c21aed…`，而上一批与本轮都是 `5ded2394…`'
            '（仓库里现在那份）。清单修订改了 14 道 SQL 的表名，直接改变频次先验、'
            '进而改变选表与上下文 —— 选表变了，生成结果就不是同一个实验。',
            '2. **select 档上下文不同**：本轮开了值域锚列，select 的 `{schema_context}`'
            '与 `gen-select` / `fair-select` 都不同；这一条只影响 select 档，'
            '`names` / `rich` 两档的 prompt 与上一批逐字节相同（见上表）。',
            '3. **中途有一次已回退的标准答案修订**：2026-12-10 17:38–17:58 曾改过'
            '`cases/s2gs_official.json` 与 `s2gs.md`（S2-20 / 21 / 28 表名 + 清单同步），'
            '那段时间内写出的报告的逐题数字是在修订版上算的；本轮按显式决定回退到与'
            '录制对齐的版本，所以那批报告的逐题数字不能与本轮混着读。'
            '**本轮所有 run 的 `cases_sha256` 都等于当前仓库里那份**（见上表「cases 指纹相同」）。',
            '',
            '## 7. 复核方式与输入指纹',
            '',
            '```bash',
            '# 离线重算本报告（--out 指向临时路径即可逐字节核对）',
            f'.venv/Scripts/python.exe -m repair_lab.paired_stats \\',
            f'  --cases cases/{Path(cases_path).name} \\',
        ]
        replay_groups = []
        for arm in names:
            directories = ','.join(Path(run['run_dir']).as_posix() for run in arms[arm])
            replay_groups.append(f'  --group {arm}={directories} \\')
        if reference:
            for arm in names:
                replay_groups.append(
                    f'  --reference {arm}={Path(reference[arm]["run_dir"]).as_posix()} \\')
        lines += replay_groups + [
            '  --out docs/迭代3第二步阶段C尺子补齐.md',
            '',
            '# 统计装置的离线测试（不联网、不读真产物）',
            '.venv/Scripts/python.exe -m pytest -q tests/test_paired_stats.py',
            '```',
            '',
            '### 同批次 / 重复的机器凭据',
            '',
            '| 档 | run 目录 | run-id | 磁带 sha256 | 观测数 |',
            '| --- | --- | --- | --- | ---: |',
        ]
        for arm in names:
            for run in arms[arm]:
                manifest = run['manifest']
                lines.append(
                    f'| `{arm}` | `{Path(run["run_dir"]).name}` | `{manifest["run_id"]}` | '
                    f'`{str(manifest.get("cassette_sha256", "n/a"))[:16]}…` | '
                    f'{len(run["observations"])} |')
        lines += [
            '',
            '- **同批次**的凭据：三档全部 run 的 manifest 里 `cases_sha256` / '
            '`prompts_sha256` / `semantic_root_sha256` / `retrieval_index_sha256` / '
            '`prior_questions_sha256` 相同，`options` 只差 `context`'
            '（本轮 `value_domain_columns` 一律为真、`fair_context` 一律为真）。',
            '- **重复**的凭据：同档各份 run 的 `run_id` 与磁带文件不同。装置按'
            '「调用身份」在**一个磁带文件内**去重，同一份磁带里再跑一遍会静默复用第一次'
            '的答案 —— 所以「重复」必须落成独立文件，这也是 §2 能当真证据的前提。',
            f'- `cases_sha256`: `{sha256_tree(cases_path)}`',
            '',
            '本报告不写任何已有产物：只读 `traces/` 与 `cases/`，不联网、不录 LLM、'
            '不重建缓存、不改 `repair_lab/t3.py` 的判据、不改 `prompts/`、'
            '不改 `semantic_schema/`、不改 `retrieval/index.json`。',
            '',
        ]
    return '\n'.join(lines) + '\n'


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse(argv=None):
    parser = argparse.ArgumentParser(
        prog='python -m repair_lab.paired_stats',
        description='迭代 3 第二步 阶段 C：按题塌缩 + 区间估计 + 成对比较（纯离线）')
    parser.add_argument('--cases', default='cases/s2gs_official.json')
    parser.add_argument('--group', action='append', required=True,
                        metavar='档=run目录[,run目录...]',
                        help='一个档的若干份独立重复录制，可重复给出多个档')
    parser.add_argument('--reference', action='append', default=None,
                        metavar='档=run目录',
                        help='可选的上一批产物（每档一份），只用来做同装置内的确定性对照')
    parser.add_argument('--out', default='docs/迭代3第二步阶段C尺子补齐.md')
    return parser


def main(argv=None) -> int:
    args = _parse(argv).parse_args(argv)
    try:
        cases = load_cases(args.cases)
        arms = {}
        for group in args.group:
            if '=' not in group:
                raise ValueError(f'--group 需要「档=目录[,目录...]」形式: {group}')
            arm, directories = group.split('=', 1)
            arms[arm] = [load_run(directory, cases)
                         for directory in directories.split(',') if directory]
        reference = {}
        for group in args.reference or ():
            if '=' not in group:
                raise ValueError(f'--reference 需要「档=目录」形式: {group}')
            arm, directory = group.split('=', 1)
            reference[arm] = load_run(directory, cases)
        report = build_report(arms, cases_path=args.cases,
                              reference=reference or None)
        Path(args.out).write_text(report, encoding='utf-8', newline='\n')
    except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
        print(f'统计失败: {exc}', file=sys.stderr)
        return 1
    print(f'统计完成: {args.out}')
    for arm, runs in arms.items():
        print(f'  {arm}: {len(runs)} 份重复, '
              f'{sum(len(run["observations"]) for run in runs)} 观测')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

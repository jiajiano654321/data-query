# tests/test_paired_stats.py
# ---------------------------------------------------------------------------
# 阶段 C（尺子补齐）的统计装置 tests：观测口径与判据口径不变，只补「按题塌缩 +
# 区间估计 + 成对比较 + 负向对照」这几件原报告明确留给后续一轮的事。
#
# 只断言**行为与不变量**：Wilson 区间对上公开参考值、bootstrap 定种子可复现、
# 零方差的区间退化为点估计、独立单位是「题」不是「观测」、成对符号检验的
# 精确 p 值、报告里负向对照与「未实现」照实写。不与某一份 Markdown 逐字节绑定。
# ---------------------------------------------------------------------------
import json
import math
from pathlib import Path

import pytest

from repair_lab import t3
from repair_lab.paired_stats import (
    BOOTSTRAP, SEED, arm_summary, bootstrap_mean_ci, build_report,
    collapse_by_question, load_cases, load_run, negative_control,
    paired_difference, sign_test_p, variance_fact, wilson,
)

ROOT = Path(__file__).parent.parent
CASES = ROOT / 'cases/s2gs_official.json'
FAIR_NAMES = ROOT / 'traces/official-2026-12-10-fair-names'
FAIR_RICH = ROOT / 'traces/official-2026-12-10-fair-rich'
FAIR_SELECT = ROOT / 'traces/official-2026-12-10-fair-select'
SAMPLE_SQL = 'select did from dim_did_info_parquet'


def _obs(case_id, config, *, key_score=0, final_ok=False, status='inequivalent'):
    """一条最小观测，形状与 load_run() 的输出一致。"""
    return {
        'case_id': case_id, 'config': config, 'key_score': key_score,
        'key_pass': key_score == 4, 'final_ok': final_ok,
        't3_status': status,
        't3_equivalent': None if status == 'undecided' else status == 'equivalent',
    }


def _synthetic_run(root, run_id, cases, *, sql=SAMPLE_SQL, context=None):
    """造一份最小可读的 run 目录：manifest + A/B/C/<case>.json。

    只造 load_run() 真正读的字段，避免测试依赖渲染细节；sql 用来伪造回答，
    从而构造「重复之间不同 / 相同」两种局面。sql 可以给 (case_id, config) -> SQL。
    """
    run_dir = Path(root) / run_id
    run_dir.mkdir(parents=True)
    (run_dir / 'manifest.json').write_text(json.dumps({
        'run_id': run_id, 'mode': 'record', 'model': 'm', 'temperature': 0.0,
        'options': {}, 'configs': ['A', 'B', 'C'],
        'case_ids': [c['id'] for c in cases],
    }, ensure_ascii=False), encoding='utf-8', newline='\n')
    for config in ('A', 'B', 'C'):
        (run_dir / config).mkdir()
        for case in cases:
            answer = sql(case['id'], config) if callable(sql) else sql
            ok = answer == case['fixed_sql']
            trace = {
                'run_id': run_id, 'case_id': case['id'], 'config': config,
                'models': case['models'], 'final_ok': ok,
                'rounds_used': 1, 'stop_reason': 'ok',
                'rounds': [{'round': 1, 'sql': answer, 'feedback': None,
                            'llm': {'role': 'generate', 'config': None, 'round': 1,
                                    'key': 'k-' + case['id'], 'prompt': 'p',
                                    'response': answer},
                            'compile': {'ok': ok}}],
                'grade': {'schema': 3, 't1': {'pass': False}, 't2': {'pass': False},
                          't4': {'pass': ok}, 'targeted_ok': False,
                          'key_elements': {
                              'parse_ok': True, 'score': 4 if ok else 0, 'pass': ok,
                              'elements': {name: {'pass': ok, 'golden': [],
                                                  'final': [], 'missing': [],
                                                  'extra': []}
                                           for name in ('tables', 'aggregates',
                                                        'group_by', 'filters')}}},
            }
            if context is not None:
                trace['context_models'] = list(context)
            (run_dir / config / f'{case["id"]}.json').write_text(
                json.dumps(trace, ensure_ascii=False), encoding='utf-8', newline='\n')
    return run_dir


def _loaded(root, run_id, cases, **kwargs):
    """造一份合成产物并读成 load_run() 的输出——variance_fact 吃的是后者。"""
    return load_run(_synthetic_run(root, run_id, cases, **kwargs), cases)


# --- Wilson 区间 -----------------------------------------------------------

def test_wilson_interval_matches_public_reference_values():
    """对公开参考值：10/50 的 95% Wilson 区间约 [0.112, 0.331]。"""
    lo, hi = wilson(10, 50)
    assert lo == pytest.approx(0.1124, abs=1e-3)
    assert hi == pytest.approx(0.3312, abs=1e-3)


def test_wilson_interval_is_bounded_and_ordered():
    """区间落在 [0,1]、下界 ≤ 上界；边界取值不越界。"""
    for k, n in ((0, 31), (31, 31), (0, 0), (93, 93), (24, 93)):
        lo, hi = wilson(k, n)
        assert 0.0 <= lo <= hi <= 1.0


def test_wilson_interval_of_empty_sample_is_full_range():
    """n=0（没有可判观测）时区间退化为 [0,1]，不假装精确。"""
    assert wilson(0, 0) == (0.0, 1.0)


# --- bootstrap -------------------------------------------------------------

_SAMPLE = [0.0, 0.0, 0.5, 1.0, 1.0, 1.0, 0.25, 0.75, 0.0, 1.0]
# 31 个取值不等的题级样本：分位数分辨率够细，换种子能真的换出不同的区间端点
# （10 个取值那个样本上端点会撞在一起，不是「种子没用」，是分位数太粗）。
_SAMPLE_31 = [(i * 7 % 11) / 10 for i in range(31)]


def test_bootstrap_is_deterministic_for_the_same_seed():
    """同输入同种子两次重抽样逐位相同；换了种子区间端点会变。"""
    assert bootstrap_mean_ci(_SAMPLE_31, seed=SEED) == bootstrap_mean_ci(_SAMPLE_31, seed=SEED)
    assert bootstrap_mean_ci(_SAMPLE_31, seed=SEED) != bootstrap_mean_ci(_SAMPLE_31, seed=SEED + 1)


def test_bootstrap_interval_brackets_the_point_estimate():
    """区间必须包住题级均值，且下界 ≤ 上界。"""
    lo, hi = bootstrap_mean_ci(_SAMPLE, seed=SEED)
    assert lo <= sum(_SAMPLE) / len(_SAMPLE) <= hi
    assert 0.0 <= lo <= hi <= 1.0


def test_bootstrap_interval_collapses_when_there_is_no_sampling_variance():
    """全同取值（重复录制零方差）时区间退化成点估计——这正是要如实写的那种情况。"""
    assert bootstrap_mean_ci([1.0] * 31, seed=SEED) == (1.0, 1.0)
    assert bootstrap_mean_ci([0.0] * 31, seed=SEED) == (0.0, 0.0)


def test_bootstrap_draw_count_is_the_declared_one():
    """B 是本模块写死的常量，报告口径不靠调用方传参。"""
    assert BOOTSTRAP >= 2000
    assert isinstance(SEED, int)


# --- 按题塌缩 -------------------------------------------------------------

def test_collapse_by_question_averages_all_cells_of_a_question():
    """一个题 = 一个独立单位：把该题全部 (配置 × 重复) 观测取均值。"""
    obs = [_obs('S2-01', 'A', key_score=4), _obs('S2-01', 'B', key_score=4),
           _obs('S2-01', 'C', key_score=0),
           _obs('S2-02', 'A', key_score=0), _obs('S2-02', 'B', key_score=0),
           _obs('S2-02', 'C', key_score=0)]
    values = collapse_by_question(obs, 'key_pass')
    assert values == {'S2-01': pytest.approx(2 / 3), 'S2-02': 0.0}
    assert len(values) == 2          # 独立单位是题，不是 6 条观测


def test_collapse_by_question_skips_undecided_t3_cells():
    """T3 未判定的 cell 既不算通过也不算失败，不进该题的分子分母。"""
    obs = [_obs('S2-01', 'A', status='equivalent'),
           _obs('S2-01', 'B', status='undecided'),
           _obs('S2-01', 'C', status='inequivalent')]
    assert collapse_by_question(obs, 't3_rate') == {'S2-01': pytest.approx(0.5)}


def test_arm_summary_counts_questions_not_observations():
    """31 题 × 3 档 = 93 条观测，但独立单位只有 31 个题。"""
    obs = [_obs(f'S2-{i:02d}', config, key_score=4 if i % 2 else 0)
           for i in range(1, 32) for config in ('A', 'B', 'C')]
    summary = arm_summary(obs, 'key_pass')
    assert summary['n_cells'] == 93
    assert summary['n_questions'] == 31
    assert summary['mean'] == pytest.approx(16 / 31)
    assert summary['cell_rate'] == pytest.approx(48 / 93)


def test_arm_summary_reports_question_level_binomial_collapses():
    """题级 0/1 塌缩：全中题数 / 至少一次题数，各自配 n=3 的 Wilson 区间。"""
    obs = ([_obs('S2-01', c, key_score=4) for c in 'ABC'] +
           [_obs('S2-02', 'A', key_score=4)] +
           [_obs('S2-02', c, key_score=0) for c in 'BC'] +
           [_obs('S2-03', c, key_score=0) for c in 'ABC'])
    summary = arm_summary(obs, 'key_pass')
    assert summary['all_questions'] == 1        # 只有 S2-01 三次全中
    assert summary['any_questions'] == 2        # S2-02 至少一次
    assert summary['wilson_all'] == pytest.approx(wilson(1, 3))
    assert summary['wilson_cells'] == pytest.approx(wilson(4, 9))


# --- 成对比较 --------------------------------------------------------------

def test_paired_difference_is_per_question_paired():
    """成对差只在**同一题**上相减，题数相同才允许比。"""
    a = {'S2-01': 1.0, 'S2-02': 0.0, 'S2-03': 0.5}
    b = {'S2-01': 1.0, 'S2-02': 1.0, 'S2-03': 0.0}
    result = paired_difference(a, b, seed=SEED)
    assert result['mean'] == pytest.approx((0.0 - 1.0 + 0.5) / 3)
    assert (result['pos'], result['neg'], result['tie']) == (1, 1, 1)
    assert result['n'] == 3


def test_paired_difference_requires_the_same_question_set():
    """题集不一致就直接报错，不允许悄悄按交集糊过去。"""
    with pytest.raises(ValueError):
        paired_difference({'S2-01': 1.0}, {'S2-02': 1.0}, seed=SEED)


def test_paired_difference_interval_collapses_on_zero_variance():
    """每题都同向同幅（无抽样方差）时，成对差的区间也退化。"""
    a = {f'S2-{i:02d}': 1.0 for i in range(1, 4)}
    b = {f'S2-{i:02d}': 0.0 for i in range(1, 4)}
    result = paired_difference(a, b, seed=SEED)
    assert result['mean'] == 1.0
    assert (result['lo'], result['hi']) == (1.0, 1.0)
    assert result['p_exact'] == pytest.approx(2 * 0.5 ** 3)


def test_sign_test_p_is_two_sided_and_symmetric():
    """精确符号检验：只数正负、丢平局；正负互换 p 不变。"""
    assert sign_test_p(10, 2) == pytest.approx(
        2 * sum(math.comb(12, k) for k in range(0, 3)) / 2 ** 12)
    assert sign_test_p(2, 10) == pytest.approx(sign_test_p(10, 2))
    assert sign_test_p(0, 0) == 1.0
    assert sign_test_p(3, 3) == 1.0


# --- 读产物 ---------------------------------------------------------------

def test_load_run_reuses_the_t3_ruler_instead_of_reimplementing_it(tmp_path):
    """load_run 的 t3 裁决必须来自 repair_lab.t3.judge()，不是另一套实现。"""
    cases = json.loads(CASES.read_text(encoding='utf-8'))[:1]
    run_dir = _synthetic_run(tmp_path, 'syn', cases, sql=lambda c, k: cases[0]['fixed_sql'])
    run = load_run(run_dir, cases)
    assert run['run_id'] == 'syn'
    assert len(run['observations']) == 3          # 1 题 × A/B/C
    for obs in run['observations']:
        expected = t3.judge(cases[0]['fixed_sql'], cases[0]['fixed_sql'])
        assert obs['t3_status'] == expected['status']
        assert obs['t3_equivalent'] is expected['equivalent']


def test_load_run_reads_the_real_fair_runs():
    """真产物上：31 题 × 3 档 = 93 条观测，且首轮 SQL 的表全在共用集合内。"""
    cases = load_cases(CASES)
    run = load_run(FAIR_NAMES, cases)
    assert run['run_id'] == 'official-2026-12-10-fair-names'
    assert len(run['observations']) == 93
    assert {o['case_id'] for o in run['observations']} == {c['id'] for c in cases}
    for obs in run['observations']:
        assert obs['out_of_context_tables'] == []      # 没有凭空写出上下文外的表


def test_variance_fact_flags_which_calls_differ_across_repeats(tmp_path):
    """三次重复：逐「调用身份」比回答文本，报出真正不同的那些坐标。"""
    cases = json.loads(CASES.read_text(encoding='utf-8'))[:2]
    same = _loaded(tmp_path, 'rep-a', cases)
    same2 = _loaded(tmp_path, 'rep-b', cases)
    other = _loaded(tmp_path, 'rep-c', cases, sql='select 1')
    fact = variance_fact([same, same2, other], cases)
    assert fact['n_repeats'] == 3
    assert fact['total_calls'] == 2               # 两道题的 generate 身份
    assert fact['identical_calls'] == 0           # 每个身份都出现了两种回答
    assert fact['differing_calls'] == 2
    assert fact['responses_identical_across_repeats'] is False
    assert [item['case_id'] for item in fact['differing_examples']] == ['S2-01', 'S2-02']
    assert fact['final_sql_differing_cells'] == [{'case_id': 'S2-01', 'config': 'A'},
                                                 {'case_id': 'S2-01', 'config': 'B'},
                                                 {'case_id': 'S2-01', 'config': 'C'},
                                                 {'case_id': 'S2-02', 'config': 'A'},
                                                 {'case_id': 'S2-02', 'config': 'B'},
                                                 {'case_id': 'S2-02', 'config': 'C'}]


def test_variance_fact_reports_zero_difference_honestly(tmp_path):
    """三次回答完全一致时，如实报「本轮没有观测到抽样方差」。"""
    cases = json.loads(CASES.read_text(encoding='utf-8'))[:2]
    runs = [_loaded(tmp_path, f'rep-{i}', cases) for i in range(3)]
    fact = variance_fact(runs, cases)
    assert fact['identical_calls'] == fact['total_calls'] == 2
    assert fact['differing_calls'] == 0
    assert fact['responses_identical_across_repeats'] is True
    assert fact['differing_examples'] == []
    assert fact['final_sql_differing_cells'] == []


# --- 报告 -----------------------------------------------------------------

def test_negative_control_separates_identical_gold_pairs_from_real_contrasts():
    """官方集里有共享同一段标准答案的题，负向对照必须把这类题排除、只比真正的对照对。"""
    cases = load_cases(CASES)
    control = negative_control(cases)
    assert control['broken_all_inequivalent']         # 尺子判得出注入的缺陷
    assert control['contrast_all_inequivalent']       # 不同标准答案互判，全部不等价
    assert control['same_gold_pairs'] > 0             # 确实存在「两题共享一段 gold」
    assert control['contrast_pairs'] > control['same_gold_pairs']
    assert control['same_gold_pairs'] + control['contrast_pairs'] == len(cases) ** 2 - len(cases)
    assert control['distinct_gold_sql'] < len(cases)
    assert control['broken_undecided_cases']          # 解析不了的 broken_sql 单列，不混进分母
    assert control['distractor_drift_implemented'] is False


def test_report_states_negative_control_and_the_unimplemented_half(tmp_path):
    """报告必须写清：负向对照做了什么、干扰题那一半因材料不足「未实现」。"""
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    runs = [_synthetic_run(tmp_path, f'r{i}', cases) for i in range(3)]
    loaded = [load_run(run, cases) for run in runs]
    text = build_report({'names': loaded}, cases_path=CASES)
    assert '负向对照' in text
    assert '未实现' in text and 'distractor_sql' in text
    assert '独立单位' in text


def test_report_reference_section_proves_the_other_batch_relationship(tmp_path):
    """给了上一批产物时，报告要逐档写出「磁带是否逐字节相同」这条机器证据。"""
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    batch = [_loaded(tmp_path, f'r{i}', cases) for i in range(3)]
    old = _loaded(tmp_path, 'ref-batch', cases)
    text = build_report({'names': batch}, cases_path=CASES,
                        reference={'names': old})
    assert '`ref-batch`' in text               # 上一批的 run-id 逐档出现
    assert '磁带逐字节相同' in text             # 比对列在（同名磁带时该列为「是」）
    assert '为什么不能与更早的历史报告直接比' in text
    # 不给上一批时这一节退化成书面口径，不再编出「对照」数字。
    without = build_report({'names': batch}, cases_path=CASES)
    assert '`ref-batch`' not in without
    assert '未提供上一批产物' in without


def test_report_regenerates_byte_identically(tmp_path):
    """报告无时间戳：同输入两次生成逐字节相同。"""
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    runs = [_synthetic_run(tmp_path, f'r{i}', cases) for i in range(3)]
    loaded = [load_run(run, cases) for run in runs]
    first = build_report({'names': loaded}, cases_path=CASES)
    second = build_report({'names': loaded}, cases_path=CASES)
    assert first == second
    assert first.endswith('\n')


def test_stage_c_report_on_the_real_repeats_is_byte_reproducible(monkeypatch):
    """仓库里那份阶段 C 报告，必须能由盘上那 9 份重复录制逐字节重算出来。

    这条守卫把「报告里写的数字」钉死在「盘上的产物」上：产物改了、装置改了、
    或者谁手改过报告，都会当场红灯。路径按仓库根相对给，和生成时的命令行一致。
    """
    report_path = ROOT / 'docs/迭代3第二步阶段C尺子补齐.md'
    if not report_path.is_file():
        pytest.skip('阶段 C 报告不在盘上')
    monkeypatch.chdir(ROOT)
    # 读归档快照:这份报告重算的是**已录制批次**,而 trace 里的 grade 是录制当时
    # 按收口前那版标准答案算的 —— 用同一版重算才不会出现混基线。
    snapshot = 'cases/archive/s2gs_official.r018-unclosed.json'
    cases = load_cases(snapshot)
    arms = {arm: [load_run(f'traces/official-2026-12-10-vd-{arm}-r{rep}', cases)
                  for rep in '123'] for arm in ('names', 'rich', 'select')}
    reference = {arm: load_run(f'traces/official-2026-12-10-fair-{arm}', cases)
                 for arm in ('names', 'rich', 'select')}
    text = build_report(arms, cases_path=snapshot, reference=reference)
    assert text == report_path.read_text(encoding='utf-8')

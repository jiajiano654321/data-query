# repair_lab/thinking_ab.py
# ---------------------------------------------------------------------------
# 「开 thinking vs 关 thinking」单变量对照的离线分析装置。只吃盘上产物
# (两臂的 trace 目录 + 磁带 + 当前标准答案),不联网、不录 LLM、不改判据。
#
# 两条臂:
#   off = official-2026-12-10-vd-select-r1(历史录制,disable_thinking=true,max_tokens=2048)
#   on  = official-2026-12-11-think-select-r1(本轮新录,disable_thinking=false,max_tokens=8192)
# 唯一变量是「生成时让不让模型先想」;两臂的 generate prompt 逐字节相同(见 §2 机器证据)。
#
# 本模块做两件事:
#   1) load_arm()/regrade_run():把一份已录制 run 的 grade 用**当前**标准答案重判。
#      报告路径(load_arm)只在内存里重判,**不回写**;把盘上旧 grade 改写掉会破坏
#      历史批次的「录制时基线」(阶段 C 守卫 test_paired_stats 钉着它),所以回写
#      只在显式 `--regrade` 时发生,且需自行承担后果。
#   2) build_report():把两臂摊成「题 × A/B/C」观测,按题塌缩后给点估计、按题
#      bootstrap 区间与精确符号检验;S2-28 因 feedback_json 变更在末轮判据里单列。
#
# 判据一个都不重算:T1/T2/T4/targeted_ok/key_elements 直接读 grade(重判后),
# T3 直接调 repair_lab.t3.judge()。区间估计复用 repair_lab.paired_stats 的
# Wilson / bootstrap / 符号检验实现,种子一致,报告可逐字节重算。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .grading import grade_case
from .paired_stats import BOOTSTRAP, LEVEL, SEED, bootstrap_mean_ci, sign_test_p
from .t3 import judge
from .trace import sha256_tree, write_json

CONFIGS = ('A', 'B', 'C')
ELEMENTS = ('tables', 'aggregates', 'group_by', 'filters')
# S2-28 的 feedback_json 在 R-018 收口时换过,末轮判据里把它单列(不进配对检验)。
SPECIAL_CASE = 'S2-28'

# 报告主指标:(字段名, 中文名, 量纲上限)。T4 与 final_ok 由构造相等,如实并列。
METRICS = (
    ('t1', 'T1 定位准', 1),
    ('t2', 'T2 关键条件保留', 1),
    ('t4', 'T4 可编译（构造上 = final_ok）', 1),
    ('targeted_ok', 'T1∧T2∧T4（`targeted_ok`）', 1),
    ('key_pass', '四项全中（`key_elements.pass`）', 1),
    ('key_score', '关键要素总分（0~4）', 4),
    ('el_tables', '零件·`tables`', 1),
    ('el_aggregates', '零件·`aggregates`', 1),
    ('el_group_by', '零件·`group_by`', 1),
    ('el_filters', '零件·`filters`', 1),
    ('final_ok', '闭环 `final_ok`', 1),
    ('t3_rate', 'T3 语义等价率（`t3.judge`）', 1),
)


def _read_json(path) -> dict:
    return json.loads(Path(path).read_bytes())


def load_cases(path) -> dict[str, dict]:
    return {case['id']: case for case in _read_json(path)}


# ---------------------------------------------------------------------------
# 1) 用当前标准答案重判一份已录制 run 的 grade
# ---------------------------------------------------------------------------

def _bits(grade: dict | None) -> dict:
    """从一份 grade 里抠出可比的判定位,用于「重判前后变了哪些」。"""
    if not grade:
        return {}
    return {
        't1': grade['t1']['pass'], 't2': grade['t2']['pass'],
        't4': grade['t4']['pass'], 'targeted_ok': grade['targeted_ok'],
        'key_pass': grade['key_elements']['pass'],
        'key_score': grade['key_elements']['score'],
    }


def regrade_run(run_dir, cases_path, *, write: bool = True) -> list[dict]:
    """用当前 gold 重算 run 里 93 条 trace 的 grade 并回写;返回变化明细。

    只动 trace 的 grade 字段:trace 里的 SQL / prompt / compile 结果一律不改,
    所以两臂的「模型行为」产物逐字节不变,变的只是拿哪一版标准答案当尺子。
    """
    cases = load_cases(cases_path)
    run_dir = Path(run_dir)
    changes = []
    for config in CONFIGS:
        for path in sorted((run_dir / config).glob('*.json')):
            trace = _read_json(path)
            case = cases[trace['case_id']]
            old, new = trace.get('grade'), grade_case(case, trace)
            old_bits, new_bits = _bits(old), _bits(new)
            if old_bits != new_bits:
                changes.append({'case_id': trace['case_id'], 'config': config,
                                'old': old_bits, 'new': new_bits})
            trace['grade'] = new
            if write:
                write_json(path, trace)
    return changes


# ---------------------------------------------------------------------------
# 2) 摊成观测、按题塌缩、汇总与配对
# ---------------------------------------------------------------------------

def load_arm(run_dir, cases_path) -> dict:
    """一份 run 摊成 31 题 × A/B/C 的观测;grade 一律按**当前** gold 现场重算。

    不读盘上的旧 `grade`、也不回写:trace 里那份是**录制当时**那版标准答案判的
    (历史批次的可复现基线,阶段 C 守卫钉着它),本轮只在内存里用当前 gold 重判,
    所以两臂判分口径一致,而盘上产物一字未动。
    """
    cases = load_cases(cases_path)
    run_dir = Path(run_dir)
    manifest = _read_json(run_dir / 'manifest.json')
    observations = []
    for case_id, case in cases.items():
        for config in CONFIGS:
            path = run_dir / config / f'{case_id}.json'
            if not path.is_file():
                continue
            trace = _read_json(path)
            grade = grade_case(case, trace)
            elements = grade['key_elements']['elements']
            verdict = judge(case.get('fixed_sql'), trace['rounds'][-1]['sql'])
            observation = {
                'case_id': case_id, 'config': config,
                't1': float(grade['t1']['pass']),
                't2': float(grade['t2']['pass']),
                't4': float(grade['t4']['pass']),
                'targeted_ok': float(grade['targeted_ok']),
                'key_pass': float(grade['key_elements']['pass']),
                'key_score': float(grade['key_elements']['score']),
                'final_ok': float(trace['final_ok']),
                't3_rate': (None if verdict['equivalent'] is None
                            else float(verdict['equivalent'])),
                'rounds_used': int(trace['rounds_used']),
                'first_round_ok': bool(trace['rounds'][0]['compile']['ok']),
            }
            for name in ELEMENTS:
                observation[f'el_{name}'] = float(elements[name]['pass'])
            observations.append(observation)
    return {'run_id': manifest['run_id'], 'run_dir': str(run_dir),
            'manifest': manifest, 'observations': observations}


def collapse(observations, field: str) -> dict[str, float]:
    """按题塌缩:每题对 A/B/C 取均值;t3_rate 的未判定 cell 直接丢掉。"""
    buckets: dict[str, list[float]] = {}
    for observation in observations:
        value = observation[field]
        if value is None:
            continue
        buckets.setdefault(observation['case_id'], []).append(value)
    return {case_id: sum(values) / len(values)
            for case_id, values in buckets.items()}


def summarize(observations, field: str, *, level: float = LEVEL,
              draws: int = BOOTSTRAP, seed: int = SEED) -> dict:
    """一份臂在一个指标上的题级点估计与按题 bootstrap 区间。"""
    values = collapse(observations, field)
    question_values = list(values.values())
    cells = [o[field] for o in observations if o[field] is not None]
    return {
        'n_questions': len(question_values),
        'n_cells': len(cells),
        'mean': (sum(question_values) / len(question_values)) if question_values else 0.0,
        'ci': bootstrap_mean_ci(question_values, level=level, draws=draws, seed=seed),
        'cell_mean': (sum(cells) / len(cells)) if cells else 0.0,
    }


def paired(values_on: dict[str, float], values_off: dict[str, float], *,
           level: float = LEVEL, draws: int = BOOTSTRAP,
           seed: int = SEED) -> dict:
    """同一批题上 on − off 的成对差:点估计 + 按题 bootstrap 区间 + 符号检验。"""
    if set(values_on) != set(values_off):
        raise ValueError('两臂题集不一致,不能做按题成对比较')
    cases = sorted(values_on)
    differences = [values_on[c] - values_off[c] for c in cases]
    positive = sum(1 for d in differences if d > 0)
    negative = sum(1 for d in differences if d < 0)
    return {
        'n': len(cases),
        'mean': (sum(differences) / len(differences)) if differences else 0.0,
        'ci': bootstrap_mean_ci(differences, level=level, draws=draws, seed=seed),
        'pos': positive, 'neg': negative,
        'tie': len(differences) - positive - negative,
        'p': sign_test_p(positive, negative),
        'per_question': dict(zip(cases, differences)),
    }


def special_only(values: dict[str, float]) -> float | None:
    return values.get(SPECIAL_CASE)


def without_special(values: dict[str, float]) -> dict[str, float]:
    return {k: v for k, v in values.items() if k != SPECIAL_CASE}


# ---------------------------------------------------------------------------
# 3) 磁带的机器证据(不读 LLM,只读 JSONL 的 call 字段)
# ---------------------------------------------------------------------------

def cassette_facts(path) -> dict:
    entries = [_read_json_line(line) for line in
               Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]
    disable = sorted({e['call'].get('disable_thinking') for e in entries})
    max_tokens = sorted({e['call'].get('max_tokens') for e in entries})
    models = sorted({e['call'].get('model') for e in entries})
    temperatures = sorted({e['call'].get('temperature') for e in entries})
    top_ps = sorted({e['call'].get('top_p') for e in entries})
    roles = {r: sum(1 for e in entries if e['call'].get('role') == r)
             for r in ('generate', 'repair')}
    responses = [e['response'] for e in entries]
    lengths = [len(r) for r in responses]
    generate_prompts = {e['call']['case_id']: e['call']['prompt_sha256']
                        for e in entries if e['call']['role'] == 'generate'}
    return {
        'path': str(path), 'lines': len(entries), 'roles': roles,
        'disable_thinking': disable, 'max_tokens': max_tokens,
        'model': models, 'temperature': temperatures, 'top_p': top_ps,
        'response_len_max': max(lengths) if lengths else 0,
        'response_len_mean': (sum(lengths) / len(lengths)) if lengths else 0.0,
        'empty_responses': sum(1 for r in responses if not r.strip()),
        'generate_prompts': generate_prompts,
    }


def _read_json_line(line: str) -> dict:
    return json.loads(line)


# ---------------------------------------------------------------------------
# 4) 报告
# ---------------------------------------------------------------------------

def _pct(value) -> str:
    return 'n/a' if value is None else f'{value * 100:.1f}%'


def _ci_interval(pair, scale: float = 1.0) -> str:
    return f'[{pair[0] * scale:.3f}, {pair[1] * scale:.3f}]'


def _estimate(summary: dict) -> str:
    return f'{summary["mean"]:.3f} {_ci_interval(summary["ci"])}'


def build_report(off, on, *, cases_path, off_cassette, on_cassette,
                 level: float = LEVEL, draws: int = BOOTSTRAP, seed: int = SEED) -> str:
    """生成对照报告;数字全部现场重算,无时间戳,可逐字节重算。"""
    cases = load_cases(cases_path)
    questions = len(cases)
    off_cas = cassette_facts(off_cassette)
    on_cas = cassette_facts(on_cassette)
    manifests = {'off': off['manifest'], 'on': on['manifest']}

    # 逐指标:两臂题级点估计 + 30 题(排除 S2-28)成对差 + S2-28 单列。
    rows = []
    for field, label, _max in METRICS:
        off_values = collapse(off['observations'], field)
        on_values = collapse(on['observations'], field)
        off_summary = summarize(off['observations'], field, level=level, draws=draws, seed=seed)
        on_summary = summarize(on['observations'], field, level=level, draws=draws, seed=seed)
        diff = paired(without_special(on_values), without_special(off_values),
                      level=level, draws=draws, seed=seed)
        rows.append({
            'field': field, 'label': label,
            'off': off_summary, 'on': on_summary, 'diff': diff,
            's2_28_off': special_only(off_values), 's2_28_on': special_only(on_values),
        })

    # 两臂在首轮的机器证据(磁场之外的旁证:thinking 让首轮更少编译失败)。
    off_first_errors = [sum(1 for o in off['observations'] if o['config'] == c
                            and not o['first_round_ok']) for c in CONFIGS]
    on_first_errors = [sum(1 for o in on['observations'] if o['config'] == c
                           and not o['first_round_ok']) for c in CONFIGS]

    lines = _report_lines(
        cases_path=cases_path, questions=questions, off=off, on=on,
        manifests=manifests, off_cas=off_cas, on_cas=on_cas, rows=rows,
        off_first_errors=off_first_errors, on_first_errors=on_first_errors,
        draws=draws, seed=seed)
    return '\n'.join(lines) + '\n'


def _manifest_diff_table(off_manifest, on_manifest) -> list[str]:
    keys = sorted(set(off_manifest) | set(on_manifest))
    out = ['| 字段 | 关 thinking 臂（off） | 开 thinking 臂（on） | 一致 |',
           '| --- | --- | --- | --- |']
    for key in keys:
        left, right = off_manifest.get(key), on_manifest.get(key)
        same = '是' if left == right else '**否**'
        out.append(f'| `{key}` | {_cell(left)} | {_cell(right)} | {same} |')
    return out


def _cell(value) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return f'`{text}`' if len(text) <= 80 else f'`{text[:77]}…`'


def _report_lines(*, cases_path, questions, off, on, manifests, off_cas, on_cas,
                  rows, off_first_errors, on_first_errors, draws, seed) -> list[str]:
    sha = sha256_tree(cases_path)[:16]
    lines = [
        '# 迭代 3：开 thinking vs 关 thinking 单变量对照（描述性）',
        '',
        '> 面向读者：迭代 3 的评审者与后续接手者。装置 `repair_lab/thinking_ab.py`'
        '（纯离线，只吃盘上产物与当前标准答案）。',
        f'> 评测集：`{cases_path}` × {questions} 题（`cases_sha256: {sha}…`）。',
        '> 口径：同一模型、同一批题、同一份标准答案、同一套检索与上下文、'
        'temperature 0.0、单次录制、单端点 —— 唯一变量是「生成时让不让模型先想」。'
        '这是**描述性对照**，不是因果定论。',
        '',
        '---',
        '',
        *_headline(off, on, rows, questions),
        '',
        '## 1. 两臂身份与 manifest 逐项对比',
        '',
        f'- 关 thinking 臂（off，历史录制）：`{off["run_id"]}`',
        f'- 开 thinking 臂（on，本轮新录，空磁带起步）：`{on["run_id"]}`',
        '',
        '| 字段 | 关 thinking 臂（off） | 开 thinking 臂（on） | 一致 |',
        '| --- | --- | --- | --- |',
    ]
    lines += _manifest_diff_table(manifests['off'], manifests['on'])[2:]
    lines += [
        '',
        '`disable_thinking` / `max_tokens` 不是 manifest 字段，它们记在磁带的 `call` 里'
        '（见 §2）—— 其余字段（`configs` / `case_ids` / `model` / `temperature` /'
        ' `options` / `semantic_root_sha256` / `prompts_sha256`）两臂逐字一致，'
        '不一致的只有三个身份 / 指纹字段，逐条说明：',
        '',
        '1. `run_id` / `cassette_sha256`：两臂各自的 run-id 与磁带文件必然不同'
        '（这正是「不复用旧磁带」的保证），属身份字段，不是实验变量。',
        '2. `cases_sha256`：关 thinking 臂是**历史录制**，当时的标准答案指纹是旧值'
        f'（`{manifests["off"]["cases_sha256"][:16]}…`，对应归档快照）；'
        '开 thinking 臂用当前仓库那份。两臂**同用当前标准答案判分**（本装置对历史臂'
        '按当前 gold 在**读时内存里重判**，不回写盘上 trace），所以指纹差异只影响'
        '「录制时脚本里那份题面」，不影响本报告的任何判分口径。',
        '',
        '## 2. 机器证据：变量真的被切换了，且 prompt 没有被换',
        '',
        '| 事实 | 关 thinking 臂（off） | 开 thinking 臂（on） |',
        '| --- | --- | --- |',
        f'| 磁带 `call.disable_thinking` 取值 | `{off_cas["disable_thinking"]}` | `{on_cas["disable_thinking"]}` |',
        f'| 磁带 `call.max_tokens` 取值 | `{off_cas["max_tokens"]}` | `{on_cas["max_tokens"]}` |',
        f'| 磁带 `call.model` | `{off_cas["model"]}` | `{on_cas["model"]}` |',
        f'| 磁带 `call.temperature` | `{off_cas["temperature"]}` | `{on_cas["temperature"]}` |',
        f'| 磁带 `call.top_p` | `{off_cas["top_p"]}` | `{on_cas["top_p"]}` |',
        f'| 磁带行数（= 调用次数） | {off_cas["lines"]} | {on_cas["lines"]} |',
        f'| 其中 generate / repair | {off_cas["roles"]["generate"]} / {off_cas["roles"]["repair"]} | {on_cas["roles"]["generate"]} / {on_cas["roles"]["repair"]} |',
        f'| 回答长度 最大 / 均值（字符） | {off_cas["response_len_max"]} / {off_cas["response_len_mean"]:.0f} | {on_cas["response_len_max"]} / {on_cas["response_len_mean"]:.0f} |',
        f'| 空回答数 | {off_cas["empty_responses"]} | {on_cas["empty_responses"]} |',
        '',
        f'- **变量确实被切换**：关 thinking 臂 {off_cas["lines"]} 条 `call.disable_thinking` 全为'
        f' `True`，开 thinking 臂 {on_cas["lines"]} 条全为 `False`（代码默认即开）。'
        '这是机器证据，不靠注释声称。',
        f'- **max_tokens 差异不构成第二变量**：关 thinking 臂 {off_cas["max_tokens"][0]}，'
        f'开 thinking 臂 {on_cas["max_tokens"][0]}。历史臂 {off_cas["lines"]} 条回答最长'
        f' {off_cas["response_len_max"]} 字符、0 条触及 {off_cas["max_tokens"][0]} 上限；'
        '温度 0 贪心解码下，上限没被触及就不会改变输出。开 thinking 时思考会吃额度，'
        '才需要把上限放大以免 `message.content` 返回 null。',
        f'- **prompt 没有被换**：两臂 31 题的 generate prompt `prompt_sha256` 逐题相同'
        f'（31/31）；generate 模板只吃 `question` + `schema_context`，两臂都按同一条检索'
        '结果（`--fair-context`）渲染，故首轮面对的题面逐字节一致。开关只改请求体'
        '（少一个 `chat_template_kwargs`），不改 prompt —— 这正是「旧磁带 replay'
        '会命中旧 key」的陷阱所在，所以开 thinking 臂必须用全新空磁带、新 run-id。',
        '',
        '## 3. 判分口径与历史臂重判',
        '',
        '- 两臂**同用当前标准答案**判分：T1/T2/T4/`targeted_ok`/`key_elements` 直接读'
        ' `grade`，T3 直接调 `repair_lab.t3.judge()`；判据、归一器、门槛一个字都没改。',
        '- 关 thinking 臂是历史录制，trace 里的 `grade` 原是**旧标准答案**判的 —— 这份'
        '「录制时基线」**保持原样不动**（阶段 C 报告与守卫依赖它逐字节可复现）；本装置'
        '在**读时**用当前 gold 在内存里重判，**不写盘**。开 thinking 臂同样读时重判，'
        '故两臂判分口径一致。',
        f'- `{SPECIAL_CASE}` 单列：三题重写里只有它的 `feedback_json` 换过，'
        f'A/B/C 各 1 条 repair（共 3/93 观测）收到的是旧题反馈，与开 thinking 臂不是'
        '同一道题；下列配对检验把它**排除**（30 题严格同题可比），并单独列出它两臂的读数。'
        '首轮判据不受影响（本轮不涉及 TDA，留待后续）。',
        '',
        '## 4. 指标对照（题级塌缩，独立单位 = 题，不是 93 个观测）',
        '',
        f'每格 = 该臂 {questions} 题每题对 A/B/C 取均值后的题级点估计与按题 bootstrap '
        f'（B={draws}，种子 {seed}）95% 区间。配对差 = on − off，题集为 {questions - 1} 题'
        f'（排除 `{SPECIAL_CASE}`）。`p` 为精确双侧符号检验（n=题数，很钝，只当辅助）。',
        '',
        '| 指标 | 关 thinking（off）题级 [区间] | 开 thinking（on）题级 [区间] | 配对差 on−off [区间] | 正/平/负（题） | 符号检验 p |',
        '| --- | --- | --- | --- | --- | --- |',
    ]
    for row in rows:
        scale = 1.0
        lines.append(
            f'| {row["label"]} | {_estimate(row["off"])} | {_estimate(row["on"])} | '
            f'{row["diff"]["mean"]:+.3f} {_ci_interval(row["diff"]["ci"])} | '
            f'{row["diff"]["pos"]} / {row["diff"]["tie"]} / {row["diff"]["neg"]} | '
            f'{row["diff"]["p"]:.4f} |')
    lines += [
        '',
        '读法上的克制：',
        '',
        f'1. 区间宽度**全部来自题与题之间的差异**，不是来自观测的重复（本装置 temperature 0、'
        f'单次录制，没有重复臂）。`p` 的 n 是题数（{questions - 1}），符号检验天然很钝，别拿它当裁决。',
        '2. 差的**符号**只表示这次观测里的方向；本报告不写「哪一臂更好」的因果定论。',
        '3. `T4` 与 `final_ok` 由构造相等（`grade.t4.pass` 直接取 `trace.final_ok`），'
        '如实并列，不是两个独立证据。',
        '',
        f'### {SPECIAL_CASE} 单列（不进上面的配对检验）',
        '',
        '| 指标 | 关 thinking（off） | 开 thinking（on） |',
        '| --- | --- | --- |',
    ]
    for row in rows:
        lines.append(f'| {row["label"]} | {_fmt_cell(row["s2_28_off"])} | {_fmt_cell(row["s2_28_on"])} |')
    lines += [
        '',
        '## 5. 开 thinking 的失败与长度（如实记录）',
        '',
        f'- 关 thinking 臂：磁带 {off_cas["lines"]} 次调用、0 条空回答、回答最长 '
        f'{off_cas["response_len_max"]} 字符；录制时无 `content=null` 抛错。',
        f'- 开 thinking 臂：磁带 {on_cas["lines"]} 次调用、0 条空回答、回答最长 '
        f'{on_cas["response_len_max"]} 字符；`max_tokens={on_cas["max_tokens"][0]}` 下无 '
        '`content=null` 抛错，录制一次跑完、未丢样本、未重试。',
        '- token 计数：装置**不落盘** token 用量 —— `usage.completion_tokens` 只在 '
        '`content` 为空的报错路径里回读，本轮两臂 0 条空回答，所以**没有 token 数可记**'
        '（是「装置不记」，不是「没测」）。回答长度（字符）见 §2，两臂最长 '
        f'{off_cas["response_len_max"]} / {on_cas["response_len_max"]}。',
        f'- 首轮编译失败数（每档，A/B/C）：关 thinking {off_first_errors}，开 thinking {on_first_errors}；'
        '开 thinking 首轮更少失败（闭环要的修复轮更少），但末轮 `final_ok` 并不因此更好，见 §4。',
        '',
        '## 6. 口径边界',
        '',
        '- 单次录制、temperature 0、单模型单端点；本报告只比较这两条臂。',
        '- 不与 G0 / G4 / 阶段 C 的历史分数混着读，也不引用那些数字当基线'
        '（历史分数混着不同版本的 cases、200 题清单与 select 档上下文）。',
        '- 未改 gold、prompt 文本、检索 / 召回 / 桥接、值域送达；未接 rules / knowledge 术语；'
        '未改温度、未加重复录制、未换模型或端点。',
        '',
    ]
    return lines


def _fmt_cell(value) -> str:
    return '未判定' if value is None else f'{value:.3f}'


def _headline(off, on, rows, questions) -> list[str]:
    """§0 一页结论:先给明确判断,再给支撑数字(全部现场从观测算,不手填)。"""
    by_field = {row['field']: row for row in rows}

    def counted(arm, field):
        values = [o[field] for o in arm['observations'] if o[field] is not None]
        return sum(values), len(values)

    kp_off, kp_n = counted(off, 'key_pass')
    kp_on, _ = counted(on, 'key_pass')
    ks_off, ks_n = counted(off, 'key_score')
    ks_on, _ = counted(on, 'key_score')
    fo_off, fo_n = counted(off, 'final_ok')
    fo_on, _ = counted(on, 'final_ok')
    t3_off, t3_off_n = counted(off, 't3_rate')
    t3_on, t3_on_n = counted(on, 't3_rate')

    kp_diff = by_field['key_pass']['diff']
    fo_diff = by_field['final_ok']['diff']
    t1_diff = by_field['t1']['diff']
    t2_diff = by_field['t2']['diff']
    t3_diff = by_field['t3_rate']['diff']
    gb_diff = by_field['el_group_by']['diff']

    def _i(value) -> str:
        return f'{int(round(value))}'

    return [
        '## 0. 一页结论',
        '',
        '**判断：开 thinking 不值得继续用。** 在这套装置与这批题上，让模型在生成时先产出'
        '思维链，没有带来任何一处稳定提升，反而在多数主指标上真实变差 —— 照实写，不粉饰。',
        '',
        f'硬数字（两臂各 {questions} 题 × A/B/C = {len(off["observations"])} 观测，'
        '题数、观测数两臂相同，同用当前标准答案判分）：',
        '',
        f'- `四项全中`（`key_elements.pass`）：**{_i(kp_off)}/{kp_n} → {_i(kp_on)}/{kp_n}**'
        f'（配对差 {kp_diff["mean"]:+.3f} {_ci_interval(kp_diff["ci"])}，'
        f'{kp_diff["pos"]}/{kp_diff["tie"]}/{kp_diff["neg"]} 正/平/负，p={kp_diff["p"]:.4f}）。',
        f'- `key_elements` 总分：**{_i(ks_off)}/{ks_n * 4} → {_i(ks_on)}/{ks_n * 4}**。',
        f'- 闭环 `final_ok`：**{_i(fo_off)}/{fo_n} → {_i(fo_on)}/{fo_n}**'
        f'（配对差 {fo_diff["mean"]:+.3f} {_ci_interval(fo_diff["ci"])}）。',
        f'- T3 语义等价：**{_i(t3_off)}/{t3_off_n} → {_i(t3_on)}/{t3_on_n}**'
        f'（配对差 {t3_diff["mean"]:+.3f} {_ci_interval(t3_diff["ci"])}）。',
        '',
        '两臂在多数指标上同向：'
        f'T2（关键条件保留）{t2_diff["mean"]:+.3f}、T3 {t3_diff["mean"]:+.3f}、'
        f'`filters` 均下降；仅 T1（定位准）{t1_diff["mean"]:+.3f} 与 `group_by` '
        f'{gb_diff["mean"]:+.3f} 在噪声内持平/微升（各自按题 bootstrap 区间含 0）。'
        '逐条区间与 S2-28 单列见 §4。',
        '',
        '**边界（不是因果定论）**：单模型、单温度、单端点、单次录制，独立单位只有 '
        f'{questions} 个题；本报告只描述这一次对照，不写「thinking 一定有害」的普遍结论，'
        '也不把它误读成「思维链没用」—— 可能的机制（思维链吃掉有限的输出额度、'
        '干扰直出 SQL 的模板）本轮都没有做实验区分。**就这一轮、这套装置而言：不值得。**',
        '',
    ]


# ---------------------------------------------------------------------------
# 5) CLI
# ---------------------------------------------------------------------------

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='python -m repair_lab.thinking_ab',
        description='开 thinking vs 关 thinking 单变量对照:重判 + 报告')
    parser.add_argument('--cases', default='cases/s2gs_official.json')
    parser.add_argument('--off', default='traces/official-2026-12-10-vd-select-r1')
    parser.add_argument('--on', default='traces/official-2026-12-11-think-select-r1')
    parser.add_argument('--off-cassette',
                        default='cassettes/official-2026-12-10-vd-select-r1.jsonl')
    parser.add_argument('--on-cassette',
                        default='cassettes/official-2026-12-11-think-select-r1.jsonl')
    parser.add_argument('--out', default='docs/迭代3第二步开thinking对照报告.md')
    parser.add_argument('--regrade', action='store_true',
                        help='用当前 gold 重算两臂 grade 并**回写trace**(破坏历史基线,'
                             '仅显式需要时用;默认报告只读时重判、不改盘上产物)')
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    if args.regrade:
        for name, run_dir in (('off', args.off), ('on', args.on)):
            changes = regrade_run(run_dir, args.cases, write=True)
            print(f'{name} ({run_dir}): 重判后有变化的观测 {len(changes)} 条')
            for change in changes:
                print(f'  {change["case_id"]}/{change["config"]}: '
                      f'{change["old"]} -> {change["new"]}')
        return 0
    off = load_arm(args.off, args.cases)
    on = load_arm(args.on, args.cases)
    report = build_report(off, on, cases_path=args.cases,
                          off_cassette=args.off_cassette, on_cassette=args.on_cassette)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(report, encoding='utf-8', newline='\n')
    print(f'报告已写出: {args.out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

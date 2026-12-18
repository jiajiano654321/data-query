# tests/test_thinking_ab.py
# ---------------------------------------------------------------------------
# 开/关 thinking 单变量对照装置的 tests。不绑定某一份 Markdown 逐字节,只钉住
# 行为与不变量:
#   - 报告在读时用**当前** gold 重判,绝不回写盘上 trace(历史基线保持可复现);
#   - 配对检验把 S2-28 排除(它的 feedback_json 换过,不是同一道题);
#   - 磁带事实按 `call` 字段读(disable_thinking / max_tokens);
#   - 报告无时间戳,同输入两次生成逐字节相同;结论行照实写。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

import pytest

from repair_lab import thinking_ab as ta

ROOT = Path(__file__).parent.parent
CASES = ROOT / 'cases/s2gs_official.json'
OFF_RUN = ROOT / 'traces/official-2026-12-10-vd-select-r1'
ON_RUN = ROOT / 'traces/official-2026-12-11-think-select-r1'
OFF_CAS = ROOT / 'cassettes/official-2026-12-10-vd-select-r1.jsonl'
ON_CAS = ROOT / 'cassettes/official-2026-12-11-think-select-r1.jsonl'
DELIVERABLE = ROOT / 'docs/迭代3第二步开thinking对照报告.md'

_ZERO_METRICS = {field: 0.0 for field, _label, _max in ta.METRICS}


def _arm(run_id, observations):
    return {'run_id': run_id, 'run_dir': run_id, 'manifest': {
        'run_id': run_id, 'cases_sha256': 'x' * 64, 'configs': ['A', 'B', 'C'],
        'case_ids': [], 'model': 'm', 'temperature': 0.0, 'options': {}},
        'observations': observations}


def _ob(case_id, config, *, score=0.0, ok=False):
    obs = dict(_ZERO_METRICS)
    obs.update({'case_id': case_id, 'config': config,
                'key_score': float(score), 'key_pass': 1.0 if score == 4 else 0.0,
                'final_ok': 1.0 if ok else 0.0, 't4': 1.0 if ok else 0.0,
                'targeted_ok': 0.0, 't3_rate': 0.0,
                'first_round_ok': True, 'rounds_used': 1})
    return obs


def _cassette(path, *, disable, max_tokens, case_ids, model='m'):
    lines = [json.dumps({
        'key': f'{cid}-generate',
        'call': {'case_id': cid, 'config': None, 'round': 1, 'role': 'generate',
                 'model': model, 'temperature': 0.0, 'top_p': 1.0,
                 'disable_thinking': disable, 'max_tokens': max_tokens,
                 'prompt_sha256': 'p-' + cid},
        'response': 'select 1'}) for cid in case_ids]
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
    return path


def _write_run(root, run_id, case, *, stored_score, stored_pass, final_sql):
    """最小可读 run:manifest + A/B/C/<id>.json,`grade` 故意写成过时值。"""
    run_dir = Path(root) / run_id
    run_dir.mkdir(parents=True)
    (run_dir / 'manifest.json').write_text(json.dumps({
        'run_id': run_id, 'configs': ['A', 'B', 'C'], 'case_ids': [case['id']],
        'cases_sha256': 'x'}, ensure_ascii=False), encoding='utf-8', newline='\n')
    for config in ('A', 'B', 'C'):
        (run_dir / config).mkdir()
        trace = {
            'case_id': case['id'], 'config': config, 'final_ok': True,
            'rounds_used': 1,
            'rounds': [{'round': 1, 'sql': final_sql, 'compile': {'ok': True}}],
            'grade': {'schema': 3, 't1': {'pass': False}, 't2': {'pass': False},
                      't4': {'pass': True}, 'targeted_ok': False,
                      'key_elements': {
                          'score': stored_score, 'pass': stored_pass,
                          'elements': {name: {'pass': False} for name in
                                       ('tables', 'aggregates', 'group_by', 'filters')}}},
        }
        (run_dir / config / f'{case["id"]}.json').write_text(
            json.dumps(trace, ensure_ascii=False), encoding='utf-8', newline='\n')
    return run_dir


# --- 报告路径不回写:读时重判,盘上旧 grade 一字不动 -----------------------

def test_load_arm_regrades_in_memory_and_leaves_disk_untouched(tmp_path):
    """盘上 grade 过时时:load_arm 用当前 gold 现场重算,但不改盘上那份。"""
    case = {'id': 'S2-99', 'broken_sql': 'select a from t where x = 1',
            'fixed_sql': 'select a from t where x = 1'}
    cases_path = tmp_path / 'cases.json'
    cases_path.write_text(json.dumps([case], ensure_ascii=False), encoding='utf-8')
    # 盘上 grade 故意写成「全不等价」的过时值;final 就是 fixed,重判必得满分。
    run_dir = _write_run(tmp_path, 'r', case, stored_score=0, stored_pass=False,
                         final_sql=case['fixed_sql'])
    before = (run_dir / 'A' / 'S2-99.json').read_bytes()

    arm = ta.load_arm(run_dir, cases_path)

    assert arm['observations'][0]['key_score'] == 4.0
    assert arm['observations'][0]['key_pass'] == 1.0
    after = (run_dir / 'A' / 'S2-99.json').read_bytes()
    assert after == before                                     # 文件逐字节未变
    assert json.loads(after)['grade']['key_elements']['score'] == 0  # 旧值仍在


def test_regrade_run_reports_only_changed_observations(tmp_path):
    """显式回写才动盘:把 grade 重判回写,返回变化明细(此处恰为 3 条)。"""
    case = {'id': 'S2-99', 'broken_sql': 'select a from t where x = 1',
            'fixed_sql': 'select a from t where x = 1'}
    cases_path = tmp_path / 'cases.json'
    cases_path.write_text(json.dumps([case], ensure_ascii=False), encoding='utf-8')
    run_dir = _write_run(tmp_path, 'r', case, stored_score=0, stored_pass=False,
                         final_sql=case['fixed_sql'])
    changes = ta.regrade_run(run_dir, cases_path, write=True)
    assert len(changes) == 3                                   # A/B/C 各一条
    assert all(change['new']['key_pass'] is True for change in changes)
    assert json.loads((run_dir / 'A' / 'S2-99.json').read_bytes()) \
        ['grade']['key_elements']['score'] == 4


# --- S2-28 在配对检验里被排除、单列 ----------------------------------------

def test_without_special_drops_s2_28_and_special_only_keeps_it():
    values = {'S2-01': 1.0, 'S2-02': 0.0, ta.SPECIAL_CASE: 0.5}
    assert ta.without_special(values) == {'S2-01': 1.0, 'S2-02': 0.0}
    assert ta.special_only(values) == 0.5
    assert ta.special_only({'S2-01': 1.0}) is None


def test_paired_requires_the_same_question_set():
    with pytest.raises(ValueError):
        ta.paired({'S2-01': 1.0}, {'S2-02': 1.0})


# --- 磁带机器证据 ----------------------------------------------------------

def test_cassette_facts_reads_the_switch_from_call_fields(tmp_path):
    path = _cassette(tmp_path / 'c.jsonl', disable=False, max_tokens=8192,
                     case_ids=['S2-01', 'S2-02'])
    facts = ta.cassette_facts(path)
    assert facts['disable_thinking'] == [False]
    assert facts['max_tokens'] == [8192]
    assert facts['roles']['generate'] == 2
    assert set(facts['generate_prompts']) == {'S2-01', 'S2-02'}


# --- 报告:可复现 + 结论亮明 -----------------------------------------------

def _synthetic_report(tmp_path):
    cases = [{'id': f'S2-{i:02d}'} for i in range(1, 5)] + [{'id': ta.SPECIAL_CASE}]
    cases_path = tmp_path / 'cases.json'
    cases_path.write_text(json.dumps(cases, ensure_ascii=False), encoding='utf-8')
    ids = [case['id'] for case in cases]
    off_obs, on_obs = [], []
    for case_id in ids:
        for config in ('A', 'B', 'C'):
            off_obs.append(_ob(case_id, config, score=4.0, ok=True))
            on_obs.append(_ob(case_id, config, score=0.0, ok=False))
    off_cas = _cassette(tmp_path / 'off.jsonl', disable=True, max_tokens=2048,
                        case_ids=ids)
    on_cas = _cassette(tmp_path / 'on.jsonl', disable=False, max_tokens=8192,
                       case_ids=ids)
    text = ta.build_report(_arm('off', off_obs), _arm('on', on_obs),
                           cases_path=cases_path, off_cassette=off_cas,
                           on_cassette=on_cas)
    return text


def test_report_is_byte_reproducible_and_states_a_plain_verdict(tmp_path):
    first = _synthetic_report(tmp_path)
    second = _synthetic_report(tmp_path)
    assert first == second                                     # 无时间戳
    assert first.endswith('\n')
    assert '不值得' in first                                    # 结论照实写
    assert '## 0.' in first                                     # 一页结论在
    # 开关字段如实出现在机器证据里
    assert '[True]' in first and '[False]' in first
    assert '[2048]' in first and '[8192]' in first
    # 配对检验排除 S2-28,但 S2-28 单列出现
    assert f'{ta.SPECIAL_CASE}` 单列' in first


# --- 交付物守卫:盘上那份报告必须能由两臂产物逐字节重算 --------------------

@pytest.mark.skipif(
    not (OFF_RUN.is_dir() and ON_RUN.is_dir() and OFF_CAS.is_file()
         and ON_CAS.is_file() and DELIVERABLE.is_file()),
    reason='两臂产物或交付物不在盘上')
def test_deliverable_report_matches_regeneration(monkeypatch):
    # 报告头会把 --cases 的路径原样写进去,所以按生成时的相对路径 + 仓库根重算。
    monkeypatch.chdir(ROOT)
    off = ta.load_arm('traces/official-2026-12-10-vd-select-r1',
                      'cases/s2gs_official.json')
    on = ta.load_arm('traces/official-2026-12-11-think-select-r1',
                     'cases/s2gs_official.json')
    text = ta.build_report(
        off, on, cases_path='cases/s2gs_official.json',
        off_cassette='cassettes/official-2026-12-10-vd-select-r1.jsonl',
        on_cassette='cassettes/official-2026-12-11-think-select-r1.jsonl')
    assert text == DELIVERABLE.read_text(encoding='utf-8')
    assert '不值得' in text

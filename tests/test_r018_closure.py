# tests/test_r018_closure.py
# ---------------------------------------------------------------------------
# R-018 收口的守护：把「标准答案与业务规则冲突」这件事**结构性**地钉死。
#
# 背景：语义层 knowledge/rules 的 R-018 写明 `dwd_trace_di` 已停止更新、与
# `dwd_device_history_track_di` 加 `type='gps'` 等价、不应再作为默认选表；
# 而官方 31 例里 S2-20 / S2-21 / S2-28 的 `fixed_sql` 仍在用它，形成「标准答案
# 与业务规则互相矛盾」。本轮按显式决定把这 3 例对齐到 200 题清单的权威口径。
#
# 收口不能靠改历史：12-08 / 12-10 / 本轮共 21 个 `official-*` run 的 manifest 里
# 都记着录制当时的 `cases_sha256`（`a5169b19…`）。所以把那一版**冻结成归档快照**
# `cases/archive/s2gs_official.r018-unclosed.json`，历史回放与冻结指纹一律读它，
# 新的录制 / 报告读新的 `cases/s2gs_official.json`。本文件守的就是这条分界线。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

import pytest
from sql_compiler import Options, compile_sql, load_layer

from repair_lab import t3_diagnosis as diag
from repair_lab.t3 import DEPRECATED_TABLE
from sqlglot import exp, parse_one

from repair_lab.trace import sha256_tree

ROOT = Path(__file__).parent.parent
CASES = ROOT / 'cases/s2gs_official.json'
SNAPSHOT = ROOT / 'cases/archive/s2gs_official.r018-unclosed.json'
TRACES = ROOT / 'traces'
REWRITTEN = ('S2-20', 'S2-21', 'S2-28')
# 录制当时那一版标准答案的内容指纹：**收口前**录下的 20 个 official-* run 的 manifest 都记着它。
SNAPSHOT_SHA = 'a5169b198c5206fece98537fcb3d24dbb28c2dcdaa138ff953e16c32a70f92fa'
# **每一代**标准答案都要冻结成归档快照：某个 run 的 manifest 记着哪个指纹，
# 就必须能用那份快照把它逐字节重放出来。加一代基线 = 加一个快照文件 + 一行登记。
SNAPSHOTS = {
    'a5169b198c5206fece98537fcb3d24dbb28c2dcdaa138ff953e16c32a70f92fa':
        'cases/archive/s2gs_official.r018-unclosed.json',   # R-018 收口前（12-08 / 12-10 / vd 各批）
    'ab3705f644ee7bde96111c64b73770309ea900a7f1ed4e65b71c0873307b6b67':
        'cases/archive/s2gs_official.r018-closed.json',     # R-018 收口后、Q11 同步前（think 那一臂）
    '53dd6f59871006d0c859904d13cef8df3254664fd540cf6129f14e50f151ae2b':
        'cases/archive/es2_official.2026-12-14.json',       # ES2 198 题新尺子（工作树 CRLF，与现役 cases 逐字节相同）
    '74c356c1203684ff4c04d1bc7e8f59f42949423a6fbc28a162f5cd5a630c5599':
        'cases/archive/es2_official.20261214.json',         # ES2 第四代:清单 20261214 修正 6 题答案后
}
# 旧两代是纯 LF 文本；ES2 两代的指纹取的是工作树字节，靠「逐字节等于对应现役 cases」保证可重放。
R018_SNAPSHOTS = {digest for digest, relative in SNAPSHOTS.items()
                  if 's2gs_official.' in relative}
# 每一代 ES2 快照对应哪份现役 cases：新清单一代不覆盖旧 cases，历史 run 才能照样回放。
ES2_ACTIVE_CASES = {
    '53dd6f59871006d0c859904d13cef8df3254664fd540cf6129f14e50f151ae2b':
        'cases/es2_official.json',
    '74c356c1203684ff4c04d1bc7e8f59f42949423a6fbc28a162f5cd5a630c5599':
        'cases/es2_official.20261214.json',
}
# 收口前录下的 run 名单是**历史事实**，钉住它既记录了版本边界，
# 也让「之后录的 run 必须落在某代已归档基线上」这条断言有确定的补集。
PRE_CLOSURE_RUNS = (
    'official-2026-12-07-fixed',
    'official-2026-12-07-nothink',
    'official-2026-12-07-nothink-r2',
    'official-2026-12-08-gen-names',
    'official-2026-12-08-gen-rich',
    'official-2026-12-08-rich',
    'official-2026-12-08-unified',
    'official-2026-12-10-fair-names',
    'official-2026-12-10-fair-rich',
    'official-2026-12-10-fair-select',
    'official-2026-12-10-gen-select',
    'official-2026-12-10-vd-names-r1',
    'official-2026-12-10-vd-names-r2',
    'official-2026-12-10-vd-names-r3',
    'official-2026-12-10-vd-rich-r1',
    'official-2026-12-10-vd-rich-r2',
    'official-2026-12-10-vd-rich-r3',
    'official-2026-12-10-vd-select-r1',
    'official-2026-12-10-vd-select-r2',
    'official-2026-12-10-vd-select-r3',
)


@pytest.fixture(scope='module')
def layer():
    loaded = load_layer(ROOT / 'semantic_schema', dialect='hive')
    assert not loaded.errors, loaded.errors
    return loaded.layer


def test_archive_snapshot_freezes_the_recording_time_standard_answers():
    """归档快照必须存在、是 LF 文本、指纹等于录制当时那一版，且确实含那 3 题。"""
    assert SNAPSHOT.is_file(), '缺少归档快照，历史回放会失去参照'
    raw = SNAPSHOT.read_bytes()
    assert b'\r' not in raw and raw.endswith(b'\n')
    assert sha256_tree(SNAPSHOT) == SNAPSHOT_SHA
    snapshot = json.loads(raw)
    assert len(snapshot) == 31
    deprecated = {case['id'] for case in snapshot
                  if DEPRECATED_TABLE in (case.get('fixed_sql') or '')}
    assert deprecated == set(REWRITTEN)


def test_every_archived_baseline_snapshot_matches_its_fingerprint():
    """每一代标准答案的归档快照都要在盘上、且指纹与登记的一致。"""
    for digest, relative in SNAPSHOTS.items():
        path = ROOT / relative
        assert path.is_file(), f'缺少归档快照: {relative}'
        raw = path.read_bytes()
        assert raw.endswith(b'\n')
        if digest in R018_SNAPSHOTS:
            assert b'\r' not in raw
        else:
            assert raw == (ROOT / ES2_ACTIVE_CASES[digest]).read_bytes()
        assert sha256_tree(path) == digest, relative


def test_every_run_records_a_known_and_archived_baseline():
    """每个 run 的 manifest 都要能读出「它属于哪一代基线」，且那代基线有快照在手。

    收口前录的 20 个 run → 快照 `a5169b19…`；之后录的 → 落在「当前 cases 指纹」
    或某代已归档基线上。出现**既不是当前、也没归档**的指纹，说明有一批产物
    说不清是拿哪版标准答案判的，必须当场红灯。
    """
    manifests = sorted(TRACES.glob('official-*/manifest.json'))
    ids = {path.parent.name for path in manifests}
    assert ids >= set(PRE_CLOSURE_RUNS), sorted(set(PRE_CLOSURE_RUNS) - ids)
    known = set(SNAPSHOTS) | {sha256_tree(CASES)}
    for path in manifests:
        run_id = path.parent.name
        recorded = json.loads(path.read_bytes())['cases_sha256']
        assert recorded in known, f'{run_id} 落在一代没归档的基线上: {recorded}'
        if run_id in PRE_CLOSURE_RUNS:
            assert recorded == SNAPSHOT_SHA, run_id
    # 另有一条非 official- 前缀的历史 run 也属于收口前基线，一并钉住。
    dryrun = TRACES / 'dryrun-scripted-2026-12-07' / 'manifest.json'
    if dryrun.is_file():
        assert json.loads(dryrun.read_bytes())['cases_sha256'] == SNAPSHOT_SHA


def test_rewritten_cases_no_longer_use_the_deprecated_table():
    """新版标准答案里，停更表不再**被当作数据表**使用。

    只查「表用法」而不是「整份 JSON 里有没有这个字符串」：语义层的 11 条关系边里
    有一条名字叫 `dwd_trace_di_dim_did_info_kudu`，它会原样出现在编译器的 hints 里
    （S2-17 的反馈就带它），那是**关系名**，不是把 `dwd_trace_di` 当选表用。
    """
    cases = json.loads(CASES.read_bytes())
    assert not [case for case in cases
                if DEPRECATED_TABLE in (case.get('fixed_sql') or '')]
    for case in cases:
        if case['id'] not in REWRITTEN:
            continue
        assert DEPRECATED_TABLE not in case['fixed_sql']
        assert DEPRECATED_TABLE not in (case.get('broken_sql') or '')
        assert DEPRECATED_TABLE not in case['models']
    # 逐题按 SQL 解析一遍表名,确认没有哪一题的**表集合**里还有它。
    for case in cases:
        tables = {table.name.lower()
                  for table in parse_one(case['fixed_sql'], read='hive').find_all(exp.Table)}
        assert DEPRECATED_TABLE not in tables, case['id']


def test_rewritten_cases_compile_and_match_expected_physical_sql(layer):
    """新标准答案实测可编译，且 `expected_physical_sql` 与编译器输出逐字一致。"""
    cases = {case['id']: case for case in json.loads(CASES.read_bytes())}
    for case_id in REWRITTEN:
        result = compile_sql(cases[case_id]['fixed_sql'], layer,
                             Options(dialect='hive', emit='catalog'))
        assert result['ok'] is True, (case_id, result)
        assert result['physical_sql'] == cases[case_id]['expected_physical_sql']


def test_r018_overlay_is_empty_on_the_new_standard_answers():
    """收口之后：新标准答案上 R-018 叠加为 0 —— 冲突从「标记着」变成「不存在」。"""
    cases = json.loads(CASES.read_bytes())
    assert diag.r018_cases(cases) == ()
    assert not [case for case in cases
                if DEPRECATED_TABLE in (case.get('fixed_sql') or '')]


def test_r018_overlay_still_flags_the_three_on_the_archive_snapshot():
    """用快照重算时仍是那 3 题 —— 历史报告的 §8 口径与数字因此原样可复现。"""
    cases = json.loads(SNAPSHOT.read_bytes())
    assert diag.r018_cases(cases) == REWRITTEN


def test_r018_cases_helper_is_derived_not_hand_maintained():
    """R-018 集合由「golden SQL 是否用停更表」现场推出，不是手写常量。"""
    synthetic = [{'id': 'X-1', 'fixed_sql': f'SELECT 1 FROM {DEPRECATED_TABLE}'},
                 {'id': 'X-2', 'fixed_sql': 'SELECT 1 FROM dwd_device_history_track_di'}]
    assert diag.r018_cases(synthetic) == ('X-1',)
    assert diag.r018_cases([]) == ()

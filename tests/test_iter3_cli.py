# tests/test_iter3_cli.py
# ---------------------------------------------------------------------------
# 迭代 3 第一步端到端:--context rich 让富信息进 prompt / manifest,
# 默认 names 保持迭代 2 原样;全程注入 scripted_live,不联网。
# ---------------------------------------------------------------------------
import json
import shutil
from pathlib import Path

import pytest

from repair_lab.cli import main
from repair_lab.llm import LLMConfig, read_entries

ROOT = Path(__file__).parent.parent
MIN = ROOT / 'tests' / 'fixtures' / 'semantic_min'
BROKEN = 'SELECT amount FROM orders'
FIXED = 'SELECT amt FROM orders'


def _lab(tmp_path):
    cases = tmp_path / 'cases.json'
    cases.write_text(json.dumps([{
        'id': 'q_amount', 'question': '查询 orders 的金额', 'models': ['orders', 'other'],
        'broken_sql': BROKEN, 'fixed_sql': FIXED,
    }], ensure_ascii=False), encoding='utf-8')
    prompts = tmp_path / 'prompts'
    shutil.copytree(ROOT / 'prompts', prompts)
    # 夹具没有富字段 / 知识层,补一份最小业务规则,验证 rich 真的进了 prompt。
    root = tmp_path / 'semantic'
    shutil.copytree(MIN, root)
    rules = root / 'knowledge' / 'rules'
    rules.mkdir(parents=True)
    (rules / 'business_rules.md').write_text(
        '## R-001 测试规则\n必须带分区过滤\n', encoding='utf-8')
    return {'cases': cases, 'prompts': prompts,
            'cassettes': tmp_path / 'cassettes', 'root': root}


def _args(lab, mode, out, extra=()):
    return ['--mode', mode, '--run-id', 'run-1', '--config', 'A',
            '--cases', str(lab['cases']), '--prompts', str(lab['prompts']),
            '--cassettes', str(lab['cassettes']), '--out', str(out),
            '--semantic-root', str(lab['root']), '--emit', 'bare', '--rounds', '3',
            *extra]


def _live(prompt):
    return FIXED if '上一轮 SQL' in prompt else BROKEN


def _record(lab, out, extra=()):
    return main(_args(lab, 'record', out, extra), live=_live,
                llm_config=LLMConfig(model='demo-model', temperature=0.0))


def _replay(lab, out, extra=()):
    return main(_args(lab, 'replay', out, extra))


def _json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def test_rich_context_changes_prompt_and_manifest(tmp_path):
    lab = _lab(tmp_path)
    out = tmp_path / 'out'
    assert _record(lab, out, ('--start', 'broken', '--grade', '--context', 'rich')) == 0
    entries = read_entries(lab['cassettes'] / 'run-1.jsonl')
    assert entries
    assert all('R-001 测试规则' in e['call']['prompt'] for e in entries)
    assert all('业务信息(说明 / 样本值 / 枚举值 / 主键标记 / 业务规则)' in e['call']['prompt']
               for e in entries)
    assert _json(out / 'run-1' / 'manifest.json')['options']['context'] == 'rich'
    trace = _json(out / 'run-1' / 'A' / 'q_amount.json')
    assert trace['grade']['key_elements']['score'] == 4
    assert _json(out / 'run-1' / 'summary.json')['A']['key_elements'] == {'pass': 1, 'score': 4}


def test_names_context_keeps_old_prompt_and_manifest(tmp_path):
    lab = _lab(tmp_path)
    out = tmp_path / 'out'
    assert _record(lab, out, ('--start', 'broken', '--grade')) == 0
    entries = read_entries(lab['cassettes'] / 'run-1.jsonl')
    assert all('R-001 测试规则' not in e['call']['prompt'] for e in entries)
    assert _json(out / 'run-1' / 'manifest.json')['options'] == {
        'dialect': 'hive', 'emit': 'bare', 'max_rounds': 3,
        'start': 'broken', 'grade': True}


def test_rich_record_replay_is_byte_identical(tmp_path):
    lab = _lab(tmp_path)
    recorded, replayed = tmp_path / 'out', tmp_path / 'replayed'
    extra = ('--start', 'broken', '--grade', '--context', 'rich')
    assert _record(lab, recorded, extra) == 0
    assert _replay(lab, replayed, extra) == 0
    # manifest 的 mode 必然一个是 record、一个是 replay,其余字段逐字节相同;
    # 逐 case trace 与 summary 则完全逐字节相同。
    left = _json(recorded / 'run-1' / 'manifest.json')
    right = _json(replayed / 'run-1' / 'manifest.json')
    assert left.pop('mode') == 'record'
    assert right.pop('mode') == 'replay'
    assert left == right
    for name in ('summary.json', 'A/q_amount.json'):
        assert (recorded / 'run-1' / name).read_bytes() == (replayed / 'run-1' / name).read_bytes()


def test_rich_without_metadata_is_rejected_by_run_case():
    from repair_lab.loop import run_case
    with pytest.raises(ValueError, match='metadata'):
        run_case({'id': 'q', 'question': 'Q', 'models': ['orders']}, 'A',
                 {}, None, None, None, context='rich')


def test_invalid_context_is_rejected(tmp_path):
    lab = _lab(tmp_path)
    with pytest.raises(SystemExit) as exc:
        main(_args(lab, 'record', tmp_path / 'out', ('--context', 'nope')))
    assert exc.value.code == 2

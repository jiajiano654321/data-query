# tests/test_s2gs_official.py
# ---------------------------------------------------------------------------
# 正式评测集 cases/s2gs_official.json 与 s2gs.md / 编译器实测产物的一致性校验。
# 不做 T1–T4 判分、不调用 LLM:这些锚点在 A/B/C 装置里只是元数据,
# 测试只负责保证「JSON 没被手工改坏、没和源文档/编译器版本脱节」。
# ---------------------------------------------------------------------------
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest
from sqlglot import exp, parse_one

from repair_lab.cases import load_cases, render_context
from sql_compiler import Options, compile_sql, load_layer

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / 's2gs.md'
CASES_PATH = ROOT / 'cases/s2gs_official.json'
BS = chr(92)
ANCHOR_KEYS = ('repair_zone', 'hint_targets', 'invariants', 'grade', 'trap', 'role')
CASE_KEYS = ('id', 'question', 'models', 'q', 'group', 'difficulty', 'layer', 'role',
             'remark', 'broken_sql', 'feedback_json', 'fixed_sql', 'round_count',
             'repair_zone', 'hint_targets', 'invariants', 'distractor', 'grade', 'trap',
             'expected_physical_sql')


# --- 从 s2gs.md 独立重解析,故意不复用生成脚本的任何代码 -------------------

def _section(start: str, end: str) -> str:
    text = DOC.read_text(encoding='utf-8')
    return text.split(start, 1)[1].split(end, 1)[0]


def _index() -> dict:
    out = {}
    for line in _section('## 3. 案例索引', '## 4. 案例').splitlines():
        m = re.match(r'^\| `(S2-\d{2})` \| ([A-I]) \| ([^|]+) \| ([易中难]) \| `(real|min)` \| ([^|]+) \|', line)
        if m:
            cid, group, q, diff, layer_name, feedback = (x.strip() for x in m.groups())
            out[cid] = {'q': q, 'group': group, 'difficulty': diff, 'layer': layer_name,
                        'feedback': [f.strip() for f in feedback.replace('`', '').split(',')]}
    assert len(out) == 40
    return out


def _chunks() -> dict:
    body = _section('## 4. 案例（40 条）', '## 5. 验证协议')
    heads = list(re.finditer(r'(?m)^### (S2-\d{2}) · ([^\n]+)$', body))
    assert len(heads) == 40
    return {h.group(1): body[h.end(): heads[i + 1].start() if i + 1 < len(heads) else len(body)]
            for i, h in enumerate(heads)}


def _coverage() -> set:
    sec = _section('### 2.1 phase × error 覆盖', '### 2.2 为什么设负向对照')
    pairs = set(re.findall(r'^\| `([^`]+)` \| `([^`]+)` \|', sec, re.M))
    # 从「数条数」改成「钉集合」：R-018 收口后 Q15/Q16 不再 JOIN `dwd_trace_di`，
    # `dwd_aoi_info` 只剩一条直连关系，`expansion/relationship_ambiguous` 在官方
    # 40 例内已不可达（样本转入附录 B.3、不计分），矩阵里那一行随之去掉：10 → 9。
    # 钉住具体集合比只数条数更严，免得再被悄悄删掉一行而不报警。
    assert pairs == {('expansion', 'relationship_not_found'),
                     ('layer', 'semantic_layer_error'),
                     ('parse', 'parse_error'),
                     ('parse', 'unsupported_syntax'),
                     ('post_validation', 'physical_column_not_found'),
                     ('validation', 'ambiguous_column'),
                     ('validation', 'column_not_found'),
                     ('validation', 'table_not_found'),
                     ('validation', 'unsupported_syntax')}
    return pairs


def _blocks(chunk: str, lang: str) -> list[str]:
    return re.findall(r'```' + lang + r'\n(.*?)\n```', chunk, re.S)


def _cells(line: str) -> list[str]:
    """按未被反斜杠转义的竖线切列,转义竖线按原文保留。"""
    parts, buf = [], []
    for i, ch in enumerate(line):
        if ch == '|' and (i == 0 or line[i - 1] != BS):
            parts.append(''.join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    parts.append(''.join(buf).strip())
    return parts


def _anchors(chunk: str) -> dict:
    out = {}
    for line in chunk.split('**定向判分锚点**', 1)[1].splitlines():
        if not line.startswith('|'):
            continue
        cells = _cells(line)
        if len(cells) < 4 or not cells[1].startswith('`'):
            continue
        for name in (*ANCHOR_KEYS, 'distractor'):
            if cells[1].startswith('`' + name + '`'):
                out[name] = cells[2]
                break
    return out


def _rounds(chunk: str) -> list[dict]:
    heads = list(re.finditer(r'(?m)^#### S2-\d{2} · 第 (\d+) 轮[ \t]*$', chunk))
    end = chunk.index('**期望修复 SQL')
    out = []
    for i, h in enumerate(heads):
        seg = chunk[h.end(): heads[i + 1].start() if i + 1 < len(heads) else end]
        note = re.search(r'(?m)^期望本轮输出：(.+)$', seg).group(1).strip()
        out.append({'round': int(h.group(1)), 'broken_sql': _blocks(seg, 'sql')[0],
                    'feedback_json': json.loads(_blocks(seg, 'json')[0]), 'note': note})
    return out


@pytest.fixture(scope='module')
def official():
    return json.loads(CASES_PATH.read_text(encoding='utf-8'))


@pytest.fixture(scope='module')
def index():
    return _index()


@pytest.fixture(scope='module')
def chunks():
    return _chunks()


@pytest.fixture(scope='module')
def coverage():
    return _coverage()


@pytest.fixture(scope='module')
def layer():
    loaded = load_layer(ROOT / 'semantic_schema', dialect='hive')
    assert not loaded.errors
    return loaded.layer


# --- 测试 ------------------------------------------------------------------

def test_case_set_shape(official):
    assert isinstance(official, list) and len(official) == 31
    assert [c['id'] for c in official] == [f'S2-{n:02d}' for n in range(1, 32)]
    assert dict(Counter(c['group'] for c in official)) == {'A': 4, 'B': 12, 'C': 5, 'D': 4, 'E': 3, 'F': 3}
    assert dict(Counter(c['difficulty'] for c in official)) == {'易': 8, '中': 13, '难': 10}
    assert {c['layer'] for c in official} == {'real'}
    assert all(c['role'] == '阳性（计入定向修复率）' for c in official)
    assert all(isinstance(c['expected_physical_sql'], str) and c['expected_physical_sql'] for c in official)
    assert not ({c['id'] for c in official} & {f'S2-{n:02d}' for n in range(32, 41)})
    assert all(tuple(c) == CASE_KEYS for c in official)


def test_load_cases_contract(official, layer):
    loaded = load_cases(CASES_PATH)
    assert len(loaded) == len(official)
    assert [c['id'] for c in loaded] == [c['id'] for c in official]
    for raw, case in zip(official, loaded):
        # load_cases() 只校验最小必需字段,其余锚点必须原样保留。
        for key in CASE_KEYS:
            assert case[key] == raw[key], (case['id'], key)
        assert render_context(layer, case['models']).startswith('可用语义对象')


def test_index_fields_match_doc(official, index, chunks):
    for case in official:
        chunk = chunks[case['id']]
        question = re.search(r'(?m)^\*\*源问题\*\*：(.+)$', chunk).group(1).strip()
        remark_match = re.search(r'(?m)^> 备注：(.+)$', chunk)
        assert case['question'] == question, case['id']
        assert case['remark'] == (remark_match.group(1).strip() if remark_match else None), case['id']
        info = index[case['id']]
        assert (case['q'], case['group'], case['difficulty'], case['layer']) == (
            info['q'], info['group'], info['difficulty'], info['layer']), case['id']


def test_sql_and_feedback_match_doc(official, index, chunks, coverage):
    for case in official:
        sqls, jsons = _blocks(chunks[case['id']], 'sql'), _blocks(chunks[case['id']], 'json')
        assert case['broken_sql'] == sqls[0], case['id']
        assert case['fixed_sql'] == sqls[-1], case['id']
        parsed = [json.loads(b) for b in jsons]
        if case['round_count'] == 1:
            assert isinstance(case['feedback_json'], dict), case['id']
            actual = [case['feedback_json']]
        else:
            assert isinstance(case['feedback_json'], list), case['id']
            actual = [item['feedback_json'] for item in case['feedback_json']]
        assert actual == parsed, case['id']
        assert case['round_count'] == len(parsed), case['id']
        assert all(fb['ok'] is False for fb in actual), case['id']
        assert all(set(fb) == {'ok', 'phase', 'error', 'message', 'hints'} for fb in actual), case['id']
        assert [(fb['phase'], fb['error']) for fb in actual] == [
            tuple(x.split('/')) for x in index[case['id']]['feedback']], case['id']
        assert all((fb['phase'], fb['error']) in coverage for fb in actual), case['id']


def test_multi_round_chains(official, chunks):
    chains = {c['id']: c for c in official if c['round_count'] > 1}
    assert set(chains) == {'S2-26', 'S2-27', 'S2-28'}
    assert {cid: c['round_count'] for cid, c in chains.items()} == {'S2-26': 2, 'S2-27': 3, 'S2-28': 2}
    for cid, case in chains.items():
        doc_rounds = _rounds(chunks[cid])
        assert len(doc_rounds) == case['round_count'], cid
        assert case['broken_sql'] == doc_rounds[0]['broken_sql'], cid
        assert [item['round'] for item in case['feedback_json']] == list(range(1, case['round_count'] + 1)), cid
        for k, (actual, expected) in enumerate(zip(case['feedback_json'], doc_rounds)):
            assert actual['round'] == expected['round'], (cid, k)
            assert actual['broken_sql'] == expected['broken_sql'], (cid, k)
            assert actual['feedback_json'] == expected['feedback_json'], (cid, k)
            assert actual['note'] == expected['note'], (cid, k)
            next_sql = (case['feedback_json'][k + 1]['broken_sql']
                        if k + 1 < case['round_count'] else case['fixed_sql'])
            assert actual['expected_output_sql'] == next_sql, (cid, k)


def test_models_match_fixed_sql(official, layer):
    for case in official:
        expected = sorted({t.name for t in parse_one(case['fixed_sql'], read='hive').find_all(exp.Table)})
        assert case['models'] == expected, case['id']
        assert all(name in layer.models for name in case['models']), case['id']
        assert render_context(layer, case['models']), case['id']


def test_fixed_sql_compiles_to_expected_physical_sql(official, layer):
    opts = Options(dialect='hive', emit='catalog')
    for case in official:
        result = compile_sql(case['fixed_sql'], layer, opts)
        assert result['ok'] is True, (case['id'], result)
        assert result['physical_sql'] == case['expected_physical_sql'], case['id']


def test_anchors_match_doc(official, chunks):
    for case in official:
        doc_anchors = _anchors(chunks[case['id']])
        for key in ANCHOR_KEYS:
            assert case[key] == doc_anchors[key], (case['id'], key)
        assert case['distractor'] == doc_anchors.get('distractor'), case['id']
        assert (case['distractor'] is not None) == (case['group'] == 'F'), case['id']


def test_file_encoding_and_shape(official):
    raw = CASES_PATH.read_bytes()
    assert b'\r' not in raw
    assert raw.endswith(b'\n')
    assert '阳性'.encode('utf-8') in raw  # ensure_ascii=False,中文按原文写入

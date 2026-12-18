# tests/test_fair_context.py
# ---------------------------------------------------------------------------
# 公平对照模式(--fair-context):三档上下文与修复反馈共用同一批检索表。
# 全部离线:脚本化 live 代替 LLM,只读 retrieval/index.json,不联网、不重建缓存、
# 不碰仓库里的磁带 / trace;所有产物写到 tmp_path。
#
# 两类断言:
#   1) 公平模式在官方 31 题上逐题核对三档表名集合 == select_models() 结果,
#      且多数题 != case['models'];反馈与规则策略也按同一批表对齐;
#   2) 守护默认路径:开关关闭时整份 run 产物(prompt / trace / manifest /
#      summary)与改动前逐字节一致,历史磁带照常回放。
# ---------------------------------------------------------------------------
import hashlib
import json
from pathlib import Path

import pytest
from sql_compiler import compile_sql, load_layer

from repair_lab.cli import main
from repair_lab.feedback import build_feedback
from repair_lab.llm import LLMConfig
from repair_lab.metadata import load_metadata
from repair_lab.recall import gold_frequency_prior, parse_question_sql_list
from repair_lab.retrieval import select_models
from repair_lab.retrieval_index import load_index
from repair_lab.trace import sha256_tree

ROOT = Path(__file__).parent.parent
REAL = ROOT / 'semantic_schema'
CASES = ROOT / 'cases/s2gs_official.json'
# 冻结的历史断言读**归档快照**：改动前的基线（BASELINE_TREES）与历史 broken 起点磁带
# 都是在那版标准答案上录的。R-018 收口换了 cases 的内容，若这里改读新文件，
# 就会变成「改标准答案顺带改守护」，而不是「标准答案改了、历史仍逐字节可复现」。
# 快照内容 = 录制当时的 `cases_sha256`（见 tests/test_r018_closure.py）。
HISTORICAL_CASES = ROOT / 'cases/archive/s2gs_official.r018-unclosed.json'
QUESTIONS = ROOT / '200道问题SQL清单-修订.md'
INDEX = ROOT / 'retrieval/index.json'
CONTEXTS = ('names', 'rich', 'select')
CONFIG = LLMConfig(model='demo-model', temperature=0.0)
# 脚本化回答:让 compile_sql 有东西可编译,与磁带 hash 一起锁住 prompt 文本。
LIVE = lambda prompt: 'SELECT did FROM dwd_device_history_track_di'

# 语义层也按代归档。2026-12-11 15:11/15:16 那次改动让活层指纹从 `5aef8f24…` 变成
# `ea41b75c…`，而**旧层没有留档、已不可复现**（只有那两个被改过的文件本身）。
# 教训是：改语义层之前必须先归档，否则拿它渲染过的那一代产物再也回放不出来。
# 从这一代起，下面两条渲染基线一律按**归档层**重算 —— 它们守的是
# 「开关默认关时默认路径逐字节稳定」，这件事与活层后续怎么改无关。
HISTORICAL_LAYER = ROOT / 'docs/archive/semantic_schema-2026-12-11'
LAYER_GENERATIONS = {
    'ea41b75c4c239feee1157e5a9f0a13c875b33641d9f7b54ab86ba97bf5e4df7f':
        'docs/archive/semantic_schema-2026-12-11',
}

# 改动前用同一条命令（`_record(...) + _tree_digest()`）录下的默认路径产物指纹，
# 全部在**归档层**上（见上）：带收口前标准答案的那一代用 HISTORICAL_CASES 喂。
# 任何 prompt / trace / manifest / summary 的字节变化都会让它变。
BASELINE_TREES = {
    'names': '38ffe4407e5bf0b67e693c3ce171049df09047d17e6df13c52ebb33f36f7db8a',
    'rich': '62cecf79f81c5977e79c1ee60694faac43df23f3e9d4d016a1cb38bd64eeaebf',
    'select': 'b0f2e1a810377a8b66ed9737ebdce939ec223625405fae28e8c982a6dffa86a7',
}

# R-018 收口**之后**、用新的标准答案、同样在归档层上录下的同一批指纹。
# 两代基线并存：历史那一代不会被收口或换层顶掉，新一代也有人守。
POST_R018_TREES = {
    'names': '05efe979d357a5958bc32fe1fc2316024ba8995123d9b4c1feeac23f86a65f62',
    'rich': 'd2e465b1f5dc19fc3aa2693f66ab3a81c83ca291d50fdbbfaefe8b01c375ac5a',
    'select': '439f8b6626873be40bb0442fc052787b92cd5e30b1966825bd660bd06e488bf1',
}


def test_semantic_layer_generations_are_archived():
    """每一代语义层都要有归档，且指纹与登记一致。

    这不是摆设：活层被改过一次而没留档（`5aef8f24…`），拿它渲染/编译过的那一代产物
    就再也回放不出来了。改语义层之前先 `cp -r semantic_schema docs/archive/semantic_schema-<date>`，
    再把指纹登到这里。
    """
    for digest, relative in LAYER_GENERATIONS.items():
        path = ROOT / relative
        assert path.is_dir(), f'缺少语义层归档: {relative}'
        assert sha256_tree(path) == digest, relative


@pytest.fixture(scope='module')
def layer():
    loaded = load_layer(REAL, dialect='hive')
    assert not loaded.errors, loaded.errors
    return loaded.layer


@pytest.fixture(scope='module')
def metadata():
    return load_metadata(REAL)


@pytest.fixture(scope='module')
def index(metadata, layer):
    return load_index(INDEX, metadata, layer, 800)


@pytest.fixture(scope='module')
def prior(layer):
    return gold_frequency_prior(parse_question_sql_list(QUESTIONS, layer))


@pytest.fixture(scope='module')
def cases():
    return json.loads(CASES.read_text(encoding='utf-8'))


@pytest.fixture(scope='module')
def retrieved(cases, index, metadata, layer, prior):
    """三档共用表集合的标准答案:与 cli / recall 同一份缓存与权重。"""
    return {case['id']: tuple(select_models(case['question'], index, layer,
                                            metadata, prior=prior).models)
            for case in cases}


def _argv(tmp_path, context, *, fair, run_id='run-1', cases_path=CASES,
          config='all', start='generate', rounds=1, retrieval_index=INDEX,
          semantic_root=REAL):
    return ['--mode', 'record', '--run-id', run_id, '--config', config,
            '--cases', str(cases_path), '--prompts', str(ROOT / 'prompts'),
            '--cassettes', str(tmp_path / 'cassettes' / run_id),
            '--out', str(tmp_path / 'traces'),
            '--semantic-root', str(semantic_root), '--dialect', 'hive', '--emit', 'catalog',
            '--start', start, '--rounds', str(rounds), '--context', context,
            '--retrieval-index', str(retrieval_index),
            '--prior-questions', str(QUESTIONS), '--column-desc-budget', '800',
            *(['--fair-context'] if fair else [])]


def _record(tmp_path, context, *, fair, **kwargs):
    code = main(_argv(tmp_path, context, fair=fair, **kwargs),
                live=LIVE, llm_config=CONFIG)
    assert code == 0
    return tmp_path / 'traces' / kwargs.get('run_id', 'run-1')


def _json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def _traces(run, config='A'):
    return {path.stem: _json(path) for path in sorted((run / config).glob('*.json'))}


def _tree_digest(run):
    h = hashlib.sha256()
    for path in sorted(run.rglob('*.json')):
        h.update(path.relative_to(run).as_posix().encode('utf-8'))
        h.update(b'\0')
        h.update(path.read_bytes())
        h.update(b'\n')
    return h.hexdigest()


def test_fair_context_shares_retrieved_tables_across_contexts(
        tmp_path, cases, retrieved):
    """官方 31 题:三档表名集合逐题相同且等于检索结果,多数题不同于标准答案表。"""
    gold = {case['id']: sorted(set(case['models'])) for case in cases}
    runs = {name: _record(tmp_path / name, name, fair=True) for name in CONTEXTS}
    per_context = {}
    for context, run in runs.items():
        manifest = _json(run / 'manifest.json')
        assert manifest['options']['fair_context'] is True
        assert manifest['options']['retrieval_index_sha256'] == sha256_tree(INDEX)
        # 三档共用表集合写进产物:每个配置、每道题都记同一批表名。
        by_case = {}
        for config in ('A', 'B', 'C'):
            for case_id, trace in _traces(run, config).items():
                assert trace['context_models'] == list(retrieved[case_id])
                assert trace['models'] == gold[case_id]   # 判分锚点不动
                by_case.setdefault(case_id, set()).add(tuple(trace['context_models']))
        assert len(by_case) == 31
        assert all(len(sets) == 1 for sets in by_case.values())
        per_context[context] = {case_id: next(iter(sets))
                                for case_id, sets in by_case.items()}

    # 三档逐题完全一致,且就是检索结果(含桥接表)。
    for case in cases:
        case_id = case['id']
        assert (per_context['names'][case_id]
                == per_context['rich'][case_id]
                == per_context['select'][case_id]
                == retrieved[case_id])
    # 开关不是摆设:绝大多数题的检索集合不等于 case['models']。
    different = sum(1 for case in cases
                    if set(retrieved[case['id']]) != set(case['models']))
    assert different > len(cases) / 2
    assert different == 31

    # 规则策略与信息详略:三档都不带规则全文,只有详略不同;
    # 同时三档 prompt 里逐字出现共用表集合的每一张表。
    prompts = {context: {case_id: trace['rounds'][0]['llm']['prompt']
                         for case_id, trace in _traces(run).items()}
               for context, run in runs.items()}
    for context in CONTEXTS:
        for case_id, prompt in prompts[context].items():
            assert '- 业务规则' not in prompt
            for name in retrieved[case_id]:
                assert f'- model {name}' in prompt
    assert all('业务信息(' not in p for p in prompts['names'].values())
    assert all('业务信息(' in p for p in prompts['rich'].values())
    assert all('检索式上下文' in p and '不含规则全文' in p
               for p in prompts['select'].values())


def test_default_path_outputs_are_byte_identical_to_pre_switch_baseline(tmp_path):
    """守护断言:不带开关时整份 run 产物与改动前逐字节一致(读收口前那版标准答案)。"""
    for context in CONTEXTS:
        # run_id 与改动前录基线时一致:它会原样写进 manifest 和每条 trace。
        run = _record(tmp_path / context, context, fair=False, run_id='baseline',
                      cases_path=HISTORICAL_CASES, semantic_root=HISTORICAL_LAYER)
        assert _tree_digest(run) == BASELINE_TREES[context]
        assert 'fair_context' not in _json(run / 'manifest.json')['options']
        assert all('context_models' not in trace for trace in _traces(run).values())


def test_default_path_is_byte_identical_on_the_new_standard_answers(tmp_path):
    """同一条断言换成收口后的标准答案:默认关时默认路径同样逐字节稳定。"""
    for context in CONTEXTS:
        run = _record(tmp_path / f'new-{context}', context, fair=False,
                      run_id='baseline', cases_path=CASES,
                      semantic_root=HISTORICAL_LAYER)
        assert _tree_digest(run) == POST_R018_TREES[context]
        assert 'fair_context' not in _json(run / 'manifest.json')['options']
        assert all('context_models' not in trace for trace in _traces(run).values())


def test_historical_run_replays_unchanged(tmp_path):
    """守护断言:默认路径下历史 broken 起点磁带仍能完整回放,产物文件集合与 manifest 一致。

    两条已知且**有据的**差异，都排除在外：
      · trace 内容不复比：这批 12-08 的 `grade` 是更老的判分器版本（`schema 2`、没有
        `key_elements`），拿今天的判分器回放必然多出 `key_elements`（同
        `tests/test_iter3_select_cli.py` 的 `_normalise` 口径）。
      · manifest 的 `semantic_root_sha256`：那是**输入指纹**，2026-12-11 语义层改过
        （旧层 `5aef8f24…` 无留档 → 新层 `ea41b75c…`，已归档到 `docs/archive/`），
        它本来就该跟着变。`--context names` 的提示词只依赖 `case['models']`，
        这批案例的表没被层改到，所以提示词一字未变、磁带照常命中。
    """
    argv = ['--mode', 'replay', '--run-id', 'official-2026-12-08-unified',
            '--config', 'all', '--cases', str(HISTORICAL_CASES),
            '--prompts', str(ROOT / 'prompts'),
            '--cassettes', str(ROOT / 'cassettes'), '--out', str(tmp_path / 'out'),
            '--semantic-root', str(REAL), '--dialect', 'hive',
            '--emit', 'catalog', '--start', 'broken', '--grade', '--rounds', '4']
    assert main(argv) == 0
    replayed = tmp_path / 'out' / 'official-2026-12-08-unified'
    committed = ROOT / 'traces' / 'official-2026-12-08-unified'
    assert {p.relative_to(replayed).as_posix() for p in replayed.rglob('*.json')} == \
           {p.relative_to(committed).as_posix() for p in committed.rglob('*.json')}
    left, right = _json(committed / 'manifest.json'), _json(replayed / 'manifest.json')
    assert left.pop('mode') == 'record' and right.pop('mode') == 'replay'
    left.pop('semantic_root_sha256')
    right.pop('semantic_root_sha256')
    assert left == right


def test_fair_context_feedback_uses_retrieved_tables(tmp_path, cases, layer, retrieved):
    """C 档「定向语义对象」不再反查标准答案表:三档反馈逐字相同。"""
    # S2-05 的编译错误会牵连不同表,默认 / 公平两种反馈在这里确实不同。
    case = next(c for c in cases if c['id'] == 'S2-05')
    cases_path = tmp_path / 'one.json'
    cases_path.write_text(json.dumps([case], ensure_ascii=False), encoding='utf-8')
    kwargs = dict(cases_path=cases_path, config='C', start='broken', rounds=2)
    fair = {context: _traces(_record(tmp_path / context, context, fair=True,
                                     run_id=f'fair-{context}', **kwargs),
                             config='C')['S2-05']
            for context in CONTEXTS}
    feedbacks = [trace['rounds'][1]['feedback'] for trace in fair.values()]
    assert len(set(feedbacks)) == 1
    assert feedbacks[0] == build_feedback('C', fair['names']['rounds'][0]['compile'],
                                          layer, retrieved[case['id']])
    # 默认路径的反馈仍是「按标准答案表反查」的旧口径,一个字节没变。
    default = _traces(_record(tmp_path / 'default', 'names', fair=False,
                              run_id='default', **kwargs), config='C')['S2-05']
    assert default['rounds'][1]['feedback'] == \
        build_feedback('C', default['rounds'][0]['compile'], layer, case['models'])
    assert default['rounds'][1]['feedback'] != feedbacks[0]


def test_fair_context_without_cache_fails_before_writing_artifacts(tmp_path):
    """公平模式要给三档供表,缺缓存时必须在建磁带 / trace 之前退出。"""
    missing = tmp_path / 'missing.json'
    code = main(_argv(tmp_path, 'names', fair=True, run_id='missing',
                      retrieval_index=missing), live=LIVE, llm_config=CONFIG)
    assert code == 1
    assert not (tmp_path / 'cassettes' / 'missing').exists()
    assert not (tmp_path / 'traces').exists()

# tests/test_value_domain_context.py
# ---------------------------------------------------------------------------
# 阶段 A(--value-domain-columns):select 上下文额外把「值域锚列」——分区列
# (dt/mt/day...)与地理行政层级列(地域:国家级/省级/市级...)——的富信息送达
# prompt。默认关时 select 渲染逐字节不变(旧磁带照常回放);打开后只多这几列,
# 选表集合 / 分数 / 候选 / 桥接一律不动。全离线:只读 retrieval/index.json
# 与语义层,不联网、不重建缓存、不碰仓库磁带 / trace;产物写到 tmp_path。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

import pytest
from sql_compiler import load_layer
from sql_compiler.models import Model, PhysicalTable, RelationshipEdge, SemanticLayer

from repair_lab.cli import main
from repair_lab.llm import LLMConfig
from repair_lab.metadata import ColumnMeta, MetadataIndex, ModelMeta, load_metadata
from repair_lab.recall import gold_frequency_prior, parse_question_sql_list
from repair_lab.retrieval import Selection, column_decisions, render_retrieved_context, select_models
from repair_lab.retrieval_index import RetrievalIndex, load_index

ROOT = Path(__file__).parent.parent
REAL = ROOT / 'semantic_schema'
CASES = ROOT / 'cases/s2gs_official.json'
QUESTIONS = ROOT / '200道问题SQL清单-修订.md'
INDEX = ROOT / 'retrieval/index.json'
CONFIG = LLMConfig(model='demo-model', temperature=0.0)
LIVE = lambda prompt: 'SELECT did FROM dwd_device_history_track_di'
# 测试自带一份地理行政层级标记表,独立于被测代码里的常量。
GEO_TAGS = ('地域:国家级', '地域:省级', '地域:市级', '地域:区县级',
            '地域:城市线级', '地域:街道级', '地域:乡镇级')
# 用户点名的送达核验列;分母是「正确表确实有这些列」的题数。
DELIVERY_COLUMNS = ('dt', 'country', 'province')


def _col(name, description=None, *, primary=False, partition=False, samples=()):
    """构造一列富信息;description 里的 '(分区)' / '(地域:...)' 是真实语料里的标记。"""
    return ColumnMeta(name, 'STRING', description, tuple(samples), None, (), primary, partition)


def _metadata():
    models = {
        'alpha': ModelMeta('alpha', '设备轨迹明细', '轨迹表', '位置', '明细', '天',
                           '设备轨迹', 'did', {
                               'did': _col('did', '设备唯一标识', primary=True),
                               'dt': _col('dt', '日期分区(分区)', partition=True,
                                          samples=('20260101',)),
                               'country': _col('country', '国家名称(地域:国家级)',
                                               samples=('中国',)),
                               'city': _col('city', '城市名称(地域:市级)',
                                            samples=('北京市', '上海市')),
                               'lat': _col('lat', '纬度(地域:坐标点(纬度))(双精度小数)',
                                           samples=('37.87',)),
                               'name': _col('name', '名称(地域:未明确)'),
                           }),
        'beta': ModelMeta('beta', 'AOI 信息', 'AOI 表', '位置', '维表', '静态',
                          '兴趣点', 'id', {
                              'id': _col('id', 'AOI 编号', primary=True),
                              'province': _col('province', '省份名称(地域:省级)',
                                               samples=('广东省',)),
                              'industry': _col('industry', '行业', samples=('政府',)),
                          }),
    }
    return MetadataIndex(models, ())


def _layer():
    metadata = _metadata()
    models = {}
    for name, meta in metadata.models.items():
        columns = tuple(sorted(meta.columns))
        models[name] = Model(name, PhysicalTable(None, None, name),
                             columns, frozenset(columns), {})
    edge = RelationshipEdge('alpha_beta', 'alpha', 'did', 'beta', 'id',
                            'alpha.did = beta.id')
    return SemanticLayer(models, {}, (edge,), None, None)


def _index():
    question = '查询城市覆盖设备数'
    return RetrievalIndex(
        models=('alpha', 'beta'),
        documents=('设备轨迹明细 城市', 'AOI 省份'),
        vectors=((1.0, 0.0), (0.0, 1.0)),
        question_vectors={question: (1.0, 0.0)},
        rerank_scores={question: {'alpha': 0.5, 'beta': 0.4}},
        embed_model='fake-embed', rerank_model='fake-rerank',
        corpus_sha256='0' * 64, candidate_k=2,
    )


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


def test_value_domain_switch_defaults_off_and_preserves_decisions():
    """默认关:四条保留理由一个不多一个不少,dt/country/city/lat/name 都是 False。"""
    question = '查询 did 在城市 city 的政府设备数'
    layer, metadata = _layer(), _metadata()
    off = column_decisions(question, layer, metadata, ('alpha', 'beta'))
    explicit_off = column_decisions(question, layer, metadata, ('alpha', 'beta'),
                                    value_domain_columns=False)
    assert off == explicit_off
    assert off['alpha'] == {'city': True, 'country': False, 'did': True,
                            'dt': False, 'lat': False, 'name': False}
    assert off['beta'] == {'id': True, 'industry': True, 'province': False}


def test_value_domain_switch_keeps_partition_and_geolevel_columns_only():
    """打开后:分区列 + 地理行政层级列变富信息;坐标点列与「地域:未明确」不变。"""
    question = '查询 did 在城市 city 的政府设备数'
    layer, metadata = _layer(), _metadata()
    on = column_decisions(question, layer, metadata, ('alpha', 'beta'),
                          value_domain_columns=True)
    assert on['alpha'] == {'city': True, 'country': True, 'did': True,
                           'dt': True, 'lat': False, 'name': False}
    assert on['beta'] == {'id': True, 'industry': True, 'province': True}
    # 只多出值域锚列,别的列一个都没被顺带打开。
    off = column_decisions(question, layer, metadata, ('alpha', 'beta'))
    added = {m: sorted(c for c in on[m] if on[m][c] and not off[m][c]) for m in on}
    assert added == {'alpha': ['country', 'dt'], 'beta': ['province']}


def test_value_domain_context_renders_partition_and_geo_samples():
    """渲染出的 select 上下文里,分区列/地域列带样例值,且不出现被排除的列段落。"""
    question = '查询 did 在城市 city 的政府设备数'
    layer, metadata = _layer(), _metadata()
    columns = column_decisions(question, layer, metadata, ('alpha', 'beta'),
                               value_domain_columns=True)
    selection = Selection(('alpha', 'beta'), {}, (), columns, ('alpha', 'beta'))
    text = render_retrieved_context(layer, metadata, selection)
    assert '列 dt; 类型: STRING; 说明: 日期分区(分区); 样本值: 20260101; 分区: 是' in text
    assert '样本值: 中国' in text and '样本值: 广东省' in text
    # 坐标点列与「地域:未明确」列仍只留在 columns: 清单里。
    assert '列 lat' not in text and '列 name' not in text


def test_select_models_switch_is_off_by_default_and_only_changes_columns():
    """select_models 默认关时与显式关逐字段一致;打开只改 columns。"""
    index, layer, metadata = _index(), _layer(), _metadata()
    question = '查询城市覆盖设备数'
    base = select_models(question, index, layer, metadata, top_n=2)
    explicit = select_models(question, index, layer, metadata, top_n=2,
                             value_domain_columns=False)
    assert base == explicit
    on = select_models(question, index, layer, metadata, top_n=2,
                       value_domain_columns=True)
    # 选表集合、分数、候选、桥接一个都没动,只有 columns 多出值域锚列。
    assert on.models == base.models and on.scores == base.scores
    assert on.candidates == base.candidates and on.bridges == base.bridges
    assert on.columns['alpha']['dt'] is True and base.columns['alpha']['dt'] is False


def test_official_config_adds_only_value_domain_columns(cases, index, metadata, layer, prior):
    """真实 31 题:开关新增的富信息列,一律是分区列或地理层级列,没有夹带其它列。"""
    added_counts = 0
    for case in cases:
        off = select_models(case['question'], index, layer, metadata, prior=prior)
        on = select_models(case['question'], index, layer, metadata, prior=prior,
                           value_domain_columns=True)
        assert on.models == off.models          # 选表集合一个字不动
        for name in off.columns:
            for column_name, was in off.columns[name].items():
                if not on.columns[name][column_name]:
                    continue
                if was:
                    continue
                column = metadata.models[name].columns.get(column_name)
                assert column is not None
                assert column.is_partition or any(tag in (column.description or '')
                                                  for tag in GEO_TAGS)
                added_counts += 1
    assert added_counts > 0                     # 开关确实生效,不是空转


def test_official_cases_deliver_gold_partition_and_geo_columns(cases, index, metadata, layer, prior):
    """阶段 A 的验收数:每道题正确表(已选中)的 dt/country/province 富信息都送达。"""
    delivered, population, misses = 0, 0, []
    for case in cases:
        selection = select_models(case['question'], index, layer, metadata,
                                  prior=prior, value_domain_columns=True)
        needed = [(gold, column)
                  for gold in (g for g in case['models'] if g in selection.models)
                  for column in DELIVERY_COLUMNS
                  if gold in metadata.models and column in metadata.models[gold].columns]
        if needed:
            population += 1
        bad = [(gold, column) for gold, column in needed
               if not selection.columns[gold].get(column)]
        if bad:
            misses.append((case['id'], bad))
        else:
            delivered += 1
    assert delivered == len(cases) == 31
    assert population == 26
    assert misses == []


def _argv(tmp_path, context, *, run_id, extra=()):
    return ['--mode', 'record', '--run-id', run_id, '--config', 'all',
            '--cases', str(CASES), '--prompts', str(ROOT / 'prompts'),
            '--cassettes', str(tmp_path / 'cassettes' / run_id),
            '--out', str(tmp_path / 'traces'),
            '--semantic-root', str(REAL), '--dialect', 'hive', '--emit', 'catalog',
            '--start', 'generate', '--rounds', '1', '--context', context,
            '--retrieval-index', str(INDEX), '--column-desc-budget', '800',
            '--prior-questions', str(QUESTIONS), '--fair-context', *extra]


def _record(tmp_path, context, *, run_id, extra=()):
    code = main(_argv(tmp_path, context, run_id=run_id, extra=extra),
                live=LIVE, llm_config=CONFIG)
    assert code == 0
    return tmp_path / 'traces' / run_id


def _prompts(run):
    return {path.stem: json.loads(path.read_text(encoding='utf-8'))['rounds'][0]['llm']['prompt']
            for path in sorted((run / 'A').glob('*.json'))}


def test_cli_switch_only_touches_select_prompt(tmp_path, metadata):
    """公平模式三档共用表:开关只让 select 档多出值域锚列,names/rich 逐字节不变。"""
    off = {c: _record(tmp_path / f'off-{c}', c, run_id=f'off-{c}')
           for c in ('names', 'rich', 'select')}
    on = {c: _record(tmp_path / f'on-{c}', c, run_id=f'on-{c}',
                     extra=('--value-domain-columns',))
          for c in ('names', 'rich', 'select')}
    # select 档确实变了,且每题都变。
    prompt_off, prompt_on = _prompts(off['select']), _prompts(on['select'])
    assert prompt_off != prompt_on
    assert all(prompt_off[cid] != prompt_on[cid] for cid in prompt_off)
    # names / rich 档一字未变(它们不读 selection.columns)。
    assert _prompts(off['names']) == _prompts(on['names'])
    assert _prompts(off['rich']) == _prompts(on['rich'])
    # 正确表 dwd_szlm_did_ip_di 的 dt 样例值进了 S2-01 的 select prompt。
    dt = metadata.models['dwd_szlm_did_ip_di'].columns['dt']
    assert dt.sample_values
    assert '列 dt' in prompt_on['S2-01'] and dt.sample_values[0] in prompt_on['S2-01']
    assert '分区: 是' in prompt_on['S2-01']
    # manifest 只在开关打开时记录这一项。
    options_on = json.loads((on['select'] / 'manifest.json').read_text(encoding='utf-8'))['options']
    options_off = json.loads((off['select'] / 'manifest.json').read_text(encoding='utf-8'))['options']
    assert options_on['value_domain_columns'] is True
    assert 'value_domain_columns' not in options_off

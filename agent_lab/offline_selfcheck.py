# agent_lab/offline_selfcheck.py
# ---------------------------------------------------------------------------
# 离线自检：不联网、不调 LLM、不跑 agent 循环、不写磁带/trace、不产出分数结论。
#
# 本节的口径声明（自检与产物里都留这一句）：
#   本节验的是选表准度那一路的源头（候选表池子 / 观察），与末轮 SQL 表集合 /
#   final_ok / 执行等价不同源，不与它们混写，不产出也不引用任何分数结论。
#
# 四段检查按顺序跑，任何一段不通过就立刻打印差异样例并停，不往下走：
#   1. 来源同源   prior 现役口径、Selection 与现役调用逐字段一致、C 档
#                 context_models 抽查一致；
#   2. 观察形状   排名/表名/分值清单可解析，表名集合 == Selection.models，
#                 排名连续、按分值降序、分值取自 Selection.scores 未改精度；
#   3. 其余都不变 调用参数逐项列出、6 动作集合、另外 5 个动作的路由、
#                 chat() 的端点/模型来源与采样参数、MAX_STEPS、异常口径、
#                 尺子侧文件哈希与 git status 快照比对；
#   4. 口径声明   写进产物并打印。
#
# 长文本只在屏幕上报预览/计数；完整清单（观察全文 + ranked_tables 全文）
# 留在 agent_lab/selfcheck_evidence.json 这份账本里。
# 用法：PYTHONDONTWRITEBYTECODE=1 python -m agent_lab.offline_selfcheck
# ---------------------------------------------------------------------------
from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
import subprocess
import sys
import urllib.error
from contextlib import contextmanager
from pathlib import Path

from repair_lab.llm import LLMConfig
from repair_lab.recall import gold_frequency_prior, parse_question_sql_list
from repair_lab.retrieval import (
    DEFAULT_PRIOR_WEIGHT, DEFAULT_RERANK_WEIGHT, DEFAULT_TOP_N, select_models,
)
from repair_lab.trace import sha256_tree

from . import chat as chat_module
from . import run as run_module
from . import tools
from .chat import Truncated, chat
from .run import MAX_STEPS, SYSTEM, error_text
from .tools import ACTIONS, PRIOR_QUESTIONS, ROOT, build_context, dispatch

# 口径声明与收尾声明：自检源码、屏幕输出、证据账本里都要有。
SCOPE = ('本节验的是选表准度那一路的源头（候选表池子/观察），与末轮 SQL 表集合 / '
         'final_ok / 执行等价不同源，不与它们混写，不产出也不引用任何分数结论。')
CLOSURE = ('本轮为被测对象内部单变量改造 + 基线对齐回归修复的离线自检，'
           '不是评测、不是因果定论、不与历史批次分数混写。')

# E2-11 + 4 题不同 gold（金表集合互不相同，且都与 E2-11 不同）。
CASE_IDS = ('E2-11', 'E2-48', 'E2-93', 'E2-100', 'E2-123')
CASES = ROOT / 'cases' / 'es2_official.20261214.json'
BASELINE = ROOT / 'traces' / 'official-2026-12-14-es2-20261214-list-top20-r03-nothink-select-r1'
SNAPSHOT = Path(__file__).resolve().parent / 'ruler_snapshot.json'
EVIDENCE = Path(__file__).resolve().parent / 'selfcheck_evidence.json'

# 尺子侧目录：一行不改也不写；快照是本次改造前取的，用来证明改造期间零改动。
RULER_DIRS = ['repair_lab', 'exec_lab', 'sql_compiler', 'prompts', 'cases',
              'semantic_schema', 'retrieval', 'cassettes', 'traces', 'docs', 'tests']
EXPECTED_ACTIONS = ('select_tables', 'inspect_table', 'write_sql', 'compile',
                    'execute_equiv', 'finish')
# 现役 C 档这次用的检索参数：前三项是 repair_lab.retrieval 的默认值，
# 所以 manifest.options 里不出现（见 docs/es2_两轮录制说明.md §2）。
EXPECTED_KWARGS = {'top_n': 20, 'rerank_weight': 0.3,
                   'prior_weight': 1.0, 'value_domain_columns': True}
# SYSTEM 里除 select_tables 那一句外的原有行，逐行核对「没被顺手改」。
SYSTEM_OTHER_LINES = (
    '你是一个自己决定下一步的 SQL Agent。每一步只看已有观察，自己选一个动作。',
    '可用动作（6 个），JSON 形状如下：',
    '2. {"type": "inspect_table", "table": "<表名>"} —— 返回这张表的富信息文本（列名、说明、样本值等）。',
    '3. {"type": "write_sql", "sql": "<SQL 文本>"} —— 记下当前 SQL，返回「已收下」；SQL 里表名写语义短名。',
    '4. {"type": "compile"} —— 编译当前 SQL，返回 ok / phase / error / hints。',
    '5. {"type": "execute_equiv"} —— 当前 SQL 转译后交给只读 DuckDB，返回执行状态 / 报错。',
    '6. {"type": "finish", "sql": "<最终 SQL>"} —— 结束循环，交出最终 SQL。',
    '每次只输出一行 JSON 动作对象，不要解释、不要 Markdown 代码块；SQL 里的换行用 \\n 转义，保持单行。',
)


def _sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as file:
        for chunk in iter(lambda: file.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def ruler_state() -> tuple[dict, list[str]]:
    """按快照同一算法重算尺子侧每目录的聚合哈希 + git status 快照。"""
    state = {}
    for name in RULER_DIRS:
        files = sorted(p for p in Path(name).rglob('*')
                       if p.is_file() and '__pycache__' not in p.parts
                       and p.suffix != '.pyc')
        lines = [p.as_posix() + '\t' + _sha_file(p) for p in files]
        state[name] = {
            'files': len(files),
            'bytes': sum(p.stat().st_size for p in files),
            'sha256_tree': hashlib.sha256(
                ('\n'.join(lines) + '\n').encode('utf-8')).hexdigest(),
        }
    status = subprocess.run(['git', 'status', '--porcelain', '--'] + RULER_DIRS,
                            capture_output=True, text=True, encoding='utf-8',
                            check=True).stdout.splitlines()
    return state, status


@contextmanager
def _spies(**replacements):
    """临时把 tools 模块里的现役函数换成探针，退出时一定还原。"""
    saved = {name: getattr(tools, name) for name in replacements}
    for name, fn in replacements.items():
        setattr(tools, name, fn)
    try:
        yield
    finally:
        for name, fn in saved.items():
            setattr(tools, name, fn)


def _capture_select(ctx):
    """走真实 dispatch 的 select_tables，用探针抓 select_models 的实参和 Selection。"""
    real = tools.select_models
    captured = {}

    def spy(*args, **kwargs):
        captured['args'] = args
        captured['kwargs'] = kwargs
        captured['selection'] = real(*args, **kwargs)
        return captured['selection']

    with _spies(select_models=spy):
        observation = dispatch({'type': 'select_tables'}, ctx)
    return observation, captured


def _field_diffs(agent: dict, reference: dict) -> list[dict]:
    """逐字段比对 Selection，差异给得出样例，不静默。"""
    diffs = []
    for field in ('models', 'scores', 'bridges', 'columns', 'candidates'):
        left, right = agent.get(field), reference.get(field)
        if left == right:
            continue
        if isinstance(left, dict) and isinstance(right, dict):
            keys = sorted(set(left) | set(right), key=str)
            samples = [{'key': key, 'select_tables': left.get(key),
                        '现役': right.get(key)}
                       for key in keys if left.get(key) != right.get(key)][:3]
        else:
            a, b = list(left or ()), list(right or ())
            samples = [{'index': i,
                        'select_tables': a[i] if i < len(a) else None,
                        '现役': b[i] if i < len(b) else None}
                       for i in range(max(len(a), len(b)))
                       if i >= len(a) or i >= len(b) or a[i] != b[i]][:3]
        diffs.append({'field': field, 'samples': samples})
    return diffs


def _prior_summary(prior: dict) -> dict:
    """prior 字典的紧凑身份：键数 + 规范 JSON 的 sha256（不塞整份进打印）。"""
    canonical = json.dumps(prior, ensure_ascii=False, sort_keys=True,
                           separators=(',', ':'))
    return {'keys': len(prior),
            'sha256': hashlib.sha256(canonical.encode('utf-8')).hexdigest()}


# ---- 第 1 段：来源同源 ------------------------------------------------------
def check_source(state: dict) -> tuple[bool, dict, list[dict]]:
    failures: list[dict] = []
    cases = {c['id']: c for c in json.loads(CASES.read_text(encoding='utf-8'))}
    manifest = json.loads((BASELINE / 'manifest.json').read_text(encoding='utf-8'))
    rows = []

    for case_id in CASE_IDS:
        case = cases[case_id]
        question = case['question']
        ctx = build_context(question)          # 只读输入一次性加载，无网络无 LLM
        observation, captured = _capture_select(ctx)
        selection = captured['selection']

        # 现役口径独立重算一份 prior：gold_frequency_prior(parse_question_sql_list(...))
        prior_now = gold_frequency_prior(parse_question_sql_list(PRIOR_QUESTIONS, ctx.layer))
        if ctx.prior != prior_now:
            failures.append({'case_id': case_id, 'where': 'ctx.prior',
                             'samples': [{'keys_ctx': len(ctx.prior),
                                          'keys_现役': len(prior_now)}]})
        if captured['kwargs'].get('prior') != prior_now:
            failures.append({'case_id': case_id, 'where': 'select_models(prior=...)',
                             'samples': [{'ctx_prior': _prior_summary(ctx.prior),
                                          '现役_prior': _prior_summary(prior_now)}]})

        # 现役同题参考调用：同样的 index / layer / metadata 与全部参数。
        reference = select_models(question, ctx.index, ctx.layer, ctx.metadata,
                                  top_n=DEFAULT_TOP_N,
                                  rerank_weight=DEFAULT_RERANK_WEIGHT,
                                  prior=prior_now,
                                  prior_weight=DEFAULT_PRIOR_WEIGHT,
                                  value_domain_columns=True)
        diffs = _field_diffs(dataclasses.asdict(selection), dataclasses.asdict(reference))
        if diffs:
            failures.append({'case_id': case_id, 'where': 'Selection 逐字段',
                             'samples': diffs})

        # C 档基线 context_models 抽查（现役 fair_context 下即 selection.models）。
        trace = json.loads((BASELINE / 'C' / f'{case_id}.json').read_text(encoding='utf-8'))
        context_models = trace['context_models']
        if list(selection.models) != context_models:
            failures.append({'case_id': case_id, 'where': 'C 档 context_models',
                             'samples': [{'只在_select_tables':
                                          sorted(set(selection.models) - set(context_models))[:3],
                                          '只在_基线':
                                          sorted(set(context_models) - set(selection.models))[:3],
                                          '顺序是否相同': list(selection.models) == context_models}]})

        rows.append({
            'id': case_id,
            'question': question,
            # 仅用于证明「覆盖了不同 gold」及自检自身；从不会进 agent 的观察。
            'case_models_for_coverage_only': case['models'],
            'call_args_are': ['question', 'ctx.index', 'ctx.layer', 'ctx.metadata'],
            'call_args_identity_ok': captured['args'] == (question, ctx.index, ctx.layer, ctx.metadata),
            'call_kwargs': {**{k: v for k, v in captured['kwargs'].items() if k != 'prior'},
                            'prior': _prior_summary(captured['kwargs'].get('prior') or {})},
            'selection_models': list(selection.models),
            'selection_scores': selection.scores,
            'reference_models': list(reference.models),
            'field_equal': not diffs,
            'baseline_context_models': context_models,
            'baseline_context_models_equal': list(selection.models) == context_models,
            'observation': observation,
        })
        if case_id == CASE_IDS[0]:
            state['ctx0'] = ctx        # 第 3 段路由探针复用同一个 Context
        state.setdefault('rows', []).append(rows[-1])

    # 清单与缓存的内容指纹对上该批 manifest，证明输入文件同源。
    prior_hash = sha256_tree(PRIOR_QUESTIONS)
    index_hash = sha256_tree(ROOT / 'retrieval' / 'index.json')
    manifest_ok = (prior_hash == manifest['options']['prior_questions_sha256']
                   and index_hash == manifest['options']['retrieval_index_sha256']
                   and manifest['options']['fair_context'] is True
                   and manifest['options']['context'] == 'select'
                   and manifest['options']['value_domain_columns'] is True
                   and (DEFAULT_TOP_N, DEFAULT_RERANK_WEIGHT, DEFAULT_PRIOR_WEIGHT)
                       == (20, 0.3, 1.0))
    if not manifest_ok:
        failures.append({'where': '基线 manifest / 输入指纹', 'samples': [
            {'prior_questions_sha256': prior_hash,
             'manifest_prior_questions_sha256': manifest['options']['prior_questions_sha256'],
             'retrieval_index_sha256': index_hash,
             'manifest_retrieval_index_sha256': manifest['options']['retrieval_index_sha256'],
             'defaults': [DEFAULT_TOP_N, DEFAULT_RERANK_WEIGHT, DEFAULT_PRIOR_WEIGHT]}]})

    evidence = {
        'prior_source': PRIOR_QUESTIONS.as_posix(),
        'prior_from_现役口径': _prior_summary(gold_frequency_prior(
            parse_question_sql_list(PRIOR_QUESTIONS, state['ctx0'].layer))),
        'prior_questions_sha256': prior_hash,
        'manifest_prior_questions_sha256': manifest['options']['prior_questions_sha256'],
        'retrieval_index_sha256': index_hash,
        'manifest_retrieval_index_sha256': manifest['options']['retrieval_index_sha256'],
        'defaults': {'top_n': DEFAULT_TOP_N, 'rerank_weight': DEFAULT_RERANK_WEIGHT,
                     'prior_weight': DEFAULT_PRIOR_WEIGHT},
        'manifest_defaults_not_in_options': [k for k in
                                             ('top_n', 'rerank_weight', 'prior_weight')
                                             if k not in manifest['options']],
        '现役参考调用': ('select_models(question, index, layer, metadata, top_n=20, '
                     'rerank_weight=0.3, prior=<现役口径>, prior_weight=1.0, '
                     'value_domain_columns=True)'),
        'cases': rows,
    }
    return not failures, evidence, failures


# ---- 第 2 段：观察形状 ------------------------------------------------------
def check_observation(state: dict) -> tuple[bool, dict, list[dict]]:
    failures: list[dict] = []
    rows = []
    for row in state['rows']:
        case_id, observation = row['id'], row['observation']
        selection_models, selection_scores = row['selection_models'], row['selection_scores']
        try:
            payload = json.loads(observation)
        except json.JSONDecodeError as exc:
            failures.append({'case_id': case_id, 'where': '观察不可解析',
                             'samples': [error_text(exc)]})
            continue
        if not isinstance(payload, dict) or set(payload) != {'ranked_tables'}:
            failures.append({'case_id': case_id, 'where': '观察顶层形状',
                             'samples': [{'keys': list(payload) if isinstance(payload, dict)
                                          else type(payload).__name__}]})
            continue
        items = payload['ranked_tables']
        checks = {
            '单行': '\n' not in observation and '\r' not in observation,
            '结构化非裸表名': isinstance(items, list) and all(
                isinstance(i, dict) and set(i) == {'rank', 'table', 'score'} for i in items),
            '表名集合等于_Selection.models':
                set(i['table'] for i in items) == set(selection_models) and
                len(items) == len(selection_models) and
                len(set(i['table'] for i in items)) == len(items),
            '排名从1连续': [i['rank'] for i in items] == list(range(1, len(items) + 1)),
            '按分值降序同分表名升序': [(-i['score'], i['table']) for i in items]
                == sorted((-i['score'], i['table']) for i in items),
            '分值取自_Selection.scores_未改精度': all(
                isinstance(i['score'], (int, float)) and
                i['score'] == selection_scores[i['table']] for i in items),
            '不含_candidates_bridges_columns_等额外字段': all(
                set(i) == {'rank', 'table', 'score'} for i in items) and
                set(payload) == {'ranked_tables'},
        }
        bad = [name for name, ok in checks.items() if not ok]
        if bad:
            samples = [{'failed': bad,
                        'head': items[:3],
                        'scores_head': list(selection_scores.items())[:3]}]
            failures.append({'case_id': case_id, 'where': '观察形状', 'samples': samples})
        rows.append({'id': case_id, 'checks': checks,
                     'item_count': len(items), 'observation': observation,
                     'ranked_tables_full': items})
    evidence = {'说明': '打印可截断；账本里保留每步观察全文与完整 ranked_tables 清单',
                'cases': rows}
    return not failures, evidence, failures


# ---- 第 3 段：其余都不变 ----------------------------------------------------
def _check_routing(ctx) -> tuple[dict, list[dict]]:
    """用探针验证另外 5 个动作的路由，全程不调现役实现、不联网、不连库。"""
    calls, failures = {}, []

    def rec(name):
        def spy(*args, **kwargs):
            calls[name] = {'args': args, 'kwargs': kwargs}
            return {'render_rich_context': 'RICH', 'compile_sql': {'ok': True},
                    'translate': ('DUCK', []),
                    'run_one': {'status': 'ran', 'cols': 1, 'notes': []}}[name]
        return spy

    with _spies(render_rich_context=rec('render_rich_context'),
                compile_sql=rec('compile_sql'),
                translate=rec('translate'), run_one=rec('run_one')):
        obs_inspect = dispatch({'type': 'inspect_table', 'table': 'dim_did_info_kudu'}, ctx)
        obs_write = dispatch({'type': 'write_sql', 'sql': 'SELECT 1'}, ctx)
        obs_compile = dispatch({'type': 'compile'}, ctx)
        obs_exec = dispatch({'type': 'execute_equiv'}, ctx)

    expected = {
        'inspect_table': ((ctx.layer, ['dim_did_info_kudu'], ctx.metadata),
                          {'include_rules': False}),
        'compile': ((ctx.sql, ctx.layer), {}),
        'translate': (('SELECT 1',), {}),
        'run_one': (('DUCK',), {}),
    }
    mapping = {'inspect_table': 'render_rich_context', 'compile': 'compile_sql',
               'translate': 'translate', 'run_one': 'run_one'}
    for key, (args, kwargs) in expected.items():
        got = calls.get(mapping[key])
        if got is None or got['args'] != args or got['kwargs'] != kwargs:
            failures.append({
                'where': f'路由:{key}',
                'samples': [{
                    'args_type': [type(a).__name__ for a in (got or {}).get('args', ())],
                    'kwargs': list((got or {}).get('kwargs', {})),
                }],
            })
    if obs_inspect != 'RICH' or obs_write != '已收下' or obs_compile != '{"ok": true}':
        failures.append({'where': '另外动作观察格式', 'samples': [
            {'inspect_table': obs_inspect, 'write_sql': obs_write, 'compile': obs_compile}]})
    # run_one 探针没返回 rows / duck_sql，观察里也就不该冒出这两项。
    expected_exec = json.dumps({'status': 'ran', 'cols': 1, 'notes': []},
                               ensure_ascii=False)
    if obs_exec != expected_exec:
        failures.append({'where': 'execute_equiv 观察', 'samples': [
            {'got': obs_exec, 'expected': expected_exec}]})
    return {'探针调用': {k: {'args_count': len(v['args']), 'kwargs': list(v['kwargs'])}
                     for k, v in calls.items()},
            'write_sql_后_ctx.sql': ctx.sql,
            'finish_由_run.main_收口': True}, failures


def _check_chat() -> tuple[dict, list[dict]]:
    """注入假 opener 抓请求体：证明端点/模型来源与采样参数，全程不联网。"""
    failures = []
    captured = {}
    answer = '{"type": "finish", "sql": "SELECT 1"}'

    class Response:
        def __init__(self, body):
            self.body = body
            self.closed = False

        def read(self):
            return json.dumps(self.body, ensure_ascii=False).encode('utf-8')

        def close(self):
            self.closed = True

    def opener(request, timeout=None):
        captured['request'] = request
        captured['timeout'] = timeout
        return Response(captured['body'])

    messages = [{'role': 'system', 'content': 'S'},
                {'role': 'user', 'content': '观察: X'}]
    cfg = LLMConfig(base_url='http://offline.invalid/v1/',
                    api_key='OFFLINE-ONLY', model='OFFLINE-MODEL')
    captured['body'] = {'choices': [{'message': {'content': answer},
                                     'finish_reason': 'stop'}]}
    text = chat(messages, config=cfg, opener=opener)
    request = captured['request']
    payload = json.loads(request.data.decode('utf-8'))
    expected_payload = {
        'model': 'OFFLINE-MODEL', 'messages': messages,
        'temperature': 0.0, 'top_p': 1.0, 'max_tokens': 8192,
        'stream': False, 'chat_template_kwargs': {'enable_thinking': False},
    }
    if text != answer or request.full_url != 'http://offline.invalid/v1/chat/completions':
        failures.append({'where': 'chat 请求地址/返回文本', 'samples': [
            {'url': request.full_url, 'text_head': text[:60]}]})
    if payload != expected_payload:
        failures.append({'where': 'chat 采样参数 / messages 整体发送', 'samples': [
            {'got': payload, 'expected': expected_payload}]})
    if request.get_header('Authorization') != 'Bearer OFFLINE-ONLY':
        failures.append({'where': '凭据只进 Authorization 头', 'samples': [
            {'header_present': request.has_header('Authorization')}]})

    # 来源：端点/模型由 LLMConfig.from_env() 拿（源码级核对），
    # 上面功能探针证明它俩确实只从 config 进请求体 / URL。
    src = inspect.getsource(chat_module)
    if 'config = config or LLMConfig.from_env()' not in src:
        failures.append({'where': 'chat 端点/模型来源', 'samples': [
            {'missing': 'LLMConfig.from_env()'}]})

    # 截断与空 content 当场抛，交给循环记一行、念回报错类型。
    captured['body'] = {'choices': [{'message': {'content': '{"type": '},
                                     'finish_reason': 'length'}]}
    try:
        chat(messages, config=cfg, opener=opener)
        failures.append({'where': '截断未抛异常', 'samples': []})
    except Truncated:
        pass
    captured['body'] = {'choices': [{'message': {'content': None},
                                     'finish_reason': 'stop'}]}
    try:
        chat(messages, config=cfg, opener=opener)
        failures.append({'where': '空 content 未抛异常', 'samples': []})
    except RuntimeError:
        pass
    return {'端点': 'LLMConfig.from_env() -> config.base_url + /chat/completions',
            '模型': 'config.model 进请求体',
            'payload': expected_payload,
            '功能探针': '假 opener，无网络、无真实 LLM 调用',
            '截断探针': 'Truncated', '空_content探针': 'RuntimeError'}, failures


def check_unchanged(state: dict) -> tuple[bool, dict, list[dict]]:
    failures: list[dict] = []
    row = state['rows'][0]
    ctx = state['ctx0']

    # 1) select_models 调用参数逐项列出，除新增 prior=ctx.prior 外与现役一致。
    kwargs = row['call_kwargs']
    listed = {k: kwargs.get(k) for k in EXPECTED_KWARGS}
    if listed != EXPECTED_KWARGS or set(kwargs) != set(EXPECTED_KWARGS) | {'prior'}:
        failures.append({'where': 'select_models 调用参数', 'samples': [
            {'listed': listed, 'extra_keys': sorted(set(kwargs) - set(EXPECTED_KWARGS))}]})
    if row['call_kwargs']['prior'] != _prior_summary(ctx.prior):
        failures.append({'where': 'prior=ctx.prior 身份', 'samples': [
            {'call': row['call_kwargs']['prior'], 'ctx': _prior_summary(ctx.prior)}]})
    if not row['call_args_identity_ok']:
        failures.append({'where': 'select_models 位置参数', 'samples': [
            {'expected': ['question', 'index', 'layer', 'metadata']}]})

    # 2) 6 动作集合与另外 5 个动作的路由。
    if ACTIONS != EXPECTED_ACTIONS:
        failures.append({'where': '6 动作集合', 'samples': [{'got': list(ACTIONS)}]})
    routing, route_failures = _check_routing(ctx)
    failures.extend(route_failures)

    # 3) chat() 来源与采样参数、MAX_STEPS、异常口径。
    chat_evidence, chat_failures = _check_chat()
    failures.extend(chat_failures)
    if MAX_STEPS != 12:
        failures.append({'where': 'MAX_STEPS', 'samples': [{'got': MAX_STEPS}]})
    if '带排名与分值的候选表清单' not in SYSTEM or not all(
            line in SYSTEM for line in SYSTEM_OTHER_LINES):
        failures.append({'where': 'SYSTEM 仅同步一句措辞', 'samples': [
            {'missing': [line[:40] for line in SYSTEM_OTHER_LINES if line not in SYSTEM]}]})
    main_src = inspect.getsource(run_module.main)
    for needle in ('except Exception as exc', 'error_text(exc)',
                   "messages.append({'role': 'user', 'content': '观察: ' + observation})",
                   'for step in range(1, MAX_STEPS + 1)'):
        if needle not in main_src:
            failures.append({'where': '循环/异常口径结构', 'samples': [{'missing': needle}]})

    # 功能探针：解析失败 / 未知动作 / 截断 / 网络异常都只念回报错类型，不重试。
    canary = 'http://should-not-leak.invalid/secret'
    probes = {
        'json.JSONDecodeError': error_text(json.JSONDecodeError('x', 'y', 0)),
        'ValueError': error_text(ValueError('unknown model: nope')),
        'Truncated': error_text(Truncated('模型输出被截断 (finish_reason=length)')),
        'urllib.error.URLError': error_text(urllib.error.URLError(canary)),
    }
    for name, line in probes.items():
        if not line.startswith('报错类型: ' + name.split('.')[-1]):
            failures.append({'where': '报错类型念回给模型', 'samples': [{'probe': name,
                                                                     'line': line}]})
    if canary in probes['urllib.error.URLError']:
        failures.append({'where': '网络异常原始文本泄漏', 'samples': [probes]})

    # 4) 尺子侧零改动：改造前快照 vs 现状（每目录聚合哈希 + git status）。
    snapshot = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
    now, now_status = ruler_state()
    for name in RULER_DIRS:
        if now[name] != snapshot['state'][name]:
            failures.append({'where': f'尺子侧文件哈希:{name}', 'samples': [
                {'改造前': snapshot['state'][name], '现状': now[name]}]})
    if now_status != snapshot['git_status_porcelain']:
        failures.append({'where': '尺子侧 git status', 'samples': [
            {'only_before': sorted(set(snapshot['git_status_porcelain']) - set(now_status))[:5],
             'only_now': sorted(set(now_status) - set(snapshot['git_status_porcelain']))[:5]}]})

    evidence = {
        'select_models_调用参数逐项': {
            '位置参数': row['call_args_are'],
            **{k: v for k, v in kwargs.items() if k != 'prior'},
            'prior（新增，基线对齐修复）': kwargs['prior'],
            '与现役一致': listed == EXPECTED_KWARGS,
        },
        '6_动作集合': list(ACTIONS),
        '另外5个动作的路由': routing,
        'chat': chat_evidence,
        'MAX_STEPS': MAX_STEPS,
        '循环与异常口径': {
            '说明': 'run.main 源码片段核对 + error_text 功能探针；每步一次 chat，无重试分支',
            'run.main_sha256': hashlib.sha256(main_src.encode('utf-8')).hexdigest(),
            'chat.py_sha256': hashlib.sha256(
                inspect.getsource(chat_module).encode('utf-8')).hexdigest(),
            'SYSTEM_仅改_select_tables_一句措辞': '带排名与分值的候选表清单' in SYSTEM
                and all(line in SYSTEM for line in SYSTEM_OTHER_LINES),
            '报错探针': probes,
        },
        '尺子侧零改动': {'改造前快照': SNAPSHOT.name, '目录数': len(RULER_DIRS),
                     '每目录_文件数_字节数_聚合哈希': now,
                     'git_status_porcelain_行数': len(now_status),
                     '与快照一致': now_status == snapshot['git_status_porcelain']},
    }
    return not failures, evidence, failures


def main() -> int:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    print(SCOPE)
    state: dict = {}
    evidence = {'kind': 'agent_lab 单变量改造离线自检证据', 'scope': SCOPE,
                'closure': CLOSURE,
                'offline': ('无真实 LLM 调用、无联网、不跑 agent 循环、不重录、'
                            '不写磁带/trace、不改 gold/语义层/缓存')}
    phases = [('1 来源同源', check_source), ('2 观察形状', check_observation),
              ('3 其余都不变', check_unchanged)]
    for title, fn in phases:
        ok, data, failures = fn(state)
        if not ok:
            print(f'[FAIL] {title}；自检不通过，停在这里，不往下走')
            for f in failures[:10]:
                print('  差异样例: ' + json.dumps(f, ensure_ascii=False, default=str)[:600])
            print(SCOPE)
            return 1
        evidence[title] = data
        print(f'[OK] {title}')
        if title.startswith('1'):
            print('    先验键数/指纹: ' + json.dumps(data['prior_from_现役口径'],
                                                  ensure_ascii=False))
            for row in data['cases']:
                print(f"    {row['id']}: 字段一致={row['field_equal']} "
                      f"context_models 一致={row['baseline_context_models_equal']} "
                      f"表数={len(row['selection_models'])}")
        if title.startswith('2'):
            for row in data['cases']:
                print(f"    {row['id']}: 清单 {row['item_count']} 项，"
                      f"全部检查={all(row['checks'].values())}；"
                      f"观察预览={row['observation'][:90]} ...[打印截断，账本存全文]")
        if title.startswith('3'):
            print('    参数: ' + json.dumps(evidence['3 其余都不变']['select_models_调用参数逐项'],
                                         ensure_ascii=False, default=str))
            print(f"    MAX_STEPS={data['MAX_STEPS']}；尺子侧目录 {data['尺子侧零改动']['目录数']} 个哈希/status 全一致")

    EVIDENCE.write_text(json.dumps(evidence, ensure_ascii=False, indent=2,
                                  default=str) + '\n',
                        encoding='utf-8', newline='\n')
    print('完整证据账本: agent_lab/selfcheck_evidence.json')
    print(SCOPE)
    print(CLOSURE)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

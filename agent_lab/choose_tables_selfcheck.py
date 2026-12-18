# agent_lab/choose_tables_selfcheck.py
# ---------------------------------------------------------------------------
# choose_tables（第 7 个动作）单变量改造的离线自检：只验判据 1、2。
#
# 离线：只调 load_layer / load_metadata / render_rich_context / dispatch，
# 注入式探针用假便条、假消息、假 opener 走 dispatch / chat，不发 HTTP、
# 不真实调 LLM、不跑 agent 循环、不写磁带/trace、不产出分数结论。
# 用法：PYTHONDONTWRITEBYTECODE=1 python -m agent_lab.choose_tables_selfcheck
#
# 任何一项不通过就打印具体差异样例并停，不往下走；差异一律报具体项与样例。
# ---------------------------------------------------------------------------
from __future__ import annotations

import inspect
import json
import sys
from contextlib import contextmanager
from types import SimpleNamespace

from repair_lab.cases import render_rich_context
from repair_lab.llm import LLMConfig
from repair_lab.metadata import load_metadata
from sql_compiler.layer import load_layer

from . import chat as chat_module
from . import run as run_module
from . import tools
from .chat import chat
from .run import MAX_STEPS, SYSTEM, error_text
from .tools import ACTIONS, ROOT, Context, dispatch

SCOPE = ('本节验的是被测对象内部第 7 个动作 choose_tables 这个单变量本身与基线同源；'
         '选表准度那一路与末轮 SQL 表集合 / final_ok / 执行等价不同源，不混写。')
CLOSURE = ('本轮为被测对象内部单变量改造的离线自检；不是评测、不是因果定论、'
           '不与历史批次分数混写。')

BASE_ACTIONS = ('select_tables', 'inspect_table', 'write_sql', 'compile',
                'execute_equiv', 'finish')
EXPECTED_ACTIONS = BASE_ACTIONS + ('choose_tables',)
# 改造前 SYSTEM 的每一行，逐字抄录（含「可用动作（6 个）」抬头）。
# 判据 2 只允许插入一行 choose_tables 说明，其余行一个字都不动。
BASE_SYSTEM_LINES = (
    '你是一个自己决定下一步的 SQL Agent。每一步只看已有观察，自己选一个动作。',
    '可用动作（6 个），JSON 形状如下：',
    '1. {"type": "select_tables"} —— 返回带排名与分值的候选表清单。',
    '2. {"type": "inspect_table", "table": "<表名>", "detail": "<brief 或 full，可省略>"} —— 省略 detail 或写 full 返回这张表的富信息文本（列名、说明、样本值等）；写 brief 返回轻量骨架（表说明、核心场景、列名、类型、列说明）。',
    '3. {"type": "write_sql", "sql": "<SQL 文本>"} —— 记下当前 SQL，返回「已收下」；SQL 里表名写语义短名。',
    '4. {"type": "compile"} —— 编译当前 SQL，返回 ok / phase / error / hints。',
    '5. {"type": "execute_equiv"} —— 当前 SQL 转译后交给只读 DuckDB，返回执行状态 / 报错。',
    '6. {"type": "finish", "sql": "<最终 SQL>"} —— 结束循环，交出最终 SQL。',
    '每次只输出一行 JSON 动作对象，不要解释、不要 Markdown 代码块；SQL 里的换行用 \\n 转义，保持单行。',
)
# 新增那一行不许出现「建议顺序 / 判据 / 选表倾向」的措辞（源码级核对，不是新判据）。
FORBIDDEN_MARKERS = ('先做', '再做', '然后', '接着', '应该', '必须', '建议',
                     '正确', '优先', '判据', 'gold', 'rank')
TABLES = ('dim_did_info_kudu', 'dwd_device_history_track_di',
          'ads_szlm_statis_vendor_mi')
BRIEF_KEYS = {'table', 'description', 'core_scene', 'columns'}


def _ctx() -> Context:
    """只为探针装最小只读上下文：不建检索缓存、不挂库、不联网、不调 LLM。"""
    loaded = load_layer(ROOT / 'semantic_schema', dialect='hive')
    if loaded.errors or loaded.layer is None:
        raise RuntimeError('语义层加载失败')
    return Context(question='', layer=loaded.layer,
                   metadata=load_metadata(ROOT / 'semantic_schema'),
                   index=None, prior={}, con=None)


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


def _fake_selection():
    """假的 Selection：models + scores 两个字段，够走完 select_tables 分支。"""
    return SimpleNamespace(
        models=['dim_did_info_kudu', 'dwd_device_history_track_di', 'ads_x'],
        scores={'dim_did_info_kudu': 1.5, 'dwd_device_history_track_di': 2.25,
                'ads_x': 0.125})


def _probe_routes(ctx: Context) -> dict:
    """假便条走 dispatch，抓另 6 个动作的调用实参 + 观察全文；不发 HTTP、不连库。"""
    calls: dict = {}

    def rec(name, result):
        def spy(*args, **kwargs):
            calls[name] = {'args': args, 'kwargs': kwargs}
            return result
        return spy

    compile_result = {'ok': True, 'phase': 'x', 'error': '', 'hints': [],
                      'physical_sql': 'BIG'}
    run_one_result = {'status': 'ran', 'cols': 1, 'notes': [],
                      'duck_sql': 'DUCKSQL', 'rows': [1, 2]}
    sql_text = 'SELECT * FROM not_chosen_table'
    with _spies(select_models=rec('select_models', _fake_selection()),
                render_rich_context=rec('render_rich_context', 'RICH'),
                compile_sql=rec('compile_sql', compile_result),
                translate=rec('translate', ('DUCK', [])),
                run_one=rec('run_one', run_one_result)):
        obs = {
            'select_tables': dispatch({'type': 'select_tables'}, ctx),
            'inspect_full': dispatch({'type': 'inspect_table', 'table': TABLES[0]}, ctx),
            'inspect_brief': dispatch({'type': 'inspect_table', 'table': TABLES[0],
                                       'detail': 'brief'}, ctx),
            'write_sql': dispatch({'type': 'write_sql', 'sql': sql_text}, ctx),
            'compile': dispatch({'type': 'compile'}, ctx),
            'execute_equiv': dispatch({'type': 'execute_equiv'}, ctx),
        }
    return {'calls': calls, 'observations': obs, 'sql_text': sql_text,
            'compile_result': compile_result}


def _route_checks(ctx: Context, probe: dict) -> tuple[dict, list[dict]]:
    """另 6 个动作的路由 / 观察逐项对改造前形状，差异给具体项与样例。"""
    failures: list[dict] = []
    calls, obs = probe['calls'], probe['observations']
    sql_text = probe['sql_text']
    expected_calls = {
        'select_models': ((ctx.question, ctx.index, ctx.layer, ctx.metadata),
                          {'top_n': 20, 'rerank_weight': 0.3, 'prior': ctx.prior,
                           'prior_weight': 1.0, 'value_domain_columns': True}),
        'render_rich_context': ((ctx.layer, [TABLES[0]], ctx.metadata),
                                {'include_rules': False}),
        'compile_sql': ((sql_text, ctx.layer), {}),
        'translate': ((sql_text,), {}),
        'run_one': ((ctx.con, 'DUCK'), {}),
    }
    if set(calls) != set(expected_calls):
        failures.append({'where': '另 6 个动作的探针调用集合', 'sample': {
            'got': sorted(calls), 'expected': sorted(expected_calls)}})
    for name, (args, kwargs) in expected_calls.items():
        got = calls.get(name)
        if got is None or got['args'] != args or got['kwargs'] != kwargs:
            failures.append({'where': f'路由:{name}', 'sample': {
                'got_args': [type(a).__name__ for a in (got or {}).get('args', ())],
                'expected_args': [type(a).__name__ for a in args],
                'got_kwargs': list((got or {}).get('kwargs', {})),
                'expected_kwargs': list(kwargs)}})

    ranked = [{'rank': 1, 'table': 'dwd_device_history_track_di', 'score': 2.25},
              {'rank': 2, 'table': 'dim_did_info_kudu', 'score': 1.5},
              {'rank': 3, 'table': 'ads_x', 'score': 0.125}]
    expected_obs = {
        'select_tables': json.dumps({'ranked_tables': ranked}, ensure_ascii=False,
                                    separators=(',', ':')),
        'inspect_full': 'RICH',
        'write_sql': '已收下',
        'compile': json.dumps({k: probe['compile_result'][k]
                               for k in ('ok', 'phase', 'error', 'hints')},
                              ensure_ascii=False),
        'execute_equiv': json.dumps({'status': 'ran', 'cols': 1,
                                     'duck_sql': 'DUCKSQL', 'notes': [],
                                     'row_count': 2}, ensure_ascii=False),
    }
    try:
        brief = json.loads(obs['inspect_brief'])
    except json.JSONDecodeError as exc:
        brief = None
        failures.append({'where': 'inspect_table brief 不可解析', 'sample': {
            'error': str(exc), 'head': obs['inspect_brief'][:160]}})
    checks = {
        '观察逐项与改造前一致': all(obs.get(k) == v for k, v in expected_obs.items()),
        'brief_单行_JSON_键为现成字段子集': (
            '\n' not in obs['inspect_brief'] and isinstance(brief, dict)
            and set(brief) <= BRIEF_KEYS and brief.get('table') == TABLES[0]),
    }
    for name, ok in checks.items():
        if not ok:
            failures.append({'where': name, 'sample': {
                'got': {k: obs.get(k) for k in expected_obs},
                'expected': expected_obs, 'brief_head': obs['inspect_brief'][:160]}})
    return checks, failures


# ---- 判据 1：变量本身 -------------------------------------------------------
def check_variable(state: dict) -> tuple[bool, dict, list[dict]]:
    failures: list[dict] = []
    checks: dict = {}
    ctx = state['ctx']
    plain = _probe_routes(ctx)      # 未发过 choose_tables 时的另 6 个动作基线

    def bad(where: str, sample: dict) -> None:
        failures.append({'where': where, 'sample': sample})

    # 1) 动作集合恰为原 6 个 + choose_tables。
    checks['动作集合=7'] = ACTIONS == EXPECTED_ACTIONS and len(ACTIONS) == 7
    if not checks['动作集合=7']:
        bad('动作集合=7', {'got': list(ACTIONS), 'expected': list(EXPECTED_ACTIONS)})

    # 2) 带 tables/reason 的假便条 -> 解析 -> 纯记录 -> 一条观察。
    tables = ['dwd_device_history_track_di', 'dim_did_info_kudu']
    reason = '题干要按设备厂商统计 did：前者有 did/国家/省份，后者有 did/device_vendor。'
    note = json.dumps({'type': 'choose_tables', 'tables': tables, 'reason': reason},
                      ensure_ascii=False)
    action = json.loads(note)
    sql_before, stop_before = ctx.sql, ctx.stop_reason
    obs = None
    try:
        obs = dispatch(action, ctx)
    except Exception as exc:  # noqa: BLE001  探针把异常变成一条差异样例
        bad('choose_tables 触发了异常', {'异常类型': type(exc).__name__,
                                     'error_text': error_text(exc)})
    checks['假便条可解析'] = isinstance(action, dict) and action.get('type') == 'choose_tables'
    if obs is not None:
        checks['tables_原样进_Context'] = ctx.chosen_tables == tables
        checks['reason_原样进_Context'] = ctx.chosen_reason == reason
        checks['观察为_已选定_清单_理由'] = (obs.startswith('已选定')
                                     and json.dumps(tables, ensure_ascii=False) in obs
                                     and reason in obs)
        checks['不触发校验_裁剪_报错'] = (obs == f'已选定: {json.dumps(tables, ensure_ascii=False)}'
                                    f'；理由: {reason}')
        checks['不改其他状态'] = (ctx.sql == sql_before and ctx.final_sql is None
                            and ctx.stop_reason == stop_before)
        for name in ('tables_原样进_Context', 'reason_原样进_Context',
                     '观察为_已选定_清单_理由', '不触发校验_裁剪_报错', '不改其他状态'):
            if not checks[name]:
                bad(name, {'observation': obs,
                           'ctx.chosen_tables': ctx.chosen_tables,
                           'ctx.chosen_reason': ctx.chosen_reason})

    # 3) 边界假便条：未登记表 / 重复表名 / 空清单 / 长理由，一律不校验不裁剪。
    edges = (
        ('未登记表+重复表名', ['not_a_model', 'not_a_model', TABLES[0]],
         '理由A：题干词；理由B：表说明文字'),
        ('空清单', [], '暂不选表'),
        ('长理由', ['ads_x'], '逐张理由' * 300),
    )
    for label, tabs, why in edges:
        edge_note = json.dumps({'type': 'choose_tables', 'tables': tabs,
                                'reason': why}, ensure_ascii=False)
        try:
            edge_obs = dispatch(json.loads(edge_note), ctx)
        except Exception as exc:  # noqa: BLE001
            bad(f'边界便条:{label} 触发异常', {'异常类型': type(exc).__name__,
                                          'error_text': error_text(exc)})
            continue
        edge_checks = {
            '未登记表确实不在语义层': 'not_a_model' not in ctx.layer.models,
            'tables_原样记录': ctx.chosen_tables == tabs,
            'reason_原样记录': ctx.chosen_reason == why,
            '清单全文回灌': json.dumps(tabs, ensure_ascii=False) in edge_obs,
            '理由全文未裁剪': why in edge_obs,
        }
        if not all(edge_checks.values()):
            bad(f'边界便条:{label}', {'failed': [k for k, v in edge_checks.items() if not v],
                                  'observation_head': edge_obs[:200],
                                  'ctx.chosen_tables': ctx.chosen_tables})
    checks['边界便条无校验无裁剪无兜底'] = not any(
        f['where'].startswith('边界便条') for f in failures)

    # 4) 表名字段本身缺失：按现有异常口径记一行，不重试、不兜底。
    try:
        dispatch({'type': 'choose_tables', 'reason': 'x'}, ctx)
    except KeyError as exc:
        line = error_text(exc)
        checks['缺失_tables_按现有异常口径'] = line.startswith('报错类型: KeyError')
        if not checks['缺失_tables_按现有异常口径']:
            bad('缺失_tables_按现有异常口径', {'line': line})
    except Exception as exc:  # noqa: BLE001
        bad('缺失_tables_抛了非_KeyError', {'异常类型': type(exc).__name__})
    else:
        bad('缺失_tables_未抛异常', {})

    # 5) 观察按现有 role:user 全文回灌；轨迹账本照现有四键结构记 action + observation 全文。
    main_src = inspect.getsource(run_module.main)
    ledger_needles = ("messages.append({'role': 'user', 'content': '观察: ' + observation})",
                      "steps.append({'step': step, 'note': note, 'action': action,",
                      "'observation': observation})",
                      "print('观察: ' + clip(observation))")
    missing = [n for n in ledger_needles if n not in main_src]
    checks['观察_role_user_全文回灌_账本记全文'] = not missing
    if missing:
        bad('观察_role_user_全文回灌_账本记全文', {'missing': missing})
    if obs is not None:
        record = {'step': 1, 'note': note, 'action': action, 'observation': obs}
        checks['账本记录形状与现有结构一致'] = (set(record) ==
                                     {'step', 'note', 'action', 'observation'}
                                     and record['observation'] == obs)
        if not checks['账本记录形状与现有结构一致']:
            bad('账本记录形状与现有结构一致', {'keys': sorted(record)})

    # 6) choose_tables 之后，另 6 个动作的观察 / 路由逐项不变；finish 仍由 run.main 收口。
    after = _probe_routes(ctx)
    _, plain_failures = _route_checks(ctx, plain)
    after_checks, after_failures = _route_checks(ctx, after)
    failures.extend({'where': '基线探针:' + f['where'], 'sample': f['sample']}
                    for f in plain_failures)
    failures.extend({'where': 'choose_tables 之后:' + f['where'], 'sample': f['sample']}
                    for f in after_failures)
    checks['其余_6_个动作路由观察逐项一致'] = not (plain_failures or after_failures)
    checks['choose_tables_不改后续动作'] = (plain['observations'] == after['observations']
                                      and plain['calls'] == after['calls']
                                      and all(after_checks.values()))
    if not checks['choose_tables_不改后续动作']:
        bad('choose_tables_不改后续动作', {
            'observations_differ': [k for k in plain['observations']
                                    if plain['observations'][k] != after['observations'][k]],
            'calls_differ': [k for k in plain['calls']
                             if plain['calls'][k] != after['calls'][k]]})
    try:
        dispatch({'type': 'finish', 'sql': 'SELECT 1'}, ctx)
    except ValueError as exc:
        msg = str(exc)
        checks['finish_仍由_run.main_收口'] = (all(name in msg for name in ACTIONS)
                                        and ctx.stop_reason == ''
                                        and "if action.get('type') == 'finish':" in main_src)
        if not checks['finish_仍由_run.main_收口']:
            bad('finish_仍由_run.main_收口', {'msg': msg[:200]})
    except Exception as exc:  # noqa: BLE001
        bad('finish 探针抛了非 ValueError', {'异常类型': type(exc).__name__})
    else:
        bad('finish 未在 dispatch 落到未知动作分支', {})

    evidence = {
        'checks': checks,
        '动作集合': list(ACTIONS),
        'choose_tables_便条': note,
        'choose_tables_观察': obs,
        'Context_新增状态': {'chosen_tables': ctx.chosen_tables,
                        'chosen_reason': ctx.chosen_reason},
        '缺失_tables_报错行': error_text(KeyError('tables')),
        '其余动作探针': {'调用': sorted(plain['calls']),
                   '观察键': sorted(plain['observations']),
                   'choose_tables_前后观察相同': plain['observations'] == after['observations'],
                   'choose_tables_前后调用相同': plain['calls'] == after['calls']},
    }
    state['plain'] = plain
    return not failures, evidence, failures


# ---- 判据 2：基线同源 -------------------------------------------------------
def _chat_probe() -> tuple[dict, list[dict]]:
    """注入假 opener 抓请求体：证明 chat() 请求体形状不变，全程不发 HTTP。"""
    captured: dict = {}
    answer = '{"type": "finish", "sql": "SELECT 1"}'

    class Response:
        def read(self):
            return json.dumps({'choices': [{'message': {'content': answer},
                                           'finish_reason': 'stop'}]},
                              ensure_ascii=False).encode('utf-8')

        def close(self):
            captured['closed'] = True

    def opener(request, timeout=None):
        captured['request'] = request
        return Response()

    messages = [{'role': 'system', 'content': 'S'},
                {'role': 'user', 'content': '观察: X'}]
    cfg = LLMConfig(base_url='http://offline.invalid/v1/',
                    api_key='OFFLINE-ONLY', model='OFFLINE-MODEL')
    text = chat(messages, config=cfg, opener=opener)
    payload = json.loads(captured['request'].data.decode('utf-8'))
    expected = {
        'model': 'OFFLINE-MODEL', 'messages': messages,
        'temperature': 0.0, 'top_p': 1.0, 'max_tokens': 8192,
        'stream': False, 'chat_template_kwargs': {'enable_thinking': False},
    }
    failures = []
    if text != answer or captured['request'].full_url != 'http://offline.invalid/v1/chat/completions':
        failures.append({'where': 'chat 请求地址/返回文本', 'sample': {
            'url': captured['request'].full_url, 'text_head': text[:60]}})
    if payload != expected:
        failures.append({'where': 'chat 请求体形状', 'sample': {
            'got': payload, 'expected': expected}})
    if 'LLMConfig.from_env()' not in inspect.getsource(chat_module):
        failures.append({'where': 'chat 端点/模型来源', 'sample': {
            'missing': 'LLMConfig.from_env()'}})
    return {'payload': expected, '探针': '假 opener，无 HTTP、无真实 LLM 调用'}, failures


def check_baseline(state: dict) -> tuple[bool, dict, list[dict]]:
    failures: list[dict] = []
    checks: dict = {}
    ctx = state['ctx']
    plain = state['plain']

    def bad(where: str, sample: dict) -> None:
        failures.append({'where': where, 'sample': sample})

    # 1) SYSTEM 除新增 choose_tables 一条说明外，与改造前逐字一致。
    lines = SYSTEM.splitlines()
    inserted = [line for line in lines if line not in BASE_SYSTEM_LINES]
    missing = [line for line in BASE_SYSTEM_LINES if line not in lines]
    kept = [line for line in lines if line in BASE_SYSTEM_LINES]
    checks['SYSTEM_其余行逐字一致'] = kept == list(BASE_SYSTEM_LINES) and not missing
    checks['SYSTEM_只新增一条说明'] = len(inserted) == 1
    if not checks['SYSTEM_其余行逐字一致'] or not checks['SYSTEM_只新增一条说明']:
        bad('SYSTEM 差异', {'missing': [s[:80] for s in missing],
                          'inserted': [s[:200] for s in inserted],
                          'kept_count': len(kept), 'base_count': len(BASE_SYSTEM_LINES)})
    new_line = inserted[0] if len(inserted) == 1 else ''
    checks['新增行=名字+JSON形状+纯记录语义'] = (
        'choose_tables' in new_line and '"tables"' in new_line and '"reason"' in new_line
        and '纯记录' in new_line and '不校验' in new_line and '不裁剪' in new_line)
    checks['新增行无建议顺序_判据_选表倾向'] = not any(
        marker in new_line for marker in FORBIDDEN_MARKERS)
    for name in ('新增行=名字+JSON形状+纯记录语义', '新增行无建议顺序_判据_选表倾向'):
        if not checks[name]:
            bad(name, {'line': new_line,
                       'hit_markers': [m for m in FORBIDDEN_MARKERS if m in new_line]})

    # 2) A 锚：select_tables 仍是带分清单，prior 与现役口径对齐（假 Selection 探针）。
    payload = json.loads(plain['observations']['select_tables'])
    items = payload['ranked_tables']
    selection = _fake_selection()
    a_checks = {
        'A_带分清单顶层': isinstance(payload, dict) and set(payload) == {'ranked_tables'},
        'A_每项键与分值': all(isinstance(i, dict) and set(i) == {'rank', 'table', 'score'}
                        and i['score'] == selection.scores[i['table']] for i in items),
        'A_表名集合等于_models': set(i['table'] for i in items) == set(selection.models),
        'A_排名从1连续': [i['rank'] for i in items] == list(range(1, len(items) + 1)),
        'A_按分值降序同分表名升序': [(-i['score'], i['table']) for i in items]
                            == sorted((-i['score'], i['table']) for i in items),
        'A_prior_对齐': plain['calls']['select_models']['kwargs'].get('prior') is ctx.prior,
    }
    checks.update(a_checks)
    for name, ok in a_checks.items():
        if not ok:
            bad(name, {'head': items[:3], 'kwargs_keys':
                       list(plain['calls']['select_models']['kwargs'])})

    # 3) B2 锚：inspect_table 的 full 与 render_rich_context(..., include_rules=False)
    #    逐字节一致；brief 仍是单行轻量骨架。
    for table in TABLES:
        full = dispatch({'type': 'inspect_table', 'table': table}, ctx)
        ref = render_rich_context(ctx.layer, [table], ctx.metadata,
                                  include_rules=False)
        brief = dispatch({'type': 'inspect_table', 'table': table,
                          'detail': 'brief'}, ctx)
        table_checks = {
            f'{table}:full_逐字节': full.encode('utf-8') == ref.encode('utf-8'),
            f'{table}:brief_单行': '\n' not in brief and '\r' not in brief,
        }
        checks.update(table_checks)
        for name, ok in table_checks.items():
            if not ok:
                bad(name, {'full_head': full[:160], 'ref_head': ref[:160],
                           'brief_head': brief[:160],
                           'full_len': len(full.encode('utf-8')),
                           'ref_len': len(ref.encode('utf-8'))})

    # 4) chat() 请求体形状、MAX_STEPS=12。
    chat_evidence, chat_failures = _chat_probe()
    failures.extend(chat_failures)
    checks['chat_请求体形状不变'] = not chat_failures
    checks['MAX_STEPS=12'] = MAX_STEPS == 12
    if not checks['MAX_STEPS=12']:
        bad('MAX_STEPS=12', {'got': MAX_STEPS})

    evidence = {'checks': checks, 'SYSTEM_新增行': new_line,
                'SYSTEM_行数': {'改造前': len(BASE_SYSTEM_LINES), '现状': len(lines)},
                'A_带分清单': plain['observations']['select_tables'],
                'B2_锚_表': list(TABLES), 'chat': chat_evidence,
                'MAX_STEPS': MAX_STEPS}
    return not failures, evidence, failures


def main() -> int:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    print(SCOPE)
    state: dict = {'ctx': _ctx()}
    phases = [('判据 1 变量本身', check_variable),
              ('判据 2 基线同源', check_baseline)]
    for title, fn in phases:
        ok, evidence, failures = fn(state)
        if not ok:
            print(f'[FAIL] {title}；自检不通过，停在这里，不往下走')
            for f in failures[:10]:
                print('  差异样例: ' + json.dumps(f, ensure_ascii=False,
                                                 default=str)[:900])
            print(SCOPE)
            return 1
        print(f'[OK] {title}；检查项 {sum(evidence["checks"].values())}'
              f'/{len(evidence["checks"])}')
        for name, passed in evidence['checks'].items():
            print(f'    {"OK" if passed else "FAIL"} {name}')
        if title.startswith('判据 1'):
            print('    动作集合(7): ' + ', '.join(evidence['动作集合']))
            print('    观察: ' + str(evidence['choose_tables_观察'])[:180])
            print('    缺失 tables 报错行: ' + evidence['缺失_tables_报错行'])
        else:
            print('    SYSTEM 新增行: ' + evidence['SYSTEM_新增行'][:180])
            print(f'    MAX_STEPS={evidence["MAX_STEPS"]}；'
                  f'SYSTEM 行数 {evidence["SYSTEM_行数"]["改造前"]} -> '
                  f'{evidence["SYSTEM_行数"]["现状"]}')
    print('[OK] 判据 1、2 全部通过；全程离线、无真实 LLM 调用、不跑 agent 循环。')
    print(SCOPE)
    print(CLOSURE)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

# repair_lab/es2_paired_review.py
# ---------------------------------------------------------------------------
# 两轮生成 vs 现役一臂的**成对描述性对照**:只读 cases + 两份 traces + 两份
# manifest / 磁带,产出按题 198 行的人工复核表(xlsx)与汇总报告(md)。
# 严格 / 宽松口径沿用 es2_metrics._last_tables();档集合取两臂 manifest.configs
# 的交集(只比两臂都真实存在的档),所有按档循环 / 计数 / 塌缩 / 表头都由它推导,
# 不写死档数。档间一致写单值、不一致在单元格内分行,不增行数。
# 不自动判分、不出总分、不出达标线、不作因果结论。
# 分母恒为 cases 数:缺 trace / 解析失败 / 抛错都占一行、按未命中计,不重试。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .es2_metrics import _last_tables, load_traces
from .es2_review import CONFIGS as REVIEW_CONFIGS, anomalies, collapse, table_diff

HEADERS = ['题号(E2)', '清单Q', '题干', 'gold 表', '标准答案 SQL', '是否送达',
           '现役末轮表', '第一轮选表', '第一轮理由', '第二轮末轮表',
           '严格命中(现役)', '严格命中(本轮)', '宽松命中(现役)', '宽松命中(本轮)',
           '变化(严格)', '调用状态', '解析状态', '异常备注', '人工判断', '备注']
_MISS = '缺 trace'


def _json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _manifest(run):
    return _json(Path(run) / 'manifest.json')


def _run_configs(run):
    """只信 manifest.configs:录制时由 --config 决定,不猜目录、不写死档数。"""
    configs = _manifest(run).get('configs')
    if not isinstance(configs, (list, tuple)) or not configs or \
            not all(isinstance(cfg, str) for cfg in configs):
        raise ValueError(f'manifest 缺 configs: {Path(run) / "manifest.json"}')
    return tuple(dict.fromkeys(configs))


def resolve_configs(active_run, current_run):
    """通用口径:档集合 = 两臂 manifest.configs 交集(按现役臂顺序),主档 C 优先。"""
    a, c = _run_configs(active_run), _run_configs(current_run)
    configs = tuple(cfg for cfg in a if cfg in c)
    if not configs:
        raise ValueError(f'两臂 manifest.configs 无交集: {a} / {c}')
    main = 'C' if 'C' in configs else configs[0]
    return configs, main


def _collapse_for(values, configs):
    """es2_review.collapse() 按实际档集合的等价泛化:一致写单值,否则按档分行。"""
    if tuple(configs) == tuple(REVIEW_CONFIGS):
        return collapse(values)
    vals = [str(values[cfg]) for cfg in configs]
    return vals[0] if len(set(vals)) == 1 else '\n'.join(
        f'{cfg}: {values[cfg]}' for cfg in configs)


def _anomalies(case_id, arms, configs):
    """es2_review.anomalies() 按实际档集合的等价泛化;缺档目录不产生假异常。"""
    if tuple(configs) == tuple(REVIEW_CONFIGS):
        return anomalies(case_id, arms)
    out = []
    for cfg in configs:
        tr = arms[cfg].get(case_id)
        if tr is None:
            out.append(f'{cfg} 缺 trace')
            continue
        for r in tr['rounds']:
            if r.get('llm') is None:
                out.append(f'{cfg} 第{r["round"]}轮无 LLM 记录')
            elif not (r.get('sql') or '').strip():
                out.append(f'{cfg} 第{r["round"]}轮输出未解析出 SELECT')
            elif 'select' not in str(r['llm'].get('response', '')).lower():
                out.append(f'{cfg} 第{r["round"]}轮原始回答里不含 select(疑异常/截断)')
    first = {cfg: arms[cfg][case_id]['rounds'][0]['sql']
             for cfg in configs if case_id in arms[cfg]}
    if len(first) == len(configs) and len(set(first.values())) != 1:
        out.append('首轮 SQL 在实际档集合间不一致(异常)')
    return list(dict.fromkeys(out))


def _cassette_facts(path):
    """磁带的机器证据:角色 / round / 参数分布,不打印端点或密钥。"""
    if not path or not Path(path).exists():
        return {'exists': False, 'lines': 0}
    entries = [_json_line(line) for line in Path(path).read_text(encoding='utf-8').splitlines()
               if line.strip()]
    params = {key: {json.dumps(e['call'].get(key), ensure_ascii=False, sort_keys=True)
                    for e in entries}
              for key in ('model', 'temperature', 'top_p', 'max_tokens',
                          'disable_thinking')}
    return {
        'exists': True, 'lines': len(entries),
        'roles': dict(collections.Counter(e['call']['role'] for e in entries)),
        'rounds': {str(k): v for k, v in sorted(collections.Counter(
            e['call']['round'] for e in entries).items())},
        'param_unique_counts': {k: len(v) for k, v in params.items()},
        'param_values': {k: next(iter(v)) for k, v in params.items() if len(v) == 1},
        'per_case_select': dict(collections.Counter(
            e['call']['case_id'] for e in entries if e['call']['role'] == 'select')),
        'per_case_generate': dict(collections.Counter(
            e['call']['case_id'] for e in entries if e['call']['role'] == 'generate'
            and e['call']['round'] == 1)),
    }


def _json_line(line):
    return json.loads(line)


def _yes(value):
    return '命中' if value else '未命中'


def _names(values):
    return ', '.join(sorted(values)) or '∅'


def _cfg_facts(case, active_arm, current_arm):
    """一题一档的成对事实。缺 trace 时表集合为空,严格/宽松都算未命中。"""
    gold = set(case['models'])
    a, c = active_arm.get(case['id']), current_arm.get(case['id'])
    a_last = _last_tables(a) if a else set()
    c_last = _last_tables(c) if c else set()
    strict_a, strict_c = a_last == gold, c_last == gold
    loose_a, loose_c = gold <= a_last, gold <= c_last
    change = '救回' if strict_c and not strict_a else (
        '修坏' if strict_a and not strict_c else '不变')
    change_loose = '救回' if loose_c and not loose_a else (
        '修坏' if loose_a and not loose_c else '不变')
    selection = (c or {}).get('table_selection') or {}
    return {
        'active_trace': a, 'current_trace': c,
        'active_last': a_last, 'current_last': c_last,
        'strict_active': strict_a, 'strict_current': strict_c,
        'loose_active': loose_a, 'loose_current': loose_c,
        'change': change, 'change_loose': change_loose,
        'selection': selection,
        'selected': list(selection.get('models') or []),
        'reasons': selection.get('reasons') or {},
        'parse_status': selection.get('status', _MISS),
        'call_status': selection.get('call_status') or {},
    }


def collect(cases, active_run, current_run, *, configs=None, main=None):
    """读两臂产物,返回逐题事实 + 实际档集合;不写盘、不下结论。"""
    if configs is None:
        configs, main = resolve_configs(active_run, current_run)
    configs = tuple(configs)
    if main is None:
        main = 'C' if 'C' in configs else configs[0]
    active, current = load_traces(active_run), load_traces(current_run)
    rows = []
    for case in cases:
        cid, gold = case['id'], set(case['models'])
        ref = (active[main].get(cid) or current[main].get(cid) or {})
        delivered = gold <= set(ref.get('context_models', ()))
        arms = {cfg: _cfg_facts(case, active[cfg], current[cfg]) for cfg in configs}
        notes = []
        for label, traces in (('现役', active), ('本轮', current)):
            selected = {cfg: traces[cfg] for cfg in configs}
            notes.extend(f'{label}·{note}' for note in _anomalies(cid, selected, configs))
        for cfg in configs:
            arm = arms[cfg]
            if arm['current_trace'] is None:
                notes.append(f'本轮 {cfg} 缺 trace')
            if arm['active_trace'] is None:
                notes.append(f'现役 {cfg} 缺 trace')
            selection, status = arm['selection'], arm['call_status']
            if 'table_selection' not in (arm['current_trace'] or {}):
                notes.append(f'本轮 {cfg} 缺 table_selection')
            for role in ('select', 'generate'):
                if status.get(role, 'ok') != 'ok':
                    notes.append(f'本轮 {cfg} {role} 调用: {status.get(role)}')
            if arm['parse_status'] != 'ok':
                notes.append(f'本轮 {cfg} 解析: {arm["parse_status"]}')
            if selection.get('invalid'):
                notes.append(f'本轮 {cfg} 白名单外表名: {", ".join(selection["invalid"])}')
            if selection.get('malformed'):
                notes.append(f'本轮 {cfg} 畸形行 {len(selection["malformed"])} 条')
            if selection.get('lines', 0) == 0:
                notes.append(f'本轮 {cfg} 第一轮无 "- " 行(空回答/截断)')
            if not arm['selected']:
                notes.append(f'本轮 {cfg} 第一轮未选出合法表')
            if (arm['current_trace'] and arm['active_trace']
                    and arm['current_trace'].get('context_models')
                    != arm['active_trace'].get('context_models')):
                notes.append(f'本轮 {cfg} context_models 与现役不一致')
        # 现役臂的送达口径是两臂共用的输入;两臂送达集合若不同,是异常而不是结论。
        rows.append({'case': case, 'gold': gold, 'delivered': delivered,
                     'arms': arms, 'notes': list(dict.fromkeys(notes))})
    return {'rows': rows, 'active': active, 'current': current,
            'configs': configs, 'main': main}


def _collapsed(row, key, configs):
    return _collapse_for(
        {cfg: (row['arms'][cfg][key] if isinstance(row['arms'][cfg][key], str)
               else _yes(row['arms'][cfg][key])) for cfg in configs}, configs)


def build_workbook(data, out, *, active_run, current_run, active_manifest,
                   current_manifest, active_cassette, current_cassette):
    rows = data['rows']
    configs, n_cfg = data['configs'], len(data['configs'])
    wb = Workbook()
    ws = wb.active
    ws.title = '对照表'
    thin = Side(style='thin', color='BBBBBB')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    ws.append(HEADERS)
    for j in range(1, len(HEADERS) + 1):
        c = ws.cell(1, j)
        c.fill = PatternFill('solid', fgColor='DDEBF7')
        c.font = Font(bold=True)
        c.border = border
        c.alignment = Alignment(wrap_text=True, vertical='center', horizontal='center')

    def by_cfg(key, render):
        return _collapse_for({cfg: render(row['arms'][cfg]) for cfg in configs}, configs)

    for row in rows:
        case = row['case']
        ws.append([
            case['id'], case.get('q'), case['question'], _names(row['gold']),
            case.get('fixed_sql') or '', '是' if row['delivered'] else '否',
            by_cfg('active_last', lambda a: _names(a['active_last'])),
            by_cfg('selected', lambda a: _names(a['selected'])),
            by_cfg('reasons', lambda a: '; '.join(
                f'{k}: {v}' for k, v in sorted(a['reasons'].items())) or '∅'),
            by_cfg('current_last', lambda a: _names(a['current_last'])),
            _collapsed(row, 'strict_active', configs), _collapsed(row, 'strict_current', configs),
            _collapsed(row, 'loose_active', configs), _collapsed(row, 'loose_current', configs),
            _collapsed(row, 'change', configs),
            by_cfg('call_status', lambda a: a['call_status'].get('select', _MISS)
                   + ' / ' + a['call_status'].get('generate', _MISS)),
            _collapsed(row, 'parse_status', configs),
            '; '.join(row['notes']), '', '',
        ])
    for r in ws.iter_rows(min_row=2, max_row=1 + len(rows), max_col=len(HEADERS)):
        for c in r:
            c.border = border
            c.alignment = Alignment(wrap_text=True, vertical='top')
    for j, w in enumerate([12, 9, 40, 30, 50, 10, 32, 30, 45, 32,
                           13, 13, 13, 13, 12, 20, 16, 46, 18, 24], 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = 'A2'
    ws.row_dimensions[1].height = 30

    info = wb.create_sheet('说明')
    a, c = active_manifest, current_manifest
    fa = _cassette_facts(active_cassette)
    fc = _cassette_facts(current_cassette)
    lines = [
        ['现役 run-id', a.get('run_id', '')],
        ['本轮 run-id', c.get('run_id', '')],
        ['现役 configs / 本轮 configs',
         f'{a.get("configs", [])} / {c.get("configs", [])}'],
        ['实际档集合 / 主档',
         f'{"/".join(configs)}（{n_cfg} 档，两臂 manifest.configs 交集）/ {data["main"]}'],
        ['现役 options', json.dumps(a.get('options', {}), ensure_ascii=False, sort_keys=True)],
        ['本轮 options', json.dumps(c.get('options', {}), ensure_ascii=False, sort_keys=True)],
        ['现役 model / temperature', f'{a.get("model", "")} / {a.get("temperature", "")}'],
        ['本轮 model / temperature', f'{c.get("model", "")} / {c.get("temperature", "")}'],
        ['cases_sha256(现役/本轮)', f'{a.get("cases_sha256", "")} / {c.get("cases_sha256", "")}'],
        ['prompts_sha256(现役/本轮)',
         f'{a.get("prompts_sha256", "")} / {c.get("prompts_sha256", "")}'],
        ['semantic_root_sha256(现役/本轮)',
         f'{a.get("semantic_root_sha256", "")} / {c.get("semantic_root_sha256", "")}'],
        ['现役磁带调用(角色)', json.dumps(fa.get('roles', {}), ensure_ascii=False)],
        ['本轮磁带调用(角色)', json.dumps(fc.get('roles', {}), ensure_ascii=False)],
        ['本轮磁带参数(唯一值)', json.dumps(fc.get('param_values', {}), ensure_ascii=False)],
        [],
        ['一、本表是什么', f'两次录制的原始材料,按题组织共 {len(rows)} 行,供人工逐题阅卷。'],
        ['', '不含自动判分、总分、通过率或达标线;「人工判断」「备注」两列留白。'],
        ['', f'实际档集合（{"/".join(configs)}，{n_cfg} 档）由两臂 manifest.configs 交集决定；'
             '档间一致写单值、不一致按档分行,不增行数,不把档数当独立样本数。'],
        [],
        ['二、口径', '严格 = 末轮表集合 == gold;宽松 = gold ⊆ 末轮表集合;'
                     '表集合用 es2_metrics._last_tables()(sqlglot, read=hive)。'],
        ['', '送达 = gold ⊆ trace["context_models"](现役臂的检索表集合,两臂共用输入)。'],
        ['', '变化(严格):现役未命中→本轮命中 = 救回;反之 = 修坏;其余 = 不变。'],
        ['', '异常 / 截断 / 解析失败 / 抛错如实记题号,占一行、按未命中入分母,不重试、不补样本。'],
        [],
        ['三、两轮臂新增字段', '第一轮选表 / 理由 / 调用状态 / 解析状态来自 trace["table_selection"];'
                              '末轮 SQL 仍在 rounds[-1],既有字段含义不变。'],
        ['', '第一轮 prompt 是现役 generate prompt 只改末句;第二轮只给选中表的完整上下文。'],
        ['', 'select / generate 的 Call 与档无关(config 恒为 None、round 恒为 1),'
             '档数只影响修复轮;不把跨档共享当成多余调用。'],
        [],
        ['四、边界', '单次成对描述性对照;温度 0、单模型单端点、无重复录制、无置信区间;'
                     '不作因果结论,不等于架构上线后的分数。'],
        ['', '复核表与报告都落在 docs/,库文件与敏感配置不提交进仓库。'],
    ]
    for item in lines:
        info.append(item)
    info.column_dimensions['A'].width = 34
    info.column_dimensions['B'].width = 115
    for r in info.iter_rows(min_row=1, max_row=info.max_row, max_col=2):
        for cell in r:
            cell.alignment = Alignment(wrap_text=True, vertical='top')
    wb.save(out)


def _counts(rows, cfg, *, key):
    active_key = 'strict_active' if key == 'strict' else 'loose_active'
    current_key = 'strict_current' if key == 'strict' else 'loose_current'
    saved = [row['case']['id'] for row in rows
             if not row['arms'][cfg][active_key] and row['arms'][cfg][current_key]]
    broken = [row['case']['id'] for row in rows
              if row['arms'][cfg][active_key] and not row['arms'][cfg][current_key]]
    return {
        'active': sum(row['arms'][cfg][active_key] for row in rows),
        'current': sum(row['arms'][cfg][current_key] for row in rows),
        'saved': saved, 'broken': broken,
        'unchanged': len(rows) - len(saved) - len(broken),
        'net': len(saved) - len(broken),
    }


def _table_counts(rows, arm_key, cfg):
    missed = collections.Counter()
    wrong = collections.Counter()
    for row in rows:
        tables = row['arms'][cfg][f'{arm_key}_last']
        missed.update(row['gold'] - tables)
        wrong.update(tables - row['gold'])
    return missed, wrong


def _groups(rows, main):
    """以现役主档为准的四组互斥分层,纯事实,不判分。"""
    out = {name: [] for name in ('送达但选错表(靶子)', '未送达', '仅宽松命中', '严格命中(其余)')}
    for row in rows:
        arm = row['arms'][main]
        if not row['delivered']:
            out['未送达'].append(row)
        elif not arm['loose_active']:
            out['送达但选错表(靶子)'].append(row)
        elif not arm['strict_active']:
            out['仅宽松命中'].append(row)
        else:
            out['严格命中(其余)'].append(row)
    return out


def _rate(n, d):
    return f'{n}/{d}（{n / d:.1%}）' if d else 'n/a'


def build_report(data, *, active_run, current_run, active_manifest, current_manifest,
                 active_cassette, current_cassette) -> str:
    rows, n = data['rows'], len(data['rows'])
    configs, main, n_cfg = data['configs'], data['main'], len(data['configs'])
    shown, main_note = '/'.join(configs) or '∅', f'主档 {main}'
    a, c = active_manifest, current_manifest
    fa, fc = _cassette_facts(active_cassette), _cassette_facts(current_cassette)
    lines = [
        '# 两轮生成（显式选表 → 写 SQL）成对描述性对照报告', '',
        f'- 现役臂：`{a.get("run_id", active_run)}`；本轮臂：`{c.get("run_id", current_run)}`',
        f'- 题量（分母）：{n} 题；实际档集合 `{shown}`（{n_cfg} 档，两臂 '
        '`manifest.configs` 交集），' + main_note + '。'
        f'generate / select 的磁带记录跨档共用（Call 的 config 恒为 None、round 恒为 1），'
        + (f'不是 {n_cfg} 倍独立样本。' if n_cfg > 1
           else '单档录制不构成跨档独立样本。'),
        '- 口径：严格 = 末轮表集合 == gold；宽松 = gold ⊆ 末轮表集合；'
        '送达 = gold ⊆ `context_models`；表集合解自 `es2_metrics._last_tables()`。',
        '',
        '## 0. 结论与边界', '',
        '本报告是一次**单次成对描述性对照**：同一批 cases / gold / 检索输入 / 模型 / 端点 / '
        '温度 / top_p / max_tokens / thinking-off / 反馈配置，唯一差异是一轮生成 vs 两轮生成。',
        '两轮臂第二轮上下文与第一轮选表结果属于该臂本身，随开关变化，§2 以机器证据披露。',
        '对照只在实际档集合（两臂 `manifest.configs` 交集）上做，交集外的档不参与读数；'
        '不把不存在的档目录当空结果计入。',
        '不作因果结论、不做显著性检验、不出加权总分、不设达标线；'
        '不因分数好看或难看调 prompt / 检索 / 达标线。', '',
        '## 1. 两臂输入与 manifest 逐项对比', '',
        '| 项 | 现役 | 本轮 |', '|---|---|---|',
    ]
    differing = []
    for key in sorted(set(a) | set(c)):
        if key == 'mode':
            continue
        va, vc = a.get(key), c.get(key)
        lines.append(f'| `{key}` | `{json.dumps(va, ensure_ascii=False, sort_keys=True)}` '
                     f'| `{json.dumps(vc, ensure_ascii=False, sort_keys=True)}` |')
        if va != vc:
            differing.append(key)
    lines += [
        '',
        f'差异字段：{", ".join("`" + k + "`" for k in differing) or "（无）"}。'
        '预期差异为 `run_id` / `cassette_sha256` / `configs`（本次录制的档集合）/ '
        '`options`（`two_round`）；这里只陈列事实，不设自动通过判定。', '',
        '## 2. 机器证据（调用与解析）', '',
        '| 项 | 现役 | 本轮 |', '|---|---|---|',
        f'| 磁带行数 | {fa.get("lines", 0)} | {fc.get("lines", 0)} |',
        f'| 角色分布 | {json.dumps(fa.get("roles", {}), ensure_ascii=False)} '
        f'| {json.dumps(fc.get("roles", {}), ensure_ascii=False)} |',
        f'| round 分布 | {json.dumps(fa.get("rounds", {}), ensure_ascii=False)} '
        f'| {json.dumps(fc.get("rounds", {}), ensure_ascii=False)} |',
        f'| 参数唯一值数 | {json.dumps(fa.get("param_unique_counts", {}), ensure_ascii=False)} '
        f'| {json.dumps(fc.get("param_unique_counts", {}), ensure_ascii=False)} |',
        '',
        '本轮 `model/temperature/top_p/max_tokens/disable_thinking` 唯一值：'
        f'`{json.dumps(fc.get("param_values", {}), ensure_ascii=False)}`'
        '（与现役臂逐项核对见上表参数唯一值数；这些字段不进磁带 key）。',
        '每题两轮各一次调用：`select` 每题记数分布 = '
        f'`{len(fc.get("per_case_select", {}))}` 个题号、'
        f'取值集合 `{sorted(set(fc.get("per_case_select", {}).values()))}`；'
        '`generate`(round 1) 同理 = '
        f'`{len(fc.get("per_case_generate", {}))}` 个题号、'
        f'取值集合 `{sorted(set(fc.get("per_case_generate", {}).values()))}`。',
        '修复轮次沿用现有逻辑（反馈配置不变），调用数如实记在上表角色分布里；'
        'select / generate 的 Call 与档无关（档集合不减这 396 次调用），'
        '档数只影响 repair（按档分 key）；不重试、不补样本、不重复录制。', '',
        '## 3. 全量 strict / loose 与成对变化', '',
        '「变化」「救回 − 修坏」一律按**严格命中**定义；宽松命中另附计数。'
        '分母恒为题数，缺 trace / 异常按未命中计。',
        f'实际档集合：`{shown}`（{n_cfg} 档）；{main_note}。', '',
        '| 档 | 严格(现役) | 严格(本轮) | 宽松(现役) | 宽松(本轮) | '
        '救回 | 修坏 | 不变 | 净变化 = 救回 − 修坏 |',
        '|---|---|---|---|---|---|---|---|---|',
    ]
    for cfg in configs:
        strict, loose = _counts(rows, cfg, key='strict'), _counts(rows, cfg, key='loose')
        lines.append(
            f'| {cfg} | {_rate(strict["active"], n)} | {_rate(strict["current"], n)} '
            f'| {_rate(loose["active"], n)} | {_rate(loose["current"], n)} '
            f'| {len(strict["saved"])} | {len(strict["broken"])} | {strict["unchanged"]} '
            f'| {strict["net"]:+d} |')
    lines += ['', '宽松命中口径下的成对变化（同一净差公式）：', '',
              '| 档 | 救回 | 修坏 | 不变 | 净变化 |', '|---|---|---|---|---|']
    for cfg in configs:
        cts = _counts(rows, cfg, key='loose')
        lines.append(f'| {cfg} | {len(cts["saved"])} | {len(cts["broken"])} '
                     f'| {cts["unchanged"]} | {cts["net"]:+d} |')
    for cfg in configs:
        cts = _counts(rows, cfg, key='strict')
        lines += ['', f'- {cfg} 档救回题号（{len(cts["saved"])}）：'
                  f'{", ".join(cts["saved"]) or "（无）"}',
                  f'- {cfg} 档修坏题号（{len(cts["broken"])}）：'
                  f'{", ".join(cts["broken"]) or "（无）"}']
    if n_cfg > 1:
        # 按实际档集合求一致:两臂在实际档集合内末轮表集合各自一致才算塌缩。
        collapsed = [row for row in rows
                     if all(len({tuple(sorted(row['arms'][cfg][f'{arm}_last']))
                                 for cfg in configs}) == 1
                            for arm in ('active', 'current'))]
        lines += ['',
                  f'题级塌缩：两臂在 `{shown}`（{n_cfg} 档）末轮表集合各自一致的题共 '
                  f'{len(collapsed)}/{n}；这些题的严格/宽松读数用主档 {main} 代表，'
                  '不把档数相加当独立样本。',
                  f'- 塌缩题：严格(现役) '
                  f'{_rate(sum(r["arms"][main]["strict_active"] for r in collapsed), len(collapsed))}；'
                  f'严格(本轮) '
                  f'{_rate(sum(r["arms"][main]["strict_current"] for r in collapsed), len(collapsed))}；'
                  f'宽松(现役) '
                  f'{_rate(sum(r["arms"][main]["loose_active"] for r in collapsed), len(collapsed))}；'
                  f'宽松(本轮) '
                  f'{_rate(sum(r["arms"][main]["loose_current"] for r in collapsed), len(collapsed))}',
                  f'- 未塌缩题号（{n - len(collapsed)}）：'
                  f'{", ".join(r["case"]["id"] for r in rows if r not in collapsed) or "（无）"}',
                  '']
    else:
        lines += ['', f'题级塌缩：单档录制（`{shown}`），无跨档塌缩这一事实；'
                  '不计算跨档一致题数与塌缩题读数。', '']
    lines += ['注意：`es2_metrics.compute()["net"]` 是「末轮 − 首轮」的修复净收益，'
              '与本报告的「救回 − 修坏」不是同一个量，两者不可混用。', '']
    return '\n'.join(lines) + '\n'.join(
        _later_sections(rows, n, fa, fc, configs, main)) + '\n'


def _later_sections(rows, n, fa, fc, configs, main):
    """§4 分层 / §5 表计数 / §6 异常 / §7 口径与边界。"""
    n_cfg = len(configs)
    groups = _groups(rows, main)
    lines = ['## 4. 「gold 送达但选错表」那一层与其它状态分层', '',
             f'分层以**现役主档 {main}**为准，四组互斥，纯事实计数；不引入关键词分类或达标线。', '',
             f'| 分层 | 题数 | 严格(现役 {main}) | 严格(本轮 {main}) | '
             f'宽松(现役 {main}) | 宽松(本轮 {main}) '
             f'| 救回({main}) | 修坏({main}) |', '|---|---|---|---|---|---|---|---|']
    for name, group in groups.items():
        d = len(group)
        cts = _counts(group, main, key='strict')
        lines.append(
            f'| {name} | {d} | {sum(r["arms"][main]["strict_active"] for r in group)} '
            f'| {sum(r["arms"][main]["strict_current"] for r in group)} '
            f'| {sum(r["arms"][main]["loose_active"] for r in group)} '
            f'| {sum(r["arms"][main]["loose_current"] for r in group)} '
            f'| {len(cts["saved"])} | {len(cts["broken"])} |')
    target = groups['送达但选错表(靶子)']
    one = [r for r in target if len(r['gold']) == 1]
    multi = [r for r in target if len(r['gold']) >= 2]
    lines += [
        '',
        f'靶子内按 gold 表数的纯事实分层：1 张表 {len(one)} 题、≥2 张表 {len(multi)} 题；'
        f'其中本轮 {main} 档严格命中 '
        f'{sum(r["arms"][main]["strict_current"] for r in target)} 题、'
        f'宽松命中 {sum(r["arms"][main]["loose_current"] for r in target)} 题。',
        f'- 靶子题号（{len(target)}）：{", ".join(r["case"]["id"] for r in target) or "（无）"}',
        f'- 未送达题号（{len(groups["未送达"])}）：'
        f'{", ".join(r["case"]["id"] for r in groups["未送达"]) or "（无）"}',
        f'- 仅宽松命中题号（{len(groups["仅宽松命中"])}）：'
        f'{", ".join(r["case"]["id"] for r in groups["仅宽松命中"]) or "（无）"}',
        '', '## 5. 被漏最多的 gold 表 / 最常被错选的表', '',
        f'按题在主档 {main} 计一次（`gold − 末轮表` = 漏掉；`末轮表 − gold` = 错选），'
        '两臂并列，不乘档数、不做归一。', '',
        '| 侧 | 现役 Top10(表:次数) | 本轮 Top10(表:次数) |', '|---|---|---|',
    ]
    ma, mc = _table_counts(rows, 'active', main), _table_counts(rows, 'current', main)
    for label, index in (('漏掉的 gold 表', 0), ('错选的表', 1)):
        left = '; '.join(f'{name}:{cnt}' for name, cnt in ma[index].most_common(10)) or '（无）'
        right = '; '.join(f'{name}:{cnt}' for name, cnt in mc[index].most_common(10)) or '（无）'
        lines.append(f'| {label} | {left} | {right} |')
    lines += [
        '',
        f'现役漏表总次数 {sum(ma[0].values())}、错选总次数 {sum(ma[1].values())}；'
        f'本轮漏表总次数 {sum(mc[0].values())}、错选总次数 {sum(mc[1].values())}。',
        f'典型表集合差异示例（{main} 档前 3 题）：'
        + '; '.join(f'{r["case"]["id"]}: {table_diff(r["gold"], r["arms"][main]["active_last"])}'
                    f' → {table_diff(r["gold"], r["arms"][main]["current_last"])}'
                   for r in rows[:3]),
        '', '## 6. 异常 / 截断 / 解析失败 / 抛错', '',
    ]
    parse = collections.Counter()
    calls = collections.Counter()
    bad_ids = []
    for row in rows:
        for cfg in configs:
            arm = row['arms'][cfg]
            parse[str(arm['parse_status'])] += 1
            for role, value in arm['call_status'].items():
                calls[f'{role}:{value}'] += 1
        if row['notes']:
            bad_ids.append(row['case']['id'])
    lines += [
        f'- 解析状态分布（题 × 实际 {n_cfg} 档）：'
        f'`{json.dumps(dict(parse), ensure_ascii=False, sort_keys=True)}`',
        f'- 调用状态分布（题 × 实际 {n_cfg} 档 × 角色）：'
        f'`{json.dumps(dict(calls), ensure_ascii=False, sort_keys=True)}`',
        f'- 带异常备注的题（{len(bad_ids)}）：{", ".join(bad_ids) or "（无）"}',
        '- 异常逐题全文见复核表「异常备注」列；缺 trace / 空回答 / 截断 / 解析失败 / '
        '调用抛错都占一行、按未命中入分母，不重试、不补样本。',
        '- 已知边界：record 模式真调用抛错时不落磁带行，该臂自身 replay 会对该 key 报 '
        '`CassetteMiss`；本轮不改磁带语义，按题号如实记录。',
        '', '## 7. 口径与边界', '',
        '- 单次成对描述性对照：温度 0、单模型单端点、两轮各一次调用、修复轮按现有逻辑；'
        f'实际档集合 `{"/".join(configs)}`（{n_cfg} 档）来自两臂 `manifest.configs` 交集；'
        '无重复录制、无置信区间、无统计显著性检验、无因果结论。',
        '- select / generate 的 Call 的 config 恒为 None、round 恒为 1，磁带 key 不含 config：'
        '录 1 档还是全档，这 198 + 198 = 396 次调用不变；档数只影响 repair（按档分 key）。',
        '- 严格 / 宽松命中只描述「末轮 SQL 解出的表集合与 gold 的关系」，'
        '不等于执行结果正确；执行等价判据的逐题结果另见 `docs/es2_两轮执行等价逐题结果.md`，'
        '不写回 `trace["grade"]`、不进 prompt / 磁带 key。',
        '- 本轮不新增自动化判分、等价归一判据、加权总分或达标线；'
        '人工复核表的「人工判断」「备注」两列留白。',
        '- 复核表与本报告落 `docs/`；库文件与敏感配置不提交进仓库。',
        '- 第一轮 prompt 只改现役 generate prompt 的末句任务指令；首段仍写'
        '「请只输出一条 Hive SELECT 语句」，这是「前文逐字节不变」硬约束的必然结果，'
        '以解析状态与异常备注如实呈现，不为此微调 prompt。',
        '',
    ]
    return lines


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='两轮生成成对复核表与描述性对照报告')
    p.add_argument('--cases', default='cases/es2_official.20261214.json')
    p.add_argument('--active-run', required=True)
    p.add_argument('--current-run', required=True)
    p.add_argument('--active-cassette', default=None)
    p.add_argument('--current-cassette', default=None)
    p.add_argument('--out-review', default='docs/es2_两轮成对复核表.xlsx')
    p.add_argument('--out-report', default='docs/es2_两轮成对对照报告.md')
    a = p.parse_args(argv)
    for path in (a.active_run, a.current_run):
        if not Path(path).is_dir():
            raise SystemExit(f'缺 run 目录: {path}')
    cases = _json(a.cases)
    active_cassette = a.active_cassette or f'cassettes/{Path(a.active_run).name}.jsonl'
    current_cassette = a.current_cassette or f'cassettes/{Path(a.current_run).name}.jsonl'
    am, cm = _manifest(a.active_run), _manifest(a.current_run)
    data = collect(cases, a.active_run, a.current_run)
    build_workbook(data, a.out_review, active_run=a.active_run, current_run=a.current_run,
                   active_manifest=am, current_manifest=cm,
                   active_cassette=active_cassette, current_cassette=current_cassette)
    report = build_report(data, active_run=a.active_run, current_run=a.current_run,
                          active_manifest=am, current_manifest=cm,
                          active_cassette=active_cassette, current_cassette=current_cassette)
    Path(a.out_report).write_text(report, encoding='utf-8')
    print(json.dumps({'rows': len(data['rows']), 'configs': list(data['configs']),
                      'main': data['main'], 'review': a.out_review,
                      'report': a.out_report}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""把 run_check 的结果渲染成按题组织的 markdown 说明。"""
from __future__ import annotations

_DISC = {'discriminating': '有区分度', 'nondiscriminating': '怎么写都对',
         'undetermined': '无法判定', 'golden_cannot_run': 'gold 跑不动'}


def _safe(value) -> str:
    """把可能含换行 / `|` / 反引号的原因压成一行 markdown 安全文本。"""
    return ' '.join(str(value).split()).replace('`', "'").replace('|', '\\|')


def _example_lines(result: dict) -> list[str]:
    if not result.get('example_md'):
        return ['（本轮没有命中样例；见 §2）' if result.get('run_id')
                else '（未给 run，仅 gold + 区分度；见 §2）']
    rows = result.get('example_rows') or {}
    cap = rows.get('cap', 10)
    gold, model = rows.get('gold') or [], rows.get('model') or []
    gold_total, model_total = rows.get('gold_total', len(gold)), rows.get('model_total', len(model))
    lines = [result['example_md'], '',
             f'两边结果（原始值 repr、按 repr 排序后展示，最多 {cap} 行；判定口径见下行）：',
             '口径：比的是行多重集，忽略行序与列名/别名；按位置对齐列、数值归一、NULL 用哨兵。']
    if gold == model and not rows.get('gold_error') and not rows.get('model_error'):
        lines.append(f'- 两边展示值一致（共 {gold_total} 行，展示 {len(gold)} 行）：')
        lines += [f'  - `{_safe(r)}`' for r in gold] or ['  - （无行）']
    else:
        for label, items, total, err in (('gold', gold, gold_total, rows.get('gold_error')),
                                         ('模型', model, model_total, rows.get('model_error'))):
            lines.append(f'- {label}（共 {total} 行，展示 {len(items)} 行）：')
            lines += [f'  - `{_safe(r)}`' for r in items] or ['  - （无行）']
            if err:
                lines.append(f'  - 结果读取失败：{_safe(err)}')
    truncated = gold_total > len(gold) or model_total > len(model)
    lines.append(f'- 截断说明：上限 {cap} 行/侧；gold {len(gold)}/{gold_total}、'
                 f'模型 {len(model)}/{model_total}'
                 + ('（已截断）' if truncated else '（未截断）'))
    return lines


def _cannot_run_lines(result: dict) -> list[str]:
    lines = []
    for case in result['cases']:
        cid = case['case_id']
        if case['golden']['status'] == 'cannot_run':
            lines.append(f'- `{cid}` / gold：{_safe(case["golden"].get("reason", ""))}')
        for obs in case['observations']:
            verdict = obs['exec_equiv']
            if verdict['status'] == 'cannot_run':
                lines.append(f'- `{cid}` / `{obs["config"]}`：{_safe(verdict.get("reason", ""))}')
        for name, reason in case['discrimination'].get('probes_cannot', []):
            lines.append(f'- `{cid}` / 探针 `{name}`：{_safe(reason)}')
    if lines:
        return lines
    if any(c['observations'] for c in result['cases']):
        return ['（本轮无 cannot_run；gold、观测与探针全部跑通。）']
    return ['（本轮无 cannot_run；未给 run，仅 gold 与探针已跑。）']


def build_report(result: dict) -> str:
    cases = result['cases']
    summary = result['summary']
    lines = [
        '# 执行等价判据说明（exec_equiv）',
        '',
        f'> 题数：{len(cases)}（首批范围：{", ".join(result["scope"])}）；'
        f'run：{result.get("run_id") or "（未给 run，仅 gold + 区分度）"}',
        '> 纯离线：跑 DuckDB 不调 LLM，不进 prompt / 磁带 key / trace；'
        '不改 gold / prompt / 检索，不覆盖 t3.judge() 与 key_elements。',
        '',
        '## 1. 口径',
        '',
        '| 项 | 裁定 |',
        '| --- | --- |',
        '| 三档 | `match` / `mismatch` / `cannot_run` |',
        '| 比什么 | 列数不等即 mismatch；否则行多重集 + 位置对齐列，忽略列名/别名、忽略行序、'
        '数值归一（round(float,9)）、NULL 用哨兵 |',
        '| 区分度 | 探针（broken_sql + AST 扰动）任一结果 ≠ gold → 有区分度；'
        '全相等 → 怎么写都对；全跑不动 → 无法判定 |',
        '',
        '## 2. 逐题结果',
        '',
        '| 题 | gold | 观测（config: exec_equiv） | 区分度 | 命中探针 |',
        '| --- | --- | --- | --- | --- |',
    ]
    for case in cases:
        obs = '；'.join(f'{o["config"]}:{o["exec_equiv"]["status"]}'
                        for o in case['observations']) or '—'
        disc = case['discrimination']
        lines.append(
            f'| `{case["case_id"]}` | {case["golden"]["status"]} | {obs} | '
            f'{_DISC.get(disc["category"], disc["category"])} | '
            f'{", ".join(disc["probes_hit"]) or "—"} |')
    lines += [
        '',
        '## 3. 计数',
        '',
        f'- 三档：match {summary["match"]} / mismatch {summary["mismatch"]} / '
        f'cannot_run {summary["cannot_run"]}（共 {summary["observations"]} 观测）',
        f'- 数据有区分度 {summary["discriminating"]} 题；'
        f'怎么写都对 {summary["nondiscriminating"]} 题；'
        f'无法判定 {summary["undetermined"]} 题',
        '',
        '## 4. 「写法不同、结果一致」的实例',
        '',
    ]
    lines += _example_lines(result)
    lines += [
        '',
        '## 5. 边界',
        '',
        '- 解决「写法不同但结果同」的假阴性；解决不了 gold 本身选错表/写错逻辑'
        '（gold 与模型都错时仍会 match）。',
        '- 样本是人造的，不等于生产库真实分布；据此的等价率只在「这套数据上」成立。',
        '- 不替代人工校验，只把「跑一下看看」自动化；人工盯 mismatch 与 cannot_run。',
        '',
        '## 6. cannot_run 清单与原因',
        '',
        '本节列出 gold、各配置观测与区分度探针的跑不动原因；条目数不等于 §3 的观测计数。',
        '',
    ]
    lines += _cannot_run_lines(result)
    lines += ['']
    return '\n'.join(lines)

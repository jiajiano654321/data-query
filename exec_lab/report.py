"""把 run_check 的结果渲染成按题组织的 markdown 说明。"""
from __future__ import annotations

_TIER = {'match': 'match', 'mismatch': 'mismatch', 'cannot_run': 'cannot_run'}
_DISC = {'discriminating': '有区分度', 'nondiscriminating': '怎么写都对',
         'undetermined': '无法判定', 'golden_cannot_run': 'gold 跑不动'}


def _pct(part, whole):
    return 'n/a' if not whole else f'{part / whole * 100:.1f}%'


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
        result.get('example_md') or '（未给 run，或本轮没有命中样例；见 §2）',
        '',
        '## 5. 边界',
        '',
        '- 解决「写法不同但结果同」的假阴性；解决不了 gold 本身选错表/写错逻辑'
        '（gold 与模型都错时仍会 match）。',
        '- 样本是人造的，不等于生产库真实分布；据此的等价率只在«这套数据上»成立。',
        '- 不替代人工校验，只把「跑一下看看」自动化；人工盯 mismatch 与 cannot_run。',
        '',
    ]
    return '\n'.join(lines)

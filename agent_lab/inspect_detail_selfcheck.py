# agent_lab/inspect_detail_selfcheck.py
# ---------------------------------------------------------------------------
# inspect_table(detail=brief/full) 单变量改造的离线自检：只验判据 1、2。
#
# 离线：只调 load_layer / load_metadata / render_rich_context / dispatch，
# 不联网、不调 LLM、不跑 agent 循环、不写磁带/trace、不产出分数结论。
# 用法：PYTHONDONTWRITEBYTECODE=1 python -m agent_lab.inspect_detail_selfcheck
#
# 差异一律报出表名与样例；任何一张表不通过就停，不往下走。
# ---------------------------------------------------------------------------
from __future__ import annotations

import json
import sys

from repair_lab.cases import render_rich_context
from repair_lab.metadata import load_metadata
from sql_compiler.layer import load_layer

from .tools import ROOT, Context, dispatch

# 真题的表：E2-11 轨迹里看过的表、E2-11 的 gold 表，另取列数不同的 gold 表。
TABLES = ('ads_szlm_statis_vendor_mi',    # E2-11 轨迹
          'dwd_device_history_track_di',  # E2-11 gold
          'dim_did_info_kudu',            # E2-11 gold
          'dws_did_install_app_mi',
          'dwd_ip_risk_score_di',
          'dwd_aoi_info')
TOP_KEYS = {'table', 'description', 'core_scene', 'columns'}
COL_KEYS = {'name', 'type', 'description'}
# 目录页不许出现的字段标签（只查键/标签，不查字段值里的字眼：列说明是原样搬来的）。
FORBIDDEN_LABELS = ('样本值', '枚举值', '库内取值', '主键', '分区', '业务规则',
                    'score', 'rank', 'gold', 'candidates', 'bridges', 'rules')
# 「brief 明显短于 full」的判定：目录页只能取现成字段子集且字段值必须原样，
# 缩短幅度有上限；这里按至少短 15% 判定，并逐表打印实际比例，不藏着。
MAX_RATIO = 0.85


def _checks(table: str, ctx: Context) -> tuple[dict, list[dict]]:
    """一张表的判据 1、2；返回检查项明细与差异样例。"""
    failures: list[dict] = []

    def bad(where: str, sample: dict) -> None:
        failures.append({'table': table, 'where': where, 'sample': sample})

    obs_default = dispatch({'type': 'inspect_table', 'table': table}, ctx)
    obs_full = dispatch({'type': 'inspect_table', 'table': table,
                         'detail': 'full'}, ctx)
    obs_brief = dispatch({'type': 'inspect_table', 'table': table,
                          'detail': 'brief'}, ctx)
    ref = render_rich_context(ctx.layer, [table], ctx.metadata,
                              include_rules=False)
    ref_lines = ref.splitlines()
    checks = {
        '缺省等于_full': obs_default == obs_full,
        'full_等于_render_rich_context_逐字节': obs_full == ref,
        'brief_单行': '\n' not in obs_brief and '\r' not in obs_brief,
        'brief_明显短于_full': len(obs_brief) <= MAX_RATIO * len(ref),
        'full_可解析出表名': f'- model {table}' in ref_lines,
    }
    try:
        page = json.loads(obs_brief)
    except json.JSONDecodeError as exc:
        bad('brief 不可解析', {'error': str(exc), 'head': obs_brief[:160]})
        return checks, failures
    checks['brief_可解析且是对象'] = isinstance(page, dict)
    if not isinstance(page, dict):
        bad('brief 顶层形状', {'type': type(page).__name__})
        return checks, failures

    # 表名一致：brief 的 table 键 == 动作参数 == full 里的 model 行。
    checks['两者表名一致'] = page.get('table') == table
    checks['brief_键是现成字段子集'] = (set(page) <= TOP_KEYS
                                   and 'table' in page and 'columns' in page)
    items = page.get('columns')
    checks['列项键是现成字段子集'] = isinstance(items, list) and all(
        isinstance(c, dict) and set(c) <= COL_KEYS and 'name' in c for c in items)
    checks['目录页不含禁写字段'] = not any(
        any(label in key for label in FORBIDDEN_LABELS)
        for key in list(page) + [k for c in (items or [])
                                 if isinstance(c, dict) for k in c])
    if not checks['列项键是现成字段子集']:
        bad('目录页形状', {'failed': [k for k, v in checks.items() if not v],
                          'head': obs_brief[:300]})
        return checks, failures

    # 每个字段值都必须是现成 metadata 的原样子集，不重算、不改措辞。
    model = ctx.metadata.models.get(table)
    expected: dict = {'table': table}
    if model is not None:
        for key, value in (('description', model.description),
                           ('core_scene', model.core_scene)):
            if value:
                expected[key] = value
        expected['columns'] = [
            {k: v for k, v in (('name', name), ('type', col.type),
                               ('description', col.description)) if v}
            for name, col in ((n, model.columns[n]) for n in sorted(model.columns))
        ]
    else:
        expected['columns'] = []
    checks['brief_字段值等于现成_metadata_子集'] = page == expected

    # 逐字段到 full 的对应字段里找原样文本。
    if 'description' in page:
        checks['表说明在_full_原样出现'] = (
            f'  说明: {page["description"]}' in ref_lines)
    if 'core_scene' in page:
        checks['核心场景在_full_原样出现'] = (
            f'  核心场景: {page["core_scene"]}' in ref_lines)
    col_lines = [line for line in ref_lines if line.startswith('  列 ')]
    checks['列名与_full_同序同集合'] = (
        [c['name'] for c in items] ==
        [line.split('; ')[0][len('  列 '):] for line in col_lines])
    verbatim = len(items) == len(col_lines)
    for item, line in zip(items, col_lines):
        if f'  列 {item["name"]}' not in line:
            verbatim = False
        for key, label in (('type', '类型'), ('description', '说明')):
            if key in item and f'{label}: {item[key]}' not in line:
                verbatim = False
    checks['列级字段值在_full_原样出现'] = verbatim
    checks['brief_含_description_core_scene_列名_type_列说明'] = (
        'description' in page and 'core_scene' in page and bool(items)
        and all('type' in c and 'description' in c for c in items))

    bad_checks = [name for name, ok in checks.items() if not ok]
    if bad_checks:
        bad('判据不通过项', {'failed': bad_checks,
                           'brief_head': obs_brief[:300],
                           'full_head': ref[:300],
                           'page_head': {k: (v[:2] if isinstance(v, list) else v)
                                         for k, v in page.items()},
                           'expected_head': {k: (v[:2] if isinstance(v, list) else v)
                                             for k, v in expected.items()}})
    return checks, failures


def main() -> int:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    loaded = load_layer(ROOT / 'semantic_schema', dialect='hive')
    if loaded.errors or loaded.layer is None:
        raise RuntimeError('语义层加载失败')
    # 只为 inspect_table 装最小只读上下文：不建检索缓存、不挂库、不联网。
    ctx = Context(question='', layer=loaded.layer,
                  metadata=load_metadata(ROOT / 'semantic_schema'),
                  index=None, prior={}, con=None)

    ratios = []
    for table in TABLES:
        checks, failures = _checks(table, ctx)
        ref = render_rich_context(ctx.layer, [table], ctx.metadata,
                                  include_rules=False)
        brief = dispatch({'type': 'inspect_table', 'table': table,
                          'detail': 'brief'}, ctx)
        ratio = len(brief) / len(ref)
        ratios.append(ratio)
        print(f'{table}: 列数={len(ctx.metadata.models[table].columns)} '
              f'full={len(ref)} 字符 brief={len(brief)} 字符 '
              f'brief/full={ratio:.3f} '
              f'检查项={sum(checks.values())}/{len(checks)}')
        if failures:
            print('[FAIL] 自检不通过，停在这里，不往下走')
            for failure in failures[:10]:
                print('  差异样例: ' + json.dumps(failure, ensure_ascii=False,
                                                 default=str)[:900])
            return 1
        print('    通过: ' + ', '.join(name for name, ok in checks.items() if ok))

    # detail 取值与异常口径：非 brief/full 抛 ValueError；未知表两种档同样抛。
    try:
        dispatch({'type': 'inspect_table', 'table': TABLES[0], 'detail': 'x'}, ctx)
    except ValueError as exc:
        print(f'非法 detail 抛 ValueError: {str(exc)[:80]}')
    else:
        print('[FAIL] 非法 detail 未抛异常')
        return 1
    for detail in ('full', 'brief'):
        try:
            dispatch({'type': 'inspect_table', 'table': 'not_a_model',
                      'detail': detail}, ctx)
        except ValueError as exc:
            print(f'未知表 detail={detail} 抛 ValueError: {str(exc)[:80]}')
        else:
            print(f'[FAIL] 未知表 detail={detail} 未抛异常')
            return 1

    print(f'brief/full 区间 {min(ratios):.3f}~{max(ratios):.3f}'
          f'（判定阈值 ≤{MAX_RATIO}）')
    print('[OK] 判据 1（变量本身）、判据 2（基线同源）全部通过；'
          'detail 缺省 full 已验证；全程离线、无真实 LLM 调用、不跑 agent 循环。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

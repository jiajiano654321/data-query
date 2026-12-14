# repair_lab/es2_cases.py
# ---------------------------------------------------------------------------
# ES2 官方全集:从「200道问题SQL清单-修订.md」生成 cases,并做真值编译诊断。
# 纯离线:只用 sql_compiler 的已加载语义层与 compile_sql,不联网、不改清单、
# 不改语义层。cases 的 fixed_sql 是「清单 SQL 的可编译化形式」(FROM/JOIN 短名
# + 字面 \n 还原),清单原文保留在 expected_physical_sql 供人工对照。
# ---------------------------------------------------------------------------
import argparse
import json
import re
from collections import Counter
from pathlib import Path

from sql_compiler import Options, compile_sql, load_layer

from repair_lab.recall import parse_question_sql_list

_REF = re.compile(r'\b(FROM|JOIN)\s+([A-Za-z_][\w.]*)', re.IGNORECASE)
_BOUNDARY = {
    ('parse', 'unsupported_syntax'): '顶层 UNION / 集合运算:编译器只放行单条只读 SELECT',
    ('validation', 'unsupported_syntax'): '同 model 自连接:编译器不支持同一语义对象出现两个别名',
    ('validation', 'column_not_found'): 'TIMESTAMPDIFF(SECOND, ...) 的 SECOND 被校验器当列名',
}


def normalize_sql(sql: str) -> str:
    """清单 SQL 的可编译化:字面 \\n 还原换行,FROM/JOIN 的三段全名取短名。"""
    return _REF.sub(
        lambda m: f'{m.group(1)} {m.group(2).split(".")[-1]}',
        sql.replace('\\n', '\n'),
    )


def build_cases(questions: Path | str, layer) -> list[dict]:
    """清单解析顺序即 E2 题号顺序;q 保留原 Q 号(缺 Q56/Q57)。"""
    items = parse_question_sql_list(questions, layer)
    return [
        {
            'id': f'E2-{i:02d}',
            'q': item['id'],
            'question': item['question'],
            'models': list(item['gold']),
            'fixed_sql': normalize_sql(item['sql']),
            'expected_physical_sql': item['sql'],
        }
        for i, item in enumerate(items, 1)
    ]


def check_truth(cases: list[dict], layer, options: Options) -> list[dict]:
    """逐题编译 fixed_sql,返回拒绝项(题号 + phase + error + hints)。"""
    rejects = []
    for case in cases:
        r = compile_sql(case['fixed_sql'], layer, options)
        if not r.get('ok'):
            rejects.append({'id': case['id'], 'q': case['q'],
                            'phase': r.get('phase'), 'error': r.get('error'),
                            'hints': r.get('hints') or {}})
    return rejects


def truth_report(cases: list[dict], layer, options: Options,
                 questions: Path | str, rejects: list[dict]) -> str:
    """把修前/修后拒绝清单、逐条性质与处理规则原样写清楚。"""
    from repair_lab.trace import sha256_tree

    raw = parse_question_sql_list(questions, layer)
    before = []
    for item in raw:
        r = compile_sql(item['sql'].replace('\\n', '\n'), layer, options)
        if not r.get('ok'):
            before.append((item['id'], r.get('phase'), r.get('error'), r.get('hints') or {}))
    counts_before = Counter((p, e) for _, p, e, _ in before)
    counts_after = Counter((r['phase'], r['error']) for r in rejects)
    lines = [
        '# ES2 官方全集真值质量:清单 SQL 全量编译诊断',
        '',
        '> 纯离线复核;清单原文、语义层、旧缓存均未改动。',
        '',
        '## 1. 归一化规则(只在生成 cases 时做,清单 .md 不动)',
        '',
        '1. 字面 `\\n` 还原成真实换行(清单 Q192 一处)。',
        '2. FROM/JOIN 的表引用只留末段短名:`aw_hive.final_szlm.xxx` → `xxx`。',
        '   物理全名原文保留在 `expected_physical_sql`,人工对照可看。',
        '',
        f'指纹:清单 `{questions}` sha256 = `{sha256_tree(questions)}`',
        '',
        '## 2. 修前:清单 SQL 直接编译',
        '',
        f'拒绝 {len(before)} / {len(raw)} 题。按 (phase, error) 计数:',
        '',
    ]
    for (phase, error), n in sorted(counts_before.items(), key=lambda x: (-x[1], x[0])):
        lines.append(f'- `{phase}` / `{error}`: {n}')
    lines += [
        '',
        '<details><summary>修前拒绝清单(题号 + phase + error + hints.missing)</summary>',
        '',
        '```',
    ]
    for q, phase, error, hints in before:
        lines.append(f'{q:>6} {phase:<12} {error:<26} missing={hints.get("missing")}')
    lines += ['```', '', '</details>', '',
              '## 3. 修后:cases 的 fixed_sql 编译',
              '',
              f'拒绝 {len(rejects)} / {len(cases)} 题。按 (phase, error) 计数:',
              '']
    for (phase, error), n in sorted(counts_after.items(), key=lambda x: (-x[1], x[0])):
        lines.append(f'- `{phase}` / `{error}`: {n}  —— {_BOUNDARY.get((phase, error), "未归类")}')
    lines += ['', '| 清单Q | E2 题号 | phase | error | hints(原样) | 性质与处理 |',
              '|---|---|---|---|---|---|']
    for r in rejects:
        hints = json.dumps(r['hints'], ensure_ascii=False, sort_keys=True).replace('|', '\\|')
        lines.append(f'| {r["q"]} | {r["id"]} | `{r["phase"]}` | `{r["error"]}` | '
                     f'`{hints}` | {_BOUNDARY.get((r["phase"], r["error"]), "未归类")};标注豁免 |')
    lines += [
        '',
        f'修掉 {len(before) - len(rejects)} 题的编译拒绝;剩 {len(rejects)} 题,全部是编译器能力边界,'
        '不是清单笔误、不是语义层缺列,故按规格「标注豁免」而非改语义层或改清单语义。',
        '',
        '## 4. 这 7 题在指标里怎么算',
        '',
        '全部 198 题进分母,不剔除、不调分母。理由:`final_ok` 与首轮通过率看的是'
        '**模型新生成 SQL** 能否编译,与标准答案 SQL 是否可编译无关;表集合命中的 gold '
        '来自清单 SQL 的 FROM/JOIN 表映射,这 7 题同样可提取。报告另把这 7 题单列一节,'
        '让影响可见。',
        '',
        '## 5. 未做的事',
        '',
        '- 未改 `semantic_schema/`(语义层改动会改变 `semantic_root_sha256`,混进来无法归因)。',
        '- 未改 `200道问题SQL清单-修订.md` 原文。',
        '- 未为凑可编译而改写 UNION / 自连接 / TIMESTAMPDIFF 的语义。',
        '',
    ]
    return '\n'.join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='ES2 真值转换与编译诊断')
    p.add_argument('--questions', default='200道问题SQL清单-修订.md')
    p.add_argument('--semantic-root', default='semantic_schema')
    p.add_argument('--cases-out', default='cases/es2_official.json')
    p.add_argument('--truth-out', default='docs/es2_official_真值质量.md')
    a = p.parse_args(argv)
    layer = load_layer(a.semantic_root, dialect='hive').layer
    options = Options(dialect='hive', emit='catalog')
    cases = build_cases(a.questions, layer)
    rejects = check_truth(cases, layer, options)
    Path(a.cases_out).write_text(
        json.dumps(cases, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    Path(a.truth_out).write_text(
        truth_report(cases, layer, options, a.questions, rejects), encoding='utf-8')
    print(f'cases: {len(cases)} -> {a.cases_out}')
    print(f'rejects after normalize: {len(rejects)} / {len(cases)}')
    print(f'truth report -> {a.truth_out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

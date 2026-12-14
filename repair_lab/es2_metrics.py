# repair_lab/es2_metrics.py
# ---------------------------------------------------------------------------
# ES2 全量评测指标:只读 cases + traces/<run>/{A,B,C}/<id>.json,现场重算,
# 不联网、不判分、不做统计检验、不与旧批次比涨跌。
# ---------------------------------------------------------------------------
import argparse
import json
from pathlib import Path

from repair_lab.grading import extract_elements
from repair_lab.trace import sha256_tree

CONFIGS = ('A', 'B', 'C')


def load_traces(run_dir: Path | str) -> dict[str, dict[str, dict]]:
    root = Path(run_dir)
    out = {}
    for cfg in CONFIGS:
        out[cfg] = {
            p.stem: json.loads(p.read_text(encoding='utf-8'))
            for p in sorted((root / cfg).glob('*.json'))
        }
    return out


def _last_tables(trace: dict) -> set[str]:
    sql = trace['rounds'][-1]['sql']
    return set(extract_elements(sql)['tables'])


def compute(cases: list[dict], traces: dict[str, dict[str, dict]],
            exempt_q: set[str] | None = None) -> dict:
    """三组数字按题算,分母恒为 len(cases);exempt_q 只用于额外单列,不剔分母。"""
    exempt_q = exempt_q or set()
    result = {}
    for cfg, arm in traces.items():
        first_ok = final_ok = strict = loose = 0
        broken, exempt = [], {'n': 0, 'final_ok': 0, 'strict': 0, 'loose': 0}
        for case in cases:
            tr = arm.get(case['id'])
            if tr is None:
                continue
            f = bool(tr['rounds'][0]['compile']['ok'])
            l = bool(tr['final_ok'])
            tables = _last_tables(tr)
            gold = set(case['models'])
            s = tables == gold
            lo = gold <= tables
            first_ok += f
            final_ok += l
            strict += s
            loose += lo
            if f and not l:
                broken.append(case['id'])
            if case['q'] in exempt_q:
                exempt['n'] += 1
                exempt['final_ok'] += l
                exempt['strict'] += s
                exempt['loose'] += lo
        first_sqls = {
            cfg2: [arm2[c['id']]['rounds'][0]['sql'] for c in cases if c['id'] in arm2]
            for cfg2, arm2 in traces.items()
        }
        result[cfg] = {
            'n': len(cases), 'first_ok': first_ok, 'final_ok': final_ok,
            'net': final_ok - first_ok, 'broken': broken,
            'strict': strict, 'loose': loose, 'exempt': exempt,
            'first_identical': (len(set(map(tuple, first_sqls.values()))) == 1
                                if len(first_sqls) > 1 else None),
        }
    return result


def _rate(n: int, d: int) -> str:
    return f'{n}/{d}（{n / d:.1%}）' if d else 'n/a'


def build_report(cases, run_dir, metrics, *, cases_path, index_path,
                 questions_path, truth_path, run_id) -> str:
    manifest = json.loads((Path(run_dir) / 'manifest.json').read_text(encoding='utf-8'))
    lines = [
        '# ES2 官方全集全量评测报告（198 题 × A/B/C）',
        '',
        f'- run-id: `{run_id}`',
        f'- 题量: {len(cases)} 题(清单 Q1–Q200,缺 Q56/Q57);E2 题号连续编号,首轮 A/B/C 逐题相同。',
        '- 口径: 现役 select 档(`--context select --fair-context --value-domain-columns '
        '--rounds 4 --start generate`, `temperature=0.0`, `dialect=hive/emit=catalog`, '
        '未加 `--grade`)。',
        '',
        '## 0. 结论与边界',
        '',
        '本报告只给这把**新尺子**的第一次读数:三组数字 + 被修坏的题 + 表集合命中。',
        '`final_ok` 只证明「语法与语义层能对上」,不证明结果对;这个指标天然偏高。',
        '丢掉 T1–T4 判分锚点后,本轮测不出「修得对不对」,只能测「修到能编译」。',
        '',
        '## 1. 主指标:final_ok(题级,分母 198)',
        '',
        '| 档 | final_ok | 说明 |',
        '|---|---|---|',
    ]
    for cfg in CONFIGS:
        m = metrics[cfg]
        lines.append(f'| {cfg} | {_rate(m["final_ok"], m["n"])} | '
                     + ('主表口径(信息最全、最接近生产)' if cfg == 'C' else '对照') + ' |')
    lines += [
        '',
        '## 2. 首轮 vs 末轮(修复净收益)',
        '',
        '| 档 | 首轮通过 | 末轮通过 | 净收益 | 被修坏的题(首轮 ok、末轮不 ok) |',
        '|---|---|---|---|---|',
    ]
    for cfg in CONFIGS:
        m = metrics[cfg]
        lines.append(f'| {cfg} | {_rate(m["first_ok"], m["n"])} | {_rate(m["final_ok"], m["n"])} '
                     f'| {m["net"]:+d} 题 | '
                     f'{", ".join(m["broken"]) or "(无)"} |')
    lines += [
        '',
        '净收益 = 末轮 − 首轮(题数差)。「被修坏」逐题列出,不能只看净差值。',
        f'三档首轮 SQL 逐题相同:{"是" if metrics["C"]["first_identical"] else "否(异常,见备注)"}'
        '——generate 的磁带 key 不含 config,A/B/C 共一条 generate 记录,不能当 3 倍独立结果。',
        '',
        '## 3. 表集合命中(末轮 SQL vs gold,分母 198)',
        '',
        'gold 来自 `repair_lab.recall.parse_question_sql_list()`;解表用 '
        '`repair_lab.grading.extract_elements(sql)["tables"]`。严格 = 表集合完全相等;'
        '宽松 = gold ⊆ 末轮表集合。',
        '',
        '| 档 | 严格 | 宽松 |',
        '|---|---|---|',
    ]
    for cfg in CONFIGS:
        m = metrics[cfg]
        lines.append(f'| {cfg} | {_rate(m["strict"], m["n"])} | {_rate(m["loose"], m["n"])} |')
    lines += [
        '',
        '## 4. 与真值质量的交叉',
        '',
        '清单 SQL 归一化后仍有 7 题编译不过(编译器能力边界,详见 '
        f'`{truth_path}`)。本轮**全部 198 题进分母**,一题不剔;这 7 题单列如下,'
        '影响可见。',
        '',
        '| 档 | 7 题里 final_ok | 7 题里严格命中 | 7 题里宽松命中 |',
        '|---|---|---|---|',
    ]
    for cfg in CONFIGS:
        e = metrics[cfg]['exempt']
        lines.append(f'| {cfg} | {e["final_ok"]}/{e["n"]} | {e["strict"]}/{e["n"]} | {e["loose"]}/{e["n"]} |')
    lines += [
        '',
        '## 5. 先验与评测集同源(知情声明)',
        '',
        '`--prior-weight` 保持默认 1.0。200 题先验就是用这 198 题的 gold 算的,与评测集同源'
        '(`recall.py` 注释原话:「200 题复核与先验同源,不拿它扫档判定」)。分数只能看趋势,'
        '不能当门槛。这是知情后的选择,如实记录。',
        '',
        '## 6. 为什么新旧分数不可比',
        '',
        '这次同时动了四个变量:①题量 31 → 198;②题目内容(题干 + 部分 gold SQL 都改过);'
        '③检索缓存(重建);④判据口径(T1–T4 → final_ok + 表集合)。不是单变量对照,'
        '旧批次的 TDA / 四项全中数字对新集一个都不适用。本报告不写「涨了/跌了」、'
        '不做统计显著性检验、不出加权总分。',
        '',
        '## 7. 改动与指纹清单',
        '',
        '- 清单真值修复:未改 `.md` 原文;cases 生成时归一化(字面 `\\n` 1 处 + '
        'FROM/JOIN 三段全名短名化),修掉 191 题的编译拒绝,剩 7 题标注豁免。',
        '- 语义层未改(指纹与现役批次一致)。',
        f'- `cases_sha256`: `{sha256_tree(cases_path)}`',
        f'- 新基线归档快照 `cases/archive/es2_official.2026-12-14.json` sha256: '
        f'`{sha256_tree("cases/archive/es2_official.2026-12-14.json")}`',
        f'- manifest.cases_sha256: `{manifest["cases_sha256"]}`'
        + ('（一致）' if manifest['cases_sha256'] == sha256_tree(cases_path) else '（不一致！）'),
        f'- `cassette_sha256`: `{manifest["cassette_sha256"]}`',
        f'- `semantic_root_sha256`: `{manifest["semantic_root_sha256"]}`',
        f'- `prompts_sha256`: `{manifest["prompts_sha256"]}`',
        f'- `{index_path}` sha256: `{sha256_tree(index_path)}`',
        f'- `{questions_path}` sha256: `{sha256_tree(questions_path)}`',
        f'- 新 run-id: `{run_id}`;新缓存 `retrieval/es2-index.json`;'
        '旧 31 题集 `cases/s2gs_official.json` 已归档保留不删。',
        '',
        '## 8. 基线登记与既有红灯',
        '',
        '新 run 用了一代新的 cases 指纹,`tests/test_r018_closure.py` 的「每个 run 都要落在'
        '一代已归档基线上」守护因此报红。按该文件自身写明的机制「加一代基线 = 加一个快照文件 '
        '+ 一行登记」,冻结 `cases/archive/es2_official.2026-12-14.json` 并登记;旧两代 R-018 '
        '快照的纯 LF 断言不动,新快照改用「逐字节等于现役 cases」保证可重放。这不是修旧红灯。',
        '',
        '执行前基线 `pytest -q` 为 7 failed / 409 passed;收尾为 7 failed / 426 passed,'
        '仍是同一 7 条(旧指纹/旧题量断言:Q56/Q57 删除、R-018 收口后的旧标准答案),无新增红灯。'
        '本轮未改语义层、未做无关重构。',
        '',
    ]
    return '\n'.join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='ES2 全量评测指标报告')
    p.add_argument('--cases', default='cases/es2_official.json')
    p.add_argument('--run', required=True, help='traces/<run-id> 目录')
    p.add_argument('--run-id', default=None)
    p.add_argument('--index', default='retrieval/es2-index.json')
    p.add_argument('--questions', default='200道问题SQL清单-修订.md')
    p.add_argument('--truth-report', default='docs/es2_official_真值质量.md')
    p.add_argument('--out', default='docs/es2_official_全量评测报告.md')
    a = p.parse_args(argv)
    cases = json.loads(Path(a.cases).read_text(encoding='utf-8'))
    run_dir = Path(a.run)
    run_id = a.run_id or run_dir.name
    truth = Path(a.truth_report).read_text(encoding='utf-8')
    exempt_q = {line.split('|')[1].strip() for line in truth.splitlines()
                if line.startswith('| Q') and '标注豁免' in line}
    metrics = compute(cases, load_traces(run_dir), exempt_q)
    text = build_report(cases, run_dir, metrics, cases_path=a.cases, index_path=a.index,
                        questions_path=a.questions, truth_path=a.truth_report, run_id=run_id)
    Path(a.out).write_text(text, encoding='utf-8')
    print(json.dumps({k: {x: m[x] for x in ('n', 'first_ok', 'final_ok', 'net', 'strict', 'loose')}
                      for k, m in metrics.items()}, ensure_ascii=False, indent=1))
    print('saved', a.out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

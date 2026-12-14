# repair_lab/es2_review.py
# ---------------------------------------------------------------------------
# ES2 人工对照表:按题组织 198 行,只摆事实,判断留给人。
# 只读 cases + traces + manifest + 磁带(取 disable_thinking 分布),不联网、不判分。
# ---------------------------------------------------------------------------
import argparse
import collections
import json
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from repair_lab.grading import extract_elements

HEADERS = ['题号(E2)', '清单Q', '题干', '标准答案 SQL', '首轮 SQL', '末轮 SQL',
           '轮数', '首轮ok', '末轮ok', '表集合差异', '人工判断', '备注']
CONFIGS = ('A', 'B', 'C')


def collapse(values: dict) -> str:
    vals = [str(values[c]) for c in CONFIGS]
    return vals[0] if vals[0] == vals[1] == vals[2] else '\n'.join(
        f'{c}: {values[c]}' for c in CONFIGS)


def table_diff(gold: set[str], final: set[str]) -> str:
    """只写差异事实,不写判分/等价结论。"""
    only_gold, only_final = sorted(gold - final), sorted(final - gold)
    if not only_gold and not only_final:
        return '无差异'
    return '; '.join(filter(None, [
        f'gold 独有: {", ".join(only_gold)}' if only_gold else '',
        f'末轮独有: {", ".join(only_final)}' if only_final else '',
    ]))


def anomalies(case_id: str, arms: dict[str, dict]) -> list[str]:
    out = []
    for cfg in CONFIGS:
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
    first = {c: arms[c][case_id]['rounds'][0]['sql'] for c in CONFIGS if case_id in arms[c]}
    if len(first) == 3 and len(set(first.values())) != 1:
        out.append('首轮 SQL 在 A/B/C 间不一致(异常)')
    return list(dict.fromkeys(out))


def build_workbook(cases: list[dict], traces: dict[str, dict[str, dict]],
                   out: Path | str, *, run_id: str, manifest: dict,
                   cassette: Path | str | None = None) -> None:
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
    for case in cases:
        cid = case['id']
        arms = {c: traces.get(c, {}) for c in CONFIGS}
        present = {c: arms[c][cid] for c in CONFIGS if cid in arms[c]}
        if not present:
            ws.append([cid, case.get('q'), case['question'], case.get('fixed_sql') or '',
                       '', '', '', '', '', '', '', '缺 trace'])
            continue
        ref = present['A'] if 'A' in present else next(iter(present.values()))
        first_sql = ref['rounds'][0]['sql']
        last = {c: ('同首轮' if tr['rounds'][-1]['sql'] == first_sql else tr['rounds'][-1]['sql'])
                for c, tr in present.items()}
        used = {c: str(tr['rounds_used']) for c, tr in present.items()}
        fok = {c: '通过' if tr['rounds'][0]['compile']['ok'] else '未通过'
               for c, tr in present.items()}
        lok = {c: '通过' if tr['final_ok'] else '未通过' for c, tr in present.items()}
        gold = set(case['models'])
        diffs = {}
        for c, tr in present.items():
            final = set(extract_elements(tr['rounds'][-1]['sql'])['tables'])
            diffs[c] = table_diff(gold, final)
        fill = lambda d, key='': {c: (d.get(c) if c in d else key) for c in CONFIGS}
        ws.append([cid, case.get('q'), case['question'], case.get('fixed_sql') or '',
                   first_sql, collapse(fill(last)), collapse(fill(used)),
                   collapse(fill(fok)), collapse(fill(lok)), collapse(fill(diffs)),
                   '', '; '.join(anomalies(cid, arms))])
    for row in ws.iter_rows(min_row=2, max_row=1 + len(cases), max_col=len(HEADERS)):
        for c in row:
            c.border = border
            c.alignment = Alignment(wrap_text=True, vertical='top')
    for j, w in enumerate([12, 9, 40, 55, 55, 55, 9, 10, 10, 30, 18, 30], 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = 'A2'
    ws.row_dimensions[1].height = 30

    info = wb.create_sheet('说明')
    dt = collections.Counter()
    n_calls = 0
    if cassette and Path(cassette).exists():
        for line in Path(cassette).read_text(encoding='utf-8').splitlines():
            if line.strip():
                dt[json.loads(line)['call'].get('disable_thinking')] += 1
                n_calls += 1
    rows = [
        ['run_id', run_id],
        ['mode', manifest.get('mode', '')],
        ['model', manifest.get('model', '')],
        ['temperature', str(manifest.get('temperature', ''))],
        ['options', json.dumps(manifest.get('options', {}), ensure_ascii=False, sort_keys=True)],
        ['cases_sha256(manifest)', manifest.get('cases_sha256', '')],
        ['磁带 disable_thinking 分布',
         json.dumps({str(k): v for k, v in dt.items()}, ensure_ascii=False) + f'(共 {n_calls} 次调用)'],
        [],
        ['一、本表是什么', f'本次单次录制的原始材料,按题组织共 {len(cases)} 行,供人工逐题阅卷。'],
        ['', '不含判分结果、汇总数字、通过率或「涨/跌」结论;「人工判断」列留白,对错一律由人判断。'],
        [],
        ['二、为什么不是 3 倍行数', 'A/B/C 共用同一条 generate 磁带记录(调用身份里 config 恒为 None),首轮 SQL 逐题相同,只陈列一次。'],
        ['', '三档只在修复轮分叉;末轮 SQL / 轮数 / ok / 表集合差异一致时写单值,不一致时按 A/B/C 分行列出。'],
        [],
        ['三、列的含义', '「首轮ok」「末轮ok」= 对应轮 compile_sql() 是否通过,不是判分、也不代表与标准答案结果相同。'],
        ['', '「表集合差异」= gold(清单 SQL 的 FROM/JOIN 表映射)与末轮 SQL 解出的表集合之差,只写差集事实。'],
        ['', '「末轮 SQL」与首轮相同写「同首轮」,不重复贴大段。'],
        [],
        ['四、参数(可复现)', 'mode=record;context=select;--fair-context;--value-domain-columns;--rounds 4;--start generate;未加 --grade。'],
        ['', '关 thinking 通过环境变量 LLM_DISABLE_THINKING=1 显式设置,取值分布见上。'],
        ['', '先验(--prior-weight 1.0)与评测集同源,分数只能看趋势,不能当门槛。'],
        [],
        ['五、异常', 'content=null / 抛错 / 截断 / 首轮三档不一致,如实记在「备注」列,不丢样本、不偷偷重试。'],
    ]
    for r in rows:
        info.append(r)
    info.column_dimensions['A'].width = 30
    info.column_dimensions['B'].width = 110
    for row in info.iter_rows(min_row=1, max_row=info.max_row, max_col=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical='top')
    wb.save(out)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description='ES2 人工对照表')
    p.add_argument('--cases', default='cases/es2_official.json')
    p.add_argument('--run', required=True, help='traces/<run-id> 目录')
    p.add_argument('--run-id', default=None)
    p.add_argument('--cassette', default=None)
    p.add_argument('--out', default='docs/es2_official_人工对照表.xlsx')
    a = p.parse_args(argv)
    cases = json.loads(Path(a.cases).read_text(encoding='utf-8'))
    run_dir = Path(a.run)
    run_id = a.run_id or run_dir.name
    manifest = json.loads((run_dir / 'manifest.json').read_text(encoding='utf-8'))
    cassette = a.cassette or f'cassettes/{run_id}.jsonl'
    traces = {c: {p.stem: json.loads(p.read_text(encoding='utf-8'))
                  for p in sorted((run_dir / c).glob('*.json'))} for c in CONFIGS}
    build_workbook(cases, traces, a.out, run_id=run_id, manifest=manifest, cassette=cassette)
    print('rows', len(cases), 'saved', a.out)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

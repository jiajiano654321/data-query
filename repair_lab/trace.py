# repair_lab/trace.py
# ---------------------------------------------------------------------------
# 只负责落盘:逐 case 的 trace、manifest、纯计数的 summary。
# 不写时间戳、不写结论;manifest 里用 sha256 记录本次实验的输入指纹,
# 这样「同样输入 + 同样磁带」的两次回放能得到逐字节相同的产物。
#
# 产物形状(<out>/<run_id>/):
#   manifest.json               一次 run 的身份与四份输入指纹
#   summary.json                每个配置只有计数
#   A/<case_id>.json 等         每轮 SQL / LLM 回答 / 反馈 / compile 结果
# ---------------------------------------------------------------------------
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

# case id 与 run id 都会直接拿去拼路径/文件名,只允许这些「安全字符」。
# 主要挡住 '/' 和 '\\',避免 '../escape' 这种 id 把文件写到 run 目录外面。
_SAFE_NAME = re.compile(r'[A-Za-z0-9_.-]+')


def sha256_tree(root: Path | str) -> str:
    """对一个文件取内容哈希;对目录则把(相对路径, 内容哈希)按序喂进摘要。

    这是 manifest 里「输入指纹」的通用算法,用在 semantic_root / cases /
    prompts / cassette 四种输入上(其中 cases、cassette 通常是单个文件)。
    目录的算法:
      - 先按相对路径排序,保证遍历顺序与操作系统/创建顺序无关;
      - 跳过 __pycache__ 和 *.pyc,免得跑一次测试指纹就变;
      - 每个文件喂进「相对路径 + 分隔符 + 文件内容哈希 + 换行符」,所以
        改内容、改文件名、增删文件都会改变指纹;
      - 用相对路径(不是绝对路径),换台机器跑同一个仓库结果仍相同。
    路径不存在时返回空字节串的 sha256:指纹依然是稳定的 64 位十六进制串,
    不会因为某个可选输入缺失就让整个 run 崩掉。
    """
    root = Path(root)
    if not root.exists():
        return hashlib.sha256(b'').hexdigest()
    if root.is_file():
        return hashlib.sha256(root.read_bytes()).hexdigest()
    digest = hashlib.sha256()
    paths = sorted(p for p in root.rglob('*')
                   if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc')
    for path in paths:
        digest.update(path.relative_to(root).as_posix().encode('utf-8'))
        digest.update(b'\0')
        digest.update(hashlib.sha256(path.read_bytes()).hexdigest().encode('ascii'))
        digest.update(b'\n')
    return digest.hexdigest()


def write_json(path: Path | str, obj) -> None:
    """固定排序 + UTF-8 + LF,保证跨次运行逐字节一致。

    四个细节都是为「可逐字节对比」服务的:
      sort_keys=True   —— 同一个 dict 不管以什么顺序构造,输出一样;
      ensure_ascii=False —— 中文按原文写,不转成 Unicode 转义序列,便于人看;
      indent=2 + 结尾固定换行 —— 文本形态固定;
      newline 参数强制 LF    —— 在 Windows 上也不写出 CRLF。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + '\n'
    path.write_text(text, encoding='utf-8', newline='\n')


def write_run(*, out_dir, run_id, mode, model, temperature, options, configs,
              cases, traces, semantic_root, cases_path, prompts_dir, cassette_path) -> None:
    """写 <out>/<run_id>/{manifest.json, summary.json, A/*.json, ...}。

    traces 是 {配置名: [该配置下每条 case 的 trace dict]},由 cli.py 先在
    内存里跑完再整份传进来:只要中间有任何一条回放失败,这里根本不会被
    调用,磁盘上就不会留下「半个 run」让人误读。
    写入顺序:先校验所有 case id,再写 manifest、summary,最后写各配置的
    per-case trace。manifest 里的四个 *_sha256 就是本次实验的输入指纹:
    语义层、评测集、prompt 目录、磁带,任何一个变了都能对出来。
    """
    out_dir = Path(out_dir)
    # 在写任何文件之前统一校验:id 不合法会直接抛 ValueError(CLI 转成
    # 退出码 1),也就不会出现「manifest 写好了、某个 trace 却没写」。
    for case in cases:
        if not _SAFE_NAME.fullmatch(case['id']):
            raise ValueError(f'case id 不能用作文件名: {case["id"]}')

    manifest = {
        'run_id': run_id,
        'mode': mode,                      # record | replay
        'configs': list(configs),          # ['A','B','C'] 或 ['A']
        'case_ids': [case['id'] for case in cases],
        'model': model,                    # replay 时也是从磁带恢复的值
        'temperature': temperature,
        'options': options,                # dialect / emit / max_rounds
        'semantic_root_sha256': sha256_tree(semantic_root),
        'cases_sha256': sha256_tree(cases_path),
        'prompts_sha256': sha256_tree(prompts_dir),
        'cassette_sha256': sha256_tree(cassette_path),
    }
    # 刻意不写时间戳、不写结论:前者会让两次回放的产物不同,后者属于
    # 使用者要做的实验分析,装置只提供原始材料。
    write_json(out_dir / 'manifest.json', manifest)
    write_json(out_dir / 'summary.json', _summary(configs, traces, options))

    for name in configs:
        for trace in traces[name]:
            # case id 已校验过安全字符,这里拼文件名不会跳出目录。
            write_json(out_dir / name / f'{trace["case_id"]}.json', trace)


def _summary(configs, traces, options) -> dict:
    """只统计数量,不做 AST 等价判定、不给实验结论(结论由使用者分析)。

    每个配置给出:
      cases              跑了几条 case;
      final_ok           最后编译成功的有几条;
      ok_at_round        {'1': n, '2': n, ...} 在第几轮成功的条数,
                         键固定覆盖 1..max_rounds,没成功的轮也写 0;
      first_round_errors 第 1 轮编译就失败的条数(即 generate 直接出错);
      failed_cases       最终仍失败的 case id,排序后写出;
      grade(可选)     --grade 时给出 t1_pass / t2_pass / targeted_ok 三个计数。
    ok_at_round 只统计 final_ok 的 trace:失败的不计入任何一轮。
    """
    max_rounds = options['max_rounds']
    out = {}
    for name in configs:
        items = traces[name]
        counts = {
            'cases': len(items),
            'final_ok': sum(1 for trace in items if trace['final_ok']),
            'ok_at_round': {
                str(number): sum(1 for trace in items
                                 if trace['final_ok'] and trace['rounds_used'] == number)
                for number in range(1, max_rounds + 1)
            },
            'first_round_errors': sum(1 for trace in items
                                     if not trace['rounds'][0]['compile']['ok']),
            'failed_cases': sorted(trace['case_id'] for trace in items if not trace['final_ok']),
        }
        # 只有 --grade 的 run 才追加判分计数;不带 grade 时形状与旧版本逐字节一致。
        graded = [trace['grade'] for trace in items if 'grade' in trace]
        if graded:
            counts['grade'] = {
                't1_pass': sum(1 for grade in graded if grade['t1']['pass']),
                't2_pass': sum(1 for grade in graded if grade['t2']['pass']),
                'targeted_ok': sum(1 for grade in graded if grade['targeted_ok']),
            }
        # 迭代 3 关键要素单独记一组,不塞进 grade 计数里,保持旧报告口径。
        keyed = [trace['grade']['key_elements'] for trace in items
                 if 'grade' in trace and 'key_elements' in trace['grade']]
        if keyed:
            counts['key_elements'] = {
                'pass': sum(1 for item in keyed if item['pass']),
                'score': sum(item['score'] for item in keyed),
            }
        out[name] = counts
    return out

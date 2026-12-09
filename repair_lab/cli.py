# repair_lab/cli.py
# ---------------------------------------------------------------------------
#   python -m repair_lab.cli --mode record --run-id demo ...   # 需要环境变量 / 注入 live
#   python -m repair_lab.cli --mode replay --run-id demo ...   # 只用磁带,不联网
#   python -m repair_lab.cli --mode index ...                  # 唯一联网步骤,建检索缓存
# replay 的 model / temperature 直接从磁带恢复,所以离线回放不需要任何凭据。
#
# 一次 run 的顺序:解析参数 -> 校验 run_id / rounds -> 加载语义层、评测集、
# prompt -> 按模式准备 LLM 配置和 Cassette -> 在内存里跑完全部配置的
# 所有 case -> 一次性落盘。跑失败(尤其回放 Miss)就不写任何产物。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from sql_compiler import Options, load_layer

from .cases import load_cases
from .feedback import CONFIGS
from .grading import grade_case
from .llm import Cassette, CassetteConflict, CassetteMiss, LLMConfig, config_from_cassette
from .loop import load_prompts, run_case
from .metadata import load_metadata
from .retrieval import DEFAULT_TOP_N
from .retrieval_index import (
    DEFAULT_CANDIDATE_K, DEFAULT_INDEX_OUT, DEFAULT_QUESTIONS,
    build_index_command, load_index,
)
from .trace import sha256_tree, write_run

# run_id 会同时当磁带文件名和输出目录名,和 case id 一样限制安全字符,
# 主要是为了挡住 '../escape' 这种会把文件写到目录之外的取值。
_SAFE_NAME = re.compile(r'[A-Za-z0-9_.-]+')


def _parser() -> argparse.ArgumentParser:
    """定义命令行参数。默认值对应仓库里那份合成 demo,可直接离线回放。

    --mode     必填,record(真调 LLM 或注入 live) / replay(只查磁带) /
               index(建检索缓存,唯一联网步骤);
    --run-id   record / replay 必填,同时决定磁带 <cassettes>/<run_id>.jsonl
               和产物 <out>/<run_id>/。显式指定而不是自动生成时间戳,是为了
               让录制和回放落到同一份文件、产物可逐字节对比;index 不用它;
    --config   A / B / C / all(默认 all,一次跑完三种反馈配置);
    --cases / --prompts / --cassettes / --out / --semantic-root
               各类输入与输出路径;
    --dialect / --emit / --rounds
               编译参数与最多几次 compile_sql() 尝试。注意这三项不参与
               磁带 key:改了它们回放仍会成功但 trace 内容不同,做对比
               实验时必须固定,详见 repair_lab/README.md。
    """
    parser = argparse.ArgumentParser(
        prog='python -m repair_lab.cli',
        description='结构化错误 JSON 定向修复实验:generate -> compile -> repair')
    parser.add_argument('--mode', choices=('record', 'replay', 'index'), required=True)
    parser.add_argument('--run-id', default=None, help='record/replay 必填,保证回放落到同一目录')
    parser.add_argument('--config', choices=(*CONFIGS, 'all'), default='all')
    parser.add_argument('--cases', default='cases/example.json')
    parser.add_argument('--prompts', default='prompts')
    parser.add_argument('--cassettes', default='cassettes')
    parser.add_argument('--out', default='traces')
    parser.add_argument('--semantic-root', default='semantic_schema')
    parser.add_argument('--dialect', default='hive')
    # emit 决定 emit_sql 阶段写不写库名/表名前缀;迭代 2 实测默认是 catalog。
    parser.add_argument('--emit', choices=('bare', 'schema', 'catalog'), default='catalog')
    parser.add_argument('--rounds', type=int, default=3, help='最多几次 compile_sql 尝试')
    parser.add_argument('--start', choices=('generate', 'broken'), default='generate',
                        help='第 1 轮起点:generate(默认,LLM 生成) / broken(case.broken_sql)')
    parser.add_argument('--grade', action='store_true',
                        help='给每条 trace 挂 T1/T2/T4 判分,并在 summary 里计数')
    parser.add_argument('--context', choices=('names', 'rich', 'select'), default='names',
                        help='schema 上下文:names(迭代 2 原样) / rich(全量业务信息) '
                             '/ select(检索式裁剪)')
    parser.add_argument('--index-out', default=DEFAULT_INDEX_OUT,
                        help='--mode index 写的确定性缓存路径')
    parser.add_argument('--retrieval-index', default=DEFAULT_INDEX_OUT,
                        help='--context select 读的确定性缓存路径')
    parser.add_argument('--questions', default=DEFAULT_QUESTIONS,
                        help='建索引时并入的题目清单')
    parser.add_argument('--candidate-k', type=int, default=DEFAULT_CANDIDATE_K)
    parser.add_argument('--top-n', type=int, default=DEFAULT_TOP_N)
    return parser


def main(argv=None, *, live=None, llm_config=None, poster=None, endpoint_config=None) -> int:
    """命令行入口,返回退出码(0 成功 / 1 失败),由 __main__ 交给 SystemExit。

    argv=None 时 argparse 自己读 sys.argv;测试则直接传参数列表。
    live / llm_config 是给测试和合成 demo 用的注入口:传了 live 就不走真实
    HTTP、也不要求环境变量,这正是「全量测试不联网」的实现方式。
    poster / endpoint_config 同理,让 --mode index 可以离线验证建缓存链路。
    异常统一在这里收口:磁带 Miss / 冲突、参数或文件错误、运行时错误、
    文件 IO 错误都打印到 stderr 并返回 1;replay 模式特意显示「回放失败」,
    让使用者一眼看出是要重新录制,而不是实验本身出了结论。
    """
    parser = _parser()
    args = parser.parse_args(argv)
    if args.mode != 'index' and not args.run_id:
        parser.error('--run-id 在 record / replay 模式下必填')
    try:
        _run(args, live=live, llm_config=llm_config,
             poster=poster, endpoint_config=endpoint_config)
    except (CassetteMiss, CassetteConflict, ValueError, RuntimeError, OSError) as exc:
        label = '回放失败' if args.mode == 'replay' else '运行失败'
        print(f'{label}: {exc}', file=sys.stderr)
        return 1
    if args.mode == 'index':
        print(f'index 完成: {args.index_out}')
    else:
        print(f'{args.mode} 完成: {Path(args.out) / args.run_id}')
    return 0


def _run(args, *, live, llm_config, poster=None, endpoint_config=None) -> None:
    """按参数跑完整个 run 并落盘;出错就往上抛,由 main() 统一报错。

    这里只做「编排」,具体逻辑都在各模块里:加载用 cases.py / sql_compiler,
    反馈用 feedback.py,闭环用 loop.py,落盘用 trace.py。
    """
    # index 不进 run 流程:没有 run_id、磁带、prompt 与 trace,只写一份缓存。
    if args.mode == 'index':
        build_index_command(args, poster=poster, config=endpoint_config)
        return

    # 先做参数校验:非法 run_id 会在拼路径之前就被挡住。
    if not _SAFE_NAME.fullmatch(args.run_id):
        raise ValueError(f'run_id 只能是字母数字下划线点横线: {args.run_id}')
    if args.rounds < 1:
        raise ValueError('rounds 必须 >= 1')

    # 'all' 展开成 A/B/C,单配置则只跑一个;顺序固定,产物目录与 summary
    # 的键顺序也由此确定。
    configs = list(CONFIGS) if args.config == 'all' else [args.config]
    # 语义层是只读输入:加载失败(errors 非空)时 layer 可能是 None,
    # 不能带着它继续跑,直接报错。
    loaded = load_layer(args.semantic_root, dialect=args.dialect)
    if loaded.errors:
        raise ValueError(f'语义层加载失败: {loaded.errors[0]}')
    cases = load_cases(args.cases)
    prompts = load_prompts(args.prompts)
    options = Options(dialect=args.dialect, emit=args.emit)
    # rich / select 才去读富元数据:names 路径连这个文件都不加载,保持迭代 2 的行为。
    metadata = (load_metadata(args.semantic_root)
                if args.context in ('rich', 'select') else None)
    index = None
    if args.context == 'select':
        # 缓存先于 Cassette 校验:缺缓存或语料指纹不符时不留磁带 / trace 目录。
        index = load_index(args.retrieval_index, metadata, loaded.layer)

    # 磁带路径由 run_id 唯一决定,record 会往里追加,replay 只读它。
    cassette_path = Path(args.cassettes) / f'{args.run_id}.jsonl'
    if args.mode == 'record':
        # 测试/演示可注入配置;正式录制从三个环境变量读端点、密钥、模型。
        llm = llm_config or LLMConfig.from_env()
    else:
        # replay 不读环境变量:model / temperature 必须从磁带恢复,
        # 否则算出来的 key 对不上,而且会留下「需要凭据」的错觉。
        llm = config_from_cassette(cassette_path)
    cassette = Cassette(cassette_path, llm, mode=args.mode, live=live)

    # 先在内存里跑完全部配置,再一次性落盘:回放失败时不会留下半个 run。
    # 三种配置共用同一个 cassette 对象,所以 generate 只会被真正调用一次,
    # 后面两种配置直接命中同一条磁带记录,从同一条 SQL 起步。
    traces = {
        name: [run_case(case, name, prompts, cassette, loaded.layer, options,
                        max_rounds=args.rounds, run_id=args.run_id, start=args.start,
                        context=args.context, metadata=metadata,
                        index=index, top_n=args.top_n)
               for case in cases]
        for name in configs
    }
    if args.grade:
        # 判分是纯离线计算,放在内存里跑完再落盘:不进 prompt、不进磁带 key,
        # 规则改了只需 replay 重算。没有 broken_sql / fixed_sql 的 case
        # (如 cases/example.json)不挂 grade,保持原产物形状;空白字符串同样
        # 视为「没有锚点」,否则 grade_case 会拒绝它并打挂整次运行。
        for name in configs:
            for case, trace in zip(cases, traces[name]):
                broken = case.get('broken_sql')
                fixed = case.get('fixed_sql')
                if (isinstance(broken, str) and broken.strip()
                        and isinstance(fixed, str) and fixed.strip()):
                    trace['grade'] = grade_case(case, trace)
    run_options = {'dialect': options.dialect, 'emit': options.emit,
                   'max_rounds': args.rounds}
    if args.start != 'generate':
        run_options['start'] = args.start
    if args.grade:
        run_options['grade'] = True
    if args.context != 'names':
        run_options['context'] = args.context
    if args.context == 'select':
        # 只记缓存内容指纹,不记路径 / 端点 / 密钥;默认 top_n 不写,保持选项精简。
        run_options['retrieval_index_sha256'] = sha256_tree(args.retrieval_index)
        if args.top_n != DEFAULT_TOP_N:
            run_options['top_n'] = args.top_n
    write_run(
        out_dir=Path(args.out) / args.run_id,
        run_id=args.run_id,
        mode=args.mode,
        model=llm.model,
        temperature=llm.temperature,
        # manifest 只记这三项编译参数;per-case trace 里还会多记
        # max_expansion_depth,两边用途不同,别混。
        options=run_options,
        configs=configs,
        cases=cases,
        traces=traces,
        semantic_root=args.semantic_root,
        cases_path=args.cases,
        prompts_dir=args.prompts,
        cassette_path=cassette_path,
    )


if __name__ == '__main__':
    # main() 返回退出码,转成 SystemExit 才能让 shell 看到 0/1。
    raise SystemExit(main())

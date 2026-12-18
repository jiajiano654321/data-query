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
#
# 迭代 3 第二步在这里只加了「一组参数 + 两个分支」:
#   --mode index      走 build_index_command(),唯一联网步骤,不进 run 流程、
#                     没有 run_id / 磁带 / prompt / trace,只写一份确定性缓存;
#   --context select  run / replay 时读同一份缓存,由 loop.run_case() 按题目
#                     算 Selection 再渲染 {schema_context},全程不联网。
# 缓存必须先于 Cassette 加载:缺缓存或语料指纹不符时直接退出,
# 不创建磁带文件、也不留半个 trace 目录。manifest 的 options 里只加
# retrieval_index_sha256(内容指纹),不记路径、端点、密钥或时间戳。
#
# --fair-context 是公平对照模式的显式开关(默认关):三档 names / rich /
# select 共用 select_models() 选出的同一批表(含桥接表)渲染上下文与构造
# 修复反馈,rich 不附规则全文;这批表写进每条 trace 的 context_models。
# 开关关闭时所有分支、manifest 与 prompt 一个字节都不变,历史磁带照常回放;
# 打开后三档 prompt 都会变,必须换新 --run-id 重新录制。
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
from .recall import gold_frequency_prior, parse_question_sql_list
from .retrieval import DEFAULT_PRIOR_WEIGHT, DEFAULT_RERANK_WEIGHT, DEFAULT_TOP_N
from .retrieval_index import (
    DEFAULT_CANDIDATE_K, DEFAULT_DESC_BUDGET, DEFAULT_INDEX_OUT, DEFAULT_QUESTIONS,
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
    --context  names(迭代 2 原样) / rich(第一步全量业务信息) /
               select(第二步检索式裁剪)。select 会换掉 {schema_context},
               于是 prompt 变了、磁带 key 也变了;未来录制必须用新 --run-id。
    --index-out / --questions / --candidate-k
               --mode index 专用的输出路径、题目清单、两路粗召回各取多少张。
    --column-desc-budget
               检索语料的宽表压缩开关(默认 800):超过 2000 字符的宽表,
               列名全留、列说明按 IDF 价值挑到这个字符预算;0 = 不留列说明,
               -1 = 完全关掉压缩、用全文语料。它是**语料口径**,不是排序权重:
               建索引、recall 评测、--context select 必须用同一个值,否则
               load_index() 的当前语义层指纹关卡会报「请重建」。改它等于改
               语料,corpus_sha256 / 向量 / rerank 输入都会变,必须重建缓存。
    --retrieval-index / --top-n / --rerank-weight
               --context select 专用的缓存路径、最终挑几张表、以及精排分
               在三路归一化加权里的权重。后两项只影响这次 run 的排序,
               不改变缓存里的候选与分数,调它们不必重建缓存。
    --prior-weight / --prior-questions
               --context select 的清单频次先验(alpha,默认 1.0;0 = 关掉)
               与统计它的 200 题清单。先验只用清单里人工写好的 gold SQL,
               纯读盘、不联网;清单路径的内容指纹会记进 manifest 的 options,
               因为这次 run 的 {schema_context} 多依赖了第五类输入。
               --context names / rich 完全不读这份清单。
    --fair-context
               公平对照模式,默认关。打开后三档都读检索缓存与清单先验,
               共用同一批检索表,names / rich 不再用 case['models'],rich
               不附规则全文,修复反馈也改用这批表;manifest 记 fair_context,
               每条 trace 记 context_models。关闭时默认路径逐字节不变,
               打开后 prompt 变化,录制必须换新 --run-id。
    --value-domain-columns
               select 上下文的「值域锚列」开关,默认关。打开后 select 档额外保留
               分区列(dt/mt/day...)与地理行政层级列(country/province/city...)
               的富信息,让正确表的值域样例进 prompt;只改 select 档渲染、不改
               选表,默认路径逐字节不变,打开后 prompt 变化、录制要换新 --run-id。
    --two-round
               两轮生成开关,默认关。打开后第一轮以现役 generate prompt 只改末句
               任务指令让模型只选语义表 + 逐张一句理由,第二轮把选中的表重新
               渲染成完整上下文再写 SQL;第一轮结果与解析状态只记进 trace 的新增
               字段 table_selection,既有 rounds / 判分字段含义不变,失败后的修复
               循环沿用 A/B/C 反馈档。关闭时逐字节不变,打开必须换新 --run-id。
    --rules-full
               规则全文独立开关,默认关。打开时是整篇 20 条(不做按题检索、不裁
               片段),与现役 rich 档口径一致;两轮路径下由第二轮上下文自带,
               第一轮 prompt 仍保持「只改末句」。本轮录制保持关闭。
    --gold-context
               只在 --two-round 下有效的显式开关,默认关。打开后整条跳过第一轮
               select 调用,第二轮的 {schema_context} 改用 case['models'](gold 表集合)
               渲染;两轮调用、A/B/C 修复循环与既有字段含义都不改。关闭时默认路径
               逐字节不变。录制代价见下面参数定义处的长注释,正式录制尚未执行。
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
    # 第二步新增的参数组:前 4 个给 --mode index 建缓存,后 2 个给
    # --context select 读缓存。index 与 run / replay 互不依赖同一份文件,
    # 所以分成两个路径参数,便于评测时指定不同缓存做对照而不改默认值。
    parser.add_argument('--context', choices=('names', 'rich', 'select'), default='names',
                        help='schema 上下文:names(迭代 2 原样) / rich(全量业务信息) '
                             '/ select(检索式裁剪)')
    parser.add_argument('--index-out', default=DEFAULT_INDEX_OUT,
                        help='--mode index 写的确定性缓存路径')
    parser.add_argument('--retrieval-index', default=DEFAULT_INDEX_OUT,
                        help='--context select 读的确定性缓存路径')
    parser.add_argument('--questions', default=DEFAULT_QUESTIONS,
                        help='建索引时并入的题目清单')
    # candidate_k 是粗召回(每路)的候选张数,top_n 是精排后最终进 prompt 的
    # 张数;前者写进缓存身份、后者只影响本次 run,所以调 top-n 不必重建缓存。
    # rerank_weight 同理:字面 / 向量各占 1,精排分归一化后占这个权重,
    # 0 就是完全不看精排;与 recall.py 的 --rerank-weight 是同一个口径。
    # prior_weight(alpha) 是第四路「清单表频次先验」的权重,默认 1.0 作起点,
    # 0 就整路关掉、连先验清单都不读;与 recall.py 的 --prior-weight 同口径。
    parser.add_argument('--candidate-k', type=int, default=DEFAULT_CANDIDATE_K)
    # 语料压缩开关:-1 关掉(全文),0 不留宽表列说明,默认 800 是列说明预算。
    # 与上面三个排序参数不同,它改的是缓存里的语料内容,不是这次 run 的排序。
    parser.add_argument('--column-desc-budget', type=int, default=DEFAULT_DESC_BUDGET,
                        help='宽表列说明字符预算(默认 800,-1 = 不压缩,0 = 不留列说明)')
    parser.add_argument('--top-n', type=int, default=DEFAULT_TOP_N)
    parser.add_argument('--rerank-weight', type=float, default=DEFAULT_RERANK_WEIGHT)
    parser.add_argument('--prior-weight', type=float, default=DEFAULT_PRIOR_WEIGHT)
    parser.add_argument('--prior-questions', default=DEFAULT_QUESTIONS,
                        help='清单频次先验的来源清单(默认 200 题清单)')
    parser.add_argument('--fair-context', action='store_true',
                        help='公平对照模式:三档共用检索表集合,对齐规则与修复反馈')
    parser.add_argument('--value-domain-columns', action='store_true',
                        help='select 上下文额外保留分区列与地理层级列(值域锚列)的富信息')
    # 两轮生成与规则全文是两个独立开关,都默认关:关时默认路径逐字节不变;
    # 打开任一个都会换 prompt,必须换新 --run-id 与空磁带。
    parser.add_argument('--two-round', action='store_true',
                        help='两轮生成:第一轮只选语义表 + 逐张理由,第二轮只给选中表的完整上下文写 SQL')
    parser.add_argument('--rules-full', action='store_true',
                        help='把 semantic_schema/knowledge/rules/business_rules.md 的整篇 20 条规则附到上下文')
    # --gold-context 与磁带 / 成本(务必在这里记清楚,别指望事后想起来):
    #   磁带 key = sha256(role / config / case_id / round / prompt / model /
    #   temperature),**prompt 全文进 key**。打开本开关后第二轮 prompt 的
    #   {schema_context} 是 gold 上下文,与现役任何档的 generate prompt 都不同
    #   -> 既有磁带一律复用不了,必须换新 --run-id 全量重录。
    #   第一轮被整条跳过,相对现役两轮臂省掉 198 次 select 调用;本轮录制 =
    #   198 次 generate 调用 + 修复轮(是否触发取决于编译,按实际计)。
    #   本轮只写实现与自检,不录制;真实录制单独确认后再开。
    parser.add_argument('--gold-context', action='store_true',
                        help='两轮路径跳过第一轮 select,第二轮上下文改用 case 的 gold 表集合'
                             '(只在 --two-round 下有效)')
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
    --mode index 不需要 run_id(它不产磁带 / trace),失败时由
    build_index_command() 保证「不写半份缓存」,这里只打印短报错并返回 1。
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
    # poster / endpoint_config 是测试注入口(假端点 + 假配置),正式跑时
    # poster 走 endpoints.http_post、配置由 EndpointConfig.from_env() 读环境变量。
    # 这是全套装置唯一会打开网络的地方;下面所有路径都只读磁盘与磁带。
    if args.mode == 'index':
        build_index_command(args, poster=poster, config=endpoint_config)
        return

    # 先做参数校验:非法 run_id 会在拼路径之前就被挡住。
    if not _SAFE_NAME.fullmatch(args.run_id):
        raise ValueError(f'run_id 只能是字母数字下划线点横线: {args.run_id}')
    if args.rounds < 1:
        raise ValueError('rounds 必须 >= 1')
    # --gold-context 只在两轮生成路径上有意义:没开 --two-round 就没有「第一轮
    # select」可跳过;--start broken 同样没有生成轮。两种组合都直接报错退出,
    # 不静默忽略开关(下面这个分支在 gold_context=False 时一行不进)。
    if args.gold_context and not args.two_round:
        raise ValueError('--gold-context 只在 --two-round 打开时有效(没有第一轮 select 可跳过)')
    if args.gold_context and args.start != 'generate':
        raise ValueError('--gold-context 需要 --start generate(与 --two-round 一致)')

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
    # 公平模式下三档都要靠 metadata 算 select_models() 的列裁剪,所以也加载。
    metadata = (load_metadata(args.semantic_root)
                if args.context in ('rich', 'select') or args.fair_context
                or args.two_round or args.rules_full else None)
    index, prior = None, None
    if args.context == 'select' or args.fair_context:
        # 缓存先于 Cassette 校验:缺缓存或语料指纹不符时不留磁带 / trace 目录。
        # 传 metadata 与 loaded.layer 进去,load_index() 会用当前语义层重算
        # 170 份语料指纹,和缓存里的 corpus_sha256 比对 —— 语义层改了却忘了
        # 重建缓存,在这里就失败,不会拿旧向量静默地选表。
        # 注意默认路径下 names / rich 两种上下文连缓存都不打开,index 一直是
        # None;只有显式 --fair-context 才让它们也打开同一份缓存。
        # desc_budget 必须和建缓存那次一致:重算的是同一版语料,不是把
        # 压缩过的缓存拿全文语料去核对(那样会误报「请重建」)。
        index = load_index(args.retrieval_index, metadata, loaded.layer,
                           args.column_desc_budget)
        if args.prior_weight:
            # 先验从 200 题清单里人工写好的 gold SQL 统计,纯读盘、不联网。
            # 这是「用已有标注调检索」,不是新模型;alpha=0 时连清单都不读,
            # 让这一路真的能关干净。200 题复核的 gold 与它同源,所以打开
            # 先验后复核不构成独立验证(召回报告 §7 会写明)。
            prior = gold_frequency_prior(parse_question_sql_list(
                args.prior_questions, loaded.layer))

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
    # select 时三种配置还共用同一份 index / prior / top_n / 两个权重:同一道题
    # 在 A/B/C 里选出的表集合、渲染出的 {schema_context} 完全相同,唯一变量仍是
    # {feedback},这样才不会把「检索选表」和「反馈配置」两个变量混在一起。
    traces = {
        name: [run_case(case, name, prompts, cassette, loaded.layer, options,
                        max_rounds=args.rounds, run_id=args.run_id, start=args.start,
                        context=args.context, metadata=metadata,
                        index=index, top_n=args.top_n,
                        rerank_weight=args.rerank_weight,
                        prior=prior, prior_weight=args.prior_weight,
                        fair_context=args.fair_context,
                        value_domain_columns=args.value_domain_columns,
                        two_round=args.two_round,
                        rules_full=args.rules_full,
                        gold_context=args.gold_context)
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
    if args.fair_context:
        # 公平模式只在显式开关下多记这一项;默认路径的 options 形状不变。
        run_options['fair_context'] = True
    if args.two_round:
        # 只在显式开关下多记这一项;默认路径的 options 形状不变。
        run_options['two_round'] = True
    if args.rules_full:
        run_options['rules_full'] = True
    if args.gold_context:
        # 显式开关才多记这一项;默认关的 options 形状不变。
        run_options['gold_context'] = True
    if args.context == 'select' or args.fair_context:
        # 只记缓存内容指纹,不记路径 / 端点 / 密钥;默认的 top_n 与权重都不写,保持选项精简。
        # sha256_tree() 是对缓存文件 / 目录算出的输入指纹,和缓存自带的
        # corpus_sha256(语料指纹)不是一个东西:前者标「这次用了哪份缓存」,
        # 后者标「缓存里的 170 份说明是哪一版」。manifest 结构没改,
        # 只是读缓存的那次 run 在 options 里多了一项;默认路径的 trace 里
        # 不记 Selection 对象,公平模式才把共用的表名写进 context_models。
        run_options['retrieval_index_sha256'] = sha256_tree(args.retrieval_index)
        if args.top_n != DEFAULT_TOP_N:
            run_options['top_n'] = args.top_n
        # 非默认权重也只记一个数字,便于回看这次 run 的排序口径;默认值不写,
        # 保持既有 select manifest 的选项形状。
        if args.rerank_weight != DEFAULT_RERANK_WEIGHT:
            run_options['rerank_weight'] = args.rerank_weight
        # alpha 非默认时同样只记一个数字;开了先验才记先验清单的内容指纹,
        # 让 manifest 能回答「这次选表多吃了哪份标注」,仍不记端点 / 密钥 / 时间戳。
        if args.prior_weight != DEFAULT_PRIOR_WEIGHT:
            run_options['prior_weight'] = args.prior_weight
        if args.prior_weight:
            run_options['prior_questions_sha256'] = sha256_tree(args.prior_questions)
        # 语料压缩预算非默认时记一个数字,便于回看这次选表用的是哪版语料;
        # 默认值不写,保持既有 select manifest 的选项形状。
        if args.column_desc_budget != DEFAULT_DESC_BUDGET:
            run_options['column_desc_budget'] = args.column_desc_budget
        if args.value_domain_columns:
            # 阶段 A 的值域锚列开关:只在显式打开时记进 options,默认路径的
            # manifest 选项形状不变;打开后 select 档 prompt 会变,必须换新 run-id。
            run_options['value_domain_columns'] = True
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

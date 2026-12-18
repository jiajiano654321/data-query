# repair_lab/loop.py
# ---------------------------------------------------------------------------
# 单 case 的闭环:1 次 generate + 最多 (max_rounds - 1) 次 repair,
# 每一轮都调用 compile_sql(),由它的 ok 字段唯一决定成功(D5)。
# max_rounds 默认 3,即「最多 3 次编译尝试」(D4)。
#
# 一句话走一遍:
#   generate prompt -> LLM 出 SQL -> compile_sql 判对错 -> 失败就把
#   compile 返回的错误 dict 交给 feedback.py 变成 {feedback} -> 拼
#   repair prompt -> LLM 再出 SQL -> 再 compile ... 直到 ok 或用尽轮数。
#   每一轮的 SQL、LLM 原始回答、喂进去的反馈、完整 compile 结果都记进
#   trace,后面人工分析就靠这些原始记录,装置自己不下结论。
#
# 迭代 3 第二步在本文件里只动了「上下文怎么来」这一处:
#   names / rich 依旧按 case['models'](题目点名的表)渲染;
#   select 改成先按题目从缓存里选表(select_models),再渲染裁剪后的上下文。
# 除此之外闭环、修复反馈、trace 形状一个字都没变 —— 尤其 build_feedback()
# 仍然吃 case['models'],不会因为检索选出别的表而改变反馈内容;
# Selection 也不写进 trace,只体现在生成的 prompt 里(由磁带与 llm.prompt 复查)。
# 这样 A/B/C 与三种上下文才是单变量对照。
#
# 公平对照模式(fair_context=True,只由 cli 的 --fair-context 显式开启)改的是
# 「上下文和反馈里给哪些表」:先按题目跑一次 select_models(),把 Selection.models
# (含桥接表)当成三档共用的表集合;names / rich 不再看 case['models'],rich 只
# 去掉规则全文(模型与列的富信息一字不裁),select 仍用同一份 Selection 渲染;
# A/B/C 的 build_feedback() 也改吃这份集合,不再反查标准答案表。三档之间
# 因此只剩「信息详略」这一个变量。该集合会写进 trace 的 context_models 供
# 自动核对;默认 fair_context=False 时上述分支一个都不进,渲染、反馈、trace
# 与旧版逐字节一致,历史磁带照常回放。
#
# --two-round 是另一条默认关的显式分支:第一轮用现役 generate prompt 只改末句
# 任务指令让模型只选语义表 + 逐张理由(白名单来自该题 prompt 的 '- model' 行),
# 第二轮把选中的表重新渲染成完整上下文再写 SQL;第一轮调用与解析结果只写进
# 新增字段 table_selection,rounds[0]['llm'] 仍是写 SQL 那次调用,之后编译失败
# 走原来的 A/B/C 修复循环。--rules-full 是独立的规则全文开关,默认关。
# 两个开关都关时上面的分支一个都不进。
#
# --gold-context 是挂在两轮路径上的第三个默认关开关:第二轮 {schema_context}
# 不再用第一轮选表结果,改用 case['models'](gold 表集合),并整条跳过第一轮
# select 调用;table_selection 只记一个明确的跳过标记,不伪造回答 / 理由。
# 第二轮调用、渲染、后续 A/B/C 修复循环与既有字段含义一字不动,连修复轮的
# feedback_models 也用这套 gold 表,与第二轮上下文一致。默认关时本分支一行不进。
# 磁带 key 含 prompt 全文:打开后第二轮 prompt 与现役任何档都不同,必须换新
# --run-id 全量重录(198 次 generate + 按编译实际触发的修复轮),相对现役两轮臂
# 省掉 198 次 select;本轮只写实现与自检,不录制。
# ---------------------------------------------------------------------------
from __future__ import annotations

import re
from pathlib import Path

from sql_compiler import compile_sql

from .cases import render_context, render_rich_context
from .feedback import CONFIGS, build_feedback
from .llm import Call, CassetteConflict, CassetteMiss
from .retrieval import (
    DEFAULT_PRIOR_WEIGHT, DEFAULT_RERANK_WEIGHT, DEFAULT_TOP_N,
    render_retrieved_context, select_models,
)
from .two_round import (
    allowed_models, append_rules, parse_selection, render_selected_context,
    selection_prompt,
)

# 四份模板一个都不能少。三份 repair 模板对应 A/B/C;generate 只有一份,
# 三种配置共用它(而且 generate 调用的磁带 key 不含 config)。
PROMPT_FILES = {
    'generate': 'generate.txt',
    'repair_A': 'repair_A.txt',
    'repair_B': 'repair_B.txt',
    'repair_C': 'repair_C.txt',
}
# 模板里必须出现的占位符。改措辞时最容易漏掉的就是这些 {xxx},
# 漏了会让 str.format 在实验跑到一半时才抛 KeyError,所以启动时先验。
_GENERATE_FIELDS = ('question', 'schema_context')
_REPAIR_FIELDS = ('question', 'schema_context', 'sql', 'feedback', 'round')


def load_prompts(directory: Path | str) -> dict[str, str]:
    """读入四个模板并确认占位符齐全,避免改措辞时漏掉变量。

    返回 {key: 模板原文},key 就是 PROMPT_FILES 的键。
    注意:这里读出来的文本会原样进 prompt、进磁带 key。任何改动(哪怕
    加一个空格)都会改变 hash,必须重新录制磁带;这也是为什么模板是
    单独的文件而不是写死在代码里 —— 便于审阅和版本化。
    """
    root = Path(directory)
    prompts = {}
    for key, filename in PROMPT_FILES.items():
        path = root / filename
        if not path.is_file():
            raise ValueError(f'缺少 prompt 文件: {path}')
        text = path.read_text(encoding='utf-8')
        for field in _GENERATE_FIELDS if key == 'generate' else _REPAIR_FIELDS:
            if '{' + field + '}' not in text:
                raise ValueError(f'prompt 文件 {path} 缺少占位符 {{{field}}}')
        prompts[key] = text
    return prompts


def render_prompt(template: str, **values) -> str:
    """把模板里的 {xxx} 用对应值替换掉(就是 str.format 的一层薄封装)。

    str.format 会忽略多传进来的值,所以 run_case() 里 generate 和 repair
    可以统一多传 sql / feedback / round,generate 模板用不上的字段会被
    自然丢掉,不必为两种模板写两套调用。
    """
    return template.format(**values)


def extract_sql(text: str) -> str:
    """从 LLM 输出里取出单条 SELECT,容忍 Markdown 代码块与多余说明。

    LLM 常见的四种输出都能处理:
      'SELECT amt FROM orders'                        -> 原样
      '```sql\\nSELECT ...\\n```'                      -> 去掉围栏和语言标记
      '```\\nSELECT ...;\\n```'                        -> 去掉围栏和结尾分号
      '好的,SQL 如下:\\nSELECT amt FROM orders;'      -> 丢掉 SELECT 前的说明
    步骤:先剥外层 ``` 围栏(有 'sql' 语言标记就再丢第一行),再从第一个
    独立的 select 单词处截断,最后去掉尾部空白/分号。
    这里只做「取文本」,不做语法检查 —— SQL 合不合法完全交给 compile_sql()。
    """
    sql = text.strip()
    if sql.startswith('```'):
        # split('```') 后第 1 段就是第一对围栏之间的正文;没有闭合围栏时
        # 取到空串,后面 compile_sql 会给出 parse_error,照常进修复流程。
        parts = sql.split('```')
        sql = parts[1] if len(parts) > 1 else ''
        if sql.lower().lstrip().startswith('sql'):
            sql = sql.split('\n', 1)[1] if '\n' in sql else ''
    # 正则里的单词边界只匹配独立的 select,避免把 'selected' 之类当成起点;
    # 从这里截断就等于丢掉 LLM 夹带的前置说明。
    match = re.search(r'\bselect\b', sql, re.IGNORECASE)
    if match:
        sql = sql[match.start():]
    return sql.strip().rstrip(';').strip()


def run_case(case: dict, config: str, prompts: dict, cassette, layer, options,
             max_rounds: int = 3, run_id: str = '', start: str = 'generate',
             context: str = 'names', metadata=None, index=None,
             top_n: int = DEFAULT_TOP_N,
             rerank_weight: float = DEFAULT_RERANK_WEIGHT,
             prior: dict[str, float] | None = None,
             prior_weight: float = DEFAULT_PRIOR_WEIGHT,
             fair_context: bool = False,
             value_domain_columns: bool = False,
             two_round: bool = False,
             rules_full: bool = False,
             gold_context: bool = False) -> dict:
    """跑完一个 case,返回可直接 json.dumps 的 trace。

    参数:
        case: load_cases() 给的一条题目(用 question / models / id)。
        config: 'A' / 'B' / 'C',决定每轮修复时 {feedback} 的内容。
        prompts: load_prompts() 的四份模板。
        cassette: Cassette 实例,record 或 replay 模式都走它取 LLM 回答。
        layer / options: 直接传给 compile_sql(),本模块不改语义层。
        max_rounds: 最多几次 compile_sql() 尝试,默认 3 = 1 次生成 + 最多 2 次修复。
        run_id: 只写进 trace 便于归属,不参与任何计算。
        start: 'generate'(默认,LLM 凭题干生成) / 'broken'(第 1 轮直接用
               case['broken_sql'],不发 generate 调用)。
        context: 'names'(默认,迭代 2 的名字清单) / 'rich'(选中 model 的
                 完整业务信息 + 规则全文) / 'select'(检索式裁剪上下文)。
                 三者只换 {schema_context} 的文本,不换闭环流程;
                 但 prompt 变了就会改变磁带 key,录制必须换新 --run-id。
        metadata: rich / select 都要的富元数据(列说明 / 样本值等)。
        index / top_n / rerank_weight: select 用的确定性缓存、最终挑几张表、
                 精排分在三路加权里的权重。缓存由 cli._run() 在读磁带之前
                 加载好传进来,这里只读不算向量、更不联网;后两项只影响这次
                 排序,不改动缓存内容,与 recall.py 的口径保持一致。
        prior / prior_weight: 可开关的清单频次先验字典(由 cli._run() 从
                 200 题清单 gold 纯读盘统计)与 alpha。这里只往 select_models()
                 透传,不解析清单;alpha=0 或 prior=None 就是关掉这一路。
        fair_context: 公平对照模式开关,默认 False。True 时三档(含 names /
                 rich)共用同一份检索结果的表集合来渲染上下文与构造反馈,
                 rich 不附规则全文,并把该集合写进 trace 的 context_models;
                 False 时所有分支都保持改动前的逐字节行为。
        value_domain_columns: select 上下文的值域锚列开关,默认 False。开启后
                 (只在 context='select' 或 fair_context=True 时才有意义)把分区列
                 与地理层级列的富信息也送进 select 上下文,让正确表的 dt /
                 country 等值域样例可查;只改 select 档渲染,names / rich 与
                 默认路径逐字节不变。
        two_round: 两轮生成开关,默认 False。True 时先按现役 generate prompt
                 (只改末句任务指令)让模型只选语义表 + 逐张理由,再把选中的表
                 重新渲染成完整上下文让它写 SQL;第一轮调用与选表结果只记进
                 新增字段 table_selection,rounds[0]['llm'] 仍是写 SQL 那次调用,
                 之后编译失败走原来的 A/B/C 修复循环。False 时本分支一行不进。
        rules_full: 规则全文独立开关,默认 False。True 时把整篇 20 条规则附到
                 生成 / 修复用的上下文末尾(两轮路径由第二轮上下文自带),不带
                 按题检索、不裁片段;rich 档本来就带规则则不重复追加。
        gold_context: gold 上下文开关,默认 False,且只在 two_round=True 时有效。
                 True 时整条跳过第一轮 select 调用,第二轮 {schema_context} 与
                 修复反馈改用 case['models'](gold 表集合)渲染;table_selection
                 只记跳过标记。False 时本分支一行不进,默认路径逐字节不变。
    返回 dict 的关键字段:
        rounds: 每轮一条,含本轮 SQL、LLM 调用记录、喂进去的 feedback、
                完整的 compile 结果;
        final_ok / stop_reason / rounds_used: 最后一轮编译是否成功、
                为什么停(ok | max_rounds)、实际用了几轮;
        model / temperature: 取自 cassette.config(replay 时来自磁带)。
    成功判据只有 compile_sql()['ok']。expected_physical_sql 只是原样抄进
    trace 供人工对照,不做 AST 等价判定、不自动出实验结论(D5)。
    """
    if config not in CONFIGS:
        raise ValueError(f'unknown config: {config}')
    if max_rounds < 1:
        raise ValueError('max_rounds 必须 >= 1')
    if start not in ('generate', 'broken'):
        raise ValueError(f'unknown start: {start}')
    if context not in ('names', 'rich', 'select'):
        raise ValueError(f'unknown context: {context}')
    if context == 'rich' and metadata is None:
        raise ValueError('--context rich 需要已加载的 metadata')
    if context == 'select' and (metadata is None or index is None):
        raise ValueError('--context select 需要已加载的 metadata 与检索缓存')
    if fair_context and (metadata is None or index is None):
        raise ValueError('公平对照模式需要已加载的 metadata 与检索缓存')
    # 下面三个开关的校验只在打开时生效,默认关的路径一个分支都不多走。
    if two_round and metadata is None:
        raise ValueError('两轮生成需要已加载的 metadata')
    if two_round and start != 'generate':
        raise ValueError('两轮生成只支持 --start generate')
    if rules_full and metadata is None:
        raise ValueError('--rules-full 需要已加载的 metadata')
    # gold_context 只在两轮生成路径上有效;单独打开或配 --start broken 直接报错,
    # 不静默忽略。默认关时这两个分支都不进。
    if gold_context and not two_round:
        raise ValueError('--gold-context 只在两轮生成(--two-round)下有效')
    if gold_context and start != 'generate':
        raise ValueError('--gold-context 只支持 --start generate')

    # question 和 schema_context 在 generate / 各轮 repair 里都一样,先算一份。
    # 这也是 A/B/C 上下文相同的保证:三份配置只有 config 和 {feedback} 不同。
    selection = None
    if fair_context or context == 'select':
        # 只拿 question 到缓存里查:这道题的字面 top-K ∪ 向量 top-K 候选与
        # 逐候选 rerank 分早就在缓存里了,select_models() 纯离线排序、补桥接表、
        # 裁列,产出 Selection。公平模式下三档共用这一份结果,且不重复检索。
        selection = select_models(case['question'], index, layer, metadata,
                                  top_n=top_n, rerank_weight=rerank_weight,
                                  prior=prior, prior_weight=prior_weight,
                                  value_domain_columns=value_domain_columns)
    # 上下文与反馈里给哪些表:公平模式一率用检索结果(含桥接表),否则沿用
    # case['models'](题目点名 / 标准答案表)。这是本轮唯一的变量来源。
    context_models = selection.models if fair_context else case['models']
    # context_models 是「送达集合」(公平模式下写进 trace,不能改含义);
    # 两轮模式的反馈改吃第一轮选中的表,所以单独留一个变量。
    feedback_models = context_models
    if context == 'names':
        schema_context = render_context(layer, context_models)
    elif context == 'rich':
        # 公平模式把规则策略对齐到另外两档:去掉 20 条规则全文,但不裁
        # 任何 model / 列的富信息,避免把「长度」也混进单变量对照。
        schema_context = render_rich_context(layer, context_models, metadata,
                                            include_rules=not fair_context)
    else:
        # 再把 Selection 渲染成 model 说明 + 裁剪列 + 两端都在集合内的关系,
        # 不附 20 条规则全文(第一步已单独验证过规则的作用)。
        schema_context = render_retrieved_context(layer, metadata, selection)
    if rules_full and not two_round and not (context == 'rich' and not fair_context):
        # 独立开关:非两轮路径把整篇规则附到现役上下文末尾;rich 档原本就有,不重复。
        # 两轮路径不在这里加,第一轮的 prompt 必须保持「只改末句」可逐字节复核,
        # 规则全文由第二轮的 render_selected_context() 自带。
        schema_context = append_rules(schema_context, metadata)
    # 之后 generate 与各轮 repair 都用同一段 schema_context;
    # 检索结果只经这段文本影响 LLM,不进 trace 的新字段、也不进磁带 key 以外的计算。
    common = {'question': case['question'], 'schema_context': schema_context}
    table_selection = None
    if start == 'broken':
        # 固定起点:第 1 轮的 SQL 是评测集里那条注入好缺陷的 broken_sql,
        # 不调 generate、不往磁带写 generate 记录;rounds[0]['llm'] 写 None
        # 就是「这一轮不是 LLM 写的」的标记。第 2 轮起仍是原来的 repair 流程,
        # 反馈来自本轮 compile_sql(broken_sql) 的真实结果(与 case 里存好的
        # feedback_json 逐字一致,由 test_s2gs_official.py 保证)。
        broken = case.get('broken_sql')
        if not isinstance(broken, str) or not broken.strip():
            raise ValueError(f"case {case['id']} 缺少 broken_sql,--start broken 需要它")
        sql = broken
        llm_record = None
    elif two_round:
        # 第一轮选表 + 第二轮写 SQL;既有 rounds / 判分字段含义不变,
        # 第一轮的答案与解析状态只落在新增字段 table_selection 里。
        sql, llm_record, table_selection, feedback_models, common = _two_round_generate(
            case, prompts, cassette, layer, metadata, common, rules_full,
            gold_context=gold_context)
    else:
        # 第 1 轮:生成。多传的 sql / feedback / round 会被 generate 模板忽略。
        prompt = render_prompt(prompts['generate'], sql='', feedback='', round=1, **common)
        call = Call('generate', None, case['id'], 1, prompt)
        response = cassette.complete(call)
        sql = extract_sql(response)
        llm_record = _record(call, cassette, response)

    feedback = None                 # 第 1 轮没有「上一轮错误」,trace 里写 null
    rounds: list[dict] = []
    result: dict = {'ok': False}    # 循环前的占位值;max_rounds>=1 保证会被覆盖
    stop_reason = 'max_rounds'      # 默认「用尽轮数」,编译成功才改成 'ok'
    for number in range(1, max_rounds + 1):
        # 每轮先编译当前 SQL,把结果原样记下来(含 phase / error / hints)。
        result = compile_sql(sql, layer, options)
        rounds.append({'round': number, 'sql': sql, 'llm': llm_record,
                       'feedback': feedback, 'compile': result})
        # 注意 feedback 的含义:第 N+1 轮里存的,是「第 N 轮编译失败后
        # 用来请求这次修复的那段反馈」;第 1 轮是 None。
        if result['ok']:
            stop_reason = 'ok'
            break
        if number == max_rounds:
            # 已经是最后一次编译机会了,不再调 LLM,直接以 max_rounds 收尾。
            break

        # 编译失败 -> 构造这一档配置的反馈 -> 拼 repair prompt -> 再问 LLM。
        # 默认路径反馈仍按 case['models'] 构造(旧磁带口径);公平模式改吃
        # 同一批检索表,C 档的「定向语义对象」不再反查标准答案表。
        feedback = build_feedback(config, result, layer, feedback_models)
        prompt = render_prompt(prompts[f'repair_{config}'], sql=sql,
                               feedback=feedback, round=number + 1, **common)
        call = Call('repair', config, case['id'], number + 1, prompt)
        response = cassette.complete(call)
        llm_record = _record(call, cassette, response)
        sql = extract_sql(response)

    trace = {
        'run_id': run_id,
        'case_id': case['id'],
        'config': config,
        'question': case['question'],
        'models': sorted(set(case['models'])),   # 去重排序,trace 逐字节稳定
        'expected_physical_sql': case.get('expected_physical_sql'),
        # 把本次编译参数记进 trace,便于回看;注意 manifest 里只记其中三项。
        'options': {
            'dialect': options.dialect,
            'emit': options.emit,
            'max_expansion_depth': options.max_expansion_depth,
            'max_rounds': max_rounds,
        },
        'model': cassette.config.model,
        'temperature': cassette.config.temperature,
        'rounds': rounds,
        'final_ok': bool(result['ok']),          # 等于最后一轮 compile 的 ok
        'rounds_used': len(rounds),
        'stop_reason': stop_reason,
    }
    if fair_context:
        # 公平模式专用字段:把「三档共用的那批表」写进产物,供自动核对;
        # 默认路径不写这个键,trace 与旧版逐字节一致。
        trace['context_models'] = sorted(set(context_models))
    if table_selection is not None:
        # 两轮模式专用字段:第一轮的调用记录、选表清单、逐张理由与解析状态。
        # 只新增键,不改写 rounds / grade / final_ok 任何既有字段的含义。
        trace['table_selection'] = table_selection
    return trace


def _two_round_generate(case, prompts, cassette, layer, metadata, common, rules_full,
                        gold_context: bool = False):
    """第一轮只选表,第二轮只给选中表的完整上下文写 SQL。

    返回 (sql, llm_record, table_selection, feedback_models, common);
    第 4 项是第二轮用的表集合,只用于修复反馈(与第二轮上下文一致),
    **不回写 trace 的 context_models** —— 那是送达集合,两轮开关不能改它;
    第 5 项让之后的修复轮沿用第二轮的上下文,反馈档仍是原来的 A/B/C。
    两轮各一次 cassette.complete()(role='select' / 'generate',round=1),
    config 都是 None,所以 A/B/C 共用同一条磁带记录。第一轮 prompt 由现役
    generate prompt 只改末句得到;第二轮把选中的表重新渲染,不塞 gold / fixed_sql。
    调用抛错(除磁带 Miss / 冲突必须照常上抛)按异常记进状态、空回答进分母,
    不重试、不补样本。
    gold_context=True 是唯一接缝:不构造、不发送第一轮 Call('select', ...)、
    不解析,chosen 直接取 case['models'](gold);第二轮调用仍是同一个
    Call('generate', None, case['id'], 1, second_prompt),只是 schema_context
    换成 gold 上下文,table_selection 只记跳过标记。磁带 key 含 prompt 全文,
    因此这次录制必须换新 --run-id,详见 cli.py 里 --gold-context 的长注释。
    """
    if gold_context:
        # 整条跳过第一轮:不发调用、不解析回答、不伪造理由。
        # sorted(set(...)) 与现役 trace 的 models 口径一致,不做裁剪、不查 gold SQL。
        chosen = sorted(set(case['models']))
    else:
        first_prompt = selection_prompt(
            render_prompt(prompts['generate'], sql='', feedback='', round=1, **common))
        allowed = allowed_models(first_prompt)
        select_call = Call('select', None, case['id'], 1, first_prompt)
        first_response, select_status = _safe_complete(cassette, select_call)
        answer = parse_selection(first_response, allowed)
        chosen = answer['models']
    # 第二轮上下文只含 chosen 表;rules_full 打开时附整篇 20 条规则。
    # gold_context 下 chosen 来自 gold,渲染仍是现役 rich 档的完整上下文口径。
    second_context = render_selected_context(layer, metadata, chosen, rules_full=rules_full)
    second_prompt = render_prompt(prompts['generate'], question=case['question'],
                                  schema_context=second_context,
                                  sql='', feedback='', round=1)
    generate_call = Call('generate', None, case['id'], 1, second_prompt)
    second_response, generate_status = _safe_complete(cassette, generate_call)
    llm_record = _record(generate_call, cassette, second_response)
    if gold_context:
        # 明确记下「本轮未发第一轮调用」:status / call_status 都写跳过,
        # llm 为 None,不伪造第一轮回答、理由或解析状态。
        table_selection = {
            'status': 'skipped_gold_context',
            'models': list(chosen),
            'llm': None,
            'call_status': {'select': 'skipped_gold_context', 'generate': generate_status},
        }
    else:
        table_selection = {
            **answer,
            'allowed_count': len(allowed),
            'llm': _record(select_call, cassette, first_response),
            'call_status': {'select': select_status, 'generate': generate_status},
        }
    return (extract_sql(second_response), llm_record, table_selection,
            tuple(chosen), {'question': case['question'], 'schema_context': second_context})


def _safe_complete(cassette, call: Call):
    """两轮路径专用的调用保护:真 LLM 抛错记状态并当空回答继续,不重试。

    磁带 Miss / 冲突是回放完整性问题,必须照常上抛(CassetteMiss / Conflict
    都是 RuntimeError 子类,所以先单独接住再 raise)。
    """
    try:
        return cassette.complete(call), 'ok'
    except (CassetteMiss, CassetteConflict):
        raise
    except (RuntimeError, ValueError, OSError) as exc:
        # 只记异常类名:URL / 端点之类的字符串可能出现在 exc 的文本里,
        # 不能让它经 trace 落进产物;题号已在 call 与 trace 里,足够定位。
        return '', f'error:{type(exc).__name__}'


def _record(call: Call, cassette, response: str) -> dict:
    """把一次 LLM 调用整理成 trace 里 rounds[i]['llm'] 的形状。

    和磁带里的 call 字段不同:这里记的是「本轮 SQL 是怎么来的」——
    role / config / round / 磁带 key / 完整 prompt / LLM 原始回答。
    generate 的 config 同样强制写成 None,和 Cassette.key() 的约定一致。
    key 让人能反查磁带里的那一行;prompt / response 原样保留,方便人工
    复盘 LLM 到底被问了什么、答了什么(这里不做任何清洗或截断)。
    """
    return {
        'role': call.role,
        'config': None if call.role == 'generate' else call.config,
        'round': call.round,
        'key': cassette.key(call),
        'prompt': call.prompt,
        'response': response,
    }

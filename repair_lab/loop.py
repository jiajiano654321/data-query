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
# ---------------------------------------------------------------------------
from __future__ import annotations

import re
from pathlib import Path

from sql_compiler import compile_sql

from .cases import render_context, render_rich_context
from .feedback import CONFIGS, build_feedback
from .llm import Call
from .retrieval import DEFAULT_TOP_N, render_retrieved_context, select_models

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
             top_n: int = DEFAULT_TOP_N) -> dict:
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
        metadata: rich / select 都要的富元数据。
        index / top_n: select 用的确定性缓存与 top-N。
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

    # question 和 schema_context 在 generate / 各轮 repair 里都一样,先算一份。
    # 这也是 A/B/C 上下文相同的保证:三份配置只有 config 和 {feedback} 不同。
    if context == 'names':
        schema_context = render_context(layer, case['models'])
    elif context == 'rich':
        schema_context = render_rich_context(layer, case['models'], metadata)
    else:
        selection = select_models(case['question'], index, layer, metadata, top_n=top_n)
        schema_context = render_retrieved_context(layer, metadata, selection)
    common = {'question': case['question'], 'schema_context': schema_context}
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
        feedback = build_feedback(config, result, layer, case['models'])
        prompt = render_prompt(prompts[f'repair_{config}'], sql=sql,
                               feedback=feedback, round=number + 1, **common)
        call = Call('repair', config, case['id'], number + 1, prompt)
        response = cassette.complete(call)
        llm_record = _record(call, cassette, response)
        sql = extract_sql(response)

    return {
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

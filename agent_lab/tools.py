# agent_lab/tools.py
# ---------------------------------------------------------------------------
# 工具箱：七个动作的分派 —— 其中六个 -> 仓库里现成函数的【只读导入】，
# choose_tables 只是纯记录（记进 Context + 回灌观察），不调现成函数。
#
# 这个文件里没有任何「第一步干啥、第二步干啥」的代码。它只回答一个问题：
#   「模型写了这张便条，我该调哪个函数、把什么文本递回去？」
# 顺序、调用哪个工具、什么时候停，全在 run.py 的循环里由模型自己定。
#
# 两段内容：
#   1) build_context()：开跑前一次性把只读输入加载好（语义层 / 富信息 /
#      检索缓存 / 只读 DuckDB 连接），装进一个 Context 对象反复用；
#   2) dispatch(action, ctx)：按便条里的 type 分派，返回一个「观察」字符串，
#      循环会把它包成 {'role':'user','content':'观察: <结果>'} 递给模型。
#
# dispatch 遇到不认识的 type、缺参数、底层函数抛错时，一律【往上抛】，
# 不自己吞掉、不重试；由循环统一记一行、把报错类型念回给模型。
# ---------------------------------------------------------------------------
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from exec_lab.judge import run_one
from exec_lab.translate import translate
from repair_lab.cases import render_rich_context
from repair_lab.metadata import load_metadata
from repair_lab.recall import gold_frequency_prior, parse_question_sql_list
from repair_lab.retrieval import select_models
from repair_lab.retrieval_index import load_index
from sql_compiler import compile_sql
from sql_compiler.layer import load_layer

# 用本文件位置反推仓库根目录，这样从任何工作目录跑 `python -m agent_lab`
# 都能找到 semantic_schema / retrieval/index.json / 本地抽样库。
ROOT = Path(__file__).resolve().parents[1]
# 就是 system 说明里给模型的那七个动作，也用于未知 type 的报错提示。
ACTIONS = ('select_tables', 'inspect_table', 'write_sql', 'compile',
           'execute_equiv', 'finish', 'choose_tables')
# 现役 C 档基线用的先验清单（--prior-questions 的值），纯读盘、不联网。
# 与 cli.py 里 gold_frequency_prior(parse_question_sql_list(...)) 同一口径。
PRIOR_QUESTIONS = ROOT / '200道问题SQL清单-20261214.md'


@dataclass
class Context:
    """一次运行共享的「书包」：只读输入 + 程序替模型记着的两条状态。

    question    本次题目原文，select_tables 要用它去检索；
    layer       语义层（load_layer 的 .layer），编译 / 渲染上下文都要；
    metadata    业务富信息索引（说明、样本值、枚举值等）；
    index       预先算好的检索缓存（字面 / 向量 / 精排分）；
    prior       清单频次先验字典，按现役 cli.py 口径从 200 题清单 gold 统计；
    con         只读挂好本地抽样库的 DuckDB 连接；
    sql         「当前 SQL」：write_sql 记下，compile / execute_equiv 读它；
    chosen_tables choose_tables 便条选定的语义表名清单（纯记录，不校验不裁剪）；
    chosen_reason choose_tables 便条带回的逐张理由文本（纯记录，不校验不裁剪）；
    final_sql   finish 便条带回来的最终 SQL，没有 finish 时是 None；
    stop_reason 循环怎么结束的：'finish' 或 '达上限'，由 run.py 写。

    前五项加载完就不改；这个包不会去动语义层、YAML、缓存或库文件。
    """
    question: str
    layer: object
    metadata: object
    index: object
    prior: dict[str, float]
    con: object
    sql: str = ''
    chosen_tables: list[str] = field(default_factory=list)
    chosen_reason: str = ''
    final_sql: str | None = None
    stop_reason: str = field(default='')


def build_context(question: str) -> Context:
    """开跑前调一次：把四份只读输入装满，再开一条只读 DuckDB 连接。

    这四份东西加载都有成本（170 张表的 YAML、检索缓存的指纹校验），
    所以只在循环外做一次，之后每一步都复用同一个 Context。
    """
    # load_layer 返回 LoadResult（layer / warnings / errors），不是直接给 layer：
    # errors 非空时 layer 是 None，后面编译会全按「表未登记」失败，
    # 与其让模型对着一堆莫名奇妙的编译错误绕圈，不如这里就报清楚。
    loaded = load_layer(ROOT / 'semantic_schema', dialect='hive')
    if loaded.errors or loaded.layer is None:
        raise RuntimeError('语义层加载失败')
    layer = loaded.layer
    metadata = load_metadata(ROOT / 'semantic_schema')
    # desc_budget=800 必须和建缓存那次用的一样：load_index 会拿当前语义层
    # 重算语料指纹来对账，口径不一致会直接报「请重建」。这里不调检索参数，
    # 只是按既有缓存的口径读回来。
    index = load_index(ROOT / 'retrieval' / 'index.json', metadata, layer,
                       desc_budget=800)
    # 基线对齐修复：现役 cli.py 在 --prior-weight 非 0 时从清单 gold 算出
    # prior 再透传给 select_models；以前这里没算（等价 prior=None），
    # 于是 agent 拿到的候选表池子和 C 档基线不同源。这里按现役口径算一次，
    # 只补「同一份输入」，不改任何检索参数、不重建缓存、不联网。
    prior = gold_frequency_prior(parse_question_sql_list(PRIOR_QUESTIONS, layer))

    # 只读挂盘上的抽样库：内存 duckdb.connect() + READ_ONLY ATTACH 文件，
    # 所以 execute_equiv 再怎么跑都不会写坏本地 .duckdb。
    # ATTACH 不能参数化，路径里的单引号按 SQL 规则翻倍转义。
    import duckdb
    db = (ROOT / 'data' / 'local_sample' / 'aw_hive.duckdb').resolve().as_posix()
    con = duckdb.connect()
    con.execute(f"ATTACH '{db.replace(chr(39), chr(39) * 2)}' AS aw_hive (READ_ONLY)")
    # USE + search_path 让「短表名」也能解析：模型 SQL 里写的是语义短名
    # （如 dwd_device_history_track_di），而库里的表挂在 final_szlm 等 schema 下。
    con.execute('USE aw_hive')
    con.execute("SET search_path='final_szlm,dsp,bigworktest,locate_db,platform'")
    return Context(question=question, layer=layer, metadata=metadata,
                   index=index, prior=prior, con=con)


def _render_brief(name: str, ctx: Context) -> str:
    """inspect_table(detail=brief) 的目录页：现成富信息字段的一个子集。

    字段、取值、排序全部照抄 render_rich_context 用的那批 metadata 对象
    （model.description / core_scene / columns 里的 type / description），
    不重算、不归纳、不另排序；只把多行文本换成单行可解析 JSON。
    """
    # render_context 的同款校验：表名不存在就抛 unknown model，异常口径不变。
    if name not in ctx.layer.models:
        raise ValueError(f'unknown model: {name}')
    model = ctx.metadata.models.get(name)
    columns = []
    if model is not None:
        # 与 render_rich_context 一样按列名排序（dict 的键天然去重）。
        for column_name in sorted(model.columns):
            col = model.columns[column_name]
            item = {'name': column_name}
            # 与现成函数一样只在 value 非空时写字段，不补默认值、不改写措辞。
            for key, value in (('type', col.type), ('description', col.description)):
                if value:
                    item[key] = value
            columns.append(item)
    payload = {'table': name}
    if model is not None:
        for key, value in (('description', model.description),
                           ('core_scene', model.core_scene)):
            if value:
                payload[key] = value
    payload['columns'] = columns
    return json.dumps(payload, ensure_ascii=False, separators=(',', ':'))


def dispatch(action: dict, ctx: Context) -> str:
    """把一张便条变成一个观察字符串；这是除 finish 外全部动作的分派处。

    注意这里只有一串 if，没有 for、没有预排的动作表、没有「第几步该干啥」：
    每次调用只看模型刚写的这一张便条。finish 不在这里实现 —— 它要结束
    循环，属于 run.py 的职责；dispatch 只在未知 type 时把七个名字报回去。
    """
    if not isinstance(action, dict):
        raise ValueError('动作必须是 JSON 对象')
    kind = action.get('type')

    # 动作 1：查候选表。参数按本轮约定写死（top_n=20 / rerank_weight=0.3 /
    # prior_weight=1.0 / value_domain_columns=True），不提供调节开关；
    # prior 按现役口径补上（基线对齐修复，其余参数一个不动）。
    #
    # 本轮唯一的新变量是「观察形状」：select_models 返回的 Selection 里
    # .models 是最终表名（含桥接表），.scores 是现成的每张表分值。
    # 以前只把 .models 裸名单递给模型；现在按 .scores 降序排（同分按表名
    # 升序做稳定 tiebreak），从 1 连续编号，输出单行可解析的 JSON：
    #   {"ranked_tables":[{"rank":1,"table":"...","score":0.123456}, ...]}
    # 遍历的仍是 selection.models 本身，所以表一项不多一项不少；
    # 分值直接取 selection.scores[name]，不重算、不改精度、不再 round；
    # candidates / bridges / columns 一律不进观察。
    if kind == 'select_tables':
        selection = select_models(ctx.question, ctx.index, ctx.layer, ctx.metadata,
                                  top_n=20, rerank_weight=0.3,
                                  prior=ctx.prior, prior_weight=1.0,
                                  value_domain_columns=True)
        ranked = sorted(selection.models,
                        key=lambda name: (-selection.scores[name], name))
        items = [{'rank': rank, 'table': name, 'score': selection.scores[name]}
                 for rank, name in enumerate(ranked, 1)]
        return json.dumps({'ranked_tables': items}, ensure_ascii=False,
                          separators=(',', ':'))

    # 动作 2：看一张表的富信息，按 detail 决定看多深。
    # 缺省 / full 走原来的详情页：render_rich_context 的参数是
    # (layer, 表名列表, metadata)，这里就传单元素列表 [table]；
    # include_rules=False 只去掉末尾的业务规则全文，列说明一字不少。
    # brief 走目录页，字段只是同一批 metadata 的子集（见 _render_brief）。
    # 表名不存在时 render_context 会抛 ValueError('unknown model: ...')，
    # 循环会把报错类型念回给模型，让它自己改名字。
    if kind == 'inspect_table':
        detail = action.get('detail', 'full')
        if detail == 'full':
            return render_rich_context(ctx.layer, [action['table']], ctx.metadata,
                                       include_rules=False)
        if detail != 'brief':
            raise ValueError(f'detail 只能是 brief / full: {detail!r}')
        return _render_brief(action['table'], ctx)

    # 动作 3：写 SQL。程序只是把这条文本记进 ctx.sql，
    # 不编译、不校验、不执行 —— 那些是后面两个动作的事。
    if kind == 'write_sql':
        ctx.sql = action['sql']
        return '已收下'

    # 动作 4：编译「当前 SQL」。compile_sql 成功和失败都返回纯 dict，
    # 只挑 ok / phase / error / hints 四项递回去（成功时通常就 {"ok": true}），
    # 不把 physical_sql 之类的大字段塞进会话里占 token。
    if kind == 'compile':
        result = compile_sql(ctx.sql, ctx.layer)
        return json.dumps({key: result[key]
                           for key in ('ok', 'phase', 'error', 'hints') if key in result},
                          ensure_ascii=False)

    # 动作 5：跑库看执行状态 / 报错。按约定先用 exec_lab.translate.translate
    # 把当前 SQL 转成 DuckDB 方言，再把译后 SQL 交给 exec_lab.judge.run_one。
    # （run_one 内部自己还会 translate 一次，重复转译对单条只读查询无害，
    #  这里照约定保留两步。）run_one 把翻译 / 执行失败统一变成
    # {'status': 'cannot_run', 'reason': ...}，不会抛异常炸掉循环。
    # 观察里只留状态、报错、列数、译后 SQL、notes 和行数，不把 rows 的
    # 实际内容整包塞回会话；完整信息以观察全文的形式存进轨迹文件。
    if kind == 'execute_equiv':
        duck_sql, _ = translate(ctx.sql)
        result = run_one(ctx.con, duck_sql)
        summary = {key: result[key]
                   for key in ('status', 'reason', 'cols', 'duck_sql', 'notes')
                   if key in result}
        if 'rows' in result:
            summary['row_count'] = len(result['rows'])
        return json.dumps(summary, ensure_ascii=False)

    # 动作 7：显式拍板用哪几张表。纯记录：把便条里的清单和理由原样存进
    # Context，再把「已选定 + 清单 + 理由」作为一条观察递回去；
    # 不校验表名、不去重、不裁剪、不兜底，也不改后面任何动作的行为。
    if kind == 'choose_tables':
        ctx.chosen_tables = action['tables']
        ctx.chosen_reason = action['reason']
        return (f'已选定: {json.dumps(ctx.chosen_tables, ensure_ascii=False)}'
                f'；理由: {ctx.chosen_reason}')

    # 走到这里说明模型写了不在清单里的动作；抛出去，让循环报一行类型。
    raise ValueError(f'未知动作 type: {kind!r};可用动作: {", ".join(ACTIONS)}')

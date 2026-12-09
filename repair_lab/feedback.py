# repair_lab/feedback.py
# ---------------------------------------------------------------------------
# 本模块决定 A/B/C 的 {feedback} 内容,也就是三档反馈的阶梯:
#   A 不给错误细节;B 给 compile_sql 的原始错误 JSON;C 再加一份按 hints
#   从 SemanticLayer 里查出来的「相关语义对象」清单。
# 代码里 A/B/C 只在这里分叉;但要注意 prompts/repair_*.txt 三份模板的
# 首句措辞目前也不一样(草稿状态),严格单变量对照时应改成三份完全一致、
# 只靠 {feedback} 区分,详见迭代 2 计划 §10 的待决项。
#
# 实验想验证的问题:编译器返回的结构化错误 JSON,能不能让 LLM 定向修复
# 错误 SQL?所以三档反馈是逐级加信息的「阶梯」:
#   A = 基线(只知道失败) -> B = 拿到错误 JSON -> C = 错误 JSON + 相关 schema。
# generate 阶段三份配置共用同一个 prompt 和同一条磁带记录,只有这里分叉。
# ---------------------------------------------------------------------------
from __future__ import annotations

import json

# 三种反馈配置的名字,全工程共用这一份定义(CLI 的 --config、loop 的校验等)。
# 顺序也是产物目录 A/ B/ C/ 和 summary 的键顺序,不要随意改。
CONFIGS = ('A', 'B', 'C')

# A 档固定话术:明确说「不提供错误细节」,避免 LLM 从措辞里猜到 hint。
_NO_DETAILS = '编译失败。请重写一条合法的模型 SQL(本轮不提供错误细节)。'


def build_feedback(config: str, error: dict, layer, models) -> str:
    """构造喂给 repair prompt 的 {feedback} 内容,这是代码里 A/B/C 唯一的分叉点。

    三份 repair 模板的措辞差异在 prompts/ 里(另见文件头注释),不在本函数范围。

    参数:
        config: 'A' / 'B' / 'C'。
        error: compile_sql() 失败时返回的那个 dict(含 error / message / hints 等)。
        layer: 加载好的 SemanticLayer,C 档要用它反查相关模型的列清单。
        models: 本 case 选中的模型名,C 档的上下文不能越出这个子集。
    返回:
        一段字符串,直接替换 repair 模板里的 {feedback}。
    三档内容:
        A -> 一句「编译失败,请重写」,不含任何错误码、列名、建议列名;
        B -> json.dumps(error, ensure_ascii=False, indent=2, sort_keys=True),
             也就是编译器原样返回的结构化错误 JSON,一个字都不加;
        C -> B 的原始 JSON + 两个换行 + targeted_context() 的补充清单。
             C 必须以 B 开头,这样 B/C 的差异只剩「多出来的那段上下文」。
    序列化约定:
        ensure_ascii=False 让中文 message 可读;indent=2 便于 LLM 阅读;
        sort_keys=True 保证同一份 error 每次序列化结果完全相同(它参与
        prompt 与磁带 key,不能因 dict 插入顺序而抖动)。
    """
    if config not in CONFIGS:
        raise ValueError(f'unknown config: {config}')
    if config == 'A':
        return _NO_DETAILS
    raw = json.dumps(error, ensure_ascii=False, indent=2, sort_keys=True)
    if config == 'B':
        return raw
    return raw + '\n\n' + targeted_context(error, layer, models)


def targeted_context(error: dict, layer, models) -> str:
    """C 档专属:按 hints 定位相关模型,再把它们的列清单补进反馈。

    不改动、不重排原始错误 JSON,只是在它后面追加一段「定位信息」:
      1) 原样列出 hints 里有用的那些键(missing / found_in / suggestion 等);
      2) 列出 _related_models() 反查出来的模型及其列 / 计算列;
      3) 列出两端都在相关集合里的 relationship。
    为什么要追加:错误 JSON 里的 found_in: ['other.amount']、suggestion:
    "did you mean 'amt'?" 只给了名字,LLM 未必知道那个表里到底有哪些列;
    把清单补上,才谈得上「定向修复」。
    边界:hints 可能为空(例如只有 message 的 parse_error),此时仍然返回
    固定的标题行 + 上面能收集到的内容,不抛异常、不编造信息。
    """
    hints = error.get('hints') or {}
    related = _related_models(error, layer, models)

    lines = ['与错误相关的语义对象(仅用于定位;SQL 中表名/列名必须来自清单):']
    # 只按这张白名单、按固定顺序输出:白名单外的 hints 键不展示,避免
    # 编译器以后新增字段时反馈文本突然变化;顺序固定保证 prompt 稳定。
    for key in ('missing', 'found_in', 'available', 'candidates',
                'available_relationships', 'chain', 'left', 'right'):
        if key in hints and hints[key] not in (None, '', [], {}):
            lines.append(f'- {key}: {_format_hint(hints[key])}')

    for name in related:
        model = layer.models[name]
        lines.append(f'- model {name}')
        lines.append('  columns: ' + ', '.join(sorted(model.columns)))
        for calc_name in sorted(model.calculated):
            lines.append(f'  calculated {calc_name} = {model.calculated[calc_name].expression}')

    for rel in sorted(layer.relationships, key=lambda r: r.name):
        # 和 render_context() 同样只给两端都相关的关系;这里 related 往往
        # 只有一两个模型,所以能列出来的关系通常很少。
        if rel.model_a in related and rel.model_b in related:
            lines.append(f'- relationship {rel.name}: {rel.condition}')
    return '\n'.join(lines)


def _related_models(error: dict, layer, models) -> list[str]:
    """从 hints 里的名字反查 case 选中的模型,只返回真正被牵连的那些。

    做法很土但够用:把 hints 里可能带名字的字段全收集成字符串列表,
    再拿这些词去和「选中模型的名字 / 列名」逐个比对。
      - 'other.amount' 这种带表前缀的词,取 '.' 前面的 other 当模型名;
      - 'amt' 这种裸列名,则看它是不是某个选中模型的列,是就把该模型算上。
    为什么先过滤 case 的 models:这是 C 档不越出上下文范围的保证。实验中
    每个 case 只看自己点名的几个模型,不能因为 hints 提到别处就把整个
    semantic_schema 的其它表也泄进反馈里。
    返回排序后的列表,保证反馈文本逐字节稳定。
    """
    hints = error.get('hints') or {}
    # 只保留语义层里确实存在、且被本 case 选中的模型;顺序固定。
    selected = sorted({m for m in set(models) if m in layer.models})
    words: list[str] = []
    # 单值型 hint:一般是模型名、列名或 'a.b' 形式的限定名。
    for key in ('missing', 'model', 'origin', 'source', 'left', 'right'):
        if isinstance(hints.get(key), str):
            words.append(hints[key])
    # 列表型 hint:可能是列名候选、found_in、关系链等;既可能是 list/tuple,
    # 个别错误也可能直接给字符串,所以两种都收。
    for key in ('found_in', 'available', 'candidates', 'available_relationships', 'chain', 'aliases'):
        value = hints.get(key)
        if isinstance(value, (list, tuple)):
            words.extend(str(v) for v in value)
        elif isinstance(value, str):
            words.append(value)

    related = set()
    for word in words:
        word = word.strip()
        head = word.split('.')[0]
        if head in selected:
            related.add(head)
        # 裸列名的情况:例如 available: ['amt'],amt 是 orders 的列,
        # 于是把 orders 加进来,好让下面的清单给出它的完整列名。
        for name in selected:
            if word in layer.models[name].columns:
                related.add(name)
    return sorted(related)


def _format_hint(value) -> str:
    """把一个 hint 值压成一行可读文本:列表用逗号连接,其余直接 str()。

    这里刻意不再 json.dumps 一遍:原始错误 JSON 已经在 B/C 的开头完整给出,
    补充段落只需要人(和 LLM)扫一眼就能读懂的名字。
    """
    if isinstance(value, (list, tuple)):
        return ', '.join(str(v) for v in value)
    return str(value)

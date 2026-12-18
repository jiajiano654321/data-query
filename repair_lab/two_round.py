# repair_lab/two_round.py
# ---------------------------------------------------------------------------
# 两轮生成(显式开关,默认关)专用的「第一轮」:只选语义表 + 逐张一句理由。
#
# 挂在 --two-round 后面,只有打开时才被 loop.run_case() 调用;默认关时本模块
# 一行都不执行,现役 prompt / trace / manifest 逐字节不变。
#
# 输入口径:
#   第一轮 prompt  = 现役 generate prompt **只改末句任务指令**(FINAL_INSTRUCTION
#                    -> SELECT_INSTRUCTION),其余字节完全照抄,便于逐字节复核;
#   语义名白名单    = 第一轮 prompt 里 '- model <名字>' 行的集合,不查 cases、
#                    不查 gold、不查检索缓存,「表名必须来自本题 prompt」由此落实;
#   回答解析        = 每行 '- <语义表名>: <一句理由>',白名单外的名字不计入
#                    选表集合,解析状态原样记进产物;
#   第二轮上下文    = 第一轮选中的表用 render_rich_context() 重新渲染(列清单 /
#                    说明 / 样例值 / 分区与值域标记),rules_full 打开时附整篇
#                    20 条规则全文,与现役 rich 档的口径一致。
#
# 这里不调 LLM、不写 trace、不改语义层:调用与落盘都仍在 loop.py 里。
# ---------------------------------------------------------------------------
from __future__ import annotations

import re

from .cases import render_rich_context

# generate.txt 的末句任务指令。逐字节比对时用这行定位,不许改模板本身。
FINAL_INSTRUCTION = '只输出一条 SELECT。'
# 只替换末句:还是一行、还是末句,前面的题干 / 上下文一个字不动。
SELECT_INSTRUCTION = (
    '只输出选用的语义表名清单:每行写 "- <语义表名>: <一句理由>",表名必须来自上面的语义名清单,'
    '理由引用题干里的词或该表的说明 / 核心场景文字;不要写 SQL、不要解释、不要用 Markdown 代码块。'
)
# 上下文里的语义名清单行;render_context() / render_retrieved_context() 都是这个形状。
_MODEL_LINE = re.compile(r'^- model ([^\s:]+)$')
# 第一轮回答的每行格式:'- <名字>: <理由>'。中英文冒号都收,理由里允许再出现冒号。
_SELECTION_LINE = re.compile(r'^-\s*([^:：]+?)\s*[:：]\s*(.*)$')


def selection_prompt(generate_prompt: str) -> str:
    """现役 generate prompt -> 第一轮选表 prompt,只替换末句任务指令。

    末句必须原样出现且在末尾(模板以 LF 收尾);不满足就报错,不悄悄做模糊替换,
    因为「第一轮 prompt 只改末句」是要能逐字节复核的硬口径。
    """
    marker = FINAL_INSTRUCTION + '\n'
    if not generate_prompt.endswith(marker):
        raise ValueError('现役 generate prompt 的末句任务指令不是预期文本,无法只改末句')
    return generate_prompt[:-len(marker)] + SELECT_INSTRUCTION + '\n'


def allowed_models(prompt: str) -> tuple[str, ...]:
    """从本题 prompt 的 '- model <名字>' 行取出语义名白名单(去重排序)。"""
    return tuple(sorted({match.group(1)
                         for line in prompt.splitlines()
                         if (match := _MODEL_LINE.match(line))}))


def parse_selection(response: str, allowed) -> dict:
    """按每行 '- <语义表名>: <一句理由>' 解析第一轮回答,不做重试不补样本。

    返回可直接写进 trace 新字段的 dict:
      models     合法且去重排序后的表名(非法名字不计入);
      reasons    合法表的理由,原样保留(不校验是否真的引用了题干/说明文字);
      status     'ok' / 'partial'(有合法表也有非法或畸形行) /
                 'no_valid_lines'(一个合法表都没解析出来);
      invalid    白名单外的名字(排序);
      malformed  不像 '- 名字: 理由' 的 '- ' 行原文,供人工看异常;
      lines      '- ' 开头的行数,用来识别截断 / 空回答。
    解析失败不抛异常:选表集合留空,照样进分母、照样发第二轮调用。
    """
    permitted = set(allowed)
    reasons: dict[str, str] = {}
    invalid: set[str] = set()
    malformed: list[str] = []
    lines = 0
    for raw in (response or '').splitlines():
        line = raw.strip()
        if not line.startswith('-'):
            continue
        lines += 1
        match = _SELECTION_LINE.match(line)
        if match is None:
            malformed.append(line)
            continue
        name, reason = match.group(1).strip(), match.group(2).strip()
        if name not in permitted:
            invalid.add(name)
            continue
        # 同名重复行以第一次为准,避免后面截断的行把理由覆盖掉。
        reasons.setdefault(name, reason)
    status = 'no_valid_lines' if not reasons else (
        'partial' if invalid or malformed or lines > len(reasons) else 'ok')
    return {'models': sorted(reasons), 'reasons': dict(sorted(reasons.items())),
            'status': status, 'invalid': sorted(invalid),
            'malformed': malformed, 'lines': lines}


def render_selected_context(layer, metadata, models, *, rules_full: bool = False) -> str:
    """第二轮完整上下文:只含第一轮选中的表,不塞 gold / fixed_sql / 检索结果。

    复用 cases.render_rich_context():列清单、说明、样例值、枚举值、库内取值、
    主键与分区标记全在;include_rules 就是「规则全文」独立开关,打开时是
    metadata 里整篇 20 条,与现役 rich 档逐字一致。models 为空也照常渲染,
    解析失败照样进第二轮、进分母。
    """
    return render_rich_context(layer, models, metadata, include_rules=rules_full)


def append_rules(schema_context: str, metadata) -> str:
    """--rules-full 在「非两轮」路径下的挂法:整篇 20 条附在现役上下文后面。

    与 render_rich_context(include_rules=True) 的尾部完全同形;rich 档本来就
    带规则,由调用方判断不重复追加。默认关时本函数不执行。
    """
    lines = ['', '- 业务规则']
    for rule in metadata.rules:
        lines.extend('  ' + line for line in rule.text.splitlines())
    return schema_context + '\n' + '\n'.join(lines)

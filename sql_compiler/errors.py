# sql_compiler/errors.py
# ---------------------------------------------------------------------------
# 所有失败都从这里出去,形状永远一致:
#   {"ok": False, "phase": ..., "error": ..., "message": ..., "hints": {...}}
# phase 由调用方填(parse / validation / expansion / post_validation / layer),
# 这样 Agent 一眼就知道是哪一步出的问题,不用等数据库报错。
# hints 是给 Agent 自我修正用的:缺什么、有哪些可选、最像哪个、是不是在别的表里。
#
# 为什么统一用 dict 而不是抛异常:
#   编译器的调用方是程序(Agent / CI / CLI),它要的是可序列化、可判定的结果,
#   而不是栈回溯。所以本项目约定「任何失败都变成纯数据」,且不含异常对象。
# ---------------------------------------------------------------------------
from __future__ import annotations

import difflib            # 标准库:算字符串相似度,用来生成 did you mean 建议
from dataclasses import dataclass, field


# 一个编译期错误。frozen 是因为错误一旦生成就只往外传,不该被中途改写。
@dataclass(frozen=True)
class CompileError:
    """一次失败的结构化描述。

    字段
    ----
    phase : str
        出错阶段:'parse' / 'layer' / 'validation' / 'expansion' / 'post_validation'。
    error : str
        机器可读的错误码,例如 'column_not_found'、'view_cycle'。
    message : str
        给人看的一句话说明。
    hints : dict
        给 Agent 的修正线索。常见键:
        missing / available / suggestion / found_in / chain / candidates / file ...
        内容由产生错误的模块决定,这里只负责原样带出去。
    """

    phase: str
    error: str
    message: str
    hints: dict = field(default_factory=dict)   # default_factory 避免可变默认值被多个实例共享

    # 统一出口。dict(self.hints) 做一次浅拷贝,避免调用方改 hints 反过来污染错误对象。
    def to_dict(self) -> dict:
        """转成对外输出的 JSON 形状;固定带上 ok=False。"""
        return {
            'ok': False,
            'phase': self.phase,
            'error': self.error,
            'message': self.message,
            'hints': dict(self.hints),
        }


# 两个字符串的相似度,供下面决定「敢不敢给 did you mean 建议」。
def _ratio(a: str, b: str) -> float:
    """返回 0~1 的相似度(基于最长匹配块的 SequenceMatcher 比率)。

    difflib.get_close_matches 内部也是这套算法,但它只返回排序结果、不给分数,
    所以这里单独再算一次最佳候选的分数,用于 0.6 的阈值判断。
    """
    return difflib.SequenceMatcher(None, a, b).ratio()


# 拼 hints 的主体。行为要点:
#   - available 最多 5 个;完全找不到相近名字时,也给出字典序前 5 个,
#     保证 Agent 总能拿到一批可参考的名字,而不是空数组。
#   - 只有最相近的那个相似度 >= 0.6 才敢写 suggestion,避免瞎猜误导。
#   - found_in 不在这里填:只有 validate 知道「这列是否在别的模型里」。
def candidate_hints(name: str, candidates) -> dict:
    """为「名字没找到」这类错误生成候选建议。

    参数
    ----
    name : str
        写错的表名或列名,例如 'amount'。
    candidates : Iterable[str]
        可选名字。validate 传进来的通常是「当前作用域可见的列」;
        表名写错时传的是「全部已登记的表名」。

    返回
    ----
    dict
        {'missing': 原名,
         'available': 至多 5 个候选(相似优先,没有相似项就取字典序前 5),
         'suggestion': "did you mean '...'?"(只在相似度 >= 0.6 时出现)}

    确定性
    ------
    pool 先 set 去重 + sorted 排序,完全找不到候选时取 pool[:5],
    保证同一条 SQL 每次得到的 hints 完全相同(可 json.dumps 逐字节比较)。
    """
    # 过滤掉 None / 空串(有些 AST 节点的 name 可能是空),再去重排序。
    pool = sorted({c for c in candidates if c})
    # cutoff=0.5 只捞「有点像」的;n=5 限制上限,别把整个 170 个 model 都塞进 JSON。
    matches = difflib.get_close_matches(name, pool, n=5, cutoff=0.5)
    # matches 为空时退化成字典序前 5 个:Agent 至少能看到有哪些名字可用。
    hints = {'missing': name, 'available': matches or pool[:5]}
    # 0.6 是「敢不敢猜」的分界线:低于它就不写 suggestion,宁可不给建议也不误导。
    if matches and _ratio(name, matches[0]) >= 0.6:
        hints['suggestion'] = f"did you mean '{matches[0]}'?"
    return hints


# 警告比错误轻:不带 ok/phase,只是 {'code','message'}。
# 成功结果里也会带(例如「物理列清单未经真实库抽样验证」),提醒调用方别过度信任。
def warning(code: str, message: str) -> dict:
    """构造一条不阻断编译、但值得提醒调用方的警告。"""
    return {'code': code, 'message': message}

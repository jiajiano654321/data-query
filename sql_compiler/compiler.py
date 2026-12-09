# sql_compiler/compiler.py
# ---------------------------------------------------------------------------
# 主编排模块:把各个零件按固定顺序串成一次编译。
# 这是整个包最重要的一个文件,看懂它就看懂了全局;每个步骤的细节再去看对应模块。
#
# 数据流(★ 是这套设计的关键):
#
#   model_sql(str,Agent 用语义层名字写的 SQL)
#     │
#     ├─ 1) parse_sql(..., phase='parse')          字符串 -> AST,兼做语句形态检查
#     │        失败 -> {"phase": "parse"}
#     ├─ 2) validate_semantic(...)                按「语义列清单」校验,policy=lenient
#     │        失败 -> {"phase": "validation"}(Agent 写错了,立即返回)
#     ├─ 3) expand(...)                           改写 AST:视图/计算列/关系/表名
#     │        失败 -> {"phase": "expansion"}
#     ├─ 4) emit_sql(...)                         AST -> physical_sql 字符串
#     ├─ 5) ★ parse_sql(physical_sql, phase='post_validation')
#     │        从「生成的字符串」重新解析出一棵新树,而不是复用改写后的旧树
#     └─ 6) validate_physical(...)                按「物理列清单」校验,policy=strict
#              失败 -> {"phase": "post_validation"}(展开没做干净 / 引入了新错误)
#     │
#     └─ 成功 -> {ok:true, physical_sql, warnings, expansions, ...}
#
# 为什么第 5 步要重新解析字符串:
#   只看改写后的 AST,等于「自己检查自己」;渲染器可能引入引号、方言、
#   残留语义引用等问题。只有把真正要执行的那条 SQL 文本重新解析一遍,
#   才能保证最终产物本身是合法、干净的。
#
# 为什么第 2 步和第 6 步能共用一个校验器:
#   validate.analyze() 是参数化的 —— 换一份 catalog(名字 -> 列集合)和
#   policy(lenient/strict)就能分别校验「模型 SQL」和「物理 SQL」。
#   第一次认 net_revenue 这种计算列,第二次只认数据库里真实存在的物理列。
#
# 全程 fail-fast:任一步返回错误 dict 就立刻 return,不攒一批错误,
# 保证同一条 SQL 每次编译得到完全相同的结果(dict 可直接 json.dumps)。
# ---------------------------------------------------------------------------
from __future__ import annotations

from .emit import emit_sql                      # 第 4 步:AST -> SQL 字符串
from .errors import CompileError, warning      # 结构化错误对象 + 警告构造器
from .expand import expand                     # 第 3 步:语义 AST -> 物理 AST
from .models import Options, SemanticLayer     # 编译选项 + 内存里的语义层
from .parse import parse_sql                   # 第 1、5 步:字符串 -> AST
from .validate import validate_physical, validate_semantic   # 第 2、6 步


def compile_sql(model_sql: str, layer: SemanticLayer, options: Options | None = None) -> dict:
    """把一条「模型 SQL」编译成「物理 SQL」,成功和失败都返回纯 dict。

    参数
    ----
    model_sql : str
        Agent 写的单条 SELECT。表名用语义层 model / view 名,
        列名可以是计算列,JOIN 可以不写 ON(由 relationships.yml 补)。
    layer : SemanticLayer
        由 load_layer() 加载好的语义层。调用方应保证 LoadResult.errors 为空、
        layer 不为 None,否则校验会全部按「表未登记」失败。
    options : Options | None
        None 表示全用默认值(hive 方言 + catalog 三段表名 + 展开深度 10)。

    返回
    ----
    dict
        失败:{"ok": False, "phase": ..., "error": ..., "message": ..., "hints": {...}}
        成功:{"ok": True, "model_sql": ..., "physical_sql": ..., "dialect": ...,
              "emit": ..., "warnings": [...], "expansions": [...]}
        两种结果都可以直接 json.dumps;没有任何异常对象或 AST 混在里面。

    说明
    ----
    这个函数是纯函数式的:不连数据库、不执行 SQL、不改 layer,
    唯一的「写」发生在 sqlglot AST 上(而且改的是 parse 出来的副本)。
    """
    # 传 None 时用默认选项。Options 是 frozen dataclass,不用担心共享可变状态。
    options = options or Options()

    # ---- 第 1 步:解析输入 SQL -------------------------------------------------
    # parse_sql 返回 (ast, None) 或 (None, 错误 dict),所以统一用 if err 判断。
    # phase='parse' 表示「语法/语句形态的问题算在解析阶段」。
    ast, err = parse_sql(model_sql, options, phase='parse')
    if err:
        return err

    # ---- 第 2 步:语义校验 -----------------------------------------------------
    # 校验器认的是语义名(orders / 某个 view),并且允许引用计算列。
    # 它还会返回 Analysis(bindings / sources),但这里用不到 ——
    # 因为下一步展开视图会改变树结构,expand() 会自己重新 analyze 一次。
    _, err = validate_semantic(ast, layer, options)
    if err:
        return err

    # ---- 第 3 步:展开(AST 改写)----------------------------------------------
    # 视图 -> 子查询、计算列 -> 表达式、无 ON 的 JOIN -> 关系条件、模型名 -> 物理表名。
    # ExpansionResult.error 已经是 to_dict() 后的错误 dict,与前面各步形状一致。
    result = expand(ast, layer, options)
    if result.error:
        return result.error

    # ---- 第 4 步:渲染成真正要执行的 SQL 文本 ----------------------------------
    physical_sql = emit_sql(result.ast, options)

    # ---- 第 5 步:★ 从渲染结果重新解析 ----------------------------------------
    # 注意解析的是字符串 physical_sql,不是 result.ast。
    # phase='post_validation' 让这一阶段的一切问题都归因于「展开产物」,
    # 而不是怪 Agent 写的原始 SQL。
    ast2, err2 = parse_sql(physical_sql, options, phase='post_validation')
    if err2:
        # 重新解析失败说明是「我们生成的 SQL」有问题,不是输入 SQL 的语法错,
        # 所以不把 parse_error 原样抛出,而是包成 residual_semantic_reference,
        # 并把展开轨迹放进 hints,方便定位是哪一次改写弄坏了语句。
        return CompileError('post_validation', 'residual_semantic_reference',
            '展开生成的 SQL 无法按物理 SQL 重新解析',
            {'detail': err2['message'], 'expansions': result.trace}).to_dict()

    # ---- 第 6 步:严格校验物理 SQL ---------------------------------------------
    # 这次 catalog 的键是渲染后的物理表名,值是真实物理列;
    # strict 策略额外禁止:残留视图名 / 残留计算列名 / 无 ON 的 JOIN。
    err = validate_physical(ast2, layer, options)
    if err:
        return err

    # ---- 组装成功结果 ---------------------------------------------------------
    # warnings 有三类,按来源拼接:
    #   1) layer.warnings     加载期问题(如 catalog 冲突),语义层自带的;
    #   2) result.warnings    展开期问题(如 emit=catalog 但表缺 catalog);
    #   3) 固定的最后一条      提醒:物理列清单来自元数据,未经真实数据库抽样验证,
    #                          所以「列存在」的判定上限就是语义层本身,别过度信任。
    warnings = list(layer.warnings) + result.warnings + [
        warning('unverified_physical_columns',
                '物理列清单来自语义层元数据,未经真实数据库抽样验证')]
    return {
        'ok': True,
        'model_sql': model_sql,        # 原样带回,便于调用方对照 / 重试
        'physical_sql': physical_sql,  # 最终可执行 SQL(唯一交付物)
        'dialect': options.dialect,    # 回显选项,避免调用方猜
        'emit': options.emit,
        'warnings': warnings,
        # 展开轨迹:每条是 {kind, from, to},记录表/视图/计算列/关系分别被改成了什么,
        # 既是给人看的审计日志,也是出错时 Agent 排查的线索。
        'expansions': result.trace,
    }

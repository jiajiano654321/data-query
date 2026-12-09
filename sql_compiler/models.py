# sql_compiler/models.py
# ---------------------------------------------------------------------------
# 这一层只定义「数据长什么样」,不放任何处理逻辑。
# 全是 frozen dataclass:load_layer() 建好之后谁都不能偷偷改写语义层;
# 编译过程中被改写的永远是 sqlglot 的 AST,不是这里的对象。
# 它不依赖项目里任何模块,却被 layer / parse / validate / expand / compiler 共同引用。
#
# 阅读提示:
#   本文件里反复出现「catalog」这个词,但它有两种完全不同的意思,别混淆:
#     1) SemanticLayer.semantic_columns() / physical_columns() 返回的
#        「名字 -> 列集合」索引表,校验器拿它当字典查;
#     2) PhysicalTable.catalog,真实表名的第一段(catalog.schema.table 里的 catalog)。
# ---------------------------------------------------------------------------
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


# 一张真实数据库表最多三段名字:catalog.schema.table。
# catalog / schema 允许缺失 —— 真实语义层里就有 9 个模型的 full_name 只有两段。
@dataclass(frozen=True)
class PhysicalTable:
    """语义模型背后那张真实表的名字,拆成三段保存。

    字段
    ----
    catalog : str | None   第一段,可缺失(真实语义层里 catalog 尚有争议)
    schema : str | None    第二段,可缺失
    table : str            表名,一定存在,来自 YAML 的 table_reference.table
    """

    catalog: str | None
    schema: str | None
    table: str

    # 输出形态由 Options.emit 决定,这是「同一份元数据生成三种 SQL」的开关:
    #   bare    -> t_order_info_2024
    #   schema  -> demo_schema.t_order_info_2024
    #   catalog -> demo_catalog.demo_schema.t_order_info_2024
    # 缺哪段就跳过哪段,所以 catalog 模式下缺 catalog 会自然降级成 schema.table。
    def render(self, emit: str) -> str:
        """按 emit 策略拼出 SQL 里用的表名。

        参数 emit: 'bare' / 'schema' / 'catalog'。

        「缺段跳过」是有意为之:不拿 project.yml 的 catalog 兜底,
        因为那个值在真实语义层里本身标注「待确认」;缺就降级输出,
        再由 expand() 补一条 catalog_unresolved 警告交给调用方决定。
        """
        if emit == 'catalog':
            return '.'.join(p for p in (self.catalog, self.schema, self.table) if p)
        if emit == 'schema':
            return '.'.join(p for p in (self.schema, self.table) if p)
        if emit == 'bare':
            return self.table
        # Options.emit 在 CLI 里已被 choices 限制,走到这里说明是代码里传了非法值,
        # 属于编程错误而非用户输入错误,所以直接抛异常而不是返回错误 dict。
        raise ValueError(f'unknown emit: {emit}')


# 计算列,例如 net_revenue = gross_revenue - tax。
# ast 是加载语义层时预先解析好的表达式树:展开时直接 copy 一份塞进 SQL,
# 不需要在编译 SQL 的时候再解析一次字符串。
@dataclass(frozen=True)
class CalculatedColumn:
    """一个「由表达式算出来、数据库里并不真实存在」的列。

    字段
    ----
    name : str          列名,例如 'net_revenue'
    expression : str    原始表达式文本,保留下来用于错误提示与审计
    ast : Any           sqlglot 表达式节点(预解析),展开时被 copy 后替换列引用
    """

    name: str
    expression: str
    ast: Any = None


# 一个语义模型。注意两个列集合的区别:
#   columns          = 对外可见的全部列名(物理列 + 计算列),校验引用时用
#   physical_columns = 真实表里存在的列,二次校验物理 SQL 时用
@dataclass(frozen=True)
class Model:
    """一个语义模型(对应 YAML 里 models/<name>/metadata.yml)。

    字段
    ----
    name : str                     语义名,Agent 在 SQL 里写的表名
    physical : PhysicalTable       真实表名(三段)
    columns : tuple[str, ...]      对外可见的全部列名,含计算列
    physical_columns : frozenset   数据库里真实存在的列,不含计算列
    calculated : dict              计算列名 -> CalculatedColumn

    为什么留两份列清单:第一次校验要允许 SELECT net_revenue;
    第二次校验(物理 SQL)则必须确保 net_revenue 已经被展开干净,
    只认 physical_columns。用 tuple 而不是 list 也是为了配合 frozen 的只读语义。
    """

    name: str
    physical: PhysicalTable
    columns: tuple[str, ...]
    physical_columns: frozenset[str]
    calculated: dict[str, CalculatedColumn] = field(default_factory=dict)


# 视图。statement 是原始 SQL 文本,ast 是预先解析好的 SELECT。
# output_columns 是投影出的列名:当有人写 SELECT x FROM some_view 时,
# 校验器只认这些名字,不会去看视图内部实现。
@dataclass(frozen=True)
class View:
    """一个语义视图(对应 views/<name>/metadata.yml 的 statement)。

    字段
    ----
    name : str                      视图名,SQL 里当表名用
    statement : str                 原始 SELECT 文本
    ast : Any                      预解析的 SELECT 节点,展开时 copy 成子查询
    output_columns : frozenset     投影输出的列名,视图的「对外契约」

    展开时视图会变成派生表 `(<statement>) AS <view名>`,
    而校验器把视图当黑盒:只看 output_columns,不钻进 statement 里查列。
    """

    name: str
    statement: str
    ast: Any = None
    output_columns: frozenset[str] = frozenset()


# 一条关系边,来自 relationships.yml 的 'orders.customer_id = customers.id'。
# model_a/column_a 对应等号左边,model_b/column_b 对应右边;
# condition 保留原文,出错时作为提示直接给人看。
# 注意:展开时 SQL 里的左右表顺序未必和这里一致,所以还要按实际 JOIN 方向换边。
@dataclass(frozen=True)
class RelationshipEdge:
    """两个模型之间的一条「直连」关系,用于给无 ON 的 JOIN 补条件。

    字段
    ----
    name : str          关系名(来自 YAML),仅用于错误提示
    model_a / column_a : str    condition 等号左边
    model_b / column_b : str    condition 等号右边
    condition : str      原始条件文本,出错提示里原样展示

    这是「无向边」:SQL 里 FROM/JOIN 的左右顺序可能和 YAML 里相反,
    expand._attach_conditions() 会按实际方向交换 column_a / column_b。
    本迭代只支持单跳直连,不做多跳路径规划。
    """

    name: str
    model_a: str
    column_a: str
    model_b: str
    column_b: str
    condition: str


# 整个语义层在内存里的样子:三张索引表 + 项目级默认值 + 加载期警告。
# 最关键的设计在下面三个方法:同一个 analyze() 换一份 catalog 就能分别
# 校验「模型名 SQL」和「物理 SQL」,不必写两套校验逻辑。
@dataclass(frozen=True)
class SemanticLayer:
    """load_layer() 成功后的产物:编译期只读的语义层快照。

    字段
    ----
    models : dict[str, Model]                 语义名 -> 模型
    views : dict[str, View]                   视图名 -> 视图(真实语义层里可能为空)
    relationships : tuple[RelationshipEdge]   关系边列表
    project_catalog / project_schema : str | None
        project.yml 里的项目级默认值。注意:它们只用于「冲突检测」,
        不会被拿来补全缺失的表名(避免替用户拍板一个未确认的值)。
    warnings : tuple[dict, ...]               加载期警告,随成功结果一起带出去
    """

    models: dict[str, Model]
    views: dict[str, View]
    relationships: tuple[RelationshipEdge, ...]
    project_catalog: str | None
    project_schema: str | None
    warnings: tuple[dict, ...] = ()

    # 第一份 catalog:键是语义名(orders / 某个 view),值是「Agent 可以写的列」。
    # 含计算列,因为第一次校验时 net_revenue 是合法引用。
    def semantic_columns(self) -> dict[str, frozenset[str]]:
        """给 validation(第一次校验)用的列索引:语义名 -> 可见列集合。

        models 用 m.columns(物理列 + 计算列),views 用 output_columns(投影别名)。
        每次调用重新构造一个 dict,不缓存,避免调用方改动影响语义层。
        """
        out = {name: frozenset(m.columns) for name, m in self.models.items()}
        out.update({name: v.output_columns for name, v in self.views.items()})
        return out

    # 第二份 catalog:键是渲染后的真实表名,值是数据库里真实存在的列。
    # 不含计算列 —— 展开后如果 SQL 里还留着计算列名,就该被判为残留。
    # emit 决定键要不要带 schema / catalog,必须和 expand() 用的 emit 一致。
    def physical_columns(self, emit: str) -> dict[str, frozenset[str]]:
        """给 post_validation(第二次校验)用的列索引:物理表名 -> 物理列集合。

        参数 emit 必须和编译时的 Options.emit 完全一致,
        因为这里的键就是 PhysicalTable.render(emit) 的结果;
        不一致会让物理 SQL 里的表名全都「未登记」。
        """
        return {m.physical.render(emit): m.physical_columns for m in self.models.values()}

    # 全局计算列名集合,用于严格校验时识别「展开没做干净」的残留。
    def calculated_names(self) -> set[str]:
        """所有模型里出现过的计算列名,strict 策略用它判断残留引用。

        注意这是跨模型的全局集合:某个名字在 A 模型是计算列,
        即使 B 模型里恰好有同名物理列,也可能被当残留检查(后续还有来源判定兜底)。
        """
        return {c for m in self.models.values() for c in m.calculated}


# 编译选项。dialect 同时控制解析和最终渲染;emit 控制表名带几段;
# max_expansion_depth 是视图 / 计算列递归展开的保险丝,防止循环定义把栈打爆。
@dataclass(frozen=True)
class Options:
    """一次编译的可选参数,全是默认值可直接 Options() 使用。

    字段
    ----
    dialect : str                 SQL 方言,默认 'hive';解析与渲染共用
    emit : str                    'bare' / 'schema' / 'catalog'(默认)
    max_expansion_depth : int     视图/计算列递归展开的深度上限,默认 10
    """

    dialect: str = 'hive'
    emit: str = 'catalog'
    max_expansion_depth: int = 10


# 加载语义层的结果。约定:只要有任一 errors,layer 就是 None ——
# 让调用方不可能拿着半残的语义层继续编译。warnings 不阻断,只随结果带出去。
@dataclass(frozen=True)
class LoadResult:
    """load_layer() 的返回值。

    字段
    ----
    layer : SemanticLayer | None   成功才有值;有任何 errors 时必定为 None
    warnings : tuple[dict, ...]    不阻断加载的问题(如 catalog 冲突)
    errors : tuple[dict, ...]      phase='layer' 的错误 dict,第一条会被 CLI 输出

    采用「错误 + None」而不是抛异常,是为了让 CLI 能把语义层定义错误
    和 SQL 编译错误当成同一种结构化结果来处理。
    """

    layer: SemanticLayer | None
    warnings: tuple[dict, ...]
    errors: tuple[dict, ...]

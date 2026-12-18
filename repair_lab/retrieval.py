# repair_lab/retrieval.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:从确定性缓存里挑 10~15 张表,补桥接表、裁剪列并渲染上下文。
# 本模块只读磁盘缓存与语义层;run / replay 打开网络是设计错误,不是降级选项。
#
# 这个文件在整条链路里的位置:
#   retrieval_index.load_index() 造出 RetrievalIndex
#     -> select_models() 挑表、补桥、裁列,产出 Selection
#     -> render_retrieved_context() 把 Selection 变成 {schema_context}
#   run / replay 用渲染结果替换 prompts/ 里的占位符;recall.py 也直接调
#   select_models() 逐题算命中率。也就是说:选表的唯一实现在这里,
#   评测和真实生成用的是同一套逻辑,不会出现「评测过的和实际跑的不一样」。
#
# 五个容易看漏的点:
#   1. 排序分是几路归一化后加权相加:字面、向量各占一份,缓存里的 rerank
#      分只在候选集内归一化后按 rerank_weight(默认 0.3)叠加,**不覆盖**
#      字面+向量的融合分(见 select_models())。
#   2. 'prior' 是第四路可开关的分量:调用方把「200 题清单 gold 表频次 /
#      最大频次」算成 prior 字典传进来,按 prior_weight(alpha,默认 1.0)
#      加到候选集上。它是用已有标注调检索的先验,不是新模型;本模块不读
#      清单、不统计频次,也不联网。关掉用 stages 去掉 'prior' 或 alpha=0。
#   3. 选表数是 top-N(默认 20)再加桥接表,总数上限从 MAX_TABLES=15 起随
#      top-N 抬高,好让桥接始终留 BRIDGE_QUOTA=3 张额度(见 effective_max_tables());
#      桥接表只补「中间那张」,不补直连边上已经选过的表。
#   4. 列裁剪是二值决策:带富信息 / 只留列名,由 column_decisions() 给出,
#      渲染时严格按它输出,所以上下文长度是可预测的。
#   5. 所有排序都带 model 名 / 列名 / 关系名作第二关键字,同分不抖;
#      scores 还 round 到 6 位,避免浮点末位差异进 trace。
# ---------------------------------------------------------------------------
from __future__ import annotations

import re
from dataclasses import dataclass

from .retrieval_index import RetrievalIndex, candidate_models, cosine, literal_scores, tokenize

DEFAULT_TOP_N = 20                 # 默认多挑几张表;可用 --top-n 调
MAX_TABLES = 15                    # 总数的下限封顶值(小 top-N 沿用旧口径)
# 桥接固定额度:top-N 调大时上限跟着抬,不让「上限 - 已选数」被压成 0。
# 必须是独立常量,不能写成 MAX_TABLES - DEFAULT_TOP_N:默认 top-N 已到 20,
# 那样会算出负数额度,等于把桥接静默关掉。3 也让旧的 12 张口径(12+3=15)
# 与改动前逐字段一致。
BRIDGE_QUOTA = 3
# rerank 只是三路里的「一部分权重」:字面与向量各自归一化后按 1.0 相加,
# rerank 分归一化后按 0.3 叠加,所以它最多贡献 0.3,不会把融合分整个换掉。
# 0.3 是 2026-12-14 定下的新默认(原 0.5),可用 --rerank-weight 调;
# 0 表示完全不看精排(等价于只跑字面+向量)。
DEFAULT_RERANK_WEIGHT = 0.3
# alpha:清单表频次先验的权重,0 就等于关掉。给 1.0 作起点是因为 prior 已经
# 按 freq/max(freq) 归一到 0~1,而字面+向量两路归一化后各最多 1 分,
# 1.0 让最高频那张表能拿到与「一整路融合分」同量级的加分。它是显式默认,
# 扫档位与关掉都靠 --prior-weight / stages,不藏在这个模块里。
DEFAULT_PRIOR_WEIGHT = 1.0
# 五个可单独开关的阶段;消融评测靠它。'prior' 只影响候选集内的排序分,
# 不扩候选集、不改向量、不改缓存,关掉它就回到之前三路加权的口径。
_STAGES = ('literal', 'embed', 'rerank', 'prior', 'bridge')

# 「值域锚列」的地理行政层级标记:描述里带这些 tag 的列是「按值过滤」的维度列
# (国家 / 省 / 市 / 区县 / 城市线级 / 街道 / 乡镇)。它们是 select 上下文当前
# 四条保留理由(JOIN 键 / 主键 / 列级主键 / 题目提及)之外、却又决定过滤值写法
# 的一类列。'地域:未明确' 是噪声 tag(226 列),坐标点 / POI / 网格也不在此列。
# 与 column_decisions() 的 value_domain_columns 开关配合,默认关,渲染逐字节不变。
_VALUE_DOMAIN_GEO_TAGS = (
    '地域:国家级', '地域:省级', '地域:市级', '地域:区县级',
    '地域:城市线级', '地域:街道级', '地域:乡镇级',
)


def is_value_domain_column(column) -> bool:
    """值域锚列 = 分区列,或描述里带地理行政层级标记的列。

    只读列的 metadata(is_partition 字段 + description 文本),不碰语义层、
    不改检索。它是 value_domain_columns 开关开启时用的「第五条保留理由」,
    用来把正确表的分区列(dt/mt/day...)与地理维度列(country/province/city...)
    的富信息(尤其样例值)送进 prompt,让模型照着值域写过滤条件。
    """
    if column is None:
        return False
    if column.is_partition:
        return True
    description = column.description or ''
    return any(tag in description for tag in _VALUE_DOMAIN_GEO_TAGS)


@dataclass(frozen=True)
class Selection:
    """一次检索的完整结果,便于召回报告与 select 上下文共用。

    models   :最终选中的表(含桥接表),按名字排序
    scores   :每张最终表的分数(字面+向量融合分 + 加权 rerank 分 +
              alpha × 清单频次先验,round 到 6 位;桥接表用融合分兜底)
    bridges  :其中由 ≤2 跳 BFS 补进来的中间表
    columns  :{model: {列名: 是否带富信息}},渲染与列裁剪诊断都读它
    candidates:粗召回的候选全集(字面 top-K ∪ 向量 top-K),用来算「上限」
    frozen=True:同一道题在一次 run / replay 里检索结果不许被中途改掉。
    """

    models: tuple[str, ...]
    scores: dict[str, float]
    bridges: tuple[str, ...]
    columns: dict[str, dict[str, bool]]
    candidates: tuple[str, ...]


def _adjacency(layer) -> dict[str, tuple[str, ...]]:
    """11 条无向关系边转成排序后的邻接表,桥接 BFS 的唯一来源。

    按 relationship.name 排序后遍历,两端都在 layer.models 里才收;
    每条边往两个方向各加一次邻居(关系本身没有方向语义,JOIN 可以反过来写)。
    最后按 model 名排序、邻居也排成 tuple,保证 BFS 的遍历次序确定。
    """
    neighbors: dict[str, set[str]] = {}
    for rel in sorted(layer.relationships, key=lambda r: r.name):
        if rel.model_a not in layer.models or rel.model_b not in layer.models:
            continue
        neighbors.setdefault(rel.model_a, set()).add(rel.model_b)
        neighbors.setdefault(rel.model_b, set()).add(rel.model_a)
    return {name: tuple(sorted(items)) for name, items in sorted(neighbors.items())}


def effective_max_tables(top_n: int) -> int:
    """本次选表的总数上限:小 top-N 按 MAX_TABLES 封顶,再大就同步抬高。

    MAX_TABLES 是下限不是硬顶。若 top_n 已经到 15 还按 15 封顶,
    「上限 - 已选数」就是 0,桥接阶段会被静默关掉:调 TOP-N 等于顺手
    把桥接关了,而且 report 上只看得到命中率变化,看不出原因。
    超出旧口径后按 top_n + BRIDGE_QUOTA 抬,桥接始终有固定额度;
    默认 top-N=20 对应上限 23,仍留 3 张补桥额度。
    """
    return max(MAX_TABLES, top_n + BRIDGE_QUOTA)


def bridge_models(selected, layer, max_hops: int = 2, limit: int | None = None) -> tuple[str, ...]:
    """在选中集合的两点之间找 A→B→C 路径,补入中间 model。

    最多两跳:source -> mid -> target,两端都必须已选中;mid 才是桥接表。
    单跳直连不补表,所以 max_hops=1 时结果为空。命中多条路径的 mid 优先。

    hits[mid] 记这个中间表被多少条 (source, target) 路径用到,按
    (-命中数, 名字) 排序,再按 limit 截断(调用方传 effective_max_tables(top_n) - 已选数),
    所以补表永远是「最像枢纽的那几张」,且次序不依赖字典遍历顺序。
    """
    selected = frozenset(selected)
    if max_hops < 2 or len(selected) < 2:
        return ()
    adjacency = _adjacency(layer)
    hits: dict[str, int] = {}
    for source in sorted(selected):
        for mid in adjacency.get(source, ()):
            if mid in selected:
                continue
            for target in adjacency.get(mid, ()):
                if target in selected and target != source:
                    hits[mid] = hits.get(mid, 0) + 1
    names = sorted(hits, key=lambda name: (-hits[name], name))
    if limit is not None:
        names = names[:max(0, int(limit))]
    return tuple(names)


def _normalise(values: dict[str, float]) -> dict[str, float]:
    """按 max 绝对值缩放到 [-1, 1];全 0 时原样返回 0 分字典。

    为什么不用 min-max:绝对值缩放不会「按候选集大小」改变同一张表的相对分,
    加字面分和余弦分之前先把两路量纲拉平。注意 _fused_scores() 是在
    **全 170 张表**(或传入的 names)上取 max,不是在候选集内取,
    这和临时诊断脚本里的 min-max 口径不同,数字不能直接相减。
    """
    highest = max((abs(value) for value in values.values()), default=0.0)
    if not highest:
        return {name: 0.0 for name in values}
    return {name: value / highest for name, value in values.items()}


def _fused_scores(question: str, index: RetrievalIndex, names,
                  use_literal: bool, use_embed: bool) -> dict[str, float]:
    """字面 + 向量各归一化后相加;缺哪一路就给那一路 0 分。

    use_literal / use_embed 是阶段开关:关掉的那一路不计算、整路给 0,
    于是「仅字面」「字面+向量」的消融和完整链路共用这一处打分代码。
    题目不在缓存里时用零向量,cosine() 会给 0 分,不会偷偷联网重算。
    返回 {name: 融合分} 只覆盖 names;调用方会再挑出候选集那一份。
    """
    names = tuple(names)
    literal = (literal_scores(question, index.models, index.documents)
               if use_literal else {name: 0.0 for name in index.models})
    vector = index.question_vectors.get(question)
    dimension = len(index.vectors[0]) if index.vectors else 0
    vector = vector or tuple([0.0] * dimension)
    similarities = ({name: cosine(vector, doc_vector)
                     for name, doc_vector in zip(index.models, index.vectors)}
                    if use_embed else {name: 0.0 for name in index.models})
    left = _normalise({name: literal[name] for name in names})
    right = _normalise({name: similarities[name] for name in names})
    return {name: left[name] + right[name] for name in names}


def _mentioned(column, lowered_question: str, question_tokens: set[str]) -> bool:
    """列名 / 样本值 / 枚举值命中题目,或列说明与题目有二元组重合。

    这是「问题里提到这列了吗」的宽松判定,顺序从强到弱:
      1. 列名整个出现在题目里(题目大小写已转小写);
      2. 样本值 / 库内取值 / 枚举值(按 ; | , ，空白 切)里长度 ≥2 的
         字符串出现在题目里 —— 长度门槛是为了别让「0」「是」到处误命中;
      3. 列说明的中文二元组与题目二元组至少重合 2 个,
         靠语义相近也能把列的富信息带上。
    只影响「这列要不要带说明」,不影响选表,所以宁可宽一点也不改召回率。
    """
    if column.name.lower() in lowered_question:
        return True
    values = [*column.sample_values, *column.db_distinct_values]
    if column.enum_values:
        values.extend(re.split(r'[;|,，\s]+', column.enum_values))
    for value in values:
        value = str(value).strip().lower()
        if len(value) >= 2 and value in lowered_question:
            return True
    description_tokens = set(tokenize(column.description or ''))
    return len(description_tokens & question_tokens) >= 2


def column_decisions(question: str, layer, metadata, selected,
                     value_domain_columns: bool = False) -> dict[str, dict[str, bool]]:
    """主键 / JOIN 键无条件带富信息;被题目提及的列带;其余只留列名。

    返回 {model: {列名: bool}},bool=True 表示渲染时输出类型 / 说明 / 样本值 /
    枚举值 / 库内取值 / 主键 / 分区标记,False 不输出逐列段落(列名只出现在
    开头的 columns: 清单里,也就是「其余列只留列名」)。
    JOIN 键集合只统计「两端都在选中集合内」用到的列:先看 rel.model_a
    是否选中收 column_a,再看 model_b 收 column_b,不需要两端同时选中
    (一端选中的表也得知道自己哪列是 JOIN 键)。
    列名以 layer.models[name].columns 为准(语义层是唯一真相),富信息从
    metadata 里按列名取,取不到就当「没有富信息」而不是报错。
    value_domain_columns(默认 False):开启后多一条保留理由——分区列与地理
    行政层级列(见 is_value_domain_column())也带富信息,把正确表的 dt /
    country 等值域样例送进 prompt。默认关时本函数逐字段不变。
    """
    selected = frozenset(selected)
    join_keys: dict[str, set[str]] = {}
    for rel in layer.relationships:
        if rel.model_a in selected:
            join_keys.setdefault(rel.model_a, set()).add(rel.column_a)
        if rel.model_b in selected:
            join_keys.setdefault(rel.model_b, set()).add(rel.column_b)
    question_tokens = set(tokenize(question))
    lowered = question.lower()
    decisions = {}
    for name in sorted(selected):
        if name not in layer.models:
            raise ValueError(f'unknown model: {name}')
        meta = metadata.models.get(name) if metadata is not None else None
        columns = {}
        for column_name in sorted(layer.models[name].columns):
            column = meta.columns.get(column_name) if meta is not None else None
            rich = (column_name in join_keys.get(name, set())
                    or (meta is not None and column_name == meta.primary_key)
                    or (column is not None and column.is_primary_key)
                    or (column is not None and _mentioned(column, lowered, question_tokens))
                    or (value_domain_columns and is_value_domain_column(column)))
            columns[column_name] = bool(rich)
        decisions[name] = columns
    return decisions


def select_models(question: str, index: RetrievalIndex, layer, metadata,
                  top_n: int = DEFAULT_TOP_N, stages=_STAGES,
                  rerank_weight: float = DEFAULT_RERANK_WEIGHT,
                  prior: dict[str, float] | None = None,
                  prior_weight: float = DEFAULT_PRIOR_WEIGHT,
                  value_domain_columns: bool = False) -> Selection:
    """字面 + 向量粗召回 → 多路归一化加权精排 → top-N → 桥接补全 → 列裁剪。

    一步步说:
      active   = 本次开启的阶段集合,出现 _STAGES 之外的名字直接报错;
      coarse   = 'literal' / 'embed' 里开着的那几路,交给
                 candidate_models() 在缓存里纯离线算候选并集;
      fused_all= 全 170 张表的融合分(字面、向量各自归一化后相加,
                 归一化口径见 _normalise()),供桥接表的分数兜底;
      fused    = 候选集上那一份融合分,是排序分的底座;
      scores   = 候选集上的排序分。'rerank' 开着且缓存对**每个候选**都有
                 分时,把 rerank 分在候选集内归一化后乘 rerank_weight
                 **加到** fused 上,不再覆盖;缓存缺一张(阶段消融 /
                 注入式假缓存)或权重为 0 时,就只剩 fused。
                 三路的权重因此是 字面 1 : 向量 1 : rerank rerank_weight,
                 默认 0.3 让精排只占约 1/8 的量级上限(0.3 / 2.3);
                 再往后,'prior' 开着且传了 prior 字典、alpha>0 时,
                 给每张候选加 alpha × prior[name](缺失的表按 0 算)。
                 prior 由 recall.gold_frequency_prior() 从 200 题清单的
                 gold 表频次算好(prior = freq / max(freq),最大 1.0),
                 本函数**不读清单、不统计、不再归一化**:这是「用已有
                 标注调检索」的加分先验,不是新模型。因为 200 题复核的
                 gold 也出自同一份清单,打开先验后 200 题复核不构成
                 独立验证,只能当同分布上的参考。开关有两处:stages 去掉
                 'prior',或传 prior_weight=0;两者都与旧口径逐字段一致。
      ranked   = 按 (-分数, 名字) 取 top_n,同分按名字保证确定;
      bridges  = 在 ranked 上跑 ≤2 跳 BFS,最多补 effective_max_tables(top_n)
                 - 已选数 张(上限随 top-N 抬,默认 20 对应 23);
      models   = 选中集 ∪ 桥接表,按名字排序;
      final_scores = 每张最终表的分数,桥接表用 fused_all 兜底,
                     round(6) 避免浮点末位差异污染 trace / 报告。
    value_domain_columns(默认 False):透传给 column_decisions(),开启后把分区列
                     与地理层级列的富信息也留进上下文;只改 columns,不改选表。
    返回 Selection,里面还带着 candidates,评测能据此算「粗召回上限」。
    """
    if top_n < 1:
        raise ValueError('top_n 必须 >= 1')
    if rerank_weight < 0:
        raise ValueError('rerank_weight 必须 >= 0')
    if prior_weight < 0:
        raise ValueError('prior_weight 必须 >= 0')
    active = set(stages)
    unknown = active - set(_STAGES)
    if unknown:
        raise ValueError('unknown stages: ' + ', '.join(sorted(unknown)))
    coarse = tuple(stage for stage in ('literal', 'embed') if stage in active)
    candidates = candidate_models(question, index, stages=coarse)
    fused_all = _fused_scores(question, index, index.models,
                              'literal' in active, 'embed' in active)
    fused = {name: fused_all[name] for name in candidates}
    cached = index.rerank_scores.get(question) or {}
    if 'rerank' in active and cached and all(name in cached for name in candidates):
        # 缓存只给候选集存了 rerank 分(不是全 170 张表),所以这一路只能在
        # 候选集内归一化;字面 / 余弦两路仍按 _fused_scores() 的全表口径。
        # _normalise() 除以 max 绝对值,把 0~1 的原始精排分拉到 0~1,
        # 再乘权重叠加 —— 融合分始终留在排序里,不会被换掉。
        rerank = _normalise({name: float(cached[name]) for name in candidates})
        scores = {name: fused[name] + rerank_weight * rerank[name]
                  for name in candidates}
    else:
        scores = fused
    if 'prior' in active and prior and prior_weight:
        # 清单频次先验只在候选集内加分,不把候选集扩成全 170 张表:
        # prior 已经由调用方按 freq/max(freq) 归一到 0~1,这里再归一化一次
        # 就会按每题候选集大小漂,所以直接乘 alpha 叠加。
        # 传 None(没读清单)、alpha=0 或去掉 'prior' stage 都会跳过这段,
        # 于是这一路是彻底可关的,旧口径的分数一个字节都不变。
        # 注意桥接表不是候选,后面 final_scores 用融合分兜底,不吃先验分。
        scores = {name: score + prior_weight * float(prior.get(name, 0.0))
                  for name, score in scores.items()}
    ranked = sorted(candidates, key=lambda name: (-scores[name], name))[:top_n]
    chosen = set(ranked)
    bridges: tuple[str, ...] = ()
    if 'bridge' in active:
        # 上限随 top-N 抬:否则 top_n >= MAX_TABLES 时额度为 0,调 TOP-N 会静默关掉桥接。
        limit = max(0, effective_max_tables(top_n) - len(chosen))
        bridges = bridge_models(chosen, layer, limit=limit)
        chosen.update(bridges)
    models = tuple(sorted(chosen))
    final_scores = {
        name: round(scores.get(name, fused_all.get(name, 0.0)), 6)
        for name in models
    }
    return Selection(
        models=models, scores=final_scores, bridges=bridges,
        columns=column_decisions(question, layer, metadata, models,
                                 value_domain_columns=value_domain_columns),
        candidates=candidates,
    )


def render_retrieved_context(layer, metadata, selection: Selection) -> str:
    """只输出选中 model 的说明、裁剪后的列与两端都在集合内的 relationship。

    这就是 --context select 时替换 {schema_context} 的那段文本,特点:
      - 开头两行声明「SQL 里表名必须写语义名」与「不含规则全文」;
        第一步已验证过 20 条规则全文的效果,本步专测表 / 列裁剪,
        所以不把规则塞进来混淆变量;
      - 每张表先列全部列名(一行逗号分隔)、计算列表达式,再列 model 级
        说明字段(说明 / 中文名 / 主题 / 子主题 / 粒度 / 核心场景 / 主键);
      - 然后按 selection.columns 走一遍列:False 的列不再单独成行(列名
        已经在 columns: 清单里),True 才把类型 / 说明 / 样本值 / 枚举值 /
        库内取值 / 主键 / 分区标记拼成一行。旧口径给每个 False 列也写一行
        「列 <名>」,于是每个列名出现两次,是当前缓存下 select 上下文中位数
        17,767 字符的主要来源;去掉这层重复后「其余列只留列名」仍成立;
      - relationship 只在两端都在选中集合里时输出,避免指向没给说明的表。
    所有遍历都 sorted,输出用 '\\n'.join,同样的输入逐字节一致。
    """
    names = sorted(set(selection.models))
    for name in names:
        if name not in layer.models:
            raise ValueError(f'unknown model: {name}')
    lines = [
        '可用语义对象(SQL 里表名必须写语义名,列名必须来自下面的清单):',
        '检索式上下文(说明 + 裁剪列 + 关系;不含规则全文):',
    ]
    for name in names:
        model = layer.models[name]
        meta = metadata.models.get(name) if metadata is not None else None
        lines.append(f'- model {name}')
        lines.append('  columns: ' + ', '.join(sorted(model.columns)))
        for calc_name in sorted(model.calculated):
            lines.append(f'  calculated {calc_name} = {model.calculated[calc_name].expression}')
        if meta is not None:
            for label, value in (
                ('说明', meta.description), ('中文名', meta.cn_name),
                ('主题', meta.topic), ('子主题', meta.sub_topic),
                ('粒度', meta.granularity), ('核心场景', meta.core_scene),
                ('主键', meta.primary_key),
            ):
                if value:
                    lines.append(f'  {label}: {value}')
        for column_name in sorted(model.columns):
            column = meta.columns.get(column_name) if meta is not None else None
            rich = bool(selection.columns.get(name, {}).get(column_name)) and column is not None
            if not rich:
                # 列名已在上面的 columns: 清单里,再写一行只是把上下文翻倍。
                continue
            parts = [f'列 {column_name}']
            for label, value in (
                ('类型', column.type), ('说明', column.description),
                ('样本值', ' | '.join(column.sample_values)),
                ('枚举值', column.enum_values),
                ('库内取值', ' | '.join(column.db_distinct_values)),
            ):
                if value:
                    parts.append(f'{label}: {value}')
            if column.is_primary_key:
                parts.append('主键: 是')
            if column.is_partition:
                parts.append('分区: 是')
            lines.append('  ' + '; '.join(parts))
    for rel in sorted(layer.relationships, key=lambda r: r.name):
        if rel.model_a in names and rel.model_b in names:
            lines.append(f'- relationship {rel.name}: {rel.condition}')
    return '\n'.join(lines)

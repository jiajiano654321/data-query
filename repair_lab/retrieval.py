# repair_lab/retrieval.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:从确定性缓存里挑 10~15 张表,补桥接表、裁剪列并渲染上下文。
# 本模块只读磁盘缓存与语义层;run / replay 打开网络是设计错误,不是降级选项。
# ---------------------------------------------------------------------------
from __future__ import annotations

import re
from dataclasses import dataclass

from .retrieval_index import RetrievalIndex, candidate_models, cosine, literal_scores, tokenize

DEFAULT_TOP_N = 12
MAX_TABLES = 15
_STAGES = ('literal', 'embed', 'rerank', 'bridge')


@dataclass(frozen=True)
class Selection:
    """一次检索的完整结果,便于召回报告与 select 上下文共用。"""

    models: tuple[str, ...]
    scores: dict[str, float]
    bridges: tuple[str, ...]
    columns: dict[str, dict[str, bool]]
    candidates: tuple[str, ...]


def _adjacency(layer) -> dict[str, tuple[str, ...]]:
    """11 条无向关系边转成排序后的邻接表,桥接 BFS 的唯一来源。"""
    neighbors: dict[str, set[str]] = {}
    for rel in sorted(layer.relationships, key=lambda r: r.name):
        if rel.model_a not in layer.models or rel.model_b not in layer.models:
            continue
        neighbors.setdefault(rel.model_a, set()).add(rel.model_b)
        neighbors.setdefault(rel.model_b, set()).add(rel.model_a)
    return {name: tuple(sorted(items)) for name, items in sorted(neighbors.items())}


def bridge_models(selected, layer, max_hops: int = 2, limit: int | None = None) -> tuple[str, ...]:
    """在选中集合的两点之间找 A→B→C 路径,补入中间 model。

    最多两跳:source -> mid -> target,两端都必须已选中;mid 才是桥接表。
    单跳直连不补表,所以 max_hops=1 时结果为空。命中多条路径的 mid 优先。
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
    highest = max((abs(value) for value in values.values()), default=0.0)
    if not highest:
        return {name: 0.0 for name in values}
    return {name: value / highest for name, value in values.items()}


def _fused_scores(question: str, index: RetrievalIndex, names,
                  use_literal: bool, use_embed: bool) -> dict[str, float]:
    """字面 + 向量各归一化后相加;缺哪一路就给那一路 0 分。"""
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
    """列名 / 样本值 / 枚举值命中题目,或列说明与题目有二元组重合。"""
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


def column_decisions(question: str, layer, metadata, selected) -> dict[str, dict[str, bool]]:
    """主键 / JOIN 键无条件带富信息;被题目提及的列带;其余只留列名。"""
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
                    or (column is not None and _mentioned(column, lowered, question_tokens)))
            columns[column_name] = bool(rich)
        decisions[name] = columns
    return decisions


def select_models(question: str, index: RetrievalIndex, layer, metadata,
                  top_n: int = DEFAULT_TOP_N, stages=_STAGES) -> Selection:
    """字面 + 向量粗召回 → rerank 精排 → top-N → 桥接补全 → 列裁剪。"""
    if top_n < 1:
        raise ValueError('top_n 必须 >= 1')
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
        scores = {name: float(cached[name]) for name in candidates}
    else:
        scores = fused
    ranked = sorted(candidates, key=lambda name: (-scores[name], name))[:top_n]
    chosen = set(ranked)
    bridges: tuple[str, ...] = ()
    if 'bridge' in active:
        bridges = bridge_models(chosen, layer, limit=max(0, MAX_TABLES - len(chosen)))
        chosen.update(bridges)
    models = tuple(sorted(chosen))
    final_scores = {
        name: round(scores.get(name, fused_all.get(name, 0.0)), 6)
        for name in models
    }
    return Selection(
        models=models, scores=final_scores, bridges=bridges,
        columns=column_decisions(question, layer, metadata, models),
        candidates=candidates,
    )


def render_retrieved_context(layer, metadata, selection: Selection) -> str:
    """只输出选中 model 的说明、裁剪后的列与两端都在集合内的 relationship。"""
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
                lines.append(f'  列 {column_name}')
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

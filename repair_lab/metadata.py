# repair_lab/metadata.py
# ---------------------------------------------------------------------------
# 迭代 3 富元数据加载器:sql_compiler/layer.py 加载时丢掉的说明 / 样本值 /
# 枚举值 / 主键标记 / 分区标记 / 业务规则,在这里读进只读的内存索引。
# 只读磁盘,不改语义层;不检索、不裁剪 —— 检索是第二步的事。
# ---------------------------------------------------------------------------
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

_RULE_HEADING = re.compile(r'^##\s+(R-\d+)\b')
_RULES_PATH = Path('knowledge') / 'rules' / 'business_rules.md'


def _text(value) -> str | None:
    """标量转单行文本;多行说明压成单行,空值统一成 None。"""
    if value is None:
        return None
    return ' '.join(str(value).split()) or None


def _values(value) -> tuple[str, ...]:
    """sample_values / db_distinct_values 统一成字符串 tuple,保持原顺序。"""
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(str(item) for item in value if item is not None)


@dataclass(frozen=True)
class ColumnMeta:
    name: str
    type: str | None
    description: str | None
    sample_values: tuple[str, ...]
    enum_values: str | None
    db_distinct_values: tuple[str, ...]
    is_primary_key: bool
    is_partition: bool


@dataclass(frozen=True)
class ModelMeta:
    name: str
    description: str | None
    cn_name: str | None
    topic: str | None
    sub_topic: str | None
    granularity: str | None
    core_scene: str | None
    primary_key: str | None
    columns: dict[str, ColumnMeta]


@dataclass(frozen=True)
class RuleChunk:
    rule_id: str
    title: str
    text: str


@dataclass(frozen=True)
class MetadataIndex:
    models: dict[str, ModelMeta]
    rules: tuple[RuleChunk, ...]


def _column(c: dict) -> ColumnMeta:
    p = c.get('properties') or {}
    return ColumnMeta(
        name=str(c['name']), type=_text(c.get('type')),
        description=_text(p.get('description')),
        sample_values=_values(p.get('sample_values')),
        enum_values=_text(p.get('enum_values')),
        db_distinct_values=_values(p.get('db_distinct_values')),
        is_primary_key=bool(c.get('is_primary_key')),
        is_partition=bool(p.get('is_partition')),
    )


def _model(meta: dict, fallback: str) -> ModelMeta:
    p = meta.get('properties') or {}
    columns = [_column(c) for c in meta.get('columns') or [] if c.get('name')]
    return ModelMeta(
        name=str(meta.get('name') or fallback),
        description=_text(p.get('description')), cn_name=_text(p.get('cn_name')),
        topic=_text(p.get('topic')), sub_topic=_text(p.get('sub_topic')),
        granularity=_text(p.get('granularity')), core_scene=_text(p.get('core_scene')),
        primary_key=_text(meta.get('primary_key')),
        columns={c.name: c for c in sorted(columns, key=lambda c: c.name)},
    )


def _rules(path: Path) -> tuple[RuleChunk, ...]:
    """按 '## R-xxx' 切块,保留原文(含代码块),编号顺序即文件顺序。"""
    if not path.is_file():
        return ()
    out, rule_id, title, body = [], None, '', []
    for line in path.read_text(encoding='utf-8').splitlines():
        match = _RULE_HEADING.match(line)
        if match:
            if rule_id:
                out.append(RuleChunk(rule_id, title, '\n'.join(body).strip()))
            rule_id, title, body = match.group(1), line.lstrip('# ').strip(), [line]
        elif rule_id:
            body.append(line)
    if rule_id:
        out.append(RuleChunk(rule_id, title, '\n'.join(body).strip()))
    return tuple(out)


def load_metadata(root: Path | str) -> MetadataIndex:
    """把 root 下全部 model YAML 与业务规则 Markdown 读成只读索引。"""
    root = Path(root)
    models: dict[str, ModelMeta] = {}
    for path in sorted((root / 'models').glob('*/metadata.yml')):
        meta = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        model = _model(meta, path.parent.name)
        models[model.name] = model
    return MetadataIndex(models, _rules(root / _RULES_PATH))

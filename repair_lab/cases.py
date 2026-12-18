# repair_lab/cases.py
# ---------------------------------------------------------------------------
# 评测集只约定最小必需字段(id / question / models),其余字段原样保留:
# 用户自己写的 case 内容(分组、锚点、期望 SQL 等)不该被这里改掉。
#
# 本模块只做两件事:
#   1) load_cases():读 cases/*.json,做最基本的格式校验;
#   2) render_context():把 case 点名的语义对象渲染成一段固定顺序的文本。
#      这段文本会同时塞进 generate prompt 和三份 repair prompt 的
#      {schema_context},所以必须逐字节稳定:它参与磁带 key 的计算,
#      渲染顺序一变,录制好的磁带就会全部失效。
# ---------------------------------------------------------------------------
from __future__ import annotations

import json
from pathlib import Path

from sqlglot import exp


def load_cases(path: Path | str) -> list[dict]:
    """读取 JSON 数组形式的评测集,校验必需字段并补 expected_physical_sql 默认值。

    参数:
        path: cases/*.json 的路径,内容必须是「非空 JSON 数组」。
    返回:
        list[dict],顺序与文件一致。每条 case 保留作者写的全部字段
        (group、hint_targets、fixed_sql 等额外字段一律不动),只在没写
        expected_physical_sql 时补一个 None。
    为什么这样设计:
        评测集内容由使用者自己维护(以后也可能换成 s2gs.md 里的 golden set),
        装置不该擅自丢字段或改字段;expected_physical_sql 只是记进 trace
        供人工对照,不参与自动判分(D5),所以补 None 就够了。
    """
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    # 空数组会让一次 run 什么都不跑,却写出「看似成功」的产物,直接拒绝。
    if not isinstance(data, list) or not data:
        raise ValueError('cases 必须是非空数组')

    cases: list[dict] = []
    seen: set[str] = set()          # 已出现过的 id,按数组顺序逐个加入,用来查重
    for index, raw in enumerate(data):
        _check(raw, index, seen)
        # 复制一份再补默认值:不改从 JSON 读出来的原始 dict,也不丢额外字段。
        case = dict(raw)
        case.setdefault('expected_physical_sql', None)
        cases.append(case)
        seen.add(case['id'])
    return cases


def _check(case, index: int, seen: set[str]) -> None:
    """校验单条 case 的必需字段、类型和 id 唯一性,不合格直接抛 ValueError。

    index 只用于拼错误信息(cases[0]、cases[1]...),方便定位到是哪一条写错了。
    这里只做「格式」校验;模型名是否真的存在于语义层,由 render_context()
    拿着加载好的 SemanticLayer 再查,因为那时才有 layer 可用。
    """
    if not isinstance(case, dict):
        raise ValueError(f'cases[{index}] 必须是对象')
    # 三个必需字段,缺一不可。
    for key in ('id', 'question', 'models'):
        if key not in case:
            raise ValueError(f'cases[{index}] 缺少 {key}')
    # id 后面要直接当文件名用(<case_id>.json),所以必须非空;
    # 重复 id 会让两条 case 互相覆盖同一个 trace 文件,也必须挡住。
    if not isinstance(case['id'], str) or not case['id'].strip():
        raise ValueError(f'cases[{index}].id 必须是非空字符串')
    if case['id'] in seen:
        raise ValueError(f'duplicate id: {case["id"]}')
    if not isinstance(case['question'], str) or not case['question'].strip():
        raise ValueError(f'cases[{index}].question 必须是非空字符串')
    models = case['models']
    # models 决定 generate / repair prompt 里能看到哪些语义对象,不能为空,
    # 也不能混进非字符串(否则后面 sorted(set(models)) 会炸得莫名其妙)。
    if not isinstance(models, list) or not models or not all(isinstance(m, str) and m.strip() for m in models):
        raise ValueError(f'cases[{index}].models 必须是非空字符串数组')
    expected = case.get('expected_physical_sql')
    # 期望 SQL 允许「不写」(None)或写字符串;不校验它能不能编译,
    # 因为它只供人工对照,装置不拿它判分。
    if expected is not None and not isinstance(expected, str):
        raise ValueError(f'cases[{index}].expected_physical_sql 必须是字符串或 null')


def render_context(layer, models) -> str:
    """把 case 选中的语义子集渲染成稳定的文本清单,供 generate / repair prompt 共用。

    参数:
        layer: 已加载好的 SemanticLayer(只读,这里不修改它)。
        models: case 里点名的模型名列表。
    返回:
        一段多行文本,内容只包含三类对象:
          1) 被选中的 model:全部列名 + 计算列的定义表达式;
          2) 引用了这些 model 的 view:输出列 + 归一化空白后的 statement;
          3) 两端都被选中的 relationship:名字 + 连接条件。
    为什么要限制范围:
        真实 semantic_schema 有 170 个 model、2705 列,全塞进 prompt 既浪费
        token 又干扰对照实验;只给 case 相关的子集,变量才可控。
    为什么要固定顺序:
        同一份 case 每次必须得到逐字节相同的上下文。model 名、列、计算列、
        view、relationship 全部排序;输入顺序和重复项都不影响结果
        (sorted(set(models)))。否则 prompt hash 变化会让离线回放抛 CassetteMiss。
    """
    names = sorted(set(models))
    # 名字不存在就早点报错,别等到 compile_sql 给出一个看不懂的错误。
    for name in names:
        if name not in layer.models:
            raise ValueError(f'unknown model: {name}')

    lines = ['可用语义对象(SQL 里表名必须写语义名,列名必须来自下面的清单):']
    for name in names:
        model = layer.models[name]
        lines.append(f'- model {name}')
        # model.columns 含物理列 + 计算列;计算列再用 calculated 单独写出表达式,
        # 这样 LLM 既知道有哪些列名,也知道 net_revenue 这类列是怎么算出来的。
        lines.append('  columns: ' + ', '.join(sorted(model.columns)))
        for calc_name in sorted(model.calculated):
            lines.append(f'  calculated {calc_name} = {model.calculated[calc_name].expression}')

    for view_name in sorted(layer.views):
        view = layer.views[view_name]
        # 从 view 的 AST 里找出它引用了哪些表;view.ast 为空(解析失败)时
        # 当作「没有引用」处理,不要让整个上下文渲染崩掉。
        tables = {t.name for t in view.ast.find_all(exp.Table)} if view.ast is not None else set()
        if not tables.intersection(names):
            continue
        lines.append(f'- view {view_name}')
        lines.append('  columns: ' + ', '.join(sorted(view.output_columns)))
        # ' '.join(split()) 把换行/多余空格压成单个空格:statement 里的排版
        # 不影响语义,却会改变 prompt 文本,统一压平更稳定。
        lines.append('  statement: ' + ' '.join(view.statement.split()))

    for rel in sorted(layer.relationships, key=lambda r: r.name):
        # 只保留两端都在本次 case 子集里的关系;单端的关系给了也用不上,
        # 还会让 prompt 里出现未选中的 model 名。
        if rel.model_a in names and rel.model_b in names:
            lines.append(f'- relationship {rel.name}: {rel.condition}')
    return '\n'.join(lines)


def render_rich_context(layer, models, metadata, include_rules: bool = True) -> str:
    """迭代 3 实验组上下文:names-only 原文 + 选中 model 的完整业务信息 + 规则全文。

    不检索、不裁剪:选中的每个 model 的每个列的全部富字段都写进去,业务规则
    按编号全文附上。排序键全部固定,输出逐字节稳定(它进磁带 key)。
    include_rules=False 只去掉末尾的规则全文,model / 列的富信息一个字不动;
    公平对照模式用它把三档的规则策略对齐(都不带规则全文),默认 True 保证
    既有 rich 路径逐字节不变。
    """
    base = render_context(layer, models)      # 复用校验与确定性,一个字符不改
    lines = ['', '业务信息(说明 / 样本值 / 枚举值 / 主键标记 / 业务规则):']
    for name in sorted(set(models)):
        model = metadata.models.get(name)
        if model is None:
            continue
        lines.append(f'- model {name} 业务信息')
        for label, value in (
            ('说明', model.description), ('中文名', model.cn_name),
            ('主题', model.topic), ('子主题', model.sub_topic),
            ('粒度', model.granularity), ('核心场景', model.core_scene),
            ('主键', model.primary_key),
        ):
            if value:
                lines.append(f'  {label}: {value}')
        for column_name in sorted(model.columns):
            col = model.columns[column_name]
            parts = [f'列 {column_name}']
            for label, value in (
                ('类型', col.type), ('说明', col.description),
                ('样本值', ' | '.join(col.sample_values)),
                ('枚举值', col.enum_values),
                ('库内取值', ' | '.join(col.db_distinct_values)),
            ):
                if value:
                    parts.append(f'{label}: {value}')
            if col.is_primary_key:
                parts.append('主键: 是')
            if col.is_partition:
                parts.append('分区: 是')
            lines.append('  ' + '; '.join(parts))
    if include_rules:
        lines.append('- 业务规则')
        for rule in metadata.rules:
            lines.extend('  ' + line for line in rule.text.splitlines())
    return base + '\n' + '\n'.join(lines)

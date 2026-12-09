# sql_compiler/layer.py
# ---------------------------------------------------------------------------
# 语义层加载器:把磁盘上的一堆 YAML 读成内存里只读的 SemanticLayer。
# 编译期间再也不碰文件系统,所以「加载」是唯一需要知道 YAML 长什么样的地方。
#
# 期望的目录结构(root 由 --semantic-root 指定,默认 semantic_schema/):
#   root/
#   ├── project.yml                 项目级默认:catalog / schema / data_source
#   ├── models/<name>/metadata.yml 模型:table_reference / properties.full_name / columns[]
#   ├── views/<name>/metadata.yml  视图:name + statement(目录可不存在)
#   ├── relationships.yml          relationships: [{name, condition: "a.col = b.col"}](可不存在)
#   └── cubes/...                  【本迭代故意不读】cube 的 measure/dimension 用不上
#
# 加载期做两件事:
#   1) 归一:把 YAML 里的多种写法(table_reference / full_name / expression)
#      收敛成 models.py 里的 dataclass,顺手把 SQL 片段预解析成 AST;
#   2) 自检:语义层自己写错了(计算列引用不存在的列、view 不是 SELECT、
#      condition 不是单个等式……)要报 phase='layer',不能怪 Agent 写错 SQL。
#
# 与 compile_sql 的 fail-fast 不同:这里会把所有定义缺陷收集完再一起返回,
# 方便一次性修完 YAML;但 CLI 只输出第一条(见 cli.py),保证输出仍是单个错误对象。
# 约定:只要 errors 非空,LoadResult.layer 就是 None,杜绝「半残语义层」被拿去编译。
# ---------------------------------------------------------------------------
from __future__ import annotations

from pathlib import Path

import sqlglot          # 只用来预解析 YAML 里的 SQL 片段,不连数据库
import yaml             # PyYAML,safe_load 避免执行 YAML 里的任意 Python 对象
from sqlglot import exp

from .errors import CompileError
from .models import (CalculatedColumn, LoadResult, Model, PhysicalTable,
                     RelationshipEdge, SemanticLayer, View)


def _yaml(path: Path) -> dict:
    """读一个 UTF-8 YAML 文件并返回 dict。

    `or {}` 很关键:空文件(或只写注释的文件)时 safe_load 返回 None,
    统一成空 dict 后,后面所有 .get() 都能直接链式调用,不用到处判空。
    """
    return yaml.safe_load(path.read_text(encoding='utf-8')) or {}


def _physical(meta: dict, project_catalog: str | None) -> tuple[PhysicalTable, bool]:
    """从一个 model 的 YAML 推导真实表名,并检测 catalog 冲突。

    参数
    ----
    meta : dict
        models/<name>/metadata.yml 的内容。
    project_catalog : str | None
        project.yml 里的 catalog,只用来比对,不用来补全。

    返回
    ----
    (PhysicalTable, conflict)
        conflict=True 表示 full_name / table_reference 里的 catalog
        与 project.yml 不一致;调用方只累计数量,最后汇成一条 warning,
        不擅自替用户选边(真实语义层里这两个值确实有争议)。

    优先级规则
    ----------
    表名:table_reference.table > YAML 的 name。
    catalog / schema:table_reference 里非空的显式值 > 从 properties.full_name 反推
        (三段 -> 前两段是 catalog、schema;两段 -> 只有 schema)。
    """
    ref = meta.get('table_reference') or {}
    table = ref.get('table') or meta['name']
    # full_name 形如 'aw_hive.final_szlm.ads_xxx_mi';过滤空段是为了容忍尾部多余的点。
    parts = [p for p in ((meta.get('properties') or {}).get('full_name') or '').split('.') if p]
    catalog, schema = None, None
    if len(parts) >= 3:
        catalog, schema = parts[0], parts[1]
    elif len(parts) == 2:
        schema = parts[0]
    # 显式声明优先:`.strip()` 是因为真实语义层里这些字段常写成空串 '   '。
    catalog = (ref.get('catalog') or '').strip() or catalog
    schema = (ref.get('schema') or '').strip() or schema
    # 两边都有值且不相等才算冲突;任一边缺失都无从判断,不算冲突。
    conflict = bool(catalog and project_catalog and catalog != project_catalog)
    # `or None` 把 '' 统一成 None,让 PhysicalTable.render() 能正确跳过缺失段。
    return PhysicalTable(catalog or None, schema or None, table), conflict


def _layer_error(path: Path, definition: str, detail: str) -> dict:
    """构造一条「语义层定义错误」(phase 固定为 'layer')。

    hints 三件套:
      file       哪个 YAML 出错,方便直接打开修改;
      definition 哪个 model / 列 / 关系出错;
      detail     具体缺陷描述。
    错误码统一是 'semantic_layer_error':这类问题该改 YAML,不是改 SQL。
    """
    return CompileError('layer', 'semantic_layer_error',
                        f'语义层定义有问题: {definition}',
                        {'file': str(path), 'definition': definition, 'detail': detail}).to_dict()


def load_layer(root: Path | str, dialect: str = 'hive') -> LoadResult:
    """加载整份语义层,返回 (layer, warnings, errors)。

    参数
    ----
    root : Path | str
        语义层根目录。
    dialect : str
        解析 YAML 内 SQL 片段(计算列 expression / view statement /
        relationship condition)用的方言,应与编译时的 Options.dialect 一致。

    返回
    ----
    LoadResult
        errors 非空时 layer 必为 None;warnings 无论成功失败都带出去。

    处理顺序
    --------
    project.yml -> models/ -> views/ -> relationships.yml -> 汇总 warning。
    顺序有依赖:关系边校验需要 models 已经建好,所以必须放在模型之后。
    目录用 sorted() 遍历,是为了让「第一条错误」稳定可复现。
    """
    root = Path(root)
    errors: list[dict] = []       # 累积所有定义缺陷(不 fail-fast)
    warnings: list[dict] = []     # 不阻断加载、但值得提醒的问题

    # ---- 1) 项目级默认值 -----------------------------------------------------
    project = _yaml(root / 'project.yml')
    # 注意:project_catalog / project_schema 只参与冲突检测与结果回显,
    # 不会被拿来补全缺失的表名(见 _physical 与 PhysicalTable.render 的说明)。
    project_catalog = (project.get('catalog') or '').strip() or None
    project_schema = (project.get('schema') or '').strip() or None

    # ---- 2) 模型:models/*/metadata.yml --------------------------------------
    models: dict[str, Model] = {}
    conflicts = 0                 # 只记数量,最后汇成一条汇总 warning
    for path in sorted((root / 'models').glob('*/metadata.yml')):
        meta = _yaml(path)
        # 语义名优先用 YAML 的 name,没写就用目录名兜底。
        name = meta.get('name') or path.parent.name
        physical, conflict = _physical(meta, project_catalog)
        conflicts += int(conflict)
        # 自检 A:full_name 要么是两段要么是三段,且末段必须等于真实表名。
        # 允许 full_name 完全缺失(parts 为空)—— 那就只靠 table_reference。
        parts = [p for p in ((meta.get('properties') or {}).get('full_name') or '').split('.') if p]
        if parts and (len(parts) not in (2, 3) or parts[-1] != physical.table):
            errors.append(_layer_error(path, name, f'full_name 与表名不一致: {".".join(parts)}'))

        columns, calculated, physical_columns = [], {}, []
        for c in meta.get('columns') or []:
            col = c['name']
            columns.append(col)                   # 对外可见列:计算列也算
            if c.get('is_calculated'):
                # 自检 B:计算列必须有 expression,且表达式能被 sqlglot 解析。
                expr = c.get('expression')
                if not expr:
                    errors.append(_layer_error(path, f'{name}.{col}', '计算列缺少 expression'))
                    continue
                try:
                    parsed = sqlglot.parse_one(expr, read=dialect)
                except Exception as e:
                    # 这里抓宽泛的 Exception:sqlglot 不同解析错误类型较多,
                    # 目的是「任何解析失败都变成结构化错误」,不让加载崩掉。
                    errors.append(_layer_error(path, f'{name}.{col}', f'expression 解析失败: {e}'))
                    continue
                # 存的是 AST 而不是字符串:expand() 时直接 copy 塞进 SQL,
                # 不必在编译每条 SQL 时重复解析一遍。
                calculated[col] = CalculatedColumn(col, expr, parsed)
            else:
                physical_columns.append(col)      # 真实存在于数据库里的列

        # 自检 C:同一模型内计算列不能和物理列重名 —— 否则展开时无法判断该不该替换。
        dup = set(calculated) & set(physical_columns)
        if dup:
            errors.append(_layer_error(path, name, f'计算列与物理列重名: {sorted(dup)}'))

        # 自检 D:计算列表达式里引用的列必须在本模型内存在,且不能引用别的 model。
        # 注意这里只查「存在性」,不查环:循环引用留到 expand() 运行时检测,
        # 因为那时才知道具体是哪条 SQL 触发了它,错误信息更有用。
        all_cols = set(columns)
        for cc in calculated.values():
            for ref in cc.ast.find_all(exp.Column):
                if ref.table and ref.table != name:
                    errors.append(_layer_error(path, f'{name}.{cc.name}', f'引用了别的 model: {ref.sql()}'))
                elif ref.name not in all_cols:
                    errors.append(_layer_error(path, f'{name}.{cc.name}', f'引用了不存在的列: {ref.name}'))
        # 即便上面记了错误也继续构造对象:反正 errors 非空时整个 layer 会被丢弃,
        # 这样写能让后续的关系边校验仍然拿到完整的 models 索引。
        models[name] = Model(name, physical, tuple(columns), frozenset(physical_columns), calculated)

    # ---- 3) 视图:views/*/metadata.yml(目录可不存在)-------------------------
    views: dict[str, View] = {}
    views_dir = root / 'views'
    if views_dir.is_dir():
        for path in sorted(views_dir.glob('*/metadata.yml')):
            meta = _yaml(path)
            name = meta.get('name') or path.parent.name
            statement = meta.get('statement')
            if not statement:
                errors.append(_layer_error(path, name, 'view 缺少 statement'))
                continue
            try:
                parsed = sqlglot.parse_one(statement, read=dialect)
            except Exception as e:
                errors.append(_layer_error(path, name, f'statement 解析失败: {e}'))
                continue
            # 视图只支持单条 SELECT:展开时会变成派生表,其它语句形态无法内联。
            if not isinstance(parsed, exp.Select):
                errors.append(_layer_error(path, name, 'statement 不是 SELECT'))
                continue
            # 投影列表的别名/列名就是视图的「对外列清单」。
            # 排除 '*':星号没有具体列名,无法给校验器当列索引用。
            outputs = frozenset(e.alias_or_name for e in parsed.expressions
                                if e.alias_or_name and e.alias_or_name != '*')
            views[name] = View(name, statement, parsed, outputs)
            # 自检 E:view 名不能和 model 名撞 —— 否则 FROM 那个名字无法确定该展开谁。
            if name in models:
                errors.append(_layer_error(path, name, 'view 名与 model 名冲突'))

    # ---- 4) 关系:relationships.yml(文件可不存在)----------------------------
    edges: list[RelationshipEdge] = []
    rel_path = root / 'relationships.yml'
    if rel_path.exists():
        for r in (_yaml(rel_path).get('relationships') or []):
            condition = r['condition']
            try:
                parsed = sqlglot.parse_one(condition, read=dialect)
            except Exception as e:
                errors.append(_layer_error(rel_path, r['name'], f'condition 解析失败: {e}'))
                continue
            # 只接受「单个 a.col = b.col」:本迭代不做多条件 / 表达式 / 多跳路径。
            a, b = parsed.this, parsed.args.get('expression')
            if not isinstance(parsed, exp.EQ) or not isinstance(a, exp.Column) or not isinstance(b, exp.Column):
                errors.append(_layer_error(rel_path, r['name'], 'condition 不是单个 a.col = b.col'))
                continue
            # 自检 F:等式两端的 model 与列都必须真实存在,否则补出来的 ON 是错的。
            for ref in (a, b):
                m = models.get(ref.table)
                if m is None or ref.name not in m.columns:
                    errors.append(_layer_error(rel_path, r['name'], f'引用了不存在的列: {ref.sql()}'))
            # 保留 condition 原文(出错提示里给人看),拆出的四段供展开时按 JOIN 方向换边。
            edges.append(RelationshipEdge(r['name'], a.table, a.name, b.table, b.name, condition))

    # ---- 5) 汇总 -------------------------------------------------------------
    if conflicts:
        # 一条汇总 warning,而不是每个 model 一条:避免刷屏,也不替用户决定该信谁;
        # 输出形态请调用方用 --emit 自己控制。
        warnings.append({'code': 'catalog_conflict',
                         'message': f'{conflicts} 个 model 的 full_name catalog 与 project.yml catalog 不一致;未替你选择,请用 emit 控制输出形态'})
    if errors:
        # 关键约定:有错就绝不给 layer,从源头掐断「拿残缺语义层编译」的可能。
        return LoadResult(None, tuple(warnings), tuple(errors))
    layer = SemanticLayer(models, views, tuple(edges), project_catalog, project_schema, tuple(warnings))
    return LoadResult(layer, tuple(warnings), ())

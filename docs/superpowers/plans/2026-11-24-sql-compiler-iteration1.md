# SQL 编译器迭代 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现离线编译器 `compile_sql()`,把 Agent 写的模型 SQL 经「解析 → 语义层校验 → AST 展开 → 生成物理 SQL → 再解析并严格校验」变成可执行物理 SQL 或结构化错误 JSON。

**Architecture:** 方案 A —— 单遍 sqlglot AST 改写 + 参数化双重校验。同一个 `analyze()` 用不同 catalog/policy 跑两次;第二次吃的是 emitter 生成出来的字符串重新解析的 AST,不是复用改写后的对象。

**Tech Stack:** Python 3.11 / sqlglot 29.0.1 / PyYAML 6.0.3 / pytest 9.0.3 / argparse。

---

## 前置约定(所有 Task 都适用)

- 仓库根:`E:/trae_projects/data-query`,以下路径均相对该根。
- 设计依据:`docs/superpowers/specs/2026-11-23-sql-compiler-iteration1-design.md`。`semantic_schema/` **只读**,任何 Task 都不得修改其中文件。
- **Commit 步骤约定**:当前工作区不是 git 仓库,用户已明确不 `git init`。每个 Task 的 Step 5 仍列出标准 git 命令,执行时勾选为 `skipped (no git repo)` 即可,**不要创建仓库**。
- 测试命令统一用 `.venv/Scripts/python.exe -m pytest ... -v`。
- **已实测的 sqlglot 29.0.1 事实**(不要再当待验证,也不要写兼容旧版本的分支):
  - `Select.args` 的键是 `from_` / `with_`(不是 `from` / `with`),另有 `joins` / `where` / `group` / `having` / `order` / `limit` / `expressions`。
  - `SELECT * FROM a JOIN b` 能解析成功,隐式 JOIN 的 `on` 是 `exp.Boolean(this=True)`;`exp.TRUE` **不存在**。`CROSS JOIN` 的 `kind == 'CROSS'` 且 `on is None`。
  - `exp.column(col, table=, db=, catalog=)` 可生成 `cat.db.tbl.a`;`exp.Subquery(this=..., alias=exp.TableAlias(...))` 渲染为 `(SELECT ...) AS v`。
  - `Expression.find_all()` / `walk()` 包含自身;`find_ancestor(exp.Select)` 可用;`replace()` 会更新父节点指向。
  - `Table.name/db/catalog/alias_or_name`、`Column.name/table`、`Expression.alias_or_name` 均可用。
  - `sqlglot.parse()` 返回列表;`ParseError` 来自 `sqlglot.errors`;`exp.SetOperation` 是 Union/Except/Intersect 的基类。
  - `SELECT FROM` 抛 `ParseError`;`DELETE FROM orders` 是 `exp.Delete`;`SELECT * FROM orders JOIN customers` 渲染为 `... ON TRUE`;`CROSS JOIN` 的 `kind == 'CROSS'`。
  - `exp.Paren(this=parse_one('gross_revenue - tax')).sql()` == `(gross_revenue - tax)`;`exp.EQ(this=..., expression=...).sql()` == `o.customer_id = c.id`。
  - `Table.replace(new_node)` 会把父节点的 `args['this']` 指向 `new_node`(`from.this is new` 为 True),因此 `Source.container.this` 在表名映射后读到的是物理表节点;未设置 `db` / `catalog` 时 `Table.db` / `Table.catalog` 返回 `''` 而非 `None`。

**实测勘误(以本计划为准,设计文档的相关措辞按此更正,设计决策不变)**

- `semantic_schema/project.yml` 的 YAML 值是 `catalog: aw_hive`(行尾注释提到的 `hf_bigdata` 是推断来源说明);170 个 model 中 161 个三段 `full_name` 的 catalog 也是 `aw_hive`,9 个两段无 catalog,`full_name` 末段与表名 100% 一致,`views/` 目录不存在,11 条 relationship。=> 真实语义层加载后**没有** `catalog_conflict` warning(设计文档 §1 表格 / §6 / §9 风险 2 的相关措辞)。`catalog_conflict` 机制照常实现,由 Task 14 的合成夹具验证。
- `unsupported_syntax` 有两个落点:语句形态(多语句 / UNION / DML / CROSS JOIN)在 `phase: "parse"`;self-join 需要 scope 才能判定,在 `phase: "validation"`(设计文档 §4.4 已写明「在这里落地」)。错误码不变。

## 文件结构(先锁定边界)

| 文件 | 唯一职责 |
|---|---|
| `pyproject.toml` / `.gitignore` | 依赖、pytest 配置、忽略项 |
| `sql_compiler/models.py` | 全部 dataclass:`PhysicalTable` / `Model` / `CalculatedColumn` / `View` / `RelationshipEdge` / `SemanticLayer` / `Options` / `LoadResult` |
| `sql_compiler/errors.py` | `CompileError` → dict、difflib 候选与建议、warning 构造 |
| `sql_compiler/layer.py` | 语义层 YAML 加载、物理名归一、加载期自检 → `LoadResult` |
| `sql_compiler/parse.py` | `parse()` + 语句形态检查 → AST 或错误 dict |
| `sql_compiler/validate.py` | `analyze()`(scope/source/列归属)、`validate_semantic()`、`validate_physical()` |
| `sql_compiler/expand.py` | 视图 / 计算列 / 表名 / relationship 的 AST 改写 + 展开轨迹 |
| `sql_compiler/emit.py` | AST → SQL 字符串 |
| `sql_compiler/compiler.py` | 编排四步两次校验 → 统一 result dict |
| `sql_compiler/cli.py` / `__main__.py` / `__init__.py` | argparse CLI 与公开导出 |
| `tests/conftest.py` | 合成语义层夹具、tmp 变体构造器 |
| `tests/fixtures/semantic_min/**` | 合成语义层(orders / customers / other / view / 2 条关系) |
| `tests/test_*.py` | 按四步分文件的用例矩阵 |
| `docs/superpowers/plans/2026-11-24-sql-compiler-iteration1.md` | 本计划 |

---

### Task 1: 环境 bootstrap + sqlglot spike

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `sql_compiler/__init__.py`(空文件)

- [ ] **Step 0: 记录 `semantic_schema/` 只读基线(纯读操作,先于任何写文件动作)**

```bash
cd E:/trae_projects/data-query && python - <<'PY'
import hashlib, json, pathlib
root = pathlib.Path('semantic_schema')
out = {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
       for p in sorted(root.rglob('*')) if p.is_file()}
pathlib.Path('C:/Users/admin/AppData/Local/Temp/semantic_schema_baseline.json').write_text(
    json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
print('baseline files:', len(out))
PY
```

Expected: `baseline files: <N>`,N 为该目录当时的实际文件数(>0)。记下 N,Task 14 Step 5 会重新计算并逐字节比对。**不要把这个基线文件写进仓库。**

- [ ] **Step 1: 建立 venv 并安装 sqlglot(离线可用)**

网络不可用;本机 `uv` 缓存里已有 sqlglot 29.0.1 的解包源码,按下面的命令先试在线、失败则从缓存打 wheel 离线安装(已实测可行,不要改成别的版本):

```bash
cd E:/trae_projects/data-query
python -m venv --system-site-packages .venv
uv pip install --python .venv/Scripts/python.exe 'sqlglot==29.0.1' || {
python - <<'PY'
import pathlib, zipfile
src = pathlib.Path('C:/Users/admin/AppData/Local/uv/cache/archive-v0/5o-g2cJDFjooMQM2')
out = pathlib.Path('C:/Users/admin/AppData/Local/Temp/sqlglot_wheels')
out.mkdir(parents=True, exist_ok=True)
whl = out / 'sqlglot-29.0.1-py3-none-any.whl'
with zipfile.ZipFile(whl, 'w', zipfile.ZIP_DEFLATED) as z:
    for p in sorted(src.rglob('*')):
        if p.is_file():
            z.write(p, p.relative_to(src).as_posix())
print('wheel:', whl)
PY
uv pip install --python .venv/Scripts/python.exe --offline --find-links C:/Users/admin/AppData/Local/Temp/sqlglot_wheels 'sqlglot==29.0.1'
}
.venv/Scripts/python.exe -c 'import sqlglot, pytest, yaml; print(sqlglot.__version__, pytest.__version__, yaml.__version__)'
```

Expected: `29.0.1 9.0.3 6.0.3`。

- [ ] **Step 2: 跑 spike,确认所有 AST 假设**

```bash
.venv/Scripts/python.exe - <<'PY'
import sqlglot
from sqlglot import exp
assert sqlglot.__version__ == '29.0.1'
t = sqlglot.parse_one('SELECT * FROM orders JOIN customers', read='hive')
on = t.args['joins'][0].args['on']
assert isinstance(on, exp.Boolean) and on.this is True
assert 'from_' in t.args
w = sqlglot.parse_one('WITH x AS (SELECT a FROM t) SELECT a FROM x', read='hive')
assert 'with_' in w.args
assert exp.column('a', table='tbl', db='sch').sql() == 'sch.tbl.a'
assert exp.Subquery(this=sqlglot.parse_one('SELECT a FROM t'), alias=exp.TableAlias(this=exp.to_identifier('v'))).sql() == '(SELECT a FROM t) AS v'
print('spike OK')
PY
```

Expected: `spike OK`。**硬门禁**:若任何断言失败,停止执行整个计划并回来找用户确认,不要自行换语法或换库。

- [ ] **Step 3: 写工程文件**

`pyproject.toml`:

```toml
[project]
name = 'sql-compiler'
version = '0.1.0'
requires-python = '>=3.11'
dependencies = ['PyYAML==6.0.3', 'sqlglot==29.0.1']

[project.optional-dependencies]
test = ['pytest==9.0.3']

[project.scripts]
sql-compile = 'sql_compiler.cli:main'

[tool.pytest.ini_options]
testpaths = ['tests']
pythonpath = ['.']
```

`.gitignore`:

```gitignore
.venv/
__pycache__/
*.pyc
.pytest_cache/
```

`sql_compiler/__init__.py` 写空文件(`touch` 即可)。

- [ ] **Step 4: 验证包可导入**

Run: `.venv/Scripts/python.exe -c "import sql_compiler; print('package OK')"`
Expected: `package OK`

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add pyproject.toml .gitignore sql_compiler/__init__.py && git commit -m 'chore: bootstrap sql compiler project'
```

---

### Task 2: `models.py` 数据结构

**Files:**
- Create: `sql_compiler/models.py`
- Test: `tests/test_models.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_models.py
from sql_compiler.models import PhysicalTable, Options


def test_physical_table_render():
    p = PhysicalTable('cat', 'sch', 'tbl')
    assert p.render('bare') == 'tbl'
    assert p.render('schema') == 'sch.tbl'
    assert p.render('catalog') == 'cat.sch.tbl'
    assert PhysicalTable(None, 'sch', 'tbl').render('catalog') == 'sch.tbl'


def test_options_defaults():
    o = Options()
    assert (o.dialect, o.emit, o.max_expansion_depth) == ('hive', 'bare', 10)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_models.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'sql_compiler.models'`

- [ ] **Step 3: 实现 `models.py`**

```python
# sql_compiler/models.py
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class PhysicalTable:
    catalog: str | None
    schema: str | None
    table: str

    def render(self, emit: str) -> str:
        if emit == 'catalog':
            return '.'.join(p for p in (self.catalog, self.schema, self.table) if p)
        if emit == 'schema':
            return '.'.join(p for p in (self.schema, self.table) if p)
        if emit == 'bare':
            return self.table
        raise ValueError(f'unknown emit: {emit}')


@dataclass(frozen=True)
class CalculatedColumn:
    name: str
    expression: str
    ast: Any = None


@dataclass(frozen=True)
class Model:
    name: str
    physical: PhysicalTable
    columns: tuple[str, ...]
    physical_columns: frozenset[str]
    calculated: dict[str, CalculatedColumn] = field(default_factory=dict)


@dataclass(frozen=True)
class View:
    name: str
    statement: str
    ast: Any = None
    output_columns: frozenset[str] = frozenset()


@dataclass(frozen=True)
class RelationshipEdge:
    name: str
    model_a: str
    column_a: str
    model_b: str
    column_b: str
    condition: str


@dataclass(frozen=True)
class SemanticLayer:
    models: dict[str, Model]
    views: dict[str, View]
    relationships: tuple[RelationshipEdge, ...]
    project_catalog: str | None
    project_schema: str | None
    warnings: tuple[dict, ...] = ()

    def semantic_columns(self) -> dict[str, frozenset[str]]:
        out = {name: frozenset(m.columns) for name, m in self.models.items()}
        out.update({name: v.output_columns for name, v in self.views.items()})
        return out

    def physical_columns(self, emit: str) -> dict[str, frozenset[str]]:
        return {m.physical.render(emit): m.physical_columns for m in self.models.values()}

    def calculated_names(self) -> set[str]:
        return {c for m in self.models.values() for c in m.calculated}


@dataclass(frozen=True)
class Options:
    dialect: str = 'hive'
    emit: str = 'bare'
    max_expansion_depth: int = 10


@dataclass(frozen=True)
class LoadResult:
    layer: SemanticLayer | None
    warnings: tuple[dict, ...]
    errors: tuple[dict, ...]
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_models.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add sql_compiler/models.py tests/test_models.py && git commit -m 'feat: add compiler data structures'
```

---

### Task 3: `errors.py` 错误契约

**Files:**
- Create: `sql_compiler/errors.py`
- Test: `tests/test_errors.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_errors.py
from sql_compiler.errors import CompileError, candidate_hints


def test_candidate_hints_amount_example():
    h = candidate_hints('amount', ['amt', 'total_amt', 'discount_amt', 'gross_revenue', 'tax', 'customer_id'])
    assert h['missing'] == 'amount'
    assert h['available'] == ['amt']
    assert h['suggestion'] == "did you mean 'amt'?"


def test_no_match_still_gives_candidates():
    h = candidate_hints('zzzz', ['alpha', 'beta'])
    assert h['available'] == ['alpha', 'beta']
    assert 'suggestion' not in h


def test_error_envelope():
    e = CompileError('validation', 'column_not_found', '列不存在', {'missing': 'x'})
    assert e.to_dict() == {
        'ok': False,
        'phase': 'validation',
        'error': 'column_not_found',
        'message': '列不存在',
        'hints': {'missing': 'x'},
    }
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_errors.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'sql_compiler.errors'`

- [ ] **Step 3: 实现 `errors.py`**

```python
# sql_compiler/errors.py
from __future__ import annotations

import difflib
from dataclasses import dataclass, field


@dataclass(frozen=True)
class CompileError:
    phase: str
    error: str
    message: str
    hints: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            'ok': False,
            'phase': self.phase,
            'error': self.error,
            'message': self.message,
            'hints': dict(self.hints),
        }


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def candidate_hints(name: str, candidates) -> dict:
    pool = sorted({c for c in candidates if c})
    matches = difflib.get_close_matches(name, pool, n=5, cutoff=0.5)
    hints = {'missing': name, 'available': matches or pool[:5]}
    if matches and _ratio(name, matches[0]) >= 0.6:
        hints['suggestion'] = f"did you mean '{matches[0]}'?"
    return hints


def warning(code: str, message: str) -> dict:
    return {'code': code, 'message': message}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_errors.py tests/test_models.py -v`
Expected: 5 passed

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add sql_compiler/errors.py tests/test_errors.py && git commit -m 'feat: add structured error envelope'
```

---

### Task 4: 合成语义层夹具 + `layer.py` 加载与物理名归一

**Files:**
- Create: `tests/conftest.py`
- Create: `tests/fixtures/semantic_min/project.yml`
- Create: `tests/fixtures/semantic_min/models/orders/metadata.yml`
- Create: `tests/fixtures/semantic_min/models/customers/metadata.yml`
- Create: `tests/fixtures/semantic_min/models/other/metadata.yml`
- Create: `tests/fixtures/semantic_min/views/v_order_summary/metadata.yml`
- Create: `tests/fixtures/semantic_min/relationships.yml`
- Create: `sql_compiler/layer.py`
- Test: `tests/test_layer_load.py`

- [ ] **Step 1: 写 conftest 与失败测试**

`tests/conftest.py`:

```python
import shutil
from pathlib import Path

import pytest
import yaml

from sql_compiler.layer import load_layer
from sql_compiler.models import Options

FIXTURES = Path(__file__).parent / 'fixtures'
MIN = FIXTURES / 'semantic_min'


@pytest.fixture(scope='session')
def min_layer():
    result = load_layer(MIN)
    assert not result.errors, result.errors
    return result.layer


@pytest.fixture
def opts():
    return Options()


@pytest.fixture
def layer_builder(tmp_path):
    def build(mutate):
        dst = tmp_path / 'layer'
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(MIN, dst)
        mutate(dst)
        return load_layer(dst)
    return build


def edit(path, fn):
    data = yaml.safe_load(path.read_text(encoding='utf-8'))
    fn(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')
```

`tests/test_layer_load.py`:

```python
from sql_compiler.models import PhysicalTable


def test_load_min_layer(min_layer):
    layer = min_layer
    assert set(layer.models) == {'orders', 'customers', 'other'}
    assert layer.models['orders'].physical == PhysicalTable('demo_catalog', 'demo_schema', 't_order_info_2024')
    assert layer.models['orders'].physical_columns == frozenset({
        'amt', 'total_amt', 'discount_amt', 'gross_revenue', 'tax', 'customer_id', 'name'})
    assert set(layer.models['orders'].calculated) == {'net_revenue'}
    assert layer.models['orders'].calculated['net_revenue'].expression == 'gross_revenue - tax'
    assert len(layer.relationships) == 2
    assert 'v_order_summary' in layer.views
    assert layer.views['v_order_summary'].output_columns == frozenset({'customer_id', 'net_revenue'})
    assert layer.project_catalog == 'demo_catalog'
    assert layer.warnings == ()


def test_semantic_and_physical_catalogs(min_layer):
    sem = min_layer.semantic_columns()
    assert 'orders' in sem and 'v_order_summary' in sem
    phy = min_layer.physical_columns('bare')
    assert phy['t_order_info_2024'] == min_layer.models['orders'].physical_columns
    assert min_layer.physical_columns('schema')['demo_schema.dim_customer'] == frozenset({'id', 'name'})
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_layer_load.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'sql_compiler.layer'`

- [ ] **Step 3: 写夹具 YAML 与 `layer.py`**

`tests/fixtures/semantic_min/project.yml`:

```yaml
schema_version: 5
name: semantic_min
version: '0.1.0'
catalog: demo_catalog
schema: demo_schema
data_source: hive
```

`tests/fixtures/semantic_min/models/orders/metadata.yml`:

```yaml
name: orders
table_reference: {catalog: '', schema: '', table: t_order_info_2024}
cached: false
columns:
- {name: amt, type: BIGINT, is_calculated: false}
- {name: total_amt, type: BIGINT, is_calculated: false}
- {name: discount_amt, type: BIGINT, is_calculated: false}
- {name: gross_revenue, type: BIGINT, is_calculated: false}
- {name: tax, type: BIGINT, is_calculated: false}
- {name: customer_id, type: BIGINT, is_calculated: false}
- {name: name, type: VARCHAR, is_calculated: false}
- {name: net_revenue, type: BIGINT, is_calculated: true, expression: 'gross_revenue - tax'}
properties:
  full_name: demo_catalog.demo_schema.t_order_info_2024
```

`tests/fixtures/semantic_min/models/customers/metadata.yml`:

```yaml
name: customers
table_reference: {catalog: '', schema: '', table: dim_customer}
cached: false
columns:
- {name: id, type: BIGINT, is_calculated: false}
- {name: name, type: VARCHAR, is_calculated: false}
properties:
  full_name: demo_catalog.demo_schema.dim_customer
```

`tests/fixtures/semantic_min/models/other/metadata.yml`:

```yaml
name: other
table_reference: {catalog: '', schema: '', table: t_other}
cached: false
columns:
- {name: amount, type: BIGINT, is_calculated: false}
- {name: customer_id, type: BIGINT, is_calculated: false}
properties:
  full_name: demo_catalog.demo_schema.t_other
```

`tests/fixtures/semantic_min/views/v_order_summary/metadata.yml`:

```yaml
name: v_order_summary
statement: 'SELECT customer_id, net_revenue AS net_revenue FROM orders'
properties: {description: 'orders 摘要视图'}
```

`tests/fixtures/semantic_min/relationships.yml`:

```yaml
relationships:
- name: orders_customers
  models: [orders, customers]
  join_type: MANY_TO_ONE
  condition: 'orders.customer_id = customers.id'
- name: other_customers
  models: [other, customers]
  join_type: MANY_TO_ONE
  condition: 'other.customer_id = customers.id'
```

`sql_compiler/layer.py`:

```python
from __future__ import annotations

from pathlib import Path

import sqlglot
import yaml
from sqlglot import exp

from .errors import CompileError
from .models import (CalculatedColumn, LoadResult, Model, PhysicalTable,
                     RelationshipEdge, SemanticLayer, View)


def _yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding='utf-8')) or {}


def _physical(meta: dict, project_catalog: str | None) -> tuple[PhysicalTable, bool]:
    ref = meta.get('table_reference') or {}
    table = ref.get('table') or meta['name']
    parts = [p for p in ((meta.get('properties') or {}).get('full_name') or '').split('.') if p]
    catalog, schema = None, None
    if len(parts) >= 3:
        catalog, schema = parts[0], parts[1]
    elif len(parts) == 2:
        schema = parts[0]
    catalog = (ref.get('catalog') or '').strip() or catalog
    schema = (ref.get('schema') or '').strip() or schema
    conflict = bool(catalog and project_catalog and catalog != project_catalog)
    return PhysicalTable(catalog or None, schema or None, table), conflict


def _layer_error(path: Path, definition: str, detail: str) -> dict:
    return CompileError('layer', 'semantic_layer_error',
                        f'语义层定义有问题: {definition}',
                        {'file': str(path), 'definition': definition, 'detail': detail}).to_dict()


def load_layer(root: Path | str, dialect: str = 'hive') -> LoadResult:
    root = Path(root)
    errors: list[dict] = []
    warnings: list[dict] = []
    project = _yaml(root / 'project.yml')
    project_catalog = (project.get('catalog') or '').strip() or None
    project_schema = (project.get('schema') or '').strip() or None

    models: dict[str, Model] = {}
    conflicts = 0
    for path in sorted((root / 'models').glob('*/metadata.yml')):
        meta = _yaml(path)
        name = meta.get('name') or path.parent.name
        physical, conflict = _physical(meta, project_catalog)
        conflicts += int(conflict)
        parts = [p for p in ((meta.get('properties') or {}).get('full_name') or '').split('.') if p]
        if parts and (len(parts) not in (2, 3) or parts[-1] != physical.table):
            errors.append(_layer_error(path, name, f'full_name 与表名不一致: {".".join(parts)}'))
        columns, calculated, physical_columns = [], {}, []
        for c in meta.get('columns') or []:
            col = c['name']
            columns.append(col)
            if c.get('is_calculated'):
                expr = c.get('expression')
                if not expr:
                    errors.append(_layer_error(path, f'{name}.{col}', '计算列缺少 expression'))
                    continue
                try:
                    parsed = sqlglot.parse_one(expr, read=dialect)
                except Exception as e:
                    errors.append(_layer_error(path, f'{name}.{col}', f'expression 解析失败: {e}'))
                    continue
                calculated[col] = CalculatedColumn(col, expr, parsed)
            else:
                physical_columns.append(col)
        dup = set(calculated) & set(physical_columns)
        if dup:
            errors.append(_layer_error(path, name, f'计算列与物理列重名: {sorted(dup)}'))
        all_cols = set(columns)
        for cc in calculated.values():
            for ref in cc.ast.find_all(exp.Column):
                if ref.table and ref.table != name:
                    errors.append(_layer_error(path, f'{name}.{cc.name}', f'引用了别的 model: {ref.sql()}'))
                elif ref.name not in all_cols:
                    errors.append(_layer_error(path, f'{name}.{cc.name}', f'引用了不存在的列: {ref.name}'))
        models[name] = Model(name, physical, tuple(columns), frozenset(physical_columns), calculated)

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
            if not isinstance(parsed, exp.Select):
                errors.append(_layer_error(path, name, 'statement 不是 SELECT'))
                continue
            outputs = frozenset(e.alias_or_name for e in parsed.expressions
                                if e.alias_or_name and e.alias_or_name != '*')
            views[name] = View(name, statement, parsed, outputs)
            if name in models:
                errors.append(_layer_error(path, name, 'view 名与 model 名冲突'))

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
            a, b = parsed.this, parsed.args.get('expression')
            if not isinstance(parsed, exp.EQ) or not isinstance(a, exp.Column) or not isinstance(b, exp.Column):
                errors.append(_layer_error(rel_path, r['name'], 'condition 不是单个 a.col = b.col'))
                continue
            for ref in (a, b):
                m = models.get(ref.table)
                if m is None or ref.name not in m.columns:
                    errors.append(_layer_error(rel_path, r['name'], f'引用了不存在的列: {ref.sql()}'))
            edges.append(RelationshipEdge(r['name'], a.table, a.name, b.table, b.name, condition))

    if conflicts:
        warnings.append({'code': 'catalog_conflict',
                         'message': f'{conflicts} 个 model 的 full_name catalog 与 project.yml catalog 不一致;未替你选择,请用 emit 控制输出形态'})
    if errors:
        return LoadResult(None, tuple(warnings), tuple(errors))
    layer = SemanticLayer(models, views, tuple(edges), project_catalog, project_schema, tuple(warnings))
    return LoadResult(layer, tuple(warnings), ())
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_layer_load.py -v`
Expected: 2 passed

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add tests/conftest.py tests/fixtures tests/test_layer_load.py sql_compiler/layer.py && git commit -m 'feat: load semantic layer with physical name normalization'
```

---

### Task 5: 加载期自检(语义层自己的错)

**Files:**
- Modify: `sql_compiler/layer.py`(已包含自检逻辑,本 Task 只加测试;若测试暴露缺陷则按报错修 `layer.py`)
- Test: `tests/test_layer_defects.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_layer_defects.py
from conftest import edit


def test_bad_calc_expression_is_layer_error(layer_builder):
    def mutate(dst):
        edit(dst / 'models' / 'orders' / 'metadata.yml',
             lambda d: d['columns'][-1].update(expression='missing_col + tax'))
    result = layer_builder(mutate)
    assert result.layer is None
    assert result.errors[0]['phase'] == 'layer'
    assert result.errors[0]['error'] == 'semantic_layer_error'


def test_bad_relationship_condition_is_layer_error(layer_builder):
    def mutate(dst):
        edit(dst / 'relationships.yml',
             lambda d: d['relationships'][0].update(condition='orders.missing = customers.id'))
    result = layer_builder(mutate)
    assert result.errors and result.errors[0]['phase'] == 'layer'


def test_view_statement_non_select_is_layer_error(layer_builder):
    def mutate(dst):
        edit(dst / 'views' / 'v_order_summary' / 'metadata.yml',
             lambda d: d.update(statement='DELETE FROM orders'))
    result = layer_builder(mutate)
    assert result.errors and result.errors[0]['phase'] == 'layer'


def test_duplicate_calc_and_physical_name_is_layer_error(layer_builder):
    def mutate(dst):
        def fn(d):
            d['columns'].append({'name': 'net_revenue', 'type': 'BIGINT', 'is_calculated': False})
        edit(dst / 'models' / 'orders' / 'metadata.yml', fn)
    result = layer_builder(mutate)
    assert result.errors and result.errors[0]['phase'] == 'layer'


def test_missing_views_dir_is_allowed(layer_builder):
    import shutil
    def mutate(dst):
        shutil.rmtree(dst / 'views')
    result = layer_builder(mutate)
    assert not result.errors
    assert result.layer.views == {}
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_layer_defects.py -v`
Expected: FAIL,至少 `test_bad_calc_expression_is_layer_error` 报错(若 `layer.py` 已完整实现则本步应全绿 —— 此时把本步记为 PASS 并直接进入 Step 4,不要为了制造失败而删代码)。

- [ ] **Step 3: 按失败补 `layer.py` 自检**

若 Step 2 有失败,依据报错定位并只补对应检查(计算列引用列存在、关系两端列存在、view statement 必须是 `exp.Select`、同名冲突)。自检的落点已在 Task 4 的 `layer.py` 代码中给出,不要另起一套实现。

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_layer_defects.py tests/test_layer_load.py -v`
Expected: 7 passed

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add tests/test_layer_defects.py sql_compiler/layer.py && git commit -m 'test: semantic layer self-check defects'
```

---

### Task 6: `parse.py` 解析与语句形态

> **执行期修订(2026-11-24,代码质量审查发现 Critical 后经确认)**:sqlglot 29.0.1 的 `ParseError` 与 `TokenError` 同为 `SqlglotError` 子类(实测 `"SELECT 'abc"` 抛 `TokenError`),只捕获 `ParseError` 会让未闭合引号逃出 `parse_sql`,破坏「永远返回结构化错误」契约。因此 Step 3 的 `from sqlglot.errors import ParseError` 改为 `SqlglotError`、`except ParseError as e` 改为 `except SqlglotError as e`;Step 1 追加 3 条回归测试(嵌套 CTE 中的 UNION、`phase='post_validation'` 透传、未闭合引号 → `parse_error`);Step 4 期望改为 `9 passed`。其余步骤与文件边界不变。

**Files:**
- Create: `sql_compiler/parse.py`
- Test: `tests/test_parse.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_parse.py
from sqlglot import exp

from sql_compiler.parse import parse_sql


def test_parse_valid_select(opts):
    ast, err = parse_sql('SELECT amt FROM orders WHERE amt > 1', opts)
    assert err is None
    assert isinstance(ast, exp.Select)


def test_parse_error(opts):
    ast, err = parse_sql('SELECT FROM', opts)
    assert ast is None
    assert err['ok'] is False
    assert err['phase'] == 'parse'
    assert err['error'] == 'parse_error'


def test_multi_statement_unsupported(opts):
    _, err = parse_sql('SELECT 1; SELECT 2', opts)
    assert err['error'] == 'unsupported_syntax'
    assert err['phase'] == 'parse'


def test_union_unsupported(opts):
    _, err = parse_sql('SELECT amt FROM orders UNION SELECT amt FROM other', opts)
    assert err['error'] == 'unsupported_syntax'


def test_cross_join_unsupported(opts):
    _, err = parse_sql('SELECT * FROM orders CROSS JOIN customers', opts)
    assert err['error'] == 'unsupported_syntax'


def test_implicit_join_keeps_boolean_true(opts):
    ast, err = parse_sql('SELECT * FROM orders JOIN customers', opts)
    assert err is None
    on = ast.args['joins'][0].args['on']
    assert isinstance(on, exp.Boolean) and on.this is True
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_parse.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'sql_compiler.parse'`

- [ ] **Step 3: 实现 `parse.py`**

```python
# sql_compiler/parse.py
from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from .errors import CompileError
from .models import Options

SUPPORTED = ['单条 SELECT(可含 CTE / 派生表 / JOIN / 聚合 / WHERE / GROUP BY / HAVING / ORDER BY / LIMIT)']
_UNSUPPORTED = tuple(getattr(exp, n) for n in
                     ('SetOperation', 'Insert', 'Update', 'Delete', 'Create', 'Drop', 'Command')
                     if hasattr(exp, n))


def parse_sql(sql: str, options: Options, phase: str = 'parse'):
    try:
        statements = sqlglot.parse(sql, read=options.dialect)
    except ParseError as e:
        return None, CompileError(phase, 'parse_error', 'SQL 解析失败', {'message': str(e)}).to_dict()
    if len(statements) != 1:
        return None, CompileError(phase, 'unsupported_syntax', '只支持单条语句',
                                  {'statement_types': [type(s).__name__ for s in statements],
                                   'supported': SUPPORTED}).to_dict()
    root = statements[0]
    if not isinstance(root, exp.Select):
        return None, CompileError(phase, 'unsupported_syntax', '只支持 SELECT 语句',
                                  {'statement_types': [type(root).__name__], 'supported': SUPPORTED}).to_dict()
    for node in root.walk():
        if isinstance(node, _UNSUPPORTED):
            return None, CompileError(phase, 'unsupported_syntax', '包含本迭代不支持的语句构造',
                                      {'statement_types': [type(node).__name__], 'supported': SUPPORTED}).to_dict()
    for join in root.find_all(exp.Join):
        if str(join.args.get('kind') or '').upper() == 'CROSS':
            return None, CompileError(phase, 'unsupported_syntax', 'CROSS JOIN 不在本迭代范围',
                                      {'statement_types': ['CROSS JOIN'], 'supported': SUPPORTED}).to_dict()
    return root, None
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_parse.py -v`
Expected: 9 passed(原 6 条 + 执行期修订追加的 3 条)

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add sql_compiler/parse.py tests/test_parse.py && git commit -m 'feat: parse model SQL into AST with shape checks'
```

---

### Task 7: `validate.py` scope 分析与第一次校验

**Files:**
- Create: `sql_compiler/validate.py`
- Test: `tests/test_validate.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_validate.py
from sql_compiler.parse import parse_sql
from sql_compiler.validate import validate_semantic


def _validate(sql, layer, opts, phase='validation'):
    ast, err = parse_sql(sql, opts, phase=phase)
    assert err is None, err
    return validate_semantic(ast, layer, opts)


def test_column_not_found_exact_json(min_layer, opts):
    _, out = _validate('SELECT amount FROM orders', min_layer, opts)
    assert out == {
        'ok': False,
        'phase': 'validation',
        'error': 'column_not_found',
        'message': '列 amount 不存在',
        'hints': {
            'missing': 'amount',
            'available': ['amt'],
            'suggestion': "did you mean 'amt'?",
            'found_in': ['other.amount'],
        },
    }


def test_column_nowhere_has_empty_found_in(min_layer, opts):
    _, out = _validate('SELECT zzzz FROM orders', min_layer, opts)
    assert out['error'] == 'column_not_found'
    assert out['hints']['found_in'] == []
    assert out['hints']['available'] == ['amt', 'customer_id', 'discount_amt', 'gross_revenue', 'name']
    assert 'suggestion' not in out['hints']


def test_ambiguous_column(min_layer, opts):
    _, out = _validate('SELECT name FROM orders o JOIN customers c', min_layer, opts)
    assert out['error'] == 'ambiguous_column'
    assert out['hints']['candidates'] == ['o.name', 'c.name']


def test_table_not_found(min_layer, opts):
    _, out = _validate('SELECT amt FROM orderz', min_layer, opts)
    assert out['error'] == 'table_not_found'
    assert 'orders' in out['hints']['available']


def test_star_is_allowed(min_layer, opts):
    _, out = _validate('SELECT * FROM orders', min_layer, opts)
    assert out is None


def test_cte_and_derived_table_columns(min_layer, opts):
    _, out = _validate('WITH x AS (SELECT amt FROM orders) SELECT amt FROM x', min_layer, opts)
    assert out is None
    _, out = _validate('SELECT amt FROM (SELECT amt FROM orders) d', min_layer, opts)
    assert out is None


def test_qualified_column_resolves_by_alias(min_layer, opts):
    analysis, out = _validate('SELECT o.amt FROM orders o JOIN customers c ON o.customer_id = c.id', min_layer, opts)
    assert out is None
    assert any(b.key == 'orders' for b in analysis.bindings.values())
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_validate.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'sql_compiler.validate'`

- [ ] **Step 3: 实现 `validate.py`**

```python
# sql_compiler/validate.py
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlglot import exp

from .errors import CompileError, candidate_hints
from .models import Options, SemanticLayer


@dataclass(frozen=True)
class Source:
    alias: str
    key: str
    model: str | None
    columns: frozenset[str] | None
    container: Any
    explicit_alias: str | None


@dataclass(frozen=True)
class Binding:
    alias: str
    key: str
    model: str | None


@dataclass
class Analysis:
    bindings: dict[int, Binding] = field(default_factory=dict)
    sources: dict[int, list[Source]] = field(default_factory=dict)
    errors: list[CompileError] = field(default_factory=list)


def table_key(t: exp.Table) -> str:
    return '.'.join(p for p in (t.catalog, t.db, t.name) if p)


def cte_names(ast) -> set[str]:
    return {n.alias_or_name for n in ast.walk() if isinstance(n, exp.CTE)}


def _depth(node) -> int:
    d, parent = 0, node.parent
    while parent is not None:
        if isinstance(parent, exp.Select):
            d += 1
        parent = parent.parent
    return d


def _outputs(select: exp.Select, scope_map: dict[int, list[Source]]):
    if any(isinstance(p, exp.Star) for p in select.expressions):
        cols: set[str] = set()
        for s in scope_map.get(id(select), []):
            if s.columns:
                cols |= set(s.columns)
        return frozenset(cols) if cols else None
    names = {p.alias_or_name for p in select.expressions
             if p.alias_or_name and p.alias_or_name != '*'}
    return frozenset(names) if names else None


def _implicit(join: exp.Join) -> bool:
    on = join.args.get('on')
    return on is None or (isinstance(on, exp.Boolean) and on.this is True)


def _column_error(col, sources, catalog, layer, phase, policy) -> CompileError:
    in_scope: set[str] = set()
    for s in sources:
        if s.columns:
            in_scope |= set(s.columns)
    hints = candidate_hints(col.name, in_scope or catalog.keys())
    hints['found_in'] = sorted(
        f'{m}.{col.name}' for m, mm in layer.models.items()
        if col.name in mm.columns and m not in {s.model for s in sources})
    code = 'column_not_found' if policy == 'lenient' else 'physical_column_not_found'
    return CompileError(phase, code, f'列 {col.name} 不存在', hints)


def analyze(ast, catalog: dict[str, frozenset[str]], *, layer: SemanticLayer,
            options: Options, phase: str, policy: str) -> Analysis:
    result = Analysis()
    selects = [n for n in ast.walk() if isinstance(n, exp.Select)]
    selects.sort(key=lambda s: -_depth(s))
    scope_map: dict[int, list[Source]] = {}
    cte_outputs: dict[str, frozenset[str] | None] = {
        n.alias_or_name: None for n in ast.walk() if isinstance(n, exp.CTE)}
    residual: list[CompileError] = []
    table_errors: list[CompileError] = []
    column_errors: list[CompileError] = []

    if policy == 'strict':
        for j in ast.find_all(exp.Join):
            if _implicit(j):
                residual.append(CompileError(phase, 'residual_semantic_reference',
                    '展开后的物理 SQL 仍存在无 ON 的 JOIN',
                    {'join': j.this.sql(dialect=options.dialect), 'origin': 'relationship'}))
        for t in ast.find_all(exp.Table):
            if t.name in layer.views:
                residual.append(CompileError(phase, 'residual_semantic_reference',
                    '展开后的物理 SQL 仍引用视图名', {'missing': t.name, 'origin': 'view'}))

    for sel in selects:
        containers = []
        f = sel.args.get('from_')
        if f is not None:
            containers.append(f)
        containers.extend(sel.args.get('joins') or [])
        sources = []
        for c in containers:
            src = c.this
            if isinstance(src, exp.Table):
                key = table_key(src)
                alias = src.alias_or_name or src.name
                alias_node = src.args.get('alias')
                explicit = src.alias_or_name if alias_node is not None else None
                if key in cte_outputs:
                    cols, model = cte_outputs[key], None
                elif key in catalog:
                    cols = catalog[key]
                    model = key if policy == 'lenient' and key in layer.models else None
                else:
                    cols, model = None, None
                    hints = candidate_hints(src.name, list(catalog))
                    code = 'table_not_found' if policy == 'lenient' else 'physical_table_not_found'
                    table_errors.append(CompileError(phase, code,
                        f'表/模型 {src.name} 未登记', hints))
                sources.append(Source(alias, key, model, cols, c, explicit))
            elif isinstance(src, exp.Subquery):
                alias = src.alias_or_name or 'subquery'
                cols = _outputs(src.this, scope_map)
                sources.append(Source(alias, alias, None, cols, c, alias))
        scope_map[id(sel)] = sources
        for n in ast.walk():
            if isinstance(n, exp.CTE) and id(n.this) == id(sel):
                cte_outputs[n.alias_or_name] = _outputs(sel, scope_map)

    for col in ast.find_all(exp.Column):
        if policy == 'strict' and col.name in layer.calculated_names():
            residual.append(CompileError(phase, 'residual_semantic_reference',
                '展开后的物理 SQL 仍引用计算列',
                {'missing': col.name, 'origin': 'calculated_column'}))
            continue
        sel = col.find_ancestor(exp.Select)
        sources = scope_map.get(id(sel), [])
        if col.table:
            hits = [s for s in sources if s.alias == col.table or s.key == col.table]
            if not hits:
                hints = candidate_hints(col.table, [s.alias for s in sources] or list(catalog))
                code = 'table_not_found' if policy == 'lenient' else 'physical_table_not_found'
                column_errors.append(CompileError(phase, code, f'列限定名 {col.table} 无法解析', hints))
                continue
            s = hits[0]
            if s.columns is not None and col.name not in s.columns:
                column_errors.append(_column_error(col, sources, catalog, layer, phase, policy))
                continue
            result.bindings[id(col)] = Binding(s.alias, s.key, s.model)
        else:
            hits = [s for s in sources if s.columns is None or col.name in s.columns]
            if len(hits) > 1:
                code = 'ambiguous_column' if policy == 'lenient' else 'physical_column_not_found'
                column_errors.append(CompileError(phase, code, f'列 {col.name} 有多个来源',
                    {'column': col.name,
                     'candidates': [f'{s.alias}.{col.name}' for s in hits],
                     'suggestion': '请加表别名限定'}))
                continue
            if not hits:
                column_errors.append(_column_error(col, sources, catalog, layer, phase, policy))
                continue
            s = hits[0]
            result.bindings[id(col)] = Binding(s.alias, s.key, s.model)

    result.sources = scope_map
    result.errors = residual + table_errors + column_errors
    return result


def validate_semantic(ast, layer: SemanticLayer, options: Options):
    a = analyze(ast, layer.semantic_columns(), layer=layer, options=options,
                phase='validation', policy='lenient')
    return a, (a.errors[0].to_dict() if a.errors else None)


def validate_physical(ast, layer: SemanticLayer, options: Options):
    a = analyze(ast, layer.physical_columns(options.emit), layer=layer, options=options,
                phase='post_validation', policy='strict')
    return a.errors[0].to_dict() if a.errors else None
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_validate.py -v`
Expected: 7 passed

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add sql_compiler/validate.py tests/test_validate.py && git commit -m 'feat: scope-based semantic validation with structured hints'
```

---

### Task 8: `validate_physical()` 第二次校验

> **执行期修订(2026-11-24,Task 7 代码质量审查发现 3 个 Important 后经确认)**:审查实测发现三个计划级缺陷,均在本 Task 替换列循环时一并修复,不新增文件:
> 1. `SELECT o.*` 被 sqlglot 解析成 `exp.Column(this=exp.Star(), table='o')`,列循环把 `'*'` 当列名校验,误报 `column_not_found`;
> 2. `_outputs()` 对无别名表达式(`SELECT SUM(amt) ...` / `SELECT amt + 1 ...`)返回 `None`,下游把它当作「来源未知,放行任意列」,导致 `SELECT zzzz FROM (SELECT SUM(amt) FROM orders) d` 静默通过;
> 3. 投影别名(`SELECT amt AS a ... ORDER BY a`)未注册进 scope,ORDER BY / GROUP BY 中的 `a` 被误报 `column_not_found`。
>
> 因此 Step 1 在 `tests/test_validate.py` 末尾(`test_self_join_unsupported` 之后)再追加 4 条回归测试:
> ```python
> def test_qualified_star_is_allowed(min_layer, opts):
>     _, out = _validate('SELECT o.* FROM orders o', min_layer, opts)
>     assert out is None
>
>
> def test_unaliased_expression_subquery_rejects_unknown_column(min_layer, opts):
>     _, out = _validate('SELECT zzzz FROM (SELECT SUM(amt) FROM orders) d', min_layer, opts)
>     assert out['error'] == 'column_not_found'
>     assert out['hints']['missing'] == 'zzzz'
>
>
> def test_unaliased_expression_cte_rejects_unknown_column(min_layer, opts):
>     _, out = _validate('WITH x AS (SELECT amt + 1 FROM orders) SELECT zzzz FROM x', min_layer, opts)
>     assert out['error'] == 'column_not_found'
>
>
> def test_projection_alias_in_order_by_and_group_by(min_layer, opts):
>     _, out = _validate('SELECT amt AS a FROM orders ORDER BY a', min_layer, opts)
>     assert out is None
>     _, out = _validate('SELECT amt AS a FROM orders GROUP BY a', min_layer, opts)
>     assert out is None
> ```
>
> Step 3 额外两处改动:
> - `sql_compiler/validate.py` 的 `_outputs()` 末行 `return frozenset(names) if names else None` 改成 `return frozenset(names)`(空集合表示「已知无输出列」,`None` 只保留给 star / 未知来源分支);
> - 完整替换后的列循环开头插入两行守卫,其余与 Step 3 原代码块逐字一致:
> ```python
>     for col in ast.find_all(exp.Column):
>         if isinstance(col.this, exp.Star):
>             continue
>         sel = col.find_ancestor(exp.Select)
>         sources = scope_map.get(id(sel), [])
>         aliases = {p.alias for p in sel.expressions if isinstance(p, exp.Alias)} if sel else set()
>         if col.name in aliases and col.find_ancestor(exp.Order, exp.Group, exp.Having):
>             continue
> ```
> (已实测:`find_ancestor` 接受多个类型;`exp.Alias.alias` 返回别名字符串;`o.*` 的 `col.this` 是 `exp.Star`。第一轮修订的守卫位置由下方修订 2 调整;此处仅记录演进过程。)
>
> Step 2 期望改为 FAIL 至少 6 条;Step 4 期望改为 `19 passed`(`test_post_validate.py` 7 条 + `test_validate.py` 12 条);全量期望 `40 passed`。其余步骤与文件边界不变。
>
> **执行期修订 2(2026-11-24,Task 8 代码质量审查发现 3 个 Important 后经确认)**:复审实测确认第一轮修订仍留三处漏洞,均在本 Task 内修复,不新增文件:
> 1. 投影别名守卫放在 strict 残留检查之前,且未排除限定名列、未限定 `Order`/`Group`/`Having` 所属的 Select → `SELECT amt AS net_revenue FROM t_order_info_2024 ORDER BY t_order_info_2024.net_revenue` 静默通过;ORDER BY 内标量子查询的列被跳过校验;
> 2. `_strict_calc_residual()` 只统计「物理 catalog 里的来源」→ 派生表已暴露 `net_revenue` 输出别名但同时 JOIN 了物理表时误报残留;两个物理来源时又退化成 `physical_column_not_found` 而非 `residual_semantic_reference`;
> 3. `_outputs()` 的 star 分支仍把「已知空输出」折叠成 `None` → `SELECT * FROM (SELECT SUM(amt) FROM orders) d` 再次放行任意列。
>
> Step 3 三处代码改为(其余不变,且覆盖修订 1 中对应片段):
> - `_outputs()` star 分支整体替换为:
> ```python
>     if any(isinstance(p, exp.Star) for p in select.expressions):
>         cols: set[str] = set()
>         for s in scope_map.get(id(select), []):
>             if s.columns is None:
>                 return None
>             cols |= set(s.columns)
>         return frozenset(cols)
> ```
> - `_strict_calc_residual()` 整体替换为:
> ```python
> def _strict_calc_residual(col, sources, catalog, layer, phase):
>     """计算列名只可能是派生表/CTE 的合法输出别名;绑定到物理表才是残留。"""
>     if col.name not in layer.calculated_names():
>         return None
>     if col.table:
>         hits = [s for s in sources if s.alias == col.table or s.key == col.table]
>     else:
>         hits = [s for s in sources if s.columns is None or col.name in s.columns]
>     # 派生表/CTE 明确暴露输出别名,或来源未知:不是计算列残留
>     if any(s.key not in catalog or s.columns is None for s in hits):
>         return None
>     physical = [s for s in sources if s.key in catalog]
>     if not physical or (hits and col.name in (hits[0].columns or frozenset())):
>         return None
>     source = hits[0].key if hits else physical[0].key
>     return CompileError(phase, 'residual_semantic_reference',
>         '展开后的物理 SQL 仍引用计算列',
>         {'missing': col.name, 'origin': 'calculated_column', 'source': source})
> ```
> - 列循环前缀替换为(后续 `if col.table:` / `else:` 分支与 Step 3 原代码块逐字一致):
> ```python
>     for col in ast.find_all(exp.Column):
>         if isinstance(col.this, exp.Star):
>             continue
>         sel = col.find_ancestor(exp.Select)
>         sources = scope_map.get(id(sel), [])
>         if policy == 'strict':
>             r = _strict_calc_residual(col, sources, catalog, layer, phase)
>             if r:
>                 residual.append(r)
>                 continue
>         aliases = {p.alias for p in sel.expressions if isinstance(p, exp.Alias)} if sel else set()
>         clause = col.find_ancestor(exp.Order, exp.Group, exp.Having)
>         if (not col.table and col.name in aliases and clause is not None
>                 and clause.find_ancestor(exp.Select) is sel):
>             continue
> ```
> (已实测:`exp.Order` / `exp.Group` / `exp.Having` 均存在;`clause.find_ancestor(exp.Select) is sel` 能区分「同一 SELECT 的 ORDER BY」与「外层 ORDER BY 里的标量子查询」。)
>
> Step 1 再追加 6 条回归测试:`tests/test_post_validate.py` 末尾 3 条、`tests/test_validate.py` 末尾 3 条:
> ```python
> # tests/test_post_validate.py 追加
> def test_qualified_alias_name_in_order_by_is_still_calc_residual(min_layer, opts):
>     out = _physical('SELECT amt AS net_revenue FROM t_order_info_2024 '
>                     'ORDER BY t_order_info_2024.net_revenue', min_layer, opts)
>     assert out['error'] == 'residual_semantic_reference'
>     assert out['hints']['origin'] == 'calculated_column'
>
>
> def test_calc_alias_from_derived_table_with_join_is_not_residual(min_layer, opts):
>     sql = ('SELECT net_revenue FROM (SELECT customer_id, '
>            '(gross_revenue - tax) AS net_revenue FROM t_order_info_2024) d '
>            'JOIN dim_customer c ON d.customer_id = c.id')
>     assert _physical(sql, min_layer, opts) is None
>
>
> def test_unqualified_calc_residual_with_two_physical_sources(min_layer, opts):
>     out = _physical('SELECT net_revenue FROM t_order_info_2024 o '
>                     'JOIN dim_customer c ON o.customer_id = c.id', min_layer, opts)
>     assert out['error'] == 'residual_semantic_reference'
>     assert out['hints']['origin'] == 'calculated_column'
> ```
> ```python
> # tests/test_validate.py 追加
> def test_scalar_subquery_in_order_by_does_not_skip_column_check(min_layer, opts):
>     _, out = _validate('SELECT amt FROM orders ORDER BY (SELECT amt AS a, a FROM orders)', min_layer, opts)
>     assert out['error'] == 'column_not_found'
>     assert out['hints']['missing'] == 'a'
>
>
> def test_star_over_empty_derived_output_rejects_unknown_column(min_layer, opts):
>     _, out = _validate('SELECT zzzz FROM (SELECT * FROM (SELECT SUM(amt) FROM orders) d) e',
>                        min_layer, opts)
>     assert out['error'] == 'column_not_found'
>     assert out['hints']['missing'] == 'zzzz'
>
>
> def test_projection_alias_in_having(min_layer, opts):
>     _, out = _validate('SELECT amt AS a FROM orders HAVING a > 0', min_layer, opts)
>     assert out is None
> ```
>
> 修订 2 后:Step 2 期望 FAIL 至少 12 条;Step 4 期望 `25 passed`(`test_post_validate.py` 10 条 + `test_validate.py` 15 条);全量期望 `46 passed`。

**Files:**
- Modify: `sql_compiler/validate.py`(Task 7 已包含 strict 分支;本 Task 用测试钉死它,若失败只修 strict 相关代码)
- Test: `tests/test_post_validate.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_post_validate.py
from sql_compiler.parse import parse_sql
from sql_compiler.validate import validate_physical


def _physical(sql, layer, opts):
    ast, err = parse_sql(sql, opts, phase='post_validation')
    assert err is None, err
    return validate_physical(ast, layer, opts)


def test_residual_on_less_join(min_layer, opts):
    out = _physical('SELECT amt FROM t_order_info_2024 JOIN dim_customer', min_layer, opts)
    assert out['phase'] == 'post_validation'
    assert out['error'] == 'residual_semantic_reference'
    assert out['hints']['origin'] == 'relationship'


def test_residual_calculated_column(min_layer, opts):
    out = _physical('SELECT t_order_info_2024.net_revenue FROM t_order_info_2024', min_layer, opts)
    assert out['error'] == 'residual_semantic_reference'
    assert out['hints']['origin'] == 'calculated_column'


def test_residual_view_name(min_layer, opts):
    out = _physical('SELECT customer_id FROM v_order_summary', min_layer, opts)
    assert out['error'] == 'residual_semantic_reference'
    assert out['hints']['origin'] == 'view'


def test_unknown_physical_column(min_layer, opts):
    out = _physical('SELECT ghost FROM t_order_info_2024', min_layer, opts)
    assert out['error'] == 'physical_column_not_found'
    assert out['hints']['missing'] == 'ghost'


def test_unknown_physical_table(min_layer, opts):
    out = _physical('SELECT amt FROM ghost_table', min_layer, opts)
    assert out['error'] == 'physical_table_not_found'


def test_valid_physical_sql_passes(min_layer, opts):
    out = _physical('SELECT o.amt FROM t_order_info_2024 o JOIN dim_customer c ON o.customer_id = c.id', min_layer, opts)
    assert out is None


def test_view_output_alias_is_not_residual(min_layer, opts):
    # 视图展开后的合法形态:net_revenue 只是派生表输出别名,不是物理表上的计算列残留
    sql = ('SELECT net_revenue FROM (SELECT customer_id, '
           '(gross_revenue - tax) AS net_revenue FROM t_order_info_2024) AS v_order_summary')
    assert _physical(sql, min_layer, opts) is None
```

同时在 `tests/test_validate.py` **末尾追加**:

```python
def test_self_join_unsupported(min_layer, opts):
    _, out = _validate('SELECT a.amt FROM orders a JOIN orders b ON a.customer_id = b.customer_id', min_layer, opts)
    assert out['phase'] == 'validation'
    assert out['error'] == 'unsupported_syntax'
    assert out['hints']['model'] == 'orders'
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_post_validate.py tests/test_validate.py -v`
Expected: FAIL,至少 12 条:原 `test_view_output_alias_is_not_residual`(宽泛的计算列名检查误伤派生表输出别名)、`test_self_join_unsupported`(尚无 self-join 检查),执行期修订 1 追加的 `test_qualified_star_is_allowed`、`test_unaliased_expression_subquery_rejects_unknown_column`、`test_unaliased_expression_cte_rejects_unknown_column`、`test_projection_alias_in_order_by_and_group_by`,以及修订 2 追加的 6 条回归测试

- [ ] **Step 3: 补 strict 分支**

在 `sql_compiler/validate.py` 里加入下面这个辅助函数,并把列循环开头的「宽泛计算列名检查」替换成精确判定。**完整替换后的列循环**见下方(其余函数不动):

```python
def _strict_calc_residual(col, sources, catalog, layer, phase):
    """计算列名只可能是派生表/CTE 的合法输出别名;绑定到物理表才是残留。"""
    if col.name not in layer.calculated_names():
        return None
    if col.table:
        hits = [s for s in sources if s.alias == col.table or s.key == col.table]
    else:
        hits = [s for s in sources if s.key in catalog]
    if len(hits) == 1 and hits[0].key in catalog and col.name not in (hits[0].columns or frozenset()):
        return CompileError(phase, 'residual_semantic_reference',
            '展开后的物理 SQL 仍引用计算列',
            {'missing': col.name, 'origin': 'calculated_column', 'source': hits[0].key})
    return None
```

列循环替换为:

```python
    for col in ast.find_all(exp.Column):
        sel = col.find_ancestor(exp.Select)
        sources = scope_map.get(id(sel), [])
        if policy == 'strict':
            r = _strict_calc_residual(col, sources, catalog, layer, phase)
            if r:
                residual.append(r)
                continue
        if col.table:
            hits = [s for s in sources if s.alias == col.table or s.key == col.table]
            if not hits:
                hints = candidate_hints(col.table, [s.alias for s in sources] or list(catalog))
                code = 'table_not_found' if policy == 'lenient' else 'physical_table_not_found'
                column_errors.append(CompileError(phase, code, f'列限定名 {col.table} 无法解析', hints))
                continue
            s = hits[0]
            if s.columns is not None and col.name not in s.columns:
                column_errors.append(_column_error(col, sources, catalog, layer, phase, policy))
                continue
            result.bindings[id(col)] = Binding(s.alias, s.key, s.model)
        else:
            hits = [s for s in sources if s.columns is None or col.name in s.columns]
            if len(hits) > 1:
                code = 'ambiguous_column' if policy == 'lenient' else 'physical_column_not_found'
                column_errors.append(CompileError(phase, code, f'列 {col.name} 有多个来源',
                    {'column': col.name,
                     'candidates': [f'{s.alias}.{col.name}' for s in hits],
                     'suggestion': '请加表别名限定'}))
                continue
            if not hits:
                column_errors.append(_column_error(col, sources, catalog, layer, phase, policy))
                continue
            s = hits[0]
            result.bindings[id(col)] = Binding(s.alias, s.key, s.model)
```

同时把 `_implicit` 改名为 `implicit_join`,供 Task 11 复用。**注意改三处**:函数定义、strict 分支里 `if _implicit(j):` 改成 `if implicit_join(j):`、Task 11 在 `expand.py` 里 import 新名字。`parse.py` 不引用这个函数。

```python
def implicit_join(join: exp.Join) -> bool:
    on = join.args.get('on')
    return on is None or (isinstance(on, exp.Boolean) and on.this is True)
```

并在 `validate.py` 顶部加 `from .parse import SUPPORTED`;在 `analyze()` 的 `for sel in selects:` 循环里、`scope_map[id(sel)] = sources` 之后、CTE 输出更新之前插入 self-join 检查:

```python
        if policy == 'lenient':
            seen: dict[str, str] = {}
            for s in sources:
                if s.model is None:
                    continue
                if s.model in seen and seen[s.model] != s.alias:
                    column_errors.append(CompileError(phase, 'unsupported_syntax',
                        '同一 model 在同一作用域出现多个别名(self-join)',
                        {'model': s.model, 'aliases': sorted({seen[s.model], s.alias}),
                         'supported': SUPPORTED}))
                    break
                seen[s.model] = s.alias
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_post_validate.py tests/test_validate.py -v`
Expected: 25 passed(`test_post_validate.py` 10 条 + `test_validate.py` 15 条);全量 `46 passed`

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add sql_compiler/validate.py tests/test_post_validate.py tests/test_validate.py && git commit -m 'feat: strict post-expansion validation and self-join guard'
```

---

### Task 9: `emit.py` + `expand.py` 表名映射 + 共享展开夹具

> **执行期修订(2026-11-24,Task 9 代码质量审查发现 Important 后经确认)**:审查实测发现 `WITH orders AS (SELECT amt FROM orders) SELECT amt FROM orders` 里,CTE 名与 model 同名时,全局 `cte_names()` 会把 CTE **定义体内**的 model 表也当成 CTE 引用跳过,导致物理 SQL 残留语义名 `orders`,而 `validate_physical()` 的 `cte_outputs` 又会把它放行。非递归 SQL 中定义体内的同名引用应解析到底层 model。
>
> 因此在 `_map_tables()` 里区分「真正的 CTE 引用」与「自身 CTE 定义体内的同名基表」:
> ```python
> def _map_tables(ast, layer, options, trace):
>     ctes = cte_names(ast)
>     used = []
>     for t in list(ast.find_all(exp.Table)):
>         cte = t.find_ancestor(exp.CTE)
>         in_own_definition = cte is not None and cte.alias_or_name == t.name
>         if t.name in ctes and not in_own_definition:
>             continue
>         model = layer.models.get(t.name)
>         if model is None:
>             continue
>         node = _physical_node(model.physical, options, t.args.get('alias'))
>         _trace(trace, 'table', t.name, node.sql(dialect=options.dialect))
>         used.append(model.physical)
>         t.replace(node)
>     return used
> ```
> (已实测:`find_ancestor(exp.CTE)` 对定义体内的表返回该 CTE、对外层 CTE 引用返回 `None`;普通 `WITH x AS (SELECT amt FROM orders) SELECT amt FROM x` 仍只映射 `orders` 一次,重新解析后的 `validate_physical()` 返回 `None`。)
>
> Step 1 在 `tests/test_expand_tables.py` **末尾追加** 1 条回归测试:
> ```python
> def test_cte_named_like_model_still_expands_definition_body(min_layer, opts):
>     sql = 'WITH orders AS (SELECT amt FROM orders) SELECT amt FROM orders'
>     out, result = expand_to_sql(sql, min_layer, opts)
>     assert 'WITH orders AS (SELECT amt FROM t_order_info_2024)' in out
>     assert result.trace == [{'kind': 'table', 'from': 'orders', 'to': 't_order_info_2024'}]
>     ast2, err2 = parse_sql(out, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, min_layer, opts) is None
> ```
> Step 4 期望改为 `6 passed`,全量 `52 passed`。其余步骤与文件边界不变。

**Files:**
- Create: `sql_compiler/emit.py`
- Create: `sql_compiler/expand.py`(v1:只做表名映射)
- Modify: `tests/conftest.py`(追加 `expand_to_sql` 辅助函数)
- Test: `tests/test_expand_tables.py`

- [ ] **Step 1: 写失败测试 + conftest 辅助函数**

在 `tests/conftest.py` **末尾追加**(用局部 import,避免模块加载期依赖尚未创建的模块):

```python
def expand_to_sql(model_sql, layer, options):
    from sql_compiler.emit import emit_sql
    from sql_compiler.expand import expand
    from sql_compiler.parse import parse_sql
    ast, err = parse_sql(model_sql, options)
    assert err is None, err
    result = expand(ast, layer, options)
    assert result.error is None, result.error
    return emit_sql(result.ast, options), result
```

`tests/test_expand_tables.py`:

```python
import sqlglot
from sqlglot import exp

from conftest import expand_to_sql
from sql_compiler.models import Options
from sql_compiler.parse import parse_sql
from sql_compiler.validate import validate_physical


def _emit_and_revalidate(model_sql, layer, emit):
    opts = Options(emit=emit)
    sql, _ = expand_to_sql(model_sql, layer, opts)
    ast2, err2 = parse_sql(sql, opts, phase='post_validation')
    assert err2 is None, err2
    assert validate_physical(ast2, layer, opts) is None
    return sql


def test_emit_bare(min_layer):
    sql = _emit_and_revalidate('SELECT amt FROM orders', min_layer, 'bare')
    assert 'FROM t_order_info_2024' in sql
    assert isinstance(sqlglot.parse_one(sql, read='hive'), exp.Select)


def test_emit_schema(min_layer):
    sql = _emit_and_revalidate('SELECT amt FROM orders', min_layer, 'schema')
    assert 'FROM demo_schema.t_order_info_2024' in sql
    assert 'demo_catalog' not in sql


def test_emit_catalog(min_layer):
    sql = _emit_and_revalidate('SELECT amt FROM orders', min_layer, 'catalog')
    assert 'FROM demo_catalog.demo_schema.t_order_info_2024' in sql


def test_alias_is_preserved(min_layer):
    sql = _emit_and_revalidate('SELECT o.amt FROM orders o', min_layer, 'schema')
    assert 'AS o' in sql
    assert 'o.amt' in sql


def test_expansion_trace_has_table_mapping(min_layer, opts):
    _, result = expand_to_sql('SELECT amt FROM orders', min_layer, opts)
    assert result.trace == [{'kind': 'table', 'from': 'orders', 'to': 't_order_info_2024'}]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_expand_tables.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'sql_compiler.expand'`

- [ ] **Step 3: 实现 `emit.py` 与 `expand.py` v1**

`sql_compiler/emit.py`:

```python
from .models import Options


def emit_sql(ast, options: Options) -> str:
    return ast.sql(dialect=options.dialect)
```

`sql_compiler/expand.py`:

```python
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlglot import exp

from .errors import CompileError, warning
from .models import Options, PhysicalTable
from .validate import analyze, cte_names


@dataclass
class ExpansionResult:
    ast: Any = None
    trace: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    error: dict | None = None


def _trace(trace, kind, frm, to):
    trace.append({'kind': kind, 'from': frm, 'to': to})


def _physical_node(p: PhysicalTable, options: Options, alias_node):
    parts = p.render(options.emit).split('.')
    node = exp.Table(this=exp.to_identifier(parts[-1]))
    if len(parts) >= 2:
        node.set('db', exp.to_identifier(parts[-2]))
    if len(parts) >= 3:
        node.set('catalog', exp.to_identifier(parts[0]))
    if alias_node is not None:
        node.set('alias', alias_node.copy())
    return node


def _map_tables(ast, layer, options, trace):
    ctes = cte_names(ast)
    used = []
    for t in list(ast.find_all(exp.Table)):
        if t.name in ctes:
            continue
        model = layer.models.get(t.name)
        if model is None:
            continue
        node = _physical_node(model.physical, options, t.args.get('alias'))
        _trace(trace, 'table', t.name, node.sql(dialect=options.dialect))
        used.append(model.physical)
        t.replace(node)
    return used


def expand(ast, layer, options):
    result = ExpansionResult()
    used = _map_tables(ast, layer, options, result.trace)
    if options.emit == 'catalog' and any(p.catalog is None for p in used):
        result.warnings.append(warning('catalog_unresolved',
            '部分表没有 catalog,已降级为 schema.table;请确认 project.yml 的 catalog'))
    result.ast = ast
    return result
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_expand_tables.py -v`
Expected: 6 passed(原 5 条 + 执行期修订 1 条);全量 `52 passed`

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add sql_compiler/emit.py sql_compiler/expand.py tests/conftest.py tests/test_expand_tables.py && git commit -m 'feat: emit physical SQL and map model tables'
```

---

### Task 10: 计算列与视图展开

> **执行期修订(2026-11-26,Task 10 代码质量审查发现 Critical 1 + Important 5 后经确认)**:审查实测复现 6 个缺陷:
> 1. (Critical) `WITH v_order_summary AS (...) SELECT ... FROM v_order_summary`:CTE 名与 view 同名时 `_expand_views()` 把 CTE 引用当成 view 展开;且 `validate_physical()` 的严格残留视图检查把 CTE 引用误判为残留视图名。
> 2. (Important) `SELECT o.net_revenue FROM orders o JOIN customers c`:别名限定的计算列展开后丢失 `o.` 限定,两表同名物理列时第二次校验报 `physical_column_not_found`。
> 3. (Important) 计算列表达式写成 `orders.gross_revenue - orders.tax` 时,展开后残留语义表限定名 `orders.`。
> 4. (Important) `SELECT net_revenue AS net_revenue FROM orders GROUP BY net_revenue`:投影别名与计算列同名时,别名护栏把 GROUP BY 里的计算列当别名跳过,物理 SQL 残留 `net_revenue`。
> 5. (Important) `max_expansion_depth=0` 时单层 view 被误判 `expansion_depth_exceeded`:深度检查位于 `_expand_views()` 函数入口而非递归前,且环检查晚于深度检查(自引用 view 在 depth=0 时报深度而不是 `view_cycle`)。
> 6. (Important) view statement 内的 `WITH orders AS (...)` 把 CTE 名泄漏到外层作用域:全局 `cte_names()` / `cte_outputs` 让外层 `orders` model 不再被映射、外层 `o.net_revenue` 不再展开。
>
> **文件边界(已批准的执行期扩展)**:本修订额外修改 `sql_compiler/validate.py`,原 Task 10 的 Files 只列了 `expand.py` + 测试文件。原因是缺陷 1 / 4 / 6 的根因在 `analyze()` 的作用域与严格残留判定,只在 `expand.py` 打补丁无法闭环。**两个审查者须把 `validate.py` 的改动视为本修订明确要求,不是 Extra。** 其余文件边界不变,`semantic_schema/` 仍只读。
>
> **Step 1 追加 8 条回归测试**:在 `tests/test_expand_calc_view.py` 顶部追加一行 `from sql_compiler.validate import validate_physical`,并在文件末尾追加以下 8 条(已实测:修订前 `7 failed / 1 passed`,其中 `test_nested_views_respect_depth_limit` 是修订前即通过的护栏;内存修订后 `8 passed`,合并全量 `65 passed`):
> ```python
> def test_cte_named_like_view_is_not_expanded(min_layer, opts):
>     sql, result = expand_to_sql(
>         'WITH v_order_summary AS (SELECT customer_id FROM orders) '
>         'SELECT customer_id FROM v_order_summary', min_layer, opts)
>     assert 'WITH v_order_summary AS (SELECT customer_id FROM t_order_info_2024)' in sql
>     assert 'AS v_order_summary' not in sql
>     assert not any(t['kind'] == 'view' for t in result.trace)
>     ast2, err2 = parse_sql(sql, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, min_layer, opts) is None
>
>
> def test_qualified_calc_column_keeps_source_alias(opts, layer_builder):
>     def mutate(dst):
>         def fn(d):
>             d['columns'].append({'name': 'gross_revenue', 'type': 'BIGINT', 'is_calculated': False})
>             d['columns'].append({'name': 'tax', 'type': 'BIGINT', 'is_calculated': False})
>         edit(dst / 'models' / 'customers' / 'metadata.yml', fn)
>     loaded = layer_builder(mutate)
>     assert not loaded.errors
>     sql, _ = expand_to_sql(
>         'SELECT o.net_revenue FROM orders o JOIN customers c ON o.customer_id = c.id',
>         loaded.layer, opts)
>     assert '(o.gross_revenue - o.tax)' in sql
>     ast2, err2 = parse_sql(sql, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, loaded.layer, opts) is None
>
>
> def test_model_qualified_calc_expression_is_stripped(opts, layer_builder):
>     def mutate(dst):
>         edit(dst / 'models' / 'orders' / 'metadata.yml',
>              lambda d: d['columns'][-1].update(expression='orders.gross_revenue - orders.tax'))
>     loaded = layer_builder(mutate)
>     assert not loaded.errors
>     sql, _ = expand_to_sql('SELECT net_revenue FROM orders', loaded.layer, opts)
>     assert '(gross_revenue - tax)' in sql
>     assert 'orders.gross_revenue' not in sql
>     ast2, err2 = parse_sql(sql, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, loaded.layer, opts) is None
>
>
> def test_calc_alias_of_same_name_in_group_by_is_expanded(min_layer, opts):
>     sql, _ = expand_to_sql(
>         'SELECT net_revenue AS net_revenue FROM orders GROUP BY net_revenue', min_layer, opts)
>     assert sql.count('(gross_revenue - tax)') == 2
>     assert 'GROUP BY (gross_revenue - tax)' in sql
>     ast2, err2 = parse_sql(sql, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, min_layer, opts) is None
>
>
> def test_single_view_allowed_at_zero_depth(min_layer):
>     opts = Options(max_expansion_depth=0)
>     sql, result = expand_to_sql('SELECT customer_id FROM v_order_summary', min_layer, opts)
>     assert 'AS v_order_summary' in sql
>     assert 't_order_info_2024' in sql
>     assert any(t['kind'] == 'view' for t in result.trace)
>     ast2, err2 = parse_sql(sql, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, min_layer, opts) is None
>
>
> def test_nested_views_respect_depth_limit(opts, layer_builder):
>     def mutate(dst):
>         v = dst / 'views' / 'v_outer'
>         v.mkdir()
>         (v / 'metadata.yml').write_text(
>             "name: v_outer\nstatement: 'SELECT customer_id FROM v_order_summary'\n",
>             encoding='utf-8')
>     loaded = layer_builder(mutate)
>     assert not loaded.errors
>     deep = Options(max_expansion_depth=0)
>     ast, err = parse_sql('SELECT customer_id FROM v_outer', deep)
>     assert err is None
>     out = expand(ast, loaded.layer, deep)
>     assert out.error['error'] == 'expansion_depth_exceeded'
>
>
> def test_view_cycle_precedes_depth_limit(opts, layer_builder):
>     def mutate(dst):
>         edit(dst / 'views' / 'v_order_summary' / 'metadata.yml',
>              lambda d: d.update(statement='SELECT customer_id FROM v_order_summary'))
>     loaded = layer_builder(mutate)
>     assert not loaded.errors
>     deep = Options(max_expansion_depth=0)
>     ast, err = parse_sql('SELECT customer_id FROM v_order_summary', deep)
>     assert err is None
>     out = expand(ast, loaded.layer, deep)
>     assert out.error['error'] == 'view_cycle'
>
>
> def test_view_statement_cte_does_not_leak_into_outer_scope(opts, layer_builder):
>     def mutate(dst):
>         edit(dst / 'views' / 'v_order_summary' / 'metadata.yml',
>              lambda d: d.update(statement='WITH orders AS '
>                                          '(SELECT id AS customer_id FROM customers) '
>                                          'SELECT customer_id FROM orders'))
>     loaded = layer_builder(mutate)
>     assert not loaded.errors
>     sql, _ = expand_to_sql(
>         'SELECT o.net_revenue, v.customer_id FROM orders o JOIN v_order_summary v '
>         'ON o.customer_id = v.customer_id', loaded.layer, opts)
>     assert 'FROM t_order_info_2024 AS o' in sql
>     assert '(o.gross_revenue - o.tax)' in sql
>     ast2, err2 = parse_sql(sql, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, loaded.layer, opts) is None
> ```
>
> **Step 2 期望改为** FAIL 7 条、`test_nested_views_respect_depth_limit` 1 条修订前即通过(护栏);全量仍 `57 passed`。
>
> **Step 3 追加 `sql_compiler/validate.py` 改动**:在 `cte_names()` 之后新增作用域辅助函数(`cte_names()` 本身保留不删):
> ```python
> def visible_ctes(node) -> set[str]:
>     names = set()
>     sel = node if isinstance(node, exp.Select) else node.find_ancestor(exp.Select)
>     while sel is not None:
>         w = sel.args.get('with_')
>         if w is not None:
>             names.update(c.alias_or_name for c in w.expressions)
>         sel = sel.find_ancestor(exp.Select)
>     return names
> ```
> 对 `analyze()` 做**四处精确替换**,其余代码字节不变:
> 1. 严格残留视图判定:
> ```python
>         for t in ast.find_all(exp.Table):
>             if t.name in layer.views and t.name not in visible_ctes(t):
>                 residual.append(CompileError(phase, 'residual_semantic_reference',
>                     '展开后的物理 SQL 仍引用视图名', {'missing': t.name, 'origin': 'view'}))
> ```
> 2. 每个 `Select` 开头计算可见 CTE:
> ```python
>     for sel in selects:
>         visible = visible_ctes(sel)
>         containers = []
> ```
> 3. CTE 来源解析按作用域生效(替代原来的 `if key in cte_outputs:`):
> ```python
>                 if key in visible and key in cte_outputs:
>                     cols, model = cte_outputs[key], None
> ```
> 4. 投影别名护栏排除计算列名:
> ```python
>         aliases = {p.alias for p in sel.expressions if isinstance(p, exp.Alias)} if sel else set()
>         aliases -= layer.calculated_names()
>         clause = col.find_ancestor(exp.Order, exp.Group, exp.Having)
> ```
>
> **Step 3 追加 `sql_compiler/expand.py` 改动**:顶部 import 行改为 `from .validate import analyze, visible_ctes`;把 `_map_tables()` / `_expand_views()` / `_calc_expr()` / `_expand_calculated()` **四个函数体整体替换**为下列代码(保持原有函数顺序:`_map_tables` → `_expand_views` → `_calc_expr` → `_expand_calculated` → `expand`);`expand()` 本身**字节不变**,含 `# 故意不检查 a.errors:坏 view statement 里的列必须流到 post_validation 报 physical_column_not_found` 注释:
> ```python
> def _map_tables(ast, layer, options, trace):
>     used = []
>     for t in list(ast.find_all(exp.Table)):
>         cte = t.find_ancestor(exp.CTE)
>         in_own_definition = cte is not None and cte.alias_or_name == t.name
>         if t.name in visible_ctes(t) and not in_own_definition:
>             continue
>         model = layer.models.get(t.name)
>         if model is None:
>             continue
>         node = _physical_node(model.physical, options, t.args.get('alias'))
>         _trace(trace, 'table', t.name, node.sql(dialect=options.dialect))
>         used.append(model.physical)
>         t.replace(node)
>     return used
>
>
> def _expand_views(ast, layer, options, trace, chain, outer_ctes=frozenset()):
>     for t in list(ast.find_all(exp.Table)):
>         name = t.name
>         cte = t.find_ancestor(exp.CTE)
>         in_own_definition = cte is not None and cte.alias_or_name == t.name
>         in_scope = visible_ctes(t) | set(outer_ctes)
>         if name in in_scope and not in_own_definition:
>             continue
>         if name not in layer.views:
>             continue
>         if name in chain:
>             return CompileError('expansion', 'view_cycle', '视图递归引用自身', {'chain': chain + [name]})
>         if len(chain) > options.max_expansion_depth:
>             return CompileError('expansion', 'expansion_depth_exceeded', '视图展开超过深度上限',
>                                 {'chain': chain + [name]})
>         inner = layer.views[name].ast.copy()
>         err = _expand_views(inner, layer, options, trace, chain + [name], in_scope)
>         if err:
>             return err
>         alias = t.args.get('alias')
>         alias_node = alias.copy() if alias is not None else exp.TableAlias(this=exp.to_identifier(name))
>         sub = exp.Subquery(this=inner, alias=alias_node)
>         _trace(trace, 'view', f'TABLE {name}', sub.sql(dialect=options.dialect)[:160])
>         t.replace(sub)
>     return None
>
>
> def _calc_expr(model, name, options, chain, qualifier=None):
>     if name in chain:
>         return None, CompileError('expansion', 'calc_column_cycle', '计算列递归引用自身', {'chain': chain + [name]})
>     if len(chain) > options.max_expansion_depth:
>         return None, CompileError('expansion', 'expansion_depth_exceeded', '计算列展开超过深度上限', {'chain': chain})
>     expr = model.calculated[name].ast.copy()
>     for inner in list(expr.find_all(exp.Column)):
>         if inner.name in model.calculated:
>             sub, err = _calc_expr(model, inner.name, options, chain + [name], qualifier)
>             if err:
>                 return None, err
>             inner.replace(sub)
>             continue
>         if inner.table == model.name:
>             inner.set('table', None)
>             inner.set('db', None)
>             inner.set('catalog', None)
>         if qualifier:
>             inner.set('table', exp.to_identifier(qualifier))
>             inner.set('db', None)
>             inner.set('catalog', None)
>     return exp.Paren(this=expr), None
>
>
> def _expand_calculated(ast, layer, options, bindings, trace):
>     for col in list(ast.find_all(exp.Column)):
>         b = bindings.get(id(col))
>         if not b or not b.model:
>             continue
>         model = layer.models.get(b.model)
>         if model is None or col.name not in model.calculated:
>             continue
>         qualifier = col.table if col.table and col.table != b.key else None
>         new_expr, err = _calc_expr(model, col.name, options, [], qualifier)
>         if err:
>             return err
>         _trace(trace, 'calculated_column', f'{b.model}.{col.name}', new_expr.sql(dialect=options.dialect))
>         col.replace(new_expr)
>     return None
> ```
> 要点:`_expand_views()` 的深度检查从函数入口移到递归之前、且环检查先于深度检查(修复缺陷 5);`_calc_expr()` 的 `qualifier` 保留调用侧别名、并剥掉表达式里以 model 名限定的列(修复缺陷 2 / 3);`visible_ctes()` 让 CTE 遮蔽与 view 内部 CTE 都按节点作用域生效(修复缺陷 1 / 6)。
>
> **Step 4 期望改为** `19 passed`(`test_expand_calc_view.py` 13 条 + `test_expand_tables.py` 6 条),全量 `65 passed`。
>
> **下游连带调整(已就地更新计划正文)**:Task 11 Step 3 的 import 行改为 `from .validate import analyze, implicit_join, visible_ctes`,其最终 `expand()` 以修订后的 Task 10 管线为基线(保留同一行 `a = analyze(...)`、`# 故意不检查 a.errors...` 注释与 `_expand_views(ast, layer, options, result.trace, [])` 调用),不要回退到未修订版本;Task 11 Step 4 期望改为 `25 passed`,全量 `71 passed`。Task 12 / 13 / 14 全量计数顺延 +8(78 / 82 / 85),其 Step 4 的单文件期望不变。其余步骤与文件边界不变。
>
> (上段下游计数已被下方「执行期修订 2」取代。)

> **执行期修订 2(2026-11-26,Task 10 质量复审发现 I-REG1 后经确认)**:第一次修订把 `analyze()` 的投影别名护栏无条件改成 `aliases -= layer.calculated_names()`,虽然修好了 GROUP BY 里的计算列残留,却把 `ORDER BY` / `HAVING` 的别名护栏也一起删了。复审实测 4 个语义错误但 `post_validation` 放行的输出:
> ```text
> SELECT -net_revenue AS net_revenue FROM orders ORDER BY net_revenue
>   -> SELECT -(gross_revenue - tax) AS net_revenue FROM t_order_info_2024 ORDER BY (gross_revenue - tax)
> SELECT customer_id AS net_revenue FROM orders ORDER BY net_revenue
>   -> SELECT customer_id AS net_revenue FROM t_order_info_2024 ORDER BY (gross_revenue - tax)
> SELECT SUM(net_revenue) AS net_revenue FROM orders HAVING net_revenue > 0
>   -> SELECT SUM((gross_revenue - tax)) AS net_revenue FROM t_order_info_2024 HAVING (gross_revenue - tax) > 0
> SELECT ABS(net_revenue) AS net_revenue FROM orders ORDER BY net_revenue
>   -> SELECT ABS((gross_revenue - tax)) AS net_revenue FROM t_order_info_2024 ORDER BY (gross_revenue - tax)
> ```
> `ORDER BY <投影别名>` / `HAVING <投影别名>` 是合法别名引用,必须原样保留;把计算列表达式塞进去会改变排序 / 过滤语义。`GROUP BY` 里与计算列同名的别名仍需展开(第一次修订的 I3),因此护栏的「绕过」必须只作用于 `exp.Group`。
>
> **文件边界(已批准)**:本修订只改 `sql_compiler/validate.py` 与 `tests/test_expand_calc_view.py` 两个文件;`sql_compiler/expand.py` **不变**;`semantic_schema/` 仍严格只读、347 文件逐字节一致。**两个审查者须把 `validate.py` 的这两处改动视为本修订明确要求,不是 Extra。**
>
> **Step 1 追加 4 条回归测试**(追加到 `tests/test_expand_calc_view.py` 文件末尾;已实测修订前 `4 failed`,修订后全绿):
> ```python
> def test_order_by_calc_named_alias_is_not_expanded(min_layer, opts):
>     sql, _ = expand_to_sql(
>         'SELECT -net_revenue AS net_revenue FROM orders ORDER BY net_revenue',
>         min_layer, opts)
>     assert 'SELECT -(gross_revenue - tax) AS net_revenue' in sql
>     assert 'ORDER BY net_revenue' in sql
>     assert 'ORDER BY (gross_revenue - tax)' not in sql
>     ast2, err2 = parse_sql(sql, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, min_layer, opts) is None
>
>
> def test_order_by_alias_over_unrelated_column_is_not_expanded(min_layer, opts):
>     sql, _ = expand_to_sql(
>         'SELECT customer_id AS net_revenue FROM orders ORDER BY net_revenue',
>         min_layer, opts)
>     assert 'SELECT customer_id AS net_revenue' in sql
>     assert 'ORDER BY net_revenue' in sql
>     assert '(gross_revenue - tax)' not in sql
>     ast2, err2 = parse_sql(sql, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, min_layer, opts) is None
>
>
> def test_having_calc_named_alias_is_not_expanded(min_layer, opts):
>     sql, _ = expand_to_sql(
>         'SELECT SUM(net_revenue) AS net_revenue FROM orders HAVING net_revenue > 0',
>         min_layer, opts)
>     assert 'SUM((gross_revenue - tax)) AS net_revenue' in sql
>     assert 'HAVING net_revenue > 0' in sql
>     assert 'HAVING (gross_revenue - tax)' not in sql
>     ast2, err2 = parse_sql(sql, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, min_layer, opts) is None
>
>
> def test_order_by_alias_over_function_is_not_expanded(min_layer, opts):
>     sql, _ = expand_to_sql(
>         'SELECT ABS(net_revenue) AS net_revenue FROM orders ORDER BY net_revenue',
>         min_layer, opts)
>     assert 'ABS((gross_revenue - tax)) AS net_revenue' in sql
>     assert 'ORDER BY net_revenue' in sql
>     assert 'ORDER BY (gross_revenue - tax)' not in sql
>     ast2, err2 = parse_sql(sql, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, min_layer, opts) is None
> ```
>
> **Step 2 期望追加**:这 4 条在修订前全部 FAIL(断言 `'ORDER BY net_revenue' in sql` / `'HAVING net_revenue > 0' in sql` 失败),原有 13 条仍全部 PASS。
>
> **Step 3 只替换 `sql_compiler/validate.py` 两处**:
>
> (a) `_strict_calc_residual()` 在 `if col.name not in layer.calculated_names(): return None` 之后插入:
> ```python
>     if not col.table:
>         sel = col.find_ancestor(exp.Select)
>         clause = col.find_ancestor(exp.Order, exp.Having)
>         aliases = {p.alias for p in sel.expressions if isinstance(p, exp.Alias)} if sel else set()
>         if (sel is not None and clause is not None
>                 and clause.find_ancestor(exp.Select) is sel and col.name in aliases):
>             # ORDER BY / HAVING 中不带限定的同名投影别名是合法引用,不是计算列残留
>             return None
> ```
> 带表限定的别名同形引用不受影响(`col.table` 为真),所以 `test_qualified_alias_name_in_order_by_is_still_calc_residual` 仍报 `residual_semantic_reference`;投影里没有同名 Alias 的裸计算列也不受影响,所以 `test_unqualified_calc_residual_with_two_physical_sources` 仍报残留。
>
> (b) `analyze()` 的列循环里,把这一整段:
> ```python
>         aliases = {p.alias for p in sel.expressions if isinstance(p, exp.Alias)} if sel else set()
>         aliases -= layer.calculated_names()
>         clause = col.find_ancestor(exp.Order, exp.Group, exp.Having)
>         if (not col.table and col.name in aliases and clause is not None
>                 and clause.find_ancestor(exp.Select) is sel):
>             continue
> ```
> 替换成:
> ```python
>         aliases = {p.alias for p in sel.expressions if isinstance(p, exp.Alias)} if sel else set()
>         clause = col.find_ancestor(exp.Order, exp.Group, exp.Having)
>         if isinstance(clause, exp.Group):
>             aliases -= layer.calculated_names()
>         if (not col.table and col.name in aliases and clause is not None
>                 and clause.find_ancestor(exp.Select) is sel):
>             continue
> ```
> 只有 `GROUP BY` 绕过计算列同名别名(保留 I3 的两次展开);`ORDER BY` / `HAVING` 恢复护栏,普通投影别名测试 `test_projection_alias_in_order_by_and_group_by` 继续通过。
>
> 已用内存原型验证:4 个报错场景全部输出合法别名引用且 `post_validation` 为 `None`;`SELECT amt AS net_revenue FROM t_order_info_2024 ORDER BY t_order_info_2024.net_revenue` 仍报 `residual_semantic_reference`;I3、CTE 同名 view、计算列基础展开、view 展开均不受影响;全量 `69 passed`。
>
> **Step 4 期望改为** `23 passed`(`test_expand_calc_view.py` 17 条 + `test_expand_tables.py` 6 条),全量 `69 passed`。
>
> **下游连带调整(已就地更新计划正文)**:Task 11 Step 4 期望改为 `29 passed`,全量 `75 passed`;Task 12 / 13 / 14 全量计数顺延 +4(82 / 86 / 89),其 Step 4 的单文件期望不变;Task 11 集成原型预期 `75 passed`。Task 11 Step 3 的 import 行与最终 `expand()` 基线仍以第一次修订为准,不要回退。其余步骤与文件边界不变。

> **修订 2 的复审结论(2026-11-26)**:规格复审 `✅ Spec compliant`(Missing / Extra / Wrong 全为 None),质量复审 `Ready to proceed`(无 Critical、无 Important)。I-REG1 关闭,第一次修订的 6 个原缺陷仍关闭,4 条回归测试与两个严格残留守卫均保持;全量 `69 passed`,`expand.py` SHA-256 仍 `dc86c62e…`,`semantic_schema/` 347/347 逐字节一致。质量复审新增 4 条**非阻塞 Minor**,不阻断 Task 11,统一留到最终交付说明:M-1 窗口函数 `ROW_NUMBER() OVER (ORDER BY net_revenue)` 内的计算列名因别名豁免边界偏宽而保留原名(窗口函数不在本迭代文档支持的 SQL 子集内,建议后续迭代把豁免收紧为「clause 必须是该 Select 自身的 `order` / `having`,且 col 与 clause 之间没有 `Window` / 聚合 / 子查询」);M-2 `ORDER BY SUM(net_revenue)` / `HAVING SUM(net_revenue)` 中聚合参数的计算列名保留原名(与既有 `test_projection_alias_in_having` 的别名可见性约定一致,方言相关);M-3 `GROUP BY` 里与计算列同名但指向无关列的投影别名仍被展开(Hive 不支持 GROUP BY 别名,既有测试明确要求当前行为);M-4 物理 SQL 的 `GROUP BY` 投影别名仍报 `residual_semantic_reference`(修订前后一致的既有行为)。此前已登记的 Minors(trace 内层优先、`catalog_unresolved` 措辞、`USING` / 显式 `ON TRUE`、`expand()` 单次展开契约、嵌套同名 CTE 最近祖先近似、CTE 自引用与 view 同名)复审确认仍然存在,同样非阻塞。

**Files:**
- Modify: `sql_compiler/expand.py`(追加三个函数 + 替换 `expand()`)
- Modify(执行期修订): `sql_compiler/validate.py`(新增 `visible_ctes()` + `analyze()` 四处替换 + 修订 2 的两处替换)
- Test: `tests/test_expand_calc_view.py`(原 5 条 + 修订 1 的 8 条 + 修订 2 的 4 条)

- [ ] **Step 1: 写失败测试**

```python
# tests/test_expand_calc_view.py
from conftest import edit, expand_to_sql
from sql_compiler.models import Options
from sql_compiler.parse import parse_sql
from sql_compiler.expand import expand


def test_calculated_column_in_select_where_group_by(min_layer, opts):
    sql, result = expand_to_sql(
        'SELECT net_revenue FROM orders WHERE net_revenue > 0 GROUP BY net_revenue', min_layer, opts)
    assert sql.count('(gross_revenue - tax)') == 3
    assert 'net_revenue' not in sql
    assert sum(t['kind'] == 'calculated_column' for t in result.trace) == 3


def test_view_becomes_subquery_with_calc_expanded(min_layer, opts):
    sql, result = expand_to_sql('SELECT customer_id, net_revenue FROM v_order_summary', min_layer, opts)
    assert 'AS v_order_summary' in sql
    assert '(gross_revenue - tax) AS net_revenue' in sql
    assert 't_order_info_2024' in sql
    assert any(t['kind'] == 'view' for t in result.trace)


def test_calc_column_cycle(opts, layer_builder):
    def mutate(dst):
        edit(dst / 'models' / 'orders' / 'metadata.yml',
             lambda d: d['columns'][-1].update(expression='net_revenue + tax'))
    loaded = layer_builder(mutate)
    assert not loaded.errors
    ast, err = parse_sql('SELECT net_revenue FROM orders', opts)
    assert err is None
    out = expand(ast, loaded.layer, opts)
    assert out.error['phase'] == 'expansion'
    assert out.error['error'] == 'calc_column_cycle'


def test_view_cycle(opts, layer_builder):
    def mutate(dst):
        edit(dst / 'views' / 'v_order_summary' / 'metadata.yml',
             lambda d: d.update(statement='SELECT customer_id FROM v_order_summary'))
    loaded = layer_builder(mutate)
    assert not loaded.errors
    ast, err = parse_sql('SELECT customer_id FROM v_order_summary', opts)
    assert err is None
    out = expand(ast, loaded.layer, opts)
    assert out.error['error'] == 'view_cycle'


def test_expansion_depth_exceeded(layer_builder):
    def mutate(dst):
        def fn(d):
            d['columns'].append({'name': 'net_revenue2', 'type': 'BIGINT',
                                 'is_calculated': True, 'expression': 'net_revenue + tax'})
            d['columns'].append({'name': 'net_revenue3', 'type': 'BIGINT',
                                 'is_calculated': True, 'expression': 'net_revenue2 + tax'})
        edit(dst / 'models' / 'orders' / 'metadata.yml', fn)
    loaded = layer_builder(mutate)
    assert not loaded.errors
    opts = Options(max_expansion_depth=1)
    ast, err = parse_sql('SELECT net_revenue3 FROM orders', opts)
    assert err is None
    out = expand(ast, loaded.layer, opts)
    assert out.error['error'] == 'expansion_depth_exceeded'
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_expand_calc_view.py -v`
Expected: FAIL,`SELECT net_revenue ...` 未被展开,字符串断言失败
> 执行期修订后:追加的 8 条中期望 FAIL 7 条,`test_nested_views_respect_depth_limit` 1 条修订前即通过(护栏)。执行期修订 2 追加的 4 条在修订 2 前期望全部 FAIL,原有 13 条仍全部 PASS。

- [ ] **Step 3: 在 `expand.py` 末尾追加三个函数,并整体替换 `expand()`**

追加(放在 `_map_tables` 之后、`expand` 之前):

```python
def _expand_views(ast, layer, options, trace, chain):
    if len(chain) > options.max_expansion_depth:
        return CompileError('expansion', 'expansion_depth_exceeded', '视图展开超过深度上限', {'chain': chain})
    for t in list(ast.find_all(exp.Table)):
        name = t.name
        if name not in layer.views:
            continue
        if name in chain:
            return CompileError('expansion', 'view_cycle', '视图递归引用自身', {'chain': chain + [name]})
        inner = layer.views[name].ast.copy()
        err = _expand_views(inner, layer, options, trace, chain + [name])
        if err:
            return err
        alias = t.args.get('alias')
        alias_node = alias.copy() if alias is not None else exp.TableAlias(this=exp.to_identifier(name))
        sub = exp.Subquery(this=inner, alias=alias_node)
        _trace(trace, 'view', f'TABLE {name}', sub.sql(dialect=options.dialect)[:160])
        t.replace(sub)
    return None


def _calc_expr(model, name, options, chain):
    if name in chain:
        return None, CompileError('expansion', 'calc_column_cycle', '计算列递归引用自身', {'chain': chain + [name]})
    if len(chain) > options.max_expansion_depth:
        return None, CompileError('expansion', 'expansion_depth_exceeded', '计算列展开超过深度上限', {'chain': chain})
    expr = model.calculated[name].ast.copy()
    for inner in list(expr.find_all(exp.Column)):
        if inner.name in model.calculated:
            sub, err = _calc_expr(model, inner.name, options, chain + [name])
            if err:
                return None, err
            inner.replace(sub)
    return exp.Paren(this=expr), None


def _expand_calculated(ast, layer, options, bindings, trace):
    for col in list(ast.find_all(exp.Column)):
        b = bindings.get(id(col))
        if not b or not b.model:
            continue
        model = layer.models.get(b.model)
        if model is None or col.name not in model.calculated:
            continue
        new_expr, err = _calc_expr(model, col.name, options, [])
        if err:
            return err
        _trace(trace, 'calculated_column', f'{b.model}.{col.name}', new_expr.sql(dialect=options.dialect))
        col.replace(new_expr)
    return None
```

把 `expand()` **整体替换**为 v2:

```python
def expand(ast, layer, options):
    result = ExpansionResult()
    err = _expand_views(ast, layer, options, result.trace, [])
    if err:
        result.error = err.to_dict()
        return result
    a = analyze(ast, layer.semantic_columns(), layer=layer, options=options,
                phase='expansion', policy='lenient')
    # 故意不检查 a.errors:坏 view statement 里的列必须流到 post_validation 报 physical_column_not_found
    err = _expand_calculated(ast, layer, options, a.bindings, result.trace)
    if err:
        result.error = err.to_dict()
        return result
    used = _map_tables(ast, layer, options, result.trace)
    if options.emit == 'catalog' and any(p.catalog is None for p in used):
        result.warnings.append(warning('catalog_unresolved',
            '部分表没有 catalog,已降级为 schema.table;请确认 project.yml 的 catalog'))
    result.ast = ast
    return result
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_expand_calc_view.py tests/test_expand_tables.py -v`
Expected: 23 passed(`test_expand_calc_view.py` 17 条 + `test_expand_tables.py` 6 条;Task 9 执行期修订较原计划多 1 条,Task 10 执行期修订 1 追加 8 条、修订 2 追加 4 条);全量 `69 passed`

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add sql_compiler/expand.py tests/test_expand_calc_view.py && git commit -m 'feat: expand calculated columns and views'
```

---

### Task 11: relationship JOIN 展开

> **执行期修订 1(2026-11-27,Task 11 代码质量复审发现 C-1 / C-2 / I-2 后经确认)**:Step 3 原版 `_plan_relationships()` 有两个 Critical 与一个 Important。真实代码实测复现:
> ```text
> SELECT o.amt FROM orders o JOIN customers c JOIN other x
>   -> relationship_ambiguous,hints.left=['orders','other'],candidates=[orders_customers, other_customers]
>      (第一个 JOIN 处 other 尚未进入作用域,不应构成歧义)
> SELECT o.amt FROM orders o JOIN customers c JOIN other x (删掉 orders_customers 的夹具副本)
>   -> JOIN dim_customer AS c ON x.customer_id = c.id JOIN t_other AS x ON c.id = x.customer_id
>      (第一个 ON 前向引用第二个 JOIN 才引入的别名 x,SQL 无效且 validate_physical 放行)
> SELECT o.amt FROM orders o JOIN customers c USING (name)
>   -> JOIN dim_customer AS c USING (o.customer_id = c.id)
>      (原 USING (name) 丢失;sqlglot 回解析 ParseError "Expecting )",无任何守卫拦截)
> SELECT o.amt FROM orders o JOIN (SELECT id, customer_id FROM customers) c
>   -> relationship_not_found,hints={'right':'','available_relationships':[]}
>      (派生表 j.this.name 为空串,且两个 relationship_not_found 分支的 hints 键不一致)
> ```
> 根因:`lefts` 用了整个 `Select` 作用域的全部源,未限制为「当前 JOIN 之前」引入的容器;`implicit_join()` 只看 `on`,没排除 `j.args['using']`。
>
> **文件边界(已批准)**:本修订只改 `sql_compiler/expand.py` 的 `_plan_relationships()` 一个函数与 `tests/test_expand_relationships.py`(追加 4 条)。`_ref()` / `_attach_conditions()` / `expand()` / import 行 / `sql_compiler/validate.py` **全部不变**;`semantic_schema/` 仍严格只读、347 文件逐字节一致。**两个审查者须把这两处改动视为本修订明确要求,不是 Extra。**
>
> **Step 3 把 `_plan_relationships()` 整体替换为**(其余函数与 `expand()` 保持 Step 3 / Step 3 最终版原文):
> ```python
> def _plan_relationships(ast, layer, sources_by_select, options):
>     plans = []
>     for j in ast.find_all(exp.Join):
>         if j.args.get('using') or not implicit_join(j):
>             continue
>         sel = j.find_ancestor(exp.Select)
>         sources = sources_by_select.get(id(sel), []) if sel else []
>         joins = (sel.args.get('joins') or []) if sel else []
>         idx = next((i for i, x in enumerate(joins) if x is j), len(joins))
>         prior = {id(c) for c in
>                  ([sel.args.get('from_')] if sel else []) + joins[:idx]
>                  if c is not None}
>         right = next((s for s in sources if s.container is j), None)
>         lefts = [s for s in sources if s is not right and s.model
>                  and id(s.container) in prior]
>         touching = [f'{e.name}: {e.condition}' for e in layer.relationships
>                     if right is not None and right.model in (e.model_a, e.model_b)]
>         if right is None or right.model is None:
>             return [], CompileError('expansion', 'relationship_not_found',
>                 '无法定位 JOIN 右侧模型',
>                 {'left': [s.model for s in lefts],
>                  'right': j.this.name or type(j.this).__name__,
>                  'available_relationships': touching,
>                  'suggestion': '请检查 relationships.yml,或改写为显式 ON'})
>         matches = [(e, s) for s in lefts for e in layer.relationships
>                    if {e.model_a, e.model_b} == {right.model, s.model}]
>         if not matches:
>             return [], CompileError('expansion', 'relationship_not_found',
>                 f'{right.model} 与作用域内其它模型没有直连关系',
>                 {'left': [s.model for s in lefts], 'right': right.model,
>                  'available_relationships': touching,
>                  'suggestion': '请检查 relationships.yml,或改写为显式 ON'})
>         if len(matches) > 1:
>             return [], CompileError('expansion', 'relationship_ambiguous',
>                 f'{right.model} 存在多条直连关系',
>                 {'left': [s.model for s in lefts], 'right': right.model,
>                  'candidates': [{'name': e.name, 'condition': e.condition} for e, _ in matches]})
>         plans.append((j, matches[0][0], matches[0][1], right))
>     return plans, None
> ```
>
> **Step 1 追加 4 条回归测试**(追加到 `tests/test_expand_relationships.py` 文件末尾;顶部加一行 `import json`):
> ```python
> def test_chained_joins_only_match_sources_introduced_before_each_join(min_layer, opts):
>     sql, result = expand_to_sql(
>         'SELECT o.amt FROM orders o JOIN customers c JOIN other x', min_layer, opts)
>     assert 'ON o.customer_id = c.id' in sql
>     assert 'ON c.id = x.customer_id' in sql
>     assert sum(t['kind'] == 'relationship' for t in result.trace) == 2
>     ast2, err2 = parse_sql(sql, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, min_layer, opts) is None
>
>
> def test_using_join_is_not_rewritten(min_layer, opts):
>     sql, result = expand_to_sql(
>         'SELECT o.amt FROM orders o JOIN customers c USING (name)', min_layer, opts)
>     assert 'USING (name)' in sql
>     assert not any(t['kind'] == 'relationship' for t in result.trace)
>     ast2, err2 = parse_sql(sql, opts, phase='post_validation')
>     assert err2 is None
>     assert validate_physical(ast2, min_layer, opts)['error'] == 'residual_semantic_reference'
>
>
> def test_derived_table_right_source_has_consistent_hints(min_layer, opts):
>     ast, err = parse_sql(
>         'SELECT o.amt FROM orders o JOIN (SELECT id, customer_id FROM customers) c', opts)
>     assert err is None
>     out = expand(ast, min_layer, opts)
>     assert out.error['error'] == 'relationship_not_found'
>     hints = out.error['hints']
>     assert hints['right']
>     assert 'left' in hints and 'suggestion' in hints and 'available_relationships' in hints
>     assert json.loads(json.dumps(out.error, ensure_ascii=False)) == out.error
>
>
> def test_reversed_relationship_condition_keeps_on_direction(opts, layer_builder):
>     def mutate(dst):
>         edit(dst / 'relationships.yml',
>              lambda d: d['relationships'][0].update(
>                  condition='customers.id = orders.customer_id'))
>     loaded = layer_builder(mutate)
>     assert not loaded.errors
>     sql, _ = expand_to_sql('SELECT o.amt FROM orders o JOIN customers c', loaded.layer, opts)
>     assert 'ON o.customer_id = c.id' in sql
> ```
> 还需在文件顶部 import 区加 `from sql_compiler.validate import validate_physical` 与 `import json`。
>
> **Step 2 期望**:修订前这 4 条里 `3 failed, 1 passed`(`test_reversed_relationship_condition_keeps_on_direction` 是修订前即通过的方向护栏);原 6 条仍全部 FAIL/PASS 如原计划。
>
> **Step 4 期望改为** `33 passed`(`test_expand_relationships.py` 10 条 + `test_expand_calc_view.py` 17 条 + `test_expand_tables.py` 6 条),全量 `79 passed`。
>
> **下游连带调整**:Task 12 / 13 / 14 的全量计数顺延 +4(86 / 90 / 93),其 Step 4 的单文件期望不变(7 / 4 / 3)。Task 12 / 13 / 14 的实现者提示词中的旧计数以本段为准。
>
> **已知非阻塞行为变更(明确接受,不在本修订处理)**:sqlglot 29 把「无 ON 的 `JOIN customers`」解析成 `on=Boolean(True)`,与「显式 `JOIN customers ON TRUE`」在 AST 上完全同形,因此无法只跳过显式 `ON TRUE` 而保留隐式 JOIN。修订后显式 `ON TRUE` 仍会被补成 `ON o.customer_id = c.id`(合法 SQL、`validate_physical = None`);而 `USING` 通过 `j.args.get('using')` 精确排除,回到 post_validation 报 `residual_semantic_reference` 的既有行为。这点须写入最终交付说明。
>
> **修订 1 的复审结论(2026-11-27)**:规格复审 `✅ Spec compliant`(Missing / Extra / Wrong 全空,`33 passed` / `79 passed`,逐字比对通过),质量复审 `Ready to proceed`(无 Critical、无代码级阻塞;C-1 / C-2 / I-1 / I-2 全部关闭,无新回归,I-REG1 仍关闭,Task 9/10 既有行为保持不变,已知 Minors 仍在且非阻塞)。质量复审如实标注一次审计留痕缺口:两条动态探针因 shell 引号解析失败、347 文件逐项哈希未由该审查者独立重算。控制器随后补齐:`semantic_schema/` 347/347、mismatch 0;4 源链 → `relationship_ambiguous`(left=['orders','customers','other']);`USING (name, id)` 原样保留且可回解析;混合 `USING` + 隐式 JOIN → 前者保留、后者补 ON;派生表 / CTE 作左源 → `relationship_not_found` 且 hints 含全部四个键、left=[];`ON TRUE` + 链式 JOIN → 双 ON、`validate_physical = None`。全程无崩溃、无无法回解析的 SQL。

**Files:**
- Modify: `sql_compiler/expand.py`(追加三个函数 + 替换 `expand()` 为最终版;执行期修订 1 再整体替换 `_plan_relationships()`)
- Test: `tests/test_expand_relationships.py`(原 6 条 + 执行期修订 1 的 4 条)

- [ ] **Step 1: 写失败测试**

```python
# tests/test_expand_relationships.py
import json

from conftest import edit, expand_to_sql
from sql_compiler.expand import expand
from sql_compiler.models import Options
from sql_compiler.parse import parse_sql
from sql_compiler.validate import validate_physical


def test_on_less_join_gets_relationship_on(min_layer, opts):
    sql, result = expand_to_sql('SELECT o.amt FROM orders o JOIN customers c', min_layer, opts)
    assert 'ON o.customer_id = c.id' in sql
    assert any(t['kind'] == 'relationship' for t in result.trace)


def test_no_alias_uses_physical_table_qualifiers(min_layer, opts):
    sql, _ = expand_to_sql('SELECT amt FROM orders JOIN customers', min_layer, opts)
    assert 'ON t_order_info_2024.customer_id = dim_customer.id' in sql


def test_three_emit_modes_keep_explicit_aliases(min_layer):
    for emit in ('bare', 'schema', 'catalog'):
        sql, _ = expand_to_sql('SELECT o.amt FROM orders o JOIN customers c',
                               min_layer, Options(emit=emit))
        assert 'ON o.customer_id = c.id' in sql, (emit, sql)


def test_explicit_on_is_untouched(min_layer, opts):
    sql, result = expand_to_sql(
        'SELECT o.amt FROM orders o JOIN customers c ON o.name = c.name', min_layer, opts)
    assert 'ON o.name = c.name' in sql
    assert not any(t['kind'] == 'relationship' for t in result.trace)


def test_relationship_not_found(opts, layer_builder):
    def mutate(dst):
        edit(dst / 'relationships.yml', lambda d: d['relationships'].pop(0))
    loaded = layer_builder(mutate)
    assert not loaded.errors
    ast, err = parse_sql('SELECT o.amt FROM orders o JOIN customers c', opts)
    assert err is None
    out = expand(ast, loaded.layer, opts)
    assert out.error['phase'] == 'expansion'
    assert out.error['error'] == 'relationship_not_found'
    assert 'other_customers' in str(out.error['hints']['available_relationships'])


def test_relationship_ambiguous(opts, layer_builder):
    def mutate(dst):
        def fn(d):
            d['relationships'].append({
                'name': 'orders_customers_secondary',
                'models': ['orders', 'customers'],
                'join_type': 'MANY_TO_ONE',
                'condition': 'orders.name = customers.name',
            })
        edit(dst / 'relationships.yml', fn)
    loaded = layer_builder(mutate)
    assert not loaded.errors
    ast, err = parse_sql('SELECT o.amt FROM orders o JOIN customers c', opts)
    assert err is None
    out = expand(ast, loaded.layer, opts)
    assert out.error['error'] == 'relationship_ambiguous'
    assert len(out.error['hints']['candidates']) == 2
```

再按上方「执行期修订 1」的 Step 1 代码,在文件末尾追加 4 条回归测试(链式 JOIN / `USING` / 派生表 hints / 反向 condition)。

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_expand_relationships.py -v`
Expected: FAIL,`ON TRUE` 残留 / 找不到 relationship 轨迹;执行期修订 1 追加的 4 条中 `3 failed, 1 passed`(方向护栏修订前即通过)

- [ ] **Step 3: 追加函数并把 `expand()` 替换为最终版**

在 `sql_compiler/expand.py` 顶部 import 行改为:

```python
from .validate import analyze, implicit_join, visible_ctes
```

追加(放在 `_expand_calculated` 之后、`expand` 之前)。`_plan_relationships()` 以下方「执行期修订 1」的版本为准(原版有多 JOIN 左源与 `USING` 两个 Critical):

```python
def _plan_relationships(ast, layer, sources_by_select, options):
    plans = []
    for j in ast.find_all(exp.Join):
        if j.args.get('using') or not implicit_join(j):
            continue
        sel = j.find_ancestor(exp.Select)
        sources = sources_by_select.get(id(sel), []) if sel else []
        joins = (sel.args.get('joins') or []) if sel else []
        idx = next((i for i, x in enumerate(joins) if x is j), len(joins))
        prior = {id(c) for c in
                 ([sel.args.get('from_')] if sel else []) + joins[:idx]
                 if c is not None}
        right = next((s for s in sources if s.container is j), None)
        lefts = [s for s in sources if s is not right and s.model
                 and id(s.container) in prior]
        touching = [f'{e.name}: {e.condition}' for e in layer.relationships
                    if right is not None and right.model in (e.model_a, e.model_b)]
        if right is None or right.model is None:
            return [], CompileError('expansion', 'relationship_not_found',
                '无法定位 JOIN 右侧模型',
                {'left': [s.model for s in lefts],
                 'right': j.this.name or type(j.this).__name__,
                 'available_relationships': touching,
                 'suggestion': '请检查 relationships.yml,或改写为显式 ON'})
        matches = [(e, s) for s in lefts for e in layer.relationships
                   if {e.model_a, e.model_b} == {right.model, s.model}]
        if not matches:
            return [], CompileError('expansion', 'relationship_not_found',
                f'{right.model} 与作用域内其它模型没有直连关系',
                {'left': [s.model for s in lefts], 'right': right.model,
                 'available_relationships': touching,
                 'suggestion': '请检查 relationships.yml,或改写为显式 ON'})
        if len(matches) > 1:
            return [], CompileError('expansion', 'relationship_ambiguous',
                f'{right.model} 存在多条直连关系',
                {'left': [s.model for s in lefts], 'right': right.model,
                 'candidates': [{'name': e.name, 'condition': e.condition} for e, _ in matches]})
        plans.append((j, matches[0][0], matches[0][1], right))
    return plans, None


def _ref(col, node, explicit_alias):
    if explicit_alias:
        return exp.column(col, table=explicit_alias)
    return exp.column(col, table=node.name, db=node.db or None, catalog=node.catalog or None)


def _attach_conditions(plans, options, trace):
    for j, edge, left, right in plans:
        left_node = left.container.this
        right_node = right.container.this
        if edge.model_a == left.model and edge.model_b == right.model:
            lc, rc = edge.column_a, edge.column_b
        else:
            rc, lc = edge.column_a, edge.column_b
        eq = exp.EQ(this=_ref(lc, left_node, left.explicit_alias),
                    expression=_ref(rc, right_node, right.explicit_alias))
        _trace(trace, 'relationship', f'JOIN {right.model}', eq.sql(dialect=options.dialect))
        j.set('on', eq)
```

把 `expand()` **整体替换**为最终版:

```python
def expand(ast, layer, options):
    result = ExpansionResult()
    err = _expand_views(ast, layer, options, result.trace, [])
    if err:
        result.error = err.to_dict()
        return result
    a = analyze(ast, layer.semantic_columns(), layer=layer, options=options,
                phase='expansion', policy='lenient')
    # 故意不检查 a.errors:坏 view statement 里的列必须流到 post_validation 报 physical_column_not_found
    err = _expand_calculated(ast, layer, options, a.bindings, result.trace)
    if err:
        result.error = err.to_dict()
        return result
    plans, err = _plan_relationships(ast, layer, a.sources, options)
    if err:
        result.error = err.to_dict()
        return result
    used = _map_tables(ast, layer, options, result.trace)
    _attach_conditions(plans, options, result.trace)
    if options.emit == 'catalog' and any(p.catalog is None for p in used):
        result.warnings.append(warning('catalog_unresolved',
            '部分表没有 catalog,已降级为 schema.table;请确认 project.yml 的 catalog'))
    result.ast = ast
    return result
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_expand_relationships.py tests/test_expand_calc_view.py tests/test_expand_tables.py -v`
Expected: 33 passed(`test_expand_relationships.py` 10 + `test_expand_calc_view.py` 17 + `test_expand_tables.py` 6;Task 9 执行期修订较原计划多 1 条,Task 10 执行期修订 1 追加 8 条、修订 2 追加 4 条,Task 11 执行期修订 1 追加 4 条);全量 `79 passed`

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add sql_compiler/expand.py tests/test_expand_relationships.py && git commit -m 'feat: expand ON-less relationship joins'
```

---

### Task 12: `compiler.py` 四步编排 + 端到端契约

**Files:**
- Create: `sql_compiler/compiler.py`
- Test: `tests/test_compiler.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_compiler.py
import json

from conftest import edit
from sql_compiler.compiler import compile_sql
from sql_compiler.models import Options


def test_user_example_error(min_layer, opts):
    out = compile_sql('SELECT amount FROM orders', min_layer, opts)
    assert out == {
        'ok': False,
        'phase': 'validation',
        'error': 'column_not_found',
        'message': '列 amount 不存在',
        'hints': {
            'missing': 'amount',
            'available': ['amt'],
            'suggestion': "did you mean 'amt'?",
            'found_in': ['other.amount'],
        },
    }


def test_parse_error_short_circuits(min_layer, opts):
    out = compile_sql('SELECT FROM', min_layer, opts)
    assert out['phase'] == 'parse'
    assert out['error'] == 'parse_error'


def test_full_success_with_three_emit_modes(min_layer):
    for emit in ('bare', 'schema', 'catalog'):
        out = compile_sql('SELECT net_revenue FROM orders o JOIN customers c',
                          min_layer, Options(emit=emit))
        assert out['ok'] is True, out
        assert 't_order_info_2024' in out['physical_sql']
        assert '(gross_revenue - tax)' in out['physical_sql']
        assert 'ON o.customer_id = c.id' in out['physical_sql']
        assert out['emit'] == emit
        assert out['dialect'] == 'hive'
        assert any(w['code'] == 'unverified_physical_columns' for w in out['warnings'])
        assert any(t['kind'] == 'relationship' for t in out['expansions'])
        assert any(t['kind'] == 'calculated_column' for t in out['expansions'])


def test_view_compiles_end_to_end(min_layer, opts):
    out = compile_sql('SELECT customer_id, net_revenue FROM v_order_summary', min_layer, opts)
    assert out['ok'] is True, out
    assert 'AS v_order_summary' in out['physical_sql']
    assert '(gross_revenue - tax) AS net_revenue' in out['physical_sql']
    assert any(t['kind'] == 'view' for t in out['expansions'])


def test_bad_view_statement_fails_post_validation(opts, layer_builder):
    def mutate(dst):
        edit(dst / 'views' / 'v_order_summary' / 'metadata.yml',
             lambda d: d.update(statement='SELECT ghost FROM orders'))
    loaded = layer_builder(mutate)
    assert not loaded.errors
    out = compile_sql('SELECT ghost FROM v_order_summary', loaded.layer, opts)
    assert out['ok'] is False
    assert out['phase'] == 'post_validation'
    assert out['error'] == 'physical_column_not_found'
    assert out['hints']['missing'] == 'ghost'


def test_determinism_and_json_serializable(min_layer, opts):
    a = compile_sql('SELECT net_revenue FROM orders o JOIN customers c', min_layer, opts)
    b = compile_sql('SELECT net_revenue FROM orders o JOIN customers c', min_layer, opts)
    assert a == b
    assert json.loads(json.dumps(a, ensure_ascii=False)) == a


def test_second_parse_failure_is_residual(min_layer, opts, monkeypatch):
    import sql_compiler.compiler as c
    monkeypatch.setattr(c, 'emit_sql', lambda ast, options: 'SELECT 1; SELECT 2')
    out = c.compile_sql('SELECT amt FROM orders', min_layer, opts)
    assert out['ok'] is False
    assert out['phase'] == 'post_validation'
    assert out['error'] == 'residual_semantic_reference'
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_compiler.py -v`
Expected: FAIL,`ModuleNotFoundError: No module named 'sql_compiler.compiler'`

- [ ] **Step 3: 实现 `compiler.py`**

```python
# sql_compiler/compiler.py
from __future__ import annotations

from .emit import emit_sql
from .errors import CompileError, warning
from .expand import expand
from .models import Options, SemanticLayer
from .parse import parse_sql
from .validate import validate_physical, validate_semantic


def compile_sql(model_sql: str, layer: SemanticLayer, options: Options | None = None) -> dict:
    options = options or Options()

    ast, err = parse_sql(model_sql, options, phase='parse')
    if err:
        return err

    _, err = validate_semantic(ast, layer, options)
    if err:
        return err

    result = expand(ast, layer, options)
    if result.error:
        return result.error

    physical_sql = emit_sql(result.ast, options)

    ast2, err2 = parse_sql(physical_sql, options, phase='post_validation')
    if err2:
        return CompileError('post_validation', 'residual_semantic_reference',
            '展开生成的 SQL 无法按物理 SQL 重新解析',
            {'detail': err2['message'], 'expansions': result.trace}).to_dict()

    err = validate_physical(ast2, layer, options)
    if err:
        return err

    warnings = list(layer.warnings) + result.warnings + [
        warning('unverified_physical_columns',
                '物理列清单来自语义层元数据,未经真实数据库抽样验证')]
    return {
        'ok': True,
        'model_sql': model_sql,
        'physical_sql': physical_sql,
        'dialect': options.dialect,
        'emit': options.emit,
        'warnings': warnings,
        'expansions': result.trace,
    }
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_compiler.py -v`
Expected: 7 passed

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add sql_compiler/compiler.py tests/test_compiler.py && git commit -m 'feat: orchestrate parse, validate, expand, re-validate'
```

---

### Task 13: CLI 与公开导出

> **执行期修订(2026-11-26,Task 1 代码质量审查 Important 延后项在此收口,已确认)**:`pyproject.toml` 只有 `[project]` 段,没有 build-system / 包发现配置,`pip wheel .` 会因 flat-layout 同时发现 `sql_compiler` 与 `semantic_schema` 两个顶层包而失败(`Multiple top-level packages discovered in a flat-layout`)。`[project.scripts]` 已声明 `sql-compile` 入口点,因此包必须可安装。
>
> 因此本 Task 额外修改两个文件(审查者须视为明确要求,不是 Extra):
> - `pyproject.toml` **追加**以下两段(现有内容保持不变):
> ```toml
> [build-system]
> requires = ['setuptools>=61']
> build-backend = 'setuptools.build_meta'
>
> [tool.setuptools]
> packages = ['sql_compiler']
> ```
> - `.gitignore` **追加**三行:
> ```
> *.egg-info/
> build/
> dist/
> ```
> 验收:`.venv/Scripts/python.exe -m pip wheel . --no-deps -w C:/Users/admin/AppData/Local/Temp/t13_wheels` 成功产出 wheel(离线即可,`setuptools>=61` 已随 venv 提供;如环境缺依赖则记录为 DONE_WITH_CONCERNS,不要联网安装)。不要修改 `semantic_schema/`,不要新增任何其它包或入口点。Step 1~5 的测试与文件边界其余部分不变。

**Files:**
- Create: `sql_compiler/cli.py`
- Create: `sql_compiler/__main__.py`
- Modify: `sql_compiler/__init__.py`(Task 1 建的空文件 → 写导出)
- Modify(执行期修订): `pyproject.toml`(追加 build-system / 包发现配置)、`.gitignore`(追加构建产物忽略)
- Test: `tests/test_cli.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_cli.py
import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import edit

ROOT = Path(__file__).resolve().parents[1]
MIN = ROOT / 'tests' / 'fixtures' / 'semantic_min'


def run_cli(*args):
    env = dict(os.environ)
    env['PYTHONPATH'] = str(ROOT) + os.pathsep + env.get('PYTHONPATH', '')
    return subprocess.run([sys.executable, '-m', 'sql_compiler', *args],
                          cwd=ROOT, env=env, capture_output=True, text=True)


def test_cli_error_exit_1():
    r = run_cli('SELECT amount FROM orders', '--semantic-root', str(MIN))
    assert r.returncode == 1, r.stderr
    out = json.loads(r.stdout)
    assert out['ok'] is False
    assert out['phase'] == 'validation'
    assert out['error'] == 'column_not_found'


def test_cli_success_exit_0():
    r = run_cli('SELECT amt FROM orders', '--semantic-root', str(MIN), '--emit', 'schema')
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out['ok'] is True
    assert 'demo_schema.t_order_info_2024' in out['physical_sql']


def test_cli_layer_error_exit_1(tmp_path, layer_builder):
    def mutate(dst):
        edit(dst / 'models' / 'orders' / 'metadata.yml',
             lambda d: d['columns'][-1].update(expression='missing_col + tax'))
    loaded = layer_builder(mutate)
    assert loaded.errors
    r = run_cli('SELECT amt FROM orders', '--semantic-root', str(tmp_path / 'layer'))
    assert r.returncode == 1, r.stderr
    out = json.loads(r.stdout)
    assert out['phase'] == 'layer'
    assert out['error'] == 'semantic_layer_error'


def test_public_exports():
    from sql_compiler import CompileError, Options, compile_sql, load_layer
    assert callable(compile_sql) and callable(load_layer)
    assert Options().emit == 'bare'
    assert CompileError('parse', 'parse_error', 'x', {}).to_dict()['ok'] is False
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_cli.py -v`
Expected: FAIL,`No module named sql_compiler.__main__` / 导出缺失

- [ ] **Step 3: 实现 CLI 与导出**

`sql_compiler/cli.py`:

```python
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .compiler import compile_sql
from .layer import load_layer
from .models import Options


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog='sql_compiler')
    p.add_argument('sql')
    p.add_argument('--semantic-root', default='semantic_schema')
    p.add_argument('--emit', choices=['bare', 'schema', 'catalog'], default='bare')
    p.add_argument('--dialect', default='hive')
    a = p.parse_args(argv)
    loaded = load_layer(Path(a.semantic_root), dialect=a.dialect)
    out = loaded.errors[0] if loaded.errors else compile_sql(
        a.sql, loaded.layer, Options(dialect=a.dialect, emit=a.emit))
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
```

`sql_compiler/__main__.py`:

```python
import sys

from .cli import main

sys.exit(main())
```

`sql_compiler/__init__.py`(整体替换为空文件的内容):

```python
from .compiler import compile_sql
from .errors import CompileError
from .layer import load_layer
from .models import Options

__all__ = ['CompileError', 'Options', 'compile_sql', 'load_layer']
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_cli.py -v`
Expected: 4 passed

- [ ] **Step 5: Commit**(本环境跳过)

```bash
git add sql_compiler/cli.py sql_compiler/__main__.py sql_compiler/__init__.py tests/test_cli.py && git commit -m 'feat: add JSON CLI and public exports'
```

> **Task 13 复审结论(2026-11-30)**:规格复审 `✅ Spec compliant`(Missing / Extra / Wrong 全空),质量复审 `Ready to proceed`(无 Critical、无新实现缺陷)。红灯 `4 failed`,绿灯 `4 passed` / 全量 `90 passed`;6 个文件逐字符合规格,`validate.py` SHA-256 仍 `a84c638711b47c4f9da0acd662278804c23f99bd1291a0ceb50d4672b1bc7f73`、`expand.py` 仍 `85c0149c96a52c37572182adef7d7d714713fa5cad7130205c7809a3f22a1315`、`compiler.py` 仍 1576 字节 / 50 行;`semantic_schema/` 347/347 逐字节一致。wheel 16 个成员只含 `sql_compiler/` 11 个模块与 5 个 dist-info 文件,不含 `semantic_schema/` / `tests/`,唯一 console script `sql-compile = sql_compiler.cli:main`;三条 CLI 退出路径(成功 `rc=0`、语义错误 `rc=1`、layer 错误 `rc=1`)均由 `main()` 返回 int 控制且 stdout 可 `json.loads`;公开导出无循环导入、无导入副作用;未发现 Task 1–12 回归。
>
> 新增一条**规格级、非阻塞 Important**(不阻断验收,留到最终交付说明并建议后续规格修订):`cli.py` 的 `print(json.dumps(out, ensure_ascii=False, indent=2))` 让 stdout 受进程 locale 支配,本机 `sys.stdout.encoding=gbk`;含非 GBK 字符(如 U+1F600)的 SQL 会触发 `UnicodeEncodeError` 且 stdout 为空,常见中文错误输出也是 GBK 而非 UTF-8,UTF-8 消费者无法 `json.loads`。规格逐字如此,不是实现偏离;建议后续改为 `ensure_ascii=True` 或把 stdout 固定为 UTF-8,并补一条编码回归测试。新增 3 条**非阻塞 Minor**:`--semantic-root` 指向不存在目录时抛 `FileNotFoundError` traceback 而非结构化 JSON(规格未要求);4 条测试未断言 `--emit catalog` / `--dialect` 透传、stderr 为空、`__all__`,未来回归捕获面偏窄;`run_cli` 在 `PYTHONPATH` 未设置时留下尾部 `os.pathsep`(无害)。此前登记的 Minors 全部仍在。

---

### Task 14: 真实语义层冒烟 + 全量验收

**Files:**
- Test: `tests/test_real_layer.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_real_layer.py
import shutil
from pathlib import Path

import yaml

from sql_compiler.compiler import compile_sql
from sql_compiler.layer import load_layer
from sql_compiler.models import Options

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / 'semantic_schema'


def test_real_layer_loads_without_errors():
    result = load_layer(REAL)
    assert not result.errors, result.errors[:1]
    assert len(result.layer.models) == 170
    assert len(result.layer.relationships) == 11
    assert result.layer.views == {}
    # project.yml 的 catalog 实际值是 aw_hive,与 161 个三段 full_name 一致 → 无 catalog_conflict
    assert not any(w['code'] == 'catalog_conflict' for w in result.warnings)


def test_catalog_conflict_mechanism_via_synthetic_fixture(tmp_path):
    dst = tmp_path / 'layer'
    shutil.copytree(ROOT / 'tests' / 'fixtures' / 'semantic_min', dst)
    p = dst / 'project.yml'
    data = yaml.safe_load(p.read_text(encoding='utf-8'))
    data['catalog'] = 'other_catalog'
    p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')
    result = load_layer(dst)
    assert not result.errors
    assert result.warnings[0]['code'] == 'catalog_conflict'


def test_real_select_and_real_relationship_join():
    layer = load_layer(REAL).layer
    out = compile_sql('SELECT deviceifa FROM dwd_trace_di', layer, Options())
    assert out['ok'] is True, out
    assert 'dwd_trace_di' in out['physical_sql']
    assert 'deviceifa' in out['physical_sql']

    out2 = compile_sql('SELECT a.deviceifa FROM dwd_trace_di a JOIN dwd_aoi_info b', layer, Options())
    assert out2['ok'] is True, out2
    assert 'ON a.aoi_id = b.id' in out2['physical_sql']
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_real_layer.py -v`
Expected: 若前序 Task 全部完成则 3 passed;记 PASS 并进 Step 4。若失败,按报错修对应模块,不要在测试里放宽断言。

- [ ] **Step 3: 按失败修复**

只修实现代码,不改 `semantic_schema/`。常见落点:`layer.py` 的 `full_name` 两段/三段解析、`validate.py` 的物理 catalog key、`expand.py` 的关系方向。

- [ ] **Step 4: 全量测试**

Run: `.venv/Scripts/python.exe -m pytest -v`
Expected: 全部 passed,0 failed,0 skipped(跳过项仅指 git commit 步骤,不是 pytest)。

- [ ] **Step 5: 校验 `semantic_schema/` 逐字节未变**

Run(与 Task 1 Step 0 生成的基线对比):

```bash
cd E:/trae_projects/data-query && python - <<'PY'
import hashlib, json, pathlib
root = pathlib.Path('semantic_schema')
cur = {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
       for p in sorted(root.rglob('*')) if p.is_file()}
base = json.loads(pathlib.Path('C:/Users/admin/AppData/Local/Temp/semantic_schema_baseline.json').read_text(encoding='utf-8'))
assert cur == base, 'semantic_schema/ 被修改了'
print('semantic_schema unchanged:', len(cur), 'files')
PY
```

Expected: `semantic_schema unchanged: <N> files`,N 与 Task 1 Step 0 一致。

- [ ] **Step 6: 静态核查离线约束**

```bash
cd E:/trae_projects/data-query && python - <<'PY'
import pathlib
src = '\n'.join(p.read_text(encoding='utf-8') for p in pathlib.Path('sql_compiler').rglob('*.py'))
forbidden = ['EXPLAIN', 'psycopg', 'pymysql', 'pyhive', 'sqlite3', 'sqlalchemy',
             'import re', 're.compile', 're.sub', 're.search', 're.match', 'str.replace']
hits = [w for w in forbidden if w in src]
assert not hits, hits
print('offline OK: no DB / no EXPLAIN / no regex parsing')
PY
```

Expected: `offline OK: no DB / no EXPLAIN / no regex parsing`。源码里唯一与字符串相关的操作是 `layer.py` 对 `properties.full_name` 的 `split('.')`(元数据字段拆分,不是 SQL 解析)与 `emit_sql()` 的 `.sql()` 渲染。

- [ ] **Step 7: Commit**(本环境跳过)

```bash
git add tests/test_real_layer.py && git commit -m 'test: smoke test against the real semantic layer'
```

---

## 计划自检(写完即执行,不再重审)

**1. Spec 覆盖对照**

| 设计文档章节 | 落地 Task |
|---|---|
| §1 语义层现状 / 只读 | Task 1 Step 0 基线、Task 4 加载、Task 14 冒烟与逐字节校验 |
| §2 四步流程 / 硬约束 | Task 6 解析、Task 7 校验、Task 9–11 展开、Task 12 编排、Task 14 Step 6 离线核查 |
| §3.1 模块边界(`layer.py` 不读 cubes) | 文件结构表、Task 4 `layer.py` |
| §3.2 第二次解析**吃生成字符串** | Task 12 `compiler.py` 的 `parse_sql(physical_sql, ...)`、`test_second_parse_failure_is_residual` |
| §3.3 公开 API / `Options` | Task 2 `Options`、Task 12 `compile_sql`、Task 13 `__init__.py` |
| §4.1 物理名归一 / emit 三档 / catalog 降级 / warning | Task 2 `PhysicalTable.render`、Task 9 三档测试、Task 14 `catalog_conflict` 合成夹具 |
| §4.2 加载期自检 | Task 4 `layer.py` + Task 5 缺陷用例 |
| §4.3 四类展开 + 环/深度 | Task 9 表名、Task 10 计算列/视图/环/深度、Task 11 relationship/歧义 |
| §4.4 列归属 / Star / self-join | Task 7 `analyze` 跳过 `exp.Star` + `test_star_is_allowed`、Task 8 self-join 检查与用例 |
| §4.5 strict policy / 残留 / 语句形态重跑 | Task 8 strict 用例、Task 12 二次 parse 失败归因 |
| §5 错误契约 + 确定性规则 | Task 3 `errors.py`、Task 7 精确 JSON、Task 12 确定性 / `json.dumps` |
| §6 测试策略(合成夹具 + 真实冒烟 + golden 用重新解析) | Task 4 夹具、Task 9 `_emit_and_revalidate`、Task 14 |
| §7 工程布局 | 文件结构表 |
| §8 验收 1–5 | Task 12 / Task 14 / Task 13 CLI 退出码 |
| §9 风险 1(sqlglot spike) | Task 1 Step 2 硬门禁 |
| §9 风险 5(非 git) | 前置约定 + 每个 Task Step 5 标 skipped |

**2. Placeholder 扫描**:无 `TBD` / `TODO` / `implement later` / `Similar to Task N` / 只描述不贴代码的步骤。Task 8 / 10 / 11 的「替换 `expand()`」都给出了完整函数体;Task 5 / 14 的 Step 2 明确写了「若已绿则记 PASS」,不是靠猜。

**3. 类型与签名一致性**

- `load_layer(root, dialect='hive') -> LoadResult(layer, warnings, errors)`;Task 12 / 13 只用 `layer` 与 `errors`。
- `compile_sql(model_sql, layer, options=None) -> dict`;CLI 传 `Options(dialect=..., emit=...)`。
- `parse_sql(sql, options, phase='parse') -> (ast | None, err | None)`;两处校验与 compiler 的第二遍都按此调用。
- `analyze(..., policy='lenient'|'strict') -> Analysis(bindings, sources, errors)`;`expand()` 用 `a.bindings` / `a.sources`,`validate_semantic` / `validate_physical` 用 `a.errors`。
- `expand(ast, layer, options) -> ExpansionResult(ast, trace, warnings, error)`;`compiler.py` 读 `result.ast` / `result.trace` / `result.warnings` / `result.error`。
- `emit_sql(ast, options) -> str`;只在 `compiler.py` 与 `conftest.expand_to_sql` 调用。
- `implicit_join` 定义在 `validate.py`,在 `validate.py` strict 分支与 `expand.py::_plan_relationships` 共用(Task 8 改名)。
- `Source.container` 是 `From` / `Join` 节点;`_map_tables` 用 `replace()` 改写 `container.this` 后,`_attach_conditions` 读到的就是物理表节点(已实测 `from.this is new` 为 True)。

**4. 相对设计文档的两处勘误(以实测为准,不改动用户已确认的设计决策)**

1. `semantic_schema/project.yml` 的 **YAML 值**是 `catalog: aw_hive`,行尾注释里提到的 `hf_bigdata` 是推断来源说明;161 个三段 `full_name` 的 catalog 也都是 `aw_hive`,9 个两段无 catalog。因此真实语义层加载后**没有** `catalog_conflict` warning(设计文档 §1 表格、§6、§9 风险 2 的相关措辞按此更正)。`catalog_conflict` 机制仍实现,并由 Task 14 的合成夹具(把 `project.yml` 改成 `other_catalog`)验证。
2. `unsupported_syntax` 有两个落点:语句形态(多语句 / UNION / DML / CROSS JOIN)在 `phase: "parse"`;self-join 需要 scope 才能判定,在 `phase: "validation"`(设计文档 §4.4 已明确「在这里落地」)。错误码不变。

---

## 执行交接

计划完成后由用户选择执行方式:

1. **Subagent-Driven(推荐)** —— 每个 Task 派一个全新 subagent,Task 之间做两阶段 review。REQUIRED SUB-SKILL:`superpowers:subagent-driven-development`。
2. **Inline Execution** —— 本会话内按 `superpowers:executing-plans` 批量执行 + 检查点。REQUIRED SUB-SKILL:`superpowers:executing-plans`。

无论哪种方式,执行时都遵守:不连数据库、不执行 SQL、不用 `EXPLAIN`、不用正则解析、不修改 `semantic_schema/`、不 `git init` / commit。

---

## 执行收口记录

> **Task 14 复审结论(2026-11-30)**:规格复审 `✅ Spec compliant`(Missing / Extra / Wrong 全空,`tests/test_real_layer.py` 逐字一致且是唯一新增文件),质量复审 `Ready to proceed`(无 Critical、无新增阻塞项)。Step 2 `3 passed`、全量 `93 passed in 4.81s`、Step 5 `semantic_schema unchanged: 347 files`、Step 6 `offline OK: no DB / no EXPLAIN / no regex parsing`,Step 3 未触发、Step 7 跳过。质量复审用 spy 证实两条真实层 `compile_sql` 都走完 `parse_sql → validate_semantic → expand → emit_sql → parse_sql → validate_physical` 六阶段且第二次 parse 的 AST 确实传给 `validate_physical`;真实层 `170 models / 11 relationships / 0 views`、`project_catalog=aw_hive`、161 个三段 `full_name` + 9 个两段、conflict 0;`catalog_conflict` 合成夹具只改系统临时副本,仓库 fixture 与 `semantic_schema/` 前后哈希不变,警告由改写触发且重复稳定。`validate.py` / `expand.py` / `compiler.py` 与 Task 13 五个文件逐字未改,未发现 Task 1–13 回归。
>
> 新增一条**非阻塞 Important**(质量建议,不要求修复后放行):3 条真实层冒烟断言偏窄,未直接断言 `project_catalog` / 三段 `full_name` 数 / `expansions` / `warnings` / 错误 envelope;既有 90 条测试与审查探针已覆盖,长期回归门禁可补显式断言。Task 13 规格级 GBK locale stdout 编码 Important 仍在。其余 Minors 全部仍在,均为已接受项。
>
> **14/14 个 Task 实现完成**:环境 bootstrap → models / errors → 合成夹具 + layer → 加载期自检 → parse → validate_semantic → validate_physical → emit → 计算列与视图展开 → relationship JOIN → compiler 四步编排 → CLI + 公开导出 + 打包修订 → 真实语义层冒烟。全程无 `git init` / commit / worktree,无 DB 连接 / SQL 执行 / `EXPLAIN` / 正则或字符串替换解析,`semantic_schema/` 347 文件逐字节未变。
>
> **全项目最终复审(2026-11-30)**:按流程应派发一次全项目最终代码复审,该派发被用户中断两次,因此**未执行**,不记作通过。控制器改用只读探针收口核验:全量 `93 passed in 5.23s`;`semantic_schema/` 347/347 逐字节一致(missing 0 / extra 0 / mismatch 0;首次探针用绝对路径键得出 `False` 是已知假警报,改用相对键后为 `True`);`sql_compiler/` 禁用词零命中;用户示例 `SELECT amount FROM orders` → `{"ok": false, "phase": "validation", "error": "column_not_found", "hints": {"missing": "amount", "available": ["amt"], "suggestion": "did you mean 'amt'?", "found_in": ["other.amount"]}}`;`SELECT amt FROM orders` → `SELECT amt FROM t_order_info_2024` 且二次 parse / `validate_physical` 均为 `None`;`SELECT a.amt FROM orders a JOIN customers c` → `SELECT a.amt FROM t_order_info_2024 AS a JOIN dim_customer AS c ON a.customer_id = c.id`;`.git` 不存在。每个 Task 的规格复审 + 质量复审均已通过,全项目最终复审若需要补齐可后续派发。




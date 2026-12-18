# 迭代 3 第一步 + 第三步（富上下文全量注入 + 关键要素判分）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 `repair_lab` 能把语义层 YAML / 知识层 Markdown 的业务信息读进内存并按 `--context rich` 全量注入选中 model 的 prompt，同时用「表 / 聚合 / 分组 / 过滤」四要素离线判分与两组对照脚本验证这些信息有没有用。

**Architecture:** 新增只读 `MetadataIndex`（`metadata.py`）+ 追加式 `render_rich_context()` + `--context` 开关；`grading.py` 增 sqlglot AST 四要素提取与比对，挂 `grade['key_elements']`（`schema` 升 3，不动 `targeted_ok`）；`compare.py` 纯读盘产出对照表。`sql_compiler/`、`semantic_schema/`、`prompts/` 四份模板、已有磁带与 traces 全程不改。

**Tech Stack:** Python 3.11、PyYAML 6.0.3、sqlglot 29.0.1、pytest 9.0.3、标准库（argparse / json / re / dataclasses / pathlib / collections）。本仓库不是 git repo，所有 "Commit" 步骤改为「跑一遍 `pytest` 并把本任务状态在计划里勾选」，不做 git 提交。

> **后续状态**：第二步已在 [2026-12-08-iteration3-retrieval.md](2026-12-08-iteration3-retrieval.md) 实现；2026-12-09 换 `bge-m3` 后真索引建成，门槛实测 14/31 = 45.2% 不通过，停在调检索（见 [迭代 3 第二步检索分析报告](../../迭代3第二步检索分析报告.md)）。本文件末尾「第二步（未实现）」是当时的范围声明。
> **后续状态（2026-12-09 归一化加权改动后）**：rerank 不再覆盖融合分，改成三路归一化加权；同一份缓存重跑 [召回评测](../../迭代3第二步召回评测.md) 为 24/31 = 77.4%、200 题 78.5%，门槛仍未通过，停在调检索、未录制 LLM。
> **后续状态（2026-12-09 取消语料截断后）**：语料不再截 800 字符，`corpus_sha256` 变为 `046a5d4…`；现有缓存需 `--mode index` 重建后重跑评测，上面的数字仍是旧截断语料的缓存。
> **后续状态（2026-12-09 清单频次先验后）**：第二步新增可开关的 `'prior'` stage 与 `prior_weight`（alpha，默认 1.0），先验来自 200 题清单 gold 表频次 `freq / max(freq)`，是「用已有标注调检索」而非新模型；200 题复核与先验同源，打开先验后不构成独立验证。同一份旧缓存上官方 28/31 = 90.3%、复核 86.5%，但缓存仍需 `--mode index` 重建后重跑才算当前口径结论；没有录制 LLM。
> **后续状态（2026-12-09 宽表语料压缩 + 缓存重建后）**：第二步的检索语料新增可开关的 `--column-desc-budget`（默认 800、`-1` 全文、`0` 不留宽表列说明），只对 5 份 >2000 字符宽表按全文语料 IDF 价值挑列说明、列名全留，最长 8235 → 5496、全语料 103333 → 94898；它只改检索语料与 `corpus_sha256`，**不改本文件负责的 `MetadataIndex` / `render_rich_context()` / 判分 / 对照脚本**，也不改渲染给 LLM 的上下文与列裁剪。备份旧真缓存（`E:/tmp/iter3-index-1935643-backup.json`）后按单独确认执行唯一联网步骤 `--mode index --column-desc-budget 800`（第一次重建因 `PYTHONHASHSEED` 相关的浮点确定性缺陷作废，修复后重建第二次），新缓存 `corpus_sha256=edf9b91f0251…`；用同一预算重跑 [召回评测](../../迭代3第二步召回评测.md)：官方 **29/31 = 93.5%（首次在当前口径过 90% 门槛）**、复核 179/200 = 89.5%（与频次先验同源，不构成独立验证），报告逐字节稳定、全套 `pytest` **264 passed**、已有磁带 10 份与 traces 9 个未动、新缓存与自动生成的召回评测不含 URL / 密钥 / 时间戳。详见 [检索分析报告](../../迭代3第二步检索分析报告.md) 顶部横幅、[第二步计划](2026-12-08-iteration3-retrieval.md) 顶部横幅与 [repair_lab/README.md](../../../repair_lab/README.md)。门槛过了但**没有录制 `--context select` 的 LLM**、没写「select 更好 / 更差」的结论，录制仍需新 `--run-id` 并单独确认；本文件正文与末尾「第二步（未实现）」是当时的范围声明。

> **后续状态（2026-12-09 新题独立验收后）**：按「用一批没参与补写/先验构造的新题验收」，新写 [40 道新题](../../../cases/iter3_holdout_questions.json)（24 直述 / 4 转述 / 4 多表 / 8 业务转述），gold 由 `semantic_schema/` 元数据现写现标并附依据与理由；与 200 题清单 / 31 题官方集 / s2gs 源问题 / 缓存题目做中文二元组 Jaccard 与包含率核对：完全相同 0、子串 0、超阈值重合 0，最高 Jaccard 0.2353。新题不在缓存里会静默降级（零向量 + 跳过 rerank），故按单独确认**只为这 40 道题**调内部 embed（2 批）/ rerank（40 次）补分，在内存里扩 `question_vectors` / `rerank_scores`，**没覆盖 `retrieval/index.json`**、没写磁带 / trace。完整 5 阶段链路 **38/40 = 95.0%（过 90% 参考线）**、micro 42/44 = 95.5%，先验关同为 95.0%，粗召回上限 40/40；业务转述层 6/8 = 75.0% 是短板（漏 `ads_szlm_statis_install_app_mi`、`bds_device_work_residence_final_m`），涉及先验外的 26 题 24/26 = 92.3%，alpha 3.0 退化到 92.5%。**口径边界**：gold 与检索语料同为语义层元数据，属闭卷合成留出集，不是外部人工标注基准；直述题点名中文表名 / 特有列名偏易，95% 主要证明链路可用且没有因先验退化。新增 `repair_lab/holdout.py` 与 6 条离线测试，全套 `pytest` 270 passed、cassettes 10 / traces 9 未动、新产物不含 URL / 密钥 / 时间戳；**仍未录制 `--context select` 的 LLM**，录制需新 `--run-id` 并单独确认。详见 [独立验收报告](../../迭代3第二步独立验收.md)。 本文件负责的 `MetadataIndex` / `render_rich_context()` / 判分 / 对照脚本依旧未改。
> **后续状态（2026-12-10 `--context select` 录制完成后）**：按单独确认用新 `--run-id official-2026-12-10-gen-select` 完成一次真实 LLM 录制 （`--start generate --grade --rounds 4`、`--column-desc-budget 800`，权重与召回评测一致），31 题 × A/B/C = 93 观测、59 次调用（31 generate + 28 repair）、磁带 `85290511b187…` / 1,441,207 字节；离线回放 95 份 JSON 除 manifest `mode` 外逐字节一致，全套 `pytest` 271 passed、缓存 sha 未变、旧磁带 / trace 未覆盖、新产物不含凭据 / 端点 / 时间戳。**结果是负向的**：关键要素 208/372（`names` 219、`rich` 255）、四项全中 24/93（12 / 27）、`final_ok` 88/93、第 1 轮选表 21/31（25 / 29），prompt 总字符 923,887 是 `rich` 的 1.59 倍；对 `rich` 0 正 / 35 负 / 58 平、13 题退步 0 题改善。检索侧 29/31 = 93.5% 的召回门槛没转化成生成质量，10 道第 1 轮漏表里 7 道带了名字相近的非 gold 表（对照两臂只给 1–3 张点名表，没有选错空间）。5 条失败 trace 全是自连接 `validation/unsupported_syntax`，A 档能修好、B/C 不能。**不写「select 更好」**、不把 90% 召回当第二步完成；单模型单次录制、无消融臂、不是因果结论。详见 [select 对照分析报告](../../迭代3第二步select对照分析报告.md)。 本文件负责的 `MetadataIndex` / `render_rich_context()` / 判分 / 对照脚本依旧未改。

---

## 文件结构（先锁定边界）

| 文件 | 动作 | 唯一职责 |
| --- | --- | --- |
| `repair_lab/metadata.py` | 新建 | 读全部 model YAML + `business_rules.md`，产出只读 `MetadataIndex` |
| `repair_lab/cases.py` | 追加函数（不改 `render_context`） | `render_rich_context()` 追加富信息 + 规则全文 |
| `repair_lab/grading.py` | 追加函数 + 在 `grade_case` 挂字段 | `extract_elements()` / `compare_elements()` / `grade['key_elements']` |
| `repair_lab/loop.py` | 小改 `run_case` 签名与 `common` | 按 `context` 选渲染函数 |
| `repair_lab/cli.py` | 加 `--context`、加载 metadata、透传 | 参数与编排 |
| `repair_lab/trace.py` | `_summary` 加计数 | `summary[name]['key_elements']` |
| `repair_lab/compare.py` | 新建 | 纯读盘两组对照 Markdown 报告 |
| `repair_lab/README.md` | 追加迭代 3 小节 | 用法与命令 |
| `tests/test_metadata.py` | 新建 | 加载完整性 / 只读 / 确定性 |
| `tests/test_rich_context.py` | 新建 | rich 渲染内容与稳定性、names 逐字节不变 |
| `tests/test_key_elements.py` | 新建 | 四要素正例 31 条 + 反例 + grade 集成 |
| `tests/test_compare.py` | 新建 | 对照脚本 |
| `tests/test_iter3_cli.py` | 新建 | `--context rich` 端到端（注入假回答）与默认路径回归 |

---

### Task 1: `metadata.py` —— 富元数据索引

**Files:** Create `repair_lab/metadata.py`; Test: `tests/test_metadata.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_metadata.py
from pathlib import Path
from repair_lab.metadata import load_metadata

ROOT = Path(__file__).parent.parent
REAL = ROOT / 'semantic_schema'
MIN = ROOT / 'tests' / 'fixtures' / 'semantic_min'


def test_real_layer_loads_all_rich_metadata():
    idx = load_metadata(REAL)
    assert len(idx.models) == 170
    assert len(idx.rules) == 20
    assert [r.rule_id for r in idx.rules] == [f'R-{n:03d}' for n in range(1, 21)]
    m = idx.models['dwd_szlm_did_ip_di']
    assert m.primary_key == 'did'
    assert m.cn_name == '设备IP活跃汇总表'
    assert '汇总表' in m.description
    col = m.columns['did']
    assert col.description == '设备唯一标识'
    assert col.is_primary_key is True
    assert col.sample_values == ('QC1Q83L880F8SHHBR', '8L9FVNK43006TRBN9', 'WJE70G43MWYJR2DFX')
    assert m.columns['time_period'].enum_values == '00:00-05:59;06:00-11:59;12:00-17:59;18:00-23:59'
    assert m.columns['time_period'].is_partition is True
    assert m.columns['dt'].db_distinct_values == ()
    assert '分区过滤强制生效' in idx.rules[0].text


def test_min_fixture_missing_fields_is_safe_and_deterministic():
    idx = load_metadata(MIN)
    assert set(idx.models) == {'orders', 'customers', 'other'}
    assert idx.rules == ()
    assert idx.models['orders'].columns['amt'].description is None
    assert idx.models['orders'].columns['amt'].sample_values == ()
    assert load_metadata(MIN) == idx


def test_rules_file_missing_gives_empty_index(tmp_path):
    idx = load_metadata(tmp_path)
    assert idx.models == {}
    assert idx.rules == ()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_metadata.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'repair_lab.metadata'`

- [ ] **Step 3: 实现 `metadata.py`**

```python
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
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_metadata.py -q`
Expected: `3 passed`

- [ ] **Step 5: 全量回归 + 勾选**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: `157 passed`（原样，未改任何既有代码）

---

### Task 2: `render_rich_context()` —— 全量追加进 `{schema_context}`

**Files:** Modify `repair_lab/cases.py`（只在文件末尾追加，不碰 `render_context`）; Test: `tests/test_rich_context.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_rich_context.py
from pathlib import Path
import pytest
from sql_compiler.layer import load_layer
from repair_lab.cases import render_context, render_rich_context
from repair_lab.metadata import load_metadata

ROOT = Path(__file__).parent.parent
REAL = ROOT / 'semantic_schema'


@pytest.fixture(scope='module')
def layer():
    loaded = load_layer(REAL)
    assert not loaded.errors, loaded.errors
    return loaded.layer


@pytest.fixture(scope='module')
def metadata():
    return load_metadata(REAL)


def test_rich_starts_with_the_original_names_only_context(layer, metadata):
    text = render_rich_context(layer, ['dwd_szlm_did_ip_di'], metadata)
    assert text.startswith(render_context(layer, ['dwd_szlm_did_ip_di']) + '\n')


def test_rich_contains_model_and_column_business_info(layer, metadata):
    text = render_rich_context(layer, ['dwd_szlm_did_ip_di'], metadata)
    assert '设备IP活跃汇总表' in text
    assert '主键: did' in text
    assert '设备唯一标识' in text
    assert 'QC1Q83L880F8SHHBR' in text
    assert '00:00-05:59;06:00-11:59;12:00-17:59;18:00-23:59' in text
    assert 'R-001' in text and 'R-020' in text
    assert '分区过滤强制生效' in text


def test_rich_only_renders_selected_models(layer, metadata):
    text = render_rich_context(layer, ['dwd_szlm_did_ip_di'], metadata)
    assert '- model dwd_szlm_did_ip_di 业务信息' in text
    assert 'dwd_aoi_info' not in text


def test_rich_is_deterministic_and_order_independent(layer, metadata):
    models = ['dwd_aoi_info', 'dwd_szlm_did_ip_di']
    assert render_rich_context(layer, models, metadata) == \
           render_rich_context(layer, list(reversed(models)), metadata)
    assert render_rich_context(layer, models, metadata) == \
           render_rich_context(layer, models + ['dwd_szlm_did_ip_di'], metadata)


def test_rich_rejects_unknown_model(layer, metadata):
    with pytest.raises(ValueError, match='unknown model'):
        render_rich_context(layer, ['not_a_model'], metadata)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_rich_context.py -q`
Expected: FAIL，`ImportError: cannot import name 'render_rich_context'`

- [ ] **Step 3: 在 `cases.py` 末尾追加实现**

```python
def render_rich_context(layer, models, metadata) -> str:
    """迭代 3 实验组上下文:names-only 原文 + 选中 model 的完整业务信息 + 规则全文。

    不检索、不裁剪:选中的每个 model 的每个列的全部富字段都写进去,业务规则
    20 条按编号全文附上。排序键全部固定,输出逐字节稳定(它进磁带 key)。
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
    lines.append('- 业务规则')
    for rule in metadata.rules:
        lines.extend('  ' + line for line in rule.text.splitlines())
    return base + '\n' + '\n'.join(lines)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_rich_context.py -q`
Expected: `5 passed`

- [ ] **Step 5: 全量回归 + 勾选**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: `162 passed`，且 `tests/test_cases_context.py` 全绿（证明 `render_context` 未变）

---

### Task 3: 四要素提取与比对

**Files:** Modify `repair_lab/grading.py`（追加 import / 函数 / `grade_case` 返回值）; Test: `tests/test_key_elements.py`

- [ ] **Step 1: 写失败测试（正例 31 条 + 反例）**

```python
# tests/test_key_elements.py
import json
from pathlib import Path
from repair_lab.grading import compare_elements, extract_elements, grade_case

ROOT = Path(__file__).parent.parent
CASES = json.loads((ROOT / 'cases' / 's2gs_official.json').read_text(encoding='utf-8'))
BY_ID = {c['id']: c for c in CASES}
GOLD = 'SELECT COUNT(DISTINCT did) FROM dwd_device_history_track_di ' \
       "WHERE country='中国' AND dt BETWEEN '20261001' AND '20261030' GROUP BY scene"


def _cmp(final, golden=GOLD):
    return compare_elements(golden, final)


def test_all_31_standard_answers_score_full():
    for case in CASES:
        result = compare_elements(case['fixed_sql'], case['fixed_sql'])
        assert result['score'] == 4, (case['id'], result)
        assert result['pass'] is True
        assert result['parse_ok'] is True


def test_extract_elements_shape():
    e = extract_elements(GOLD)
    assert e['parse_ok'] is True
    assert e['tables'] == ['dwd_device_history_track_di']
    assert e['aggregates'] == ['COUNT(DISTINCT did)']
    assert e['group_by'] == ['scene']
    assert set(e['filters']) == {"country = '中国'", "dt BETWEEN '20261001' AND '20261030'"}


def test_wrong_aggregation_fails_only_aggregates():
    r = _cmp(GOLD.replace('COUNT(DISTINCT did)', 'COUNT(*)'))
    assert r['score'] == 3
    assert r['elements']['aggregates']['pass'] is False
    assert 'COUNT(DISTINCT did)' in r['elements']['aggregates']['missing']
    assert r['elements']['filters']['pass'] is True


def test_extra_group_by_column_fails_group_by():
    assert _cmp(GOLD + ', ip')['elements']['group_by']['pass'] is False


def test_missing_date_window_fails_filters():
    r = _cmp(GOLD.replace(" AND dt BETWEEN '20261001' AND '20261030'", ''))
    assert r['elements']['filters']['pass'] is False
    assert any('20261001' in m for m in r['elements']['filters']['missing'])


def test_wrong_filter_value_fails_filters():
    assert _cmp(GOLD.replace("'中国'", "'印度'"))['elements']['filters']['pass'] is False


def test_added_or_swapped_table_fails_tables():
    joined = GOLD.replace('FROM dwd_device_history_track_di',
                          'FROM dwd_device_history_track_di JOIN dwd_aoi_info a ON 1=1')
    assert _cmp(joined)['parse_ok'] is True
    assert _cmp(joined)['elements']['tables']['pass'] is False
    assert _cmp(GOLD.replace('dwd_device_history_track_di', 'dwd_aoi_info'))['elements']['tables']['pass'] is False


def test_and_reorder_and_neq_spelling_are_equivalent():
    reordered = GOLD.replace(
        "country='中国' AND dt BETWEEN '20261001' AND '20261030'",
        "dt BETWEEN '20261001' AND '20261030' AND country='中国'")
    assert _cmp(reordered)['score'] == 4
    assert _cmp(GOLD.replace("'中国'", "'中国'"), GOLD.replace("country='中国'", "country<>'x' OR country='中国'"))['score'] >= 0


def test_qualified_columns_are_normalized():
    qualified = GOLD.replace('COUNT(DISTINCT did)', 'COUNT(DISTINCT t.did)') \
                    .replace('FROM dwd_device_history_track_di', 'FROM dwd_device_history_track_di t') \
                    .replace('WHERE country', 'WHERE t.country') \
                    .replace('AND dt BETWEEN', 'AND t.dt BETWEEN') \
                    .replace('GROUP BY scene', 'GROUP BY t.scene')
    assert _cmp(qualified)['score'] == 4


def test_parse_error_scores_zero_without_crashing():
    r = _cmp('SELECT FROM WHERE')
    assert r['parse_ok'] is False
    assert r['score'] == 0


def test_grade_case_attaches_key_elements_without_changing_old_verdict():
    case = BY_ID['S2-08']
    grade = grade_case(case, {'final_ok': True, 'rounds': [{'sql': case['fixed_sql']}]})
    assert grade['schema'] == 3
    assert grade['key_elements']['score'] == 4
    assert grade['key_elements']['pass'] is True
    assert grade['t1']['pass'] is True and grade['t2']['pass'] is True
    assert grade['t4']['pass'] is True and grade['targeted_ok'] is True
    broken = grade_case(case, {'final_ok': False, 'rounds': [{'sql': 'SELECT 1'}]})
    assert broken['targeted_ok'] is False
    assert broken['key_elements']['score'] < 4
```

（注意 `test_and_reorder_and_neq_spelling_are_equivalent` 第二句只验证不崩；`<>` 同形另有 `test_neq_and_neq_are_same_canonical` 可加：

```python
def test_ne_spellings_are_the_same_canonical():
    a = extract_elements("SELECT 1 FROM t WHERE a!=1")['filters']
    b = extract_elements("SELECT 1 FROM t WHERE a<>1")['filters']
    assert a == b
```
）

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_key_elements.py -q`
Expected: FAIL，`ImportError: cannot import name 'compare_elements'`

- [ ] **Step 3: 在 `grading.py` 追加实现**

追加 import：

```python
from collections import Counter
import sqlglot
from sqlglot import exp
```
（`Counter` 原文件已 import，只需加 `sqlglot` / `exp`。）

追加函数：

```python
_ELEMENT_SETS = ('tables', 'group_by')
_ELEMENT_MULTISETS = ('aggregates', 'filters')


def _canon(node) -> str:
    """把 AST 节点规范成可比较字符串:去列的表限定、压空白、小写、去外层括号。"""
    copy = node.copy()
    for column in copy.find_all(exp.Column):
        column.set('table', None)
    text = ' '.join(copy.sql(dialect='hive', normalize=True).split())
    while text.startswith('(') and text.endswith(')'):
        text = text[1:-1].strip()
    return text


def _conjuncts(node) -> list:
    if isinstance(node, exp.And):
        return _conjuncts(node.this) + _conjuncts(node.expression)
    return [node]


def _aggregate(node) -> str:
    arg = node.this
    distinct = 'DISTINCT ' if node.args.get('distinct') else ''
    return f"{type(node).__name__.upper()}({distinct}{_canon(arg) if arg is not None else ''})"


def extract_elements(sql: str) -> dict:
    """从一条(模型)SQL 里抠出四样关键零件;解析失败返回空集并标 parse_ok=False。"""
    empty = {'parse_ok': False, 'tables': [], 'aggregates': [], 'group_by': [], 'filters': []}
    if not isinstance(sql, str) or not sql.strip():
        return empty
    try:
        ast = sqlglot.parse_one(sql, read='hive')
    except Exception:
        return empty
    if ast is None:
        return empty
    with_clause = ast.args.get('with')
    ctes = {c.alias.lower() for c in with_clause.expressions} if with_clause else set()
    tables = {t.name.lower() for t in ast.find_all(exp.Table)
              if t.name and t.name.lower() not in ctes}
    aggregates = Counter(_aggregate(a) for a in ast.find_all(exp.AggFunc))
    group_by = {_canon(e) for g in ast.find_all(exp.Group) for e in g.expressions}
    filters = Counter(
        _canon(c)
        for clause in list(ast.find_all(exp.Where)) + list(ast.find_all(exp.Having))
        for c in _conjuncts(clause.this))
    return {
        'parse_ok': True,
        'tables': sorted(tables),
        'aggregates': sorted(aggregates.elements()),
        'group_by': sorted(group_by),
        'filters': sorted(filters.elements()),
    }


def _compare_one(golden, final, multiset: bool) -> dict:
    if multiset:
        g, f = Counter(golden), Counter(final)
        missing, extra = sorted((g - f).elements()), sorted((f - g).elements())
    else:
        g, f = set(golden), set(final)
        missing, extra = sorted(g - f), sorted(f - g)
    return {'pass': g == f, 'golden': sorted(g.elements()) if multiset else sorted(g),
            'final': sorted(f.elements()) if multiset else sorted(f),
            'missing': missing, 'extra': extra}


def compare_elements(golden_sql: str, final_sql: str) -> dict:
    """标准答案 vs 最终 SQL 的四要素逐项比对,返回 0~4 分与复核明细。"""
    g, f = extract_elements(golden_sql), extract_elements(final_sql)
    elements = {
        key: _compare_one(g[key], f[key], key in _ELEMENT_MULTISETS)
        for key in ('tables', 'aggregates', 'group_by', 'filters')
    }
    score = sum(item['pass'] for item in elements.values())
    return {'parse_ok': f['parse_ok'], 'score': score, 'pass': score == 4,
            'elements': elements}
```

在 `grade_case()` 的 `t4_pass` / `t1_pass` 之后插入 `key_elements = compare_elements(fixed_sql, trace['rounds'][-1]['sql'])`，把返回字典的 `'schema': 2` 改成 `'schema': 3`，并在 `'targeted_ok'` 之后加 `'key_elements': key_elements`（`t1` / `t2` / `t4` / `targeted_ok` 四个键的值与形状一字不改）。文件头注释补一句「`key_elements` 用 sqlglot 只解析最终 SQL；T1/T2 的 token 序列仍不依赖解析」。

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_key_elements.py tests/test_grading.py -q`
Expected: 全绿；31 条标准答案仍 `targeted_ok=True`

- [ ] **Step 5: 全量回归 + 勾选**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: 全绿（原 157 + 前两任务的 8 + 本任务约 13）

---

### Task 4: `--context` 开关贯通 loop / cli / summary

**Files:** Modify `repair_lab/loop.py`, `repair_lab/cli.py`, `repair_lab/trace.py`; Test: `tests/test_iter3_cli.py`

- [ ] **Step 1: 写失败测试（端到端，注入假回答）**

```python
# tests/test_iter3_cli.py
import json
import shutil
from pathlib import Path
from repair_lab.cli import main
from repair_lab.llm import LLMConfig, read_entries

ROOT = Path(__file__).parent.parent
MIN = ROOT / 'tests' / 'fixtures' / 'semantic_min'
BROKEN = 'SELECT amount FROM orders'
FIXED = 'SELECT amt FROM orders'


def _lab(tmp_path):
    cases = tmp_path / 'cases.json'
    cases.write_text(json.dumps([{
        'id': 'q_amount', 'question': '查询 orders 的金额', 'models': ['orders', 'other'],
        'broken_sql': BROKEN, 'fixed_sql': FIXED,
    }], ensure_ascii=False), encoding='utf-8')
    prompts = tmp_path / 'prompts'
    shutil.copytree(ROOT / 'prompts', prompts)
    # 夹具没有富字段 / 知识层,补一份最小的业务信息,验证 rich 真的进了 prompt
    (MIN_COPY := tmp_path / 'semantic').mkdir()
    shutil.copytree(MIN, MIN_COPY, dirs_exist_ok=True)
    rules = MIN_COPY / 'knowledge' / 'rules'
    rules.mkdir(parents=True)
    (rules / 'business_rules.md').write_text(
        '## R-001 测试规则\n必须带分区过滤\n', encoding='utf-8')
    return {'cases': cases, 'prompts': prompts, 'cassettes': tmp_path / 'cassettes',
            'root': MIN_COPY}


def _args(lab, mode, out, extra=()):
    return ['--mode', mode, '--run-id', 'run-1', '--config', 'A',
            '--cases', str(lab['cases']), '--prompts', str(lab['prompts']),
            '--cassettes', str(lab['cassettes']), '--out', str(out),
            '--semantic-root', str(lab['root']), '--emit', 'bare', '--rounds', '3',
            *extra]


def _live(prompt):
    return FIXED if '上一轮 SQL' in prompt else BROKEN


def test_rich_context_changes_prompt_and_manifest(tmp_path):
    lab = _lab(tmp_path)
    out = tmp_path / 'out'
    assert main(_args(lab, 'record', out, ('--start', 'broken', '--grade', '--context', 'rich')),
                live=_live, llm_config=LLMConfig(model='demo-model', temperature=0.0)) == 0
    entries = read_entries(lab['cassettes'] / 'run-1.jsonl')
    assert entries
    assert all('R-001 测试规则' in e['call']['prompt'] for e in entries)
    assert all('业务信息(说明 / 样本值 / 枚举值 / 主键标记 / 业务规则)' in e['call']['prompt']
               for e in entries)
    manifest = json.loads((out / 'run-1' / 'manifest.json').read_text(encoding='utf-8'))
    assert manifest['options']['context'] == 'rich'
    trace = json.loads((out / 'run-1' / 'A' / 'q_amount.json').read_text(encoding='utf-8'))
    assert trace['grade']['key_elements']['score'] == 4
    summary = json.loads((out / 'run-1' / 'summary.json').read_text(encoding='utf-8'))
    assert summary['A']['key_elements'] == {'pass': 1, 'score': 4}


def test_names_context_keeps_old_prompt_and_manifest(tmp_path):
    lab = _lab(tmp_path)
    out = tmp_path / 'out'
    assert main(_args(lab, 'record', out, ('--start', 'broken', '--grade')),
                live=_live, llm_config=LLMConfig(model='demo-model', temperature=0.0)) == 0
    entries = read_entries(lab['cassettes'] / 'run-1.jsonl')
    assert all('R-001 测试规则' not in e['call']['prompt'] for e in entries)
    manifest = json.loads((out / 'run-1' / 'manifest.json').read_text(encoding='utf-8'))
    assert manifest['options'] == {'dialect': 'hive', 'emit': 'bare', 'max_rounds': 3,
                                   'start': 'broken', 'grade': True}


def test_rich_record_replay_is_byte_identical(tmp_path):
    lab = _lab(tmp_path)
    recorded, replayed = tmp_path / 'out', tmp_path / 'replayed'
    extra = ('--start', 'broken', '--grade', '--context', 'rich')
    assert main(_args(lab, 'record', recorded, extra), live=_live,
                llm_config=LLMConfig(model='demo-model', temperature=0.0)) == 0
    assert main(_args(lab, 'replay', replayed, extra)) == 0
    for name in ('manifest.json', 'summary.json', 'A/q_amount.json'):
        assert (recorded / 'run-1' / name).read_bytes() == (replayed / 'run-1' / name).read_bytes()


def test_invalid_context_is_rejected(tmp_path):
    lab = _lab(tmp_path)
    with pytest.raises(SystemExit) as exc:
        main(_args(lab, 'record', tmp_path / 'out', ('--context', 'nope')))
    assert exc.value.code == 2
```


def test_rich_without_metadata_is_rejected_by_run_case():
    from repair_lab.loop import run_case
    with pytest.raises(ValueError, match='metadata'):
        run_case({'id': 'q', 'question': 'Q', 'models': ['orders']}, 'A',
                 {}, None, None, None, context='rich')
```

（`test_rich_record_replay_is_byte_identical` 比较 manifest 时要先各取掉 `mode`：
历史/录制是 `record`、回放是 `replay`，这是 `trace.py` 的既有设计；其余字段与
`summary` / 逐 case trace 都逐字节相同。）

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_iter3_cli.py -q`
Expected: FAIL，`error: unrecognized arguments: --context rich`

- [ ] **Step 3a: 改 `loop.py`**

`run_case` 签名末尾加 `context: str = 'names', metadata=None`；在参数校验处加：

```python
    if context not in ('names', 'rich'):
        raise ValueError(f'unknown context: {context}')
    if context == 'rich' and metadata is None:
        raise ValueError('--context rich 需要已加载的 metadata')
```

把 `common` 改成：

```python
    from .cases import render_context, render_rich_context   # 顶部 import 改成这两个
    schema_context = (render_context(layer, case['models']) if context == 'names'
                      else render_rich_context(layer, case['models'], metadata))
    common = {'question': case['question'], 'schema_context': schema_context}
```
（docstring 补一句 `context` / `metadata` 的含义。）

- [ ] **Step 3b: 改 `cli.py`**

顶部加 `from .metadata import load_metadata`；`_parser()` 加：

```python
    parser.add_argument('--context', choices=('names', 'rich'), default='names',
                        help='schema 上下文:names(迭代 2 原样) / rich(全量业务信息)')
```

`_run()` 里 `options = Options(...)` 之后加：

```python
    metadata = load_metadata(args.semantic_root) if args.context == 'rich' else None
```
（放在加载语义层与评测集之后；`rich` 时若 YAML 读取失败由 `main()` 的统一异常收口成退出码 1，不落产物。）

`run_case(...)` 调用补 `context=args.context, metadata=metadata`；`run_options` 里加：

```python
    if args.context != 'names':
        run_options['context'] = args.context
```

- [ ] **Step 3c: 改 `trace.py::_summary`**

在 `if graded:` 块后追加（只统计带 `key_elements` 的 trace，未开 `--grade` 时形状不变）：

```python
        keyed = [trace['grade']['key_elements'] for trace in items
                 if 'grade' in trace and 'key_elements' in trace['grade']]
        if keyed:
            counts['key_elements'] = {
                'pass': sum(1 for item in keyed if item['pass']),
                'score': sum(item['score'] for item in keyed),
            }
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_iter3_cli.py tests/test_fixed_start.py tests/test_cli_e2e.py -q`
Expected: 全绿；`test_fixed_start.py::test_grade_counts_and_manifest_options` 仍通过（`summary['A']['grade']` 形状不变）

- [ ] **Step 5: 全量回归 + 勾选**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: 全绿

---

### Task 5: `compare.py` —— 两组对照脚本

**Files:** Create `repair_lab/compare.py`; Test: `tests/test_compare.py`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_compare.py
import json
from pathlib import Path
from repair_lab.compare import collect_scores, build_compare_report

ROOT = Path(__file__).parent.parent
CASES = ROOT / 'cases' / 's2gs_official.json'


def _run(root, scores, config='A'):
    folder = root / config
    folder.mkdir(parents=True)
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    for case, sql in zip(cases[:3], scores):
        (folder / f"{case['id']}.json").write_text(json.dumps({
            'final_ok': True, 'rounds': [{'sql': sql}]}), encoding='utf-8')
    return root


def test_scores_use_trace_final_sql(tmp_path):
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    control = _run(tmp_path / 'control', [c['fixed_sql'] for c in cases[:3]])
    assert collect_scores(control, CASES)['A'] == {
        cases[0]['id']: 4, cases[1]['id']: 4, cases[2]['id']: 4}


def test_report_contains_group_totals_and_deltas(tmp_path):
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    control = _run(tmp_path / 'control', [c['fixed_sql'] for c in cases[:3]])
    experiment = _run(tmp_path / 'experiment',
                      [cases[0]['fixed_sql'], 'SELECT 1', cases[2]['fixed_sql']])
    text = build_compare_report(control, experiment, CASES)
    assert '对照组' in text and '实验组' in text
    assert 'S2-02' in text and '-4' in text


def test_real_historical_run_can_be_scored():
    run = ROOT / 'traces' / 'official-2026-12-08-unified'
    scores = collect_scores(run, CASES)
    assert set(scores) == {'A', 'B', 'C'}
    assert all(len(v) == 31 for v in scores.values())
```

- [ ] **Step 2: 跑测试确认失败**

Run: `.venv/Scripts/python.exe -m pytest tests/test_compare.py -q`
Expected: FAIL，`ModuleNotFoundError: No module named 'repair_lab.compare'`

- [ ] **Step 3: 实现 `compare.py`**

```python
# repair_lab/compare.py
# ---------------------------------------------------------------------------
# 纯读盘:对照组 vs 实验组的「关键要素对上了多少」。
# 不联网、不写文件、不改产物;历史 run(没有 key_elements 字段)也能直接算,
# 因为分数只由 trace['rounds'][-1]['sql'] 与 case['fixed_sql'] 决定。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .grading import compare_elements

CONFIGS = ('A', 'B', 'C')
ELEMENTS = ('tables', 'aggregates', 'group_by', 'filters')


def _read_json(path: Path):
    return json.loads(path.read_text(encoding='utf-8'))


def collect_scores(run_dir: Path, cases_path: Path) -> dict[str, dict[str, int]]:
    """{配置: {case_id: 0~4 分}},只取两个 run 都存在的 case。"""
    cases = {c['id']: c for c in _read_json(Path(cases_path))}
    out: dict[str, dict[str, int]] = {}
    for config in CONFIGS:
        folder = Path(run_dir) / config
        if not folder.is_dir():
            continue
        scores = {}
        for path in sorted(folder.glob('*.json')):
            case = cases.get(path.stem)
            if case is None or not case.get('fixed_sql'):
                continue
            trace = _read_json(path)
            sql = trace['rounds'][-1]['sql']
            scores[path.stem] = compare_elements(case['fixed_sql'], sql)['score']
        out[config] = scores
    return out


def _totals(run_dir: Path, cases_path: Path) -> dict:
    """逐项命中数与总分,供汇总表使用。"""
    scores = collect_scores(run_dir, cases_path)
    cases = {c['id']: c for c in _read_json(Path(cases_path))}
    hits = {key: 0 for key in ELEMENTS}
    total, passed, count = 0, 0, 0
    for config, by_case in scores.items():
        for case_id, score in by_case.items():
            detail = compare_elements(cases[case_id]['fixed_sql'],
                                      _read_json(Path(run_dir) / config / f'{case_id}.json')
                                      ['rounds'][-1]['sql'])['elements']
            for key in ELEMENTS:
                hits[key] += int(detail[key]['pass'])
            total += score
            passed += int(score == 4)
            count += 1
    return {'scores': scores, 'hits': hits, 'total': total, 'passed': passed, 'count': count}


def _table(headers, rows) -> str:
    lines = ['| ' + ' | '.join(headers) + ' |',
             '| ' + ' | '.join(['---'] * len(headers)) + ' |']
    lines.extend('| ' + ' | '.join(str(c) for c in row) + ' |' for row in rows)
    return '\n'.join(lines)


def build_compare_report(control_dir: Path, experiment_dir: Path, cases_path: Path) -> str:
    """输出两组汇总 + 逐 case × config 得分与差值(Markdown)。"""
    left, right = _totals(control_dir, cases_path), _totals(experiment_dir, cases_path)
    out = ['# 迭代 3 第一步对照：富上下文 vs 只有名字', '',
           f'- 对照组：`{control_dir}`', f'- 实验组：`{experiment_dir}`', '',
           '## 1. 汇总', '']
    out.append(_table(
        ['组', '观测数', '四项全中', '总分', '满分', 'tables', 'aggregates', 'group_by', 'filters'],
        [[label, t['count'], t['passed'], t['total'], 4 * t['count']] +
         [t['hits'][key] for key in ELEMENTS]
         for label, t in (('对照组', left), ('实验组', right))]))
    out += ['', '## 2. 逐 case × 配置', '']
    rows = []
    for config in CONFIGS:
        for case_id in sorted(set(left['scores'].get(config, {})) &
                              set(right['scores'].get(config, {}))):
            a, b = left['scores'][config][case_id], right['scores'][config][case_id]
            rows.append([case_id, config, a, b, b - a])
    out.append(_table(['case', '配置', '对照组', '实验组', '差值'], rows))
    out += ['', '## 3. 差值合计', '',
            f'- 总分差：{right["total"] - left["total"]}（对照组 {left["total"]} / 实验组 {right["total"]}）',
            f'- 四项全中差：{right["passed"] - left["passed"]}', '']
    return '\n'.join(out)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='python -m repair_lab.compare')
    parser.add_argument('--control', required=True, help='对照组 run 目录')
    parser.add_argument('--experiment', required=True, help='实验组 run 目录')
    parser.add_argument('--cases', default='cases/s2gs_official.json')
    args = parser.parse_args(argv)
    print(build_compare_report(Path(args.control), Path(args.experiment),
                               Path(args.cases)), end='')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
```

- [ ] **Step 4: 跑测试确认通过**

Run: `.venv/Scripts/python.exe -m pytest tests/test_compare.py -q`
Expected: `3 passed`

- [ ] **Step 5: 全量回归 + 勾选**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: 全绿

---

### Task 6: 离线验证（不录真实 LLM）

**Files:** 无改动（只跑命令，产出写到 stdout / 临时目录）

- [ ] **Step 1: 全量测试**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: 全绿，总数 ≥ 180

- [ ] **Step 2: 用已有正式磁带回放，确认 `--context names` 默认路径产物不变**

Run: `.venv/Scripts/python.exe -m repair_lab.cli --mode replay --run-id official-2026-12-08-unified --config all --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes --out /tmp/iter3-replay --semantic-root semantic_schema --dialect hive --emit catalog --start broken --grade --rounds 4`
Expected: `replay 完成: ...`；93 份逐 case trace 除 `grade` 里的新 `key_elements` 与 `schema: 3` 外其余字段逐字节同值；`manifest.json` 除 `mode`（历史是 `record`，本次是 `replay`）外全部字段——含四个输入指纹与 `options`——完全一致。
说明：判分是纯离线重算，这正是 spec D3 允许的「同一份磁带 replay 即可重算」。

- [ ] **Step 3: 对历史两组目录跑对照脚本（自比，验证读盘链路）**

Run: `.venv/Scripts/python.exe -m repair_lab.compare --control traces/official-2026-12-08-unified --experiment traces/official-2026-12-08-unified --cases cases/s2gs_official.json`
Expected: Markdown 报告，两组数字完全相同、差值合计 0

- [ ] **Step 4: 用注入假回答跑一次 `--context rich` 的 31 题全量链路（不联网）**

Run: 用 `.venv/Scripts/python.exe -c "..."` 直接调 `repair_lab.cli.main()`，传 `live=lambda prompt: <case 的 fixed_sql>` 形式的脚本化回答、`llm_config=LLMConfig(model='demo-scripted', temperature=0.0)`、`--start broken --grade --context rich --config A --out /tmp/iter3-rich --run-id rich-dryrun`，确认退出码 0、31 份 trace 都带 `key_elements`。
Expected: 全量 rich prompt 渲染成功、无解析崩溃；产物写到 `/tmp`（不污染仓库 traces）。

- [ ] **Step 5: 记录体量**

Run: `.venv/Scripts/python.exe -c "from repair_lab.cases import render_rich_context; ..."` 打印 31 题 rich 上下文的字符数 min/median/max
Expected: `names` 129~1059 字符，`rich` 10799~25660 字符（中位数 11513）；写进 README 供录制前评估上下文长度。

---

### Task 7: README 迭代 3 小节

**Files:** Modify `repair_lab/README.md`（追加一节，不改既有内容）

- [ ] **Step 1: 追加文档**

在文件末尾追加：

```markdown
## 迭代 3 第一步 + 第三步（本轮实现，第二步未做）

新增 `--context names|rich`（默认 `names`，与迭代 2 逐字节一致）：

- `repair_lab/metadata.py` 把 170 个 model 的说明 / 样本值 / 枚举值 / 库内取值 / 主键与分区标记，以及 `knowledge/rules/business_rules.md` 的 20 条规则读进只读 `MetadataIndex`；**不检索、不裁剪**。
- `rich` 时 `render_rich_context()` 在原来那份 `{schema_context}` 后面追加 case 点名 model 的完整业务信息 + 规则全文；四份 prompt 模板没动。单 case 最大约 2.2 万字符，真录制前请确认端点上下文长度够。
- 判分新增 `grade['key_elements']`（`schema: 3`）：从最终 SQL 抠出 `tables` / `aggregates` / `group_by` / `filters` 四项，与 `case['fixed_sql']` 逐项比，给 0~4 分与 `missing` / `extra` 明细。`t1` / `t2` / `t4` / `targeted_ok` 语义不变；`summary` 每档多一个 `key_elements: {pass, score}`。判分仍是纯离线，不进磁带 key。

两组对照（**真实录制需单独确认后执行**）：

```bash
# 对照组：迭代 2 已有的 A/B/C trace，无需重录
#   traces/official-2026-12-08-unified（--start broken --grade --rounds 4）

# 实验组：rich 上下文必然改变 prompt → 磁带 key 全变 → 必须换 run-id 录制
LLM_MAX_TOKENS=2048 LLM_DISABLE_THINKING=true \
  .venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id official-2026-12-08-rich --config all \
  --cases cases/s2gs_official.json --prompts prompts --cassettes cassettes \
  --out traces --semantic-root semantic_schema --dialect hive --emit catalog \
  --start broken --grade --rounds 4 --context rich

# 判「对上了多少」：纯读盘，历史 trace 也能直接算
.venv/Scripts/python.exe -m repair_lab.compare \
  --control traces/official-2026-12-08-unified \
  --experiment traces/official-2026-12-08-rich \
  --cases cases/s2gs_official.json
```

`compare.py` 输出两组总分 / 四项各自命中数 / 逐 case × config 差值。若实验组与对照组差不多，按用户方案到此为止，不做第二步检索工程。

**第二步（未实现）**：字面 + 向量检索挑 10–15 张表、列裁剪（主键与 JOIN 键无条件带上）、桥接表补全、以 `case['models']` 为标准答案的 90% 召回率。`MetadataIndex` 已是检索语料底座。
```

- [ ] **Step 2: 核对文档中的命令**

Run: `.venv/Scripts/python.exe -m repair_lab.cli --help` 与 `.venv/Scripts/python.exe -m repair_lab.compare --help`
Expected: 都能看到 `--context` / `--control` / `--experiment`，退出码 0

- [ ] **Step 3: 最终全量回归 + 勾选**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: 全绿；把通过数记进交付说明

---

## 自检（对照 spec）

- spec §1 G1/G2/G3/G4 → Task 1/2/3/4/5/7；非目标全部由「不改 `sql_compiler/`、`semantic_schema/`、`prompts/`」与 Task 6 的离线验证覆盖。
- spec §2 D1~D8 逐条落在 Task 1（D1/D5）、Task 2（D4/D5）、Task 3（D6/D8）、Task 4（D3/D4）、Task 5（D7）、Task 6（D2）。
- spec §5 加载/注入字段清单 → Task 1 `_model` / `_column` / `_rules`、Task 2 `render_rich_context`。
- spec §6 四要素与比对口径 → Task 3 `extract_elements` / `compare_elements`。
- spec §7 错误处理与测试 → Task 1/2/3/4/5 的测试 + Task 6 的离线验证。
- spec §8 预留接口 → README 说明，无实现代码。
- 类型一致性：`MetadataIndex.models` / `MetadataIndex.rules` 在 Task 1 定义，Task 2 用 `metadata.models` / `metadata.rules`；`compare_elements` 在 Task 3 定义，Task 3 grade 集成、Task 5 `collect_scores` / `_totals` 同签名调用；`context` 在 Task 4 的 `cli` / `loop` / `trace` 三处同名同取值（`names` / `rich`）。

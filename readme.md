# data-query

语义层 SQL 编译器 + 可离线回放的 LLM 修复实验台。

把业务侧的「模型 SQL」（短表名、计算字段、关联关系）编译成可执行的 Hive 物理 SQL；
另附 `repair_lab`，用结构化错误 JSON 驱动 LLM 修复，并用磁带（cassette）录制 /
回放，使实验结果可逐字节复现、无需联网重跑。

## 仓库内容

| 路径 | 说明 |
| --- | --- |
| `sql_compiler/` | 编译器核心：语义层加载、SQL 解析与展开、校验、emit、CLI |
| `repair_lab/` | 实验台核心：LLM 客户端、磁带、trace、判分、检索与召回评测、CLI |
| `tests/` | 单元测试与 `tests/fixtures/semantic_min` 合成语义层 |
| `config.example.md` | **脱敏**配置模板（占位符，无真实凭据） |
| `pyproject.toml` | 包定义与 pytest 配置 |

本仓库只发布源码与配置模板，不含以下本地资产：真实语义层 `semantic_schema/`、
评测案例 `cases/`、LLM 录制 `cassettes/`、回放产物 `traces/`、prompt 模板
`prompts/`、分析报告 `docs/`。因此依赖这些目录的部分测试用例需要自备数据才能运行；
自包含的编译器 / 配置 / 磁带机制用例可直接运行。

## 安装

需要 Python 3.11+。

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[test]"   # Windows
# .venv/bin/python -m pip install -e ".[test]"          # Linux / macOS
```

依赖：`PyYAML==6.0.3`、`sqlglot==29.0.1`；测试可选依赖 `pytest==9.0.3`。

## 配置

真实凭据**不入库**。复制脱敏模板为本地配置后填入自己的值：

```bash
cp config.example.md config.local.md
```

`config.local.md` 已被 `.gitignore` 排除。配置是逐行 `LLM_*=值` 的纯文本，
`repair_lab.run_with_readme` 只读取行首为 `LLM_` 的行并注入本进程环境变量，
值不会打印、不写文件、不进磁带或 trace（对外只暴露变量名）。
数据库连接块 `SR_CONFIG` 不是 `LLM_` 前缀，不会被注入。

## 使用

编译器 CLI 在 stdout 输出单个 JSON 对象（成功失败都一样），退出码 0/1：

```bash
.venv/Scripts/python.exe -m sql_compiler "SELECT amt FROM orders"
.venv/Scripts/python.exe -m sql_compiler "SELECT amt FROM orders" --emit schema
# 指定自己的语义层目录：--semantic-root <dir>
```

安装后可直接使用 `sql-compile` 命令。

实验台 CLI：

```bash
# 离线回放：不需要凭据、不联网
.venv/Scripts/python.exe -m repair_lab.cli --mode replay --run-id demo

# 录制：会真的调用 LLM，需自备 config.local.md 与数据目录
.venv/Scripts/python.exe -m repair_lab.run_with_readme \
  --mode record --run-id my-run --config all --cases <your-cases.json>
```

## 测试

```bash
.venv/Scripts/python.exe -m pytest -q
```

`tests/fixtures/semantic_min` 是自包含的小型合成语义层，多数编译器用例基于它。
如上所述，引用 `cases/` / `cassettes/` / `traces/` / `prompts/` / `semantic_schema/`
的用例需要把对应资产放到仓库根目录后才能运行。

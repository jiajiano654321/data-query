# 本地配置模板 —— 复制成 config.local.md 后填入你自己的值。
# config.local.md 已被 .gitignore 排除，请勿把真实口令 / API key 提交到版本库。
#
# 格式约定（见 repair_lab/run_with_readme.py 的 parse_llm_env）：
#   只认行首为 LLM_ 且含 '=' 的行；注释、空行、SR_CONFIG 等非 LLM_ 行一律跳过。
#   值可以带成对引号，也支持行尾 ' # 注释'；值里再出现 '=' 也不会被截断。

# 数据库连接（实验脚本用；不是 LLM_ 前缀，不会被注入环境变量）
SR_CONFIG = {
    "host": "<your-db-host>",
    "port": 9030,
    "user": "<your-db-user>",
    "password": "<your-db-password>",
    "charset": "utf8mb4",
    "connect_timeout": 30,
    "read_timeout": 1800,
    "database": "<your-database>",
}

# 主 LLM，OpenAI 兼容端点
LLM_BASE_URL=http://localhost:8000/v1
LLM_API_KEY=<your-api-key>
LLM_MODEL=<your-model-name>
LLM_MAX_TOKENS=8192
LLM_TEMPERATURE=0.0
LLM_DISABLE_THINKING=

# 迭代 3 第二步：向量检索 / 精排端点（可选，只有用到 --mode index 或检索时才需要）
LLM_EMBED_BASE_URL=http://localhost:8001/v1
LLM_EMBED_MODEL=<your-embed-model>
LLM_EMBED_API_KEY=empty
LLM_RERANK_BASE_URL=http://localhost:8002/v1
LLM_RERANK_MODEL=<your-rerank-model>
LLM_RERANK_API_KEY=empty

# repair_lab/endpoints.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:bgem3 向量端点与 bge-rerank 精排端点的最小客户端。
# 只认 config.local.md 注入到进程环境的 6 个 LLM_* 变量;值只在内存与 HTTP 头里
# 出现,不打印、不落盘、不进缓存。网络调用全部集中在这里,便于注入式离线测试。
# ---------------------------------------------------------------------------
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

_VARIABLES = (
    'LLM_EMBED_BASE_URL', 'LLM_EMBED_MODEL', 'LLM_EMBED_API_KEY',
    'LLM_RERANK_BASE_URL', 'LLM_RERANK_MODEL', 'LLM_RERANK_API_KEY',
)
_TIMEOUT = 60


@dataclass(frozen=True, repr=False)
class EndpointConfig:
    """两个内部端点的地址 / 模型名 / 密钥;repr 只暴露模型名。"""

    embed_base: str
    embed_model: str
    embed_api_key: str
    rerank_base: str
    rerank_model: str
    rerank_api_key: str

    @classmethod
    def from_env(cls, env=None) -> 'EndpointConfig':
        """读 6 个 LLM_* 变量,缺哪个只报变量名,不回显任何值。"""
        source = os.environ if env is None else env
        values = {name: str(source.get(name, '')).strip() for name in _VARIABLES}
        missing = [name for name in _VARIABLES if not values[name]]
        if missing:
            raise ValueError('缺少端点配置变量: ' + ', '.join(missing))
        return cls(
            embed_base=values['LLM_EMBED_BASE_URL'].rstrip('/'),
            embed_model=values['LLM_EMBED_MODEL'],
            embed_api_key=values['LLM_EMBED_API_KEY'],
            rerank_base=values['LLM_RERANK_BASE_URL'].rstrip('/'),
            rerank_model=values['LLM_RERANK_MODEL'],
            rerank_api_key=values['LLM_RERANK_API_KEY'],
        )

    def __repr__(self) -> str:
        return (f'EndpointConfig(embed_model={self.embed_model!r}, '
                f'rerank_model={self.rerank_model!r})')


def http_post(url: str, payload: dict, api_key: str, timeout: int = _TIMEOUT) -> dict:
    """POST 一个 JSON 对象并返回解析后的 dict;异常里不回显 URL / 密钥。"""
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    request = urllib.request.Request(
        url, data=body, method='POST',
        headers={'Content-Type': 'application/json',
                 'Authorization': f'Bearer {api_key}'},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f'端点返回 HTTP {exc.code}') from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f'端点不可达: {type(exc.reason).__name__}') from None
    try:
        parsed = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError('端点返回体不是 JSON') from None
    if not isinstance(parsed, dict):
        raise ValueError('端点返回体不是 JSON 对象')
    return parsed


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def embed(config: EndpointConfig, texts, poster=http_post) -> tuple[tuple[float, ...], ...]:
    """批量取 embedding;返回顺序、条数、维度都按入参对齐。"""
    texts = list(texts)
    if not texts:
        return ()
    response = poster(
        f'{config.embed_base}/embeddings',
        {'model': config.embed_model, 'input': texts},
        config.embed_api_key, _TIMEOUT,
    )
    data = response.get('data')
    if not isinstance(data, list) or len(data) != len(texts):
        raise ValueError('embeddings 返回条数不符')
    vectors = []
    for item in data:
        vector = item.get('embedding') if isinstance(item, dict) else None
        if (not isinstance(vector, (list, tuple)) or not vector
                or not all(_number(x) for x in vector)):
            raise ValueError('embedding 字段格式错误')
        vectors.append(tuple(float(x) for x in vector))
    return tuple(vectors)


def rerank(config: EndpointConfig, query: str, documents, poster=http_post) -> tuple[float, ...]:
    """对候选文档精排;按 index 回填分数,缺项 / 重复 / 越界都直接报错。"""
    documents = list(documents)
    if not documents:
        return ()
    response = poster(
        f'{config.rerank_base}/rerank',
        {'model': config.rerank_model, 'query': query, 'documents': documents},
        config.rerank_api_key, _TIMEOUT,
    )
    results = response.get('results')
    if not isinstance(results, list):
        raise ValueError('rerank 缺少 results 数组')
    scores: list[float | None] = [None] * len(documents)
    for item in results:
        index = item.get('index') if isinstance(item, dict) else None
        score = item.get('relevance_score') if isinstance(item, dict) else None
        if (not isinstance(index, int) or isinstance(index, bool)
                or index < 0 or index >= len(documents)
                or not _number(score) or scores[index] is not None):
            raise ValueError('rerank 的 index / relevance_score 不合法')
        scores[index] = float(score)
    if any(score is None for score in scores):
        raise ValueError('rerank 的 index 没有覆盖全部候选')
    return tuple(score for score in scores if score is not None)

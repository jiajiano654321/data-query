# repair_lab/endpoints.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:向量端点与 rerank 精排端点的最小客户端(当前配置是
# bge-m3 做 embedding、reranker-v2-m3 做精排;模型名从配置读,不写死在代码里)。
# 只认 config.local.md 注入到进程环境的 6 个 LLM_* 变量;值只在内存与 HTTP 头里
# 出现,不打印、不落盘、不进缓存。网络调用全部集中在这里,便于注入式离线测试。
#
# 这个文件在整条链路里的位置:
#   --mode index -> retrieval_index.build_index() -> embed() / rerank()
#                -> http_post() -> 两个内部端点
#   之后生成的 retrieval/index.json 被 run / replay / recall 反复读,
#   它们一行都不会走到这里。换句话说:本文件是整套装置唯一的联网出口。
#
# 三个「为什么」:
#   1. 为什么不用 requests / openai 之类的库:约束是零新依赖,标准库
#      urllib.request 足够发一个 JSON POST。
#   2. 为什么每个函数都带 poster 参数:测试传一个假的 poster 函数就能
#      完全离线地验证建缓存链路,不用真的开端口、也不用碰凭据。
#   3. 为什么报错只说「端点返回 HTTP <状态码>」这么笼统:HTTPError /
#      URLError 的原始文本可能带上 URL 和请求头;转成自己的短句再用
#      `from None` 掐掉异常链,报错里就不会漏出端点地址和密钥。
# ---------------------------------------------------------------------------
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass

# 六个必需变量,按用途分成 embedding / rerank 两组:
#   *_BASE_URL:端点前缀,代码会再拼 /embeddings 或 /rerank;
#   *_MODEL   :请求体里的模型名,也写进缓存身份(不是密钥,可以打印);
#   *_API_KEY :只进 Authorization 头,绝不写文件。
# 缺哪个就在 from_env() 里报哪个「名字」,不回显任何值。
_VARIABLES = (
    'LLM_EMBED_BASE_URL', 'LLM_EMBED_MODEL', 'LLM_EMBED_API_KEY',
    'LLM_RERANK_BASE_URL', 'LLM_RERANK_MODEL', 'LLM_RERANK_API_KEY',
)
# 一次 HTTP 最多等 60 秒。建索引要对 200 道题逐题调 rerank,单个请求
# 卡死会拖住整批;超时后被 http_post() 转成「端点不可达」并让 --mode index 失败。
_TIMEOUT = 60


@dataclass(frozen=True, repr=False)
class EndpointConfig:
    """两个内部端点的地址 / 模型名 / 密钥;repr 只暴露模型名。

    frozen=True:同一份配置在建索引的全过程中不许被改,免得前半批用 A 模型、
    后半批用 B 模型却写进同一个缓存。
    repr=False:dataclass 自动生成的 __repr__ 会把 6 个字段全打出来,包括地址
    和密钥;关掉它,换成下面只打印两个模型名的自定义 __repr__。
    """

    embed_base: str
    embed_model: str
    embed_api_key: str
    rerank_base: str
    rerank_model: str
    rerank_api_key: str

    @classmethod
    def from_env(cls, env=None) -> 'EndpointConfig':
        """读 6 个 LLM_* 变量,缺哪个只报变量名,不回显任何值。

        env 默认 os.environ(由 run_with_readme.inject() 从 config.local.md 注入);
        测试可以传 dict,完全不碰真实进程环境。
        两个 BASE_URL 都 rstrip('/'):后面 f'{base}/embeddings' 才不会拼出双斜杠。
        """
        source = os.environ if env is None else env
        values = {name: str(source.get(name, '')).strip() for name in _VARIABLES}
        # 空字符串按缺失处理,错误信息里只有变量名(例如「缺少端点配置变量:
        # LLM_EMBED_MODEL」),不会有 URL / 密钥 / 值。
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
        # 日志 / traceback 里能看出用的是哪两个模型就够了;地址和密钥一个字都不出。
        return (f'EndpointConfig(embed_model={self.embed_model!r}, '
                f'rerank_model={self.rerank_model!r})')


def http_post(url: str, payload: dict, api_key: str, timeout: int = _TIMEOUT) -> dict:
    """POST 一个 JSON 对象并返回解析后的 dict;异常里不回显 URL / 密钥。

    poster 的默认实现,也是离线测试唯一要替换的东西:测试传一个签名为
    (url, payload, api_key, timeout) -> dict 的假函数即可。
    返回体必须是 JSON 对象(dict);是数组 / 纯文本 / 乱码一律报错,免得后面的
    .get('data') / .get('results') 在半路上抛难懂的 AttributeError。
    """
    # ensure_ascii=False 让中文题目按 UTF-8 原样发出,不被转成 \\uXXXX;
    # 手写 encode('utf-8') 而不是让 urllib 猜编码。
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
        # 只留状态码(12-08 实测 502、12-09 模型名不符时实测 404),不读响应体,
        # 也不带 exc 自身;`from None` 掐断异常链,traceback 里不出现 URL。
        raise RuntimeError(f'端点返回 HTTP {exc.code}') from None
    except urllib.error.URLError as exc:
        # 只报 reason 的异常类名(如 ConnectionRefusedError),不报 reason 的文本,
        # 因为文本里可能带地址。
        raise RuntimeError(f'端点不可达: {type(exc.reason).__name__}') from None
    try:
        parsed = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError('端点返回体不是 JSON') from None
    if not isinstance(parsed, dict):
        raise ValueError('端点返回体不是 JSON 对象')
    return parsed


def _number(value) -> bool:
    # bool 是 int 的子类,但 True/False 不是向量分量也不是相关性分数;
    # 不排掉的话 float(True)=1.0 会被当成合法数值悄悄写进缓存。
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def embed(config: EndpointConfig, texts, poster=http_post) -> tuple[tuple[float, ...], ...]:
    """批量取 embedding;返回顺序、条数、维度都按入参对齐。

    发 POST <embed_base>/embeddings,请求体 {'model': ..., 'input': [...文本...]},
    读 response['data'][i]['embedding'],返回 tuple[tuple[float,...],...],
    第 i 个向量对应第 i 条文本。空输入直接返回 (),不发请求。
    严格校验是为了让「端点给了半份数据」当场失败、绝不写出半份缓存。
    """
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
        # 每个 embedding 必须是非空数字数组;空向量会让 cosine() 的分母变 0,
        # 向量维度不一致会让 build_index() 的维度检查失去意义。
        if (not isinstance(vector, (list, tuple)) or not vector
                or not all(_number(x) for x in vector)):
            raise ValueError('embedding 字段格式错误')
        vectors.append(tuple(float(x) for x in vector))
    return tuple(vectors)


def rerank(config: EndpointConfig, query: str, documents, poster=http_post) -> tuple[float, ...]:
    """对候选文档精排;按 index 回填分数,缺项 / 重复 / 越界都直接报错。

    发 POST <rerank_base>/rerank,请求体 {'model', 'query', 'documents'};
    返回体 results 是 [{index, relevance_score}, ...],index 指 documents 的下标,
    顺序可能和 documents 不一致。这里按 index 回填成一个与 documents 等长、
    位置一一对应的分数元组,后面 build_index() 才能直接 zip(候选名, 分数) 存档。
    空 documents 直接返回 (),不发请求。
    """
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
    # None 当占位符:填过的位置不是 None,既能查重复也能在最后查有没有漏项。
    scores: list[float | None] = [None] * len(documents)
    for item in results:
        index = item.get('index') if isinstance(item, dict) else None
        score = item.get('relevance_score') if isinstance(item, dict) else None
        # index 必须是 [0, len(documents)) 内的整数(且不是 bool),分数必须是数值,
        # 同一 index 出现两次说明端点返回有重复,一律当作坏数据报错。
        if (not isinstance(index, int) or isinstance(index, bool)
                or index < 0 or index >= len(documents)
                or not _number(score) or scores[index] is not None):
            raise ValueError('rerank 的 index / relevance_score 不合法')
        scores[index] = float(score)
    if any(score is None for score in scores):
        raise ValueError('rerank 的 index 没有覆盖全部候选')
    return tuple(score for score in scores if score is not None)

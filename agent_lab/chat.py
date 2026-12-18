# agent_lab/chat.py
# ---------------------------------------------------------------------------
# 最小「多轮会话」客户端：把整个 messages 数组原样发给 /chat/completions，
# 取回模型这一轮写的一张便条（一行 JSON 动作对象）。
#
# 为什么不直接用 repair_lab.llm.http_complete()：
#   那个函数是把一大段 prompt 包成【单条 user message】发出去的，因为
#   repair_lab 的装置只做单轮 generate / repair。这里模型要看着上一步的
#   观察再决定下一步，所以每轮都得把累积起来的 messages 整体重发一遍。
# 为什么不用 repair_lab.llm.Cassette（磁带）：
#   磁带 key 是「一条固定 prompt + 采样参数」的 sha256，同一 key 永远复用
#   同一条回答。累积会话每轮的 messages 都不一样，套不上这个契约；硬套
#   会把磁带写成一大串互不相同的 key，回放也没意义。所以这里直接走 HTTP。
#
# 一轮的数据流（就这么简单）：
#   messages（system + 题目 + 一串观察）
#     -> JSON POST 到 <base_url>/chat/completions
#     -> 取 body['choices'][0]['message']['content']
#     -> strip 后返回这一行文本
#   便条的 json.loads / 分派 / 报错处理全在 run.py 的循环里，这里不掺和。
#
# 凭据安全：LLMConfig.from_env() 读 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL，
# api_key 只拼进 Authorization 头；不打印、不写文件、不进轨迹。
# ---------------------------------------------------------------------------
from __future__ import annotations

import json
import urllib.request

from repair_lab.llm import LLMConfig


class Truncated(RuntimeError):
    """finish_reason == 'length'：模型这一轮没把便条写完整。

    半截 JSON 是解析不出来的，所以宁可当异常抛出去，让循环记一行、
    把报错类型念回给模型，也不把残缺文本伪装成一次正常回答。
    继承 RuntimeError 是为了和「空 content」共用同一套报错处理。
    """


def chat(messages: list[dict], *, config=None, opener=None) -> str:
    """发整段会话，返回模型这一轮的便条文本（一行 JSON 动作对象）。

    messages 就是标准 OpenAI 格式：[{'role': ..., 'content': ...}, ...]。
    每轮调用都把当前完整的 messages 发过去 —— HTTP 本身无状态，
    服务端不会替我们记住上一轮说了什么，「多轮」是靠重发整个数组实现的。

    config 默认由 LLMConfig.from_env() 现取（读三个 LLM_* 环境变量）；
    opener 是给测试用的注入口，传个假的 urlopen 就能完全离线验证。
    """
    config = config or LLMConfig.from_env()
    # 请求体里这几项按本轮约定钉死，不从环境变量读、也不让模型改：
    #   temperature 0.0 尽量让输出可复现；
    #   max_tokens 8192 给写 SQL 留够长度；
    #   chat_template_kwargs.enable_thinking=False 关掉 Qwen3 的 thinking，
    #   否则 reasoning 可能把 token 吃光，content 变成 null（下面会当场报错）；
    #   stream=False 我们要一次性拿完整回答，不处理流式分片。
    # messages 原样放进去，不在这里拼接、截断或改写历史。
    payload = {
        'model': config.model,
        'messages': messages,
        'temperature': 0.0,
        'top_p': 1.0,
        'max_tokens': 8192,
        'stream': False,
        'chat_template_kwargs': {'enable_thinking': False},
    }
    # 和 repair_lab.llm.http_complete 一样用标准库 urllib，零新依赖；
    # 中文靠 ensure_ascii=False + 手写 encode('utf-8')，不让 urllib 猜编码。
    request = urllib.request.Request(
        config.base_url.rstrip('/') + '/chat/completions',
        data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        headers={'Content-Type': 'application/json',
                 'Authorization': 'Bearer ' + config.api_key},
        method='POST',
    )
    # 本地 32B 模型生成一版 SQL 可能要几十秒，超时给宽一点（300 秒）。
    open_url = opener or urllib.request.urlopen
    response = open_url(request, timeout=300)
    try:
        body = json.loads(response.read().decode('utf-8'))
    finally:
        # 不管解析成功失败都关掉响应对象，避免长循环里连接泄漏。
        close = getattr(response, 'close', None)
        if close is not None:
            close()
    choice = body['choices'][0]
    content = (choice.get('message') or {}).get('content')
    # 先判截断：finish_reason == 'length' 说明是 max_tokens 用完了，
    # 此时就算 content 有内容也是半句话，不能当便条用。
    if choice.get('finish_reason') == 'length':
        raise Truncated('模型输出被截断 (finish_reason=length)')
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError(f'LLM 返回空 content (finish_reason={choice.get("finish_reason")})')
    # 只去掉首尾空白；不剥 Markdown 代码块、不修 JSON —— 模型写坏了就是
    # 写坏了，交给循环记一行「报错类型: json.JSONDecodeError」念回给它。
    return content.strip()

# repair_lab/llm.py
# ---------------------------------------------------------------------------
# 全部 LLM 调用都收敛到 complete(prompt) -> str 这一个缝。
# record 模式把每次调用写成一行 JSONL 磁带;replay 模式只查磁带,
# 不碰网络、不需要 API key。改了 prompt / case / model / 温度就会换 key,
# 回放时立刻报 CassetteMiss,逼你重新录制,而不是悄悄用旧答案。
#
# 只用标准库 urllib,不新增依赖;凭据只在 HTTP 头里出现,从不落盘。
#
# 一句话理解磁带:每次调用先按「调用身份」算一个 sha256 key,
#   - record:key 没见过 -> 真调 LLM -> 把 {key, call, response} 追加到 JSONL;
#   - replay:key 必须能查到,查不到就失败退出(严格 hash,不模糊匹配)。
# 同一个 run 里 A/B/C 共用一份磁带,generate 的 key 不含 config,
# 所以三种配置必然从同一条 generate 回答(同一条起始 SQL)出发。
# ---------------------------------------------------------------------------
from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from dataclasses import dataclass
from pathlib import Path


class CassetteMiss(RuntimeError):
    """回放时找不到对应调用(通常是 prompt 或采样参数被改过)。

    也可能是磁带文件不存在/为空/某行不是合法 JSON。CLI 会把它转成
    stderr 里的「回放失败」并以退出码 1 结束,而不是拿旧答案凑数。
    """


class CassetteConflict(RuntimeError):
    """同一个 key 出现了两条不同的回应,磁带不可信。

    正常录制不会出现这种情况(key 相同会直接复用内存里的旧回答);
    一般是有人手工编辑磁带,或两轮录制把不一致的答案混进了同一份文件。
    """


@dataclass(frozen=True)
class Call:
    """一次 LLM 调用的完整身份。generate 的 config 恒为 None,所以 A/B/C 共用。

    frozen=True:调用身份不该被中途改写,否则算出来的 key 和写进磁带的
    call 字段会不一致。这里不存 model / temperature,它们属于 LLMConfig,
    由 Cassette.key() 一起参与 hash。
    """

    role: str                    # 'generate' | 'repair'
    config: str | None           # 'A' | 'B' | 'C' | None(generate 时恒为 None)
    case_id: str                # 哪条评测题,保证不同 case 不串答案
    round: int                  # 第几轮编译(1 = generate,2/3 = repair)
    prompt: str                 # 完整 prompt 文本,参与 hash,也写进磁带供人审阅


@dataclass(frozen=True)
class LLMConfig:
    """端点与采样参数。replay 时 base_url / api_key 留空即可。

    record 模式:前三项由环境变量(或测试注入)提供,缺一不可;
    replay 模式:config_from_cassette() 只恢复 model / temperature /
    top_p / max_tokens,端点和密钥故意留空字符串,确保离线回放既不需要
    凭据,也没有「不小心联网」的路径。
    """

    base_url: str = ''           # OpenAI 兼容端点,例如 http://host/v1(尾部 / 会被去掉)
    api_key: str = ''            # 只进 Authorization 头,绝不写进磁带 / trace / 日志
    model: str = ''              # 参与磁带 key;换了模型必须重新录制
    temperature: float = 0.0     # 参与磁带 key;默认 0.0 尽量让输出可复现
    top_p: float = 1.0           # 固定默认值,不参与 key
    max_tokens: int = 1024       # 可由 LLM_MAX_TOKENS 调整,不参与 key
    disable_thinking: bool = False  # vLLM/Qwen3 专属开关,不参与 key

    @classmethod
    def from_env(cls, env=None) -> 'LLMConfig':
        """从环境变量构造 record 模式用的配置,缺必需变量就报错。

        env 参数主要是为了测试:传一个 dict 就能不碰真实 os.environ。
        必需:LLM_BASE_URL / LLM_API_KEY / LLM_MODEL;
        可选:LLM_TEMPERATURE(0.0)、LLM_MAX_TOKENS(1024)、
             LLM_DISABLE_THINKING(默认关,1/true/yes/on 开)。后两项是
             「本次运行怎么问模型」的参数,不进磁带 key,但会记进磁带的
             call 字段供回看,所以换配置要换 run-id 重新录制。
        base_url 去掉尾部斜杠,因为 http_complete() 会统一拼 '/chat/completions',
        否则可能出现 'v1//chat/completions'。
        """
        env = os.environ if env is None else env
        required = ('LLM_BASE_URL', 'LLM_API_KEY', 'LLM_MODEL')
        missing = [name for name in required if not env.get(name)]
        if missing:
            raise ValueError('缺少环境变量: ' + ', '.join(missing))
        return cls(
            base_url=env['LLM_BASE_URL'].rstrip('/'),
            api_key=env['LLM_API_KEY'],
            model=env['LLM_MODEL'],
            temperature=float(env.get('LLM_TEMPERATURE', '0.0')),
            max_tokens=int(env.get('LLM_MAX_TOKENS', '1024')),
            disable_thinking=env.get('LLM_DISABLE_THINKING', '').strip().lower()
                             in ('1', 'true', 'yes', 'on'),
        )


def sha256_text(text: str) -> str:
    """对一段文本取 sha256 十六进制串,统一按 UTF-8 编码。"""
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _canonical(obj) -> str:
    """把 dict 序列化成「规范 JSON」用于算 key。

    sort_keys=True:键顺序固定;separators=(',', ':'):不带多余空格;
    ensure_ascii=False:中文按原文编码,不转成 Unicode 转义序列。三者缺一个,
    同一份调用就可能在两次运行里算出不同 hash,回放就会莫名失败。
    """
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def read_entries(path: Path | str) -> list[dict]:
    """读取 JSONL 磁带,忽略空行;格式错误按 CassetteMiss 报出。

    磁带是纯文本、每行一个 JSON 对象,方便人工审阅/改写。
    每行至少要有 key / call / response 三个字段,否则不信任它。
    文件不存在时返回 []:record 模式第一次运行就是这种情况。
    """
    file = Path(path)
    if not file.exists():
        return []
    entries = []
    for number, line in enumerate(file.read_text(encoding='utf-8').splitlines(), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            raise CassetteMiss(f'磁带第 {number} 行不是合法 JSON: {exc}') from exc
        if not all(key in entry for key in ('key', 'call', 'response')):
            raise CassetteMiss(f'磁带第 {number} 行缺少 key / call / response')
        entries.append(entry)
    return entries


def config_from_cassette(path: Path | str) -> LLMConfig:
    """从磁带恢复 model / temperature,让离线回放完全不需要环境变量。

    为什么要恢复:model / temperature 是磁带 key 的一部分。回放时如果
    从环境变量里读到一个不同的模型,算出的 key 就对不上;所以回放必须
    用「录制当时」的采样参数才能命中磁带。
    一致性检查:整份磁带只允许一个 model、一个 temperature,缺字段或出现
    多个值都抛 CassetteConflict(说明磁带被混拼过,回放结果不可信)。
    top_p / max_tokens 取第一行记录的值,老磁带没有这两个字段时用默认 1.0/1024。
    base_url / api_key 不返回(保持空字符串),这是「replay 不联网」的保证。
    """
    entries = read_entries(path)
    if not entries:
        raise CassetteMiss(f'磁带为空或不存在: {path}')
    models = {e['call'].get('model') for e in entries}
    temperatures = {e['call'].get('temperature') for e in entries}
    if len(models) != 1 or len(temperatures) != 1 or None in models or None in temperatures:
        raise CassetteConflict('磁带里出现了不一致的 model / temperature')
    first = entries[0]['call']
    return LLMConfig(
        model=first['model'],
        temperature=first['temperature'],
        top_p=first.get('top_p', 1.0),
        max_tokens=first.get('max_tokens', 1024),
        disable_thinking=first.get('disable_thinking', False),
    )


class Cassette:
    """一个 run 共用一份磁带;key 相同的调用永远拿到同一份 response。

    mode='record':命中已有 key 就直接返回旧回答(不重复调用 LLM),
                  没命中才调 live / HTTP,然后追加一行到 JSONL;
    mode='replay':只查内存里的 _entries,查不到抛 CassetteMiss,
                  全程不构造 HTTP 请求、不看 api_key。
    live 是测试/演示用的注入函数 prompt -> str;传了它就不走真实 HTTP,
    cassettes/demo.jsonl 正是用这种脚本化 live 录出来的(不是真实 LLM 输出)。
    """

    def __init__(self, path: Path | str, config: LLMConfig, *,
                 mode: str = 'replay', live=None):
        if mode not in ('record', 'replay'):
            raise ValueError(f'unknown cassette mode: {mode}')
        self.path = Path(path)
        self.config = config
        self.mode = mode
        self._live = live
        # 磁带在内存里的形态就是 {key: response};重复的同 key 同回答
        # 只是覆盖成同一个值,同 key 不同回答则说明磁带自相矛盾。
        self._entries: dict[str, str] = {}
        for entry in read_entries(self.path):
            key, response = entry['key'], entry['response']
            if key in self._entries and self._entries[key] != response:
                raise CassetteConflict(f'磁带里 key {key} 有两条不同的回应')
            self._entries[key] = response

    def key(self, call: Call) -> str:
        """按「调用身份」算 sha256,作为磁带的主键。

        进 key 的字段:role / config / case_id / round / prompt / model /
        temperature —— 也就是任何会改变 LLM 输入或输出分布的东西。
        generate 阶段不看 config:三种反馈配置必须从同一条 SQL 起步。
        不进 key 的:api_key、base_url、时间戳(否则凭据会落盘、产物也无法
        逐字节复现);top_p / max_tokens、--emit / --dialect / --rounds 也
        不进 key —— 这些是已知边界,改变它们 trace 会变但回放仍会成功,
        做对比实验时必须固定,详见 repair_lab/README.md。
        """
        # generate 阶段不看 config:三种反馈配置必须从同一条 SQL 起步。
        payload = {
            'role': call.role,
            'config': None if call.role == 'generate' else call.config,
            'case_id': call.case_id,
            'round': call.round,
            'prompt': call.prompt,
            'model': self.config.model,
            'temperature': self.config.temperature,
        }
        return hashlib.sha256(_canonical(payload).encode('utf-8')).hexdigest()

    def complete(self, call: Call) -> str:
        """整个装置唯一的 LLM 调用入口:输入调用身份,输出回答文本。

        replay 分支:查不到 key 立刻抛 CassetteMiss,提示「prompt、case、
        model 或温度可能被改过,请重新录制」;这是 D6 的严格性要求,
        宁可失败也不悄悄复用语义相近的旧答案。
        record 分支:先看内存里有没有同 key 的旧回答(A/B/C 的 generate
        就会命中),有就复用;没有才真调 LLM,并立刻把结果追加到磁带,
        保证「先落盘再返回」——中途崩了也不会丢掉已经花过钱的回答。
        """
        key = self.key(call)
        if self.mode == 'replay':
            if key not in self._entries:
                raise CassetteMiss(
                    f'回放失败: 找不到 key {key} ({call.role}/{call.case_id}/round {call.round})。'
                    'prompt、case、model 或温度可能被改过,请重新录制磁带。')
            return self._entries[key]

        if key in self._entries:
            return self._entries[key]
        response = self._call_live(call.prompt)
        self._append(key, call, response)
        self._entries[key] = response
        return response

    def _call_live(self, prompt: str) -> str:
        """record 模式下真正取回答的地方,优先级:注入的 live > 真实 HTTP。

        live 让测试与 demo 完全离线;没注入时才要求环境变量里的端点/密钥,
        缺了就报错,避免「以为在录制、其实什么都没调」的静默失败。
        """
        if self._live is not None:
            return self._live(prompt)
        if not self.config.api_key or not self.config.base_url:
            raise RuntimeError('record 模式需要 LLM_BASE_URL / LLM_API_KEY,或注入 live')
        return http_complete(prompt, self.config)

    def _append(self, key: str, call: Call, response: str) -> None:
        """把一次调用追加成一行 JSONL:只写调用信息 + 回答,绝不写凭据。

        call 字段里记 role/config/case_id/round、采样参数、prompt_sha256
        和完整 prompt:前半用于人工核对身份,prompt 用于审阅「当时到底问了
        什么」。generate 的 config 同样强制写成 None,和 key() 保持一致。
        没有 base_url、api_key、时间戳:磁带里出现这些就会污染可复现性,
        也有泄漏凭据的风险。
        sort_keys=True + ensure_ascii=False 让每行稳定且中文可读;
        newline 参数强制 LF,避免 Windows 上写出 CRLF 导致哈希抖动。
        """
        entry = {
            'key': key,
            'call': {
                'role': call.role,
                'config': None if call.role == 'generate' else call.config,
                'case_id': call.case_id,
                'round': call.round,
                'model': self.config.model,
                'temperature': self.config.temperature,
                'top_p': self.config.top_p,
                'max_tokens': self.config.max_tokens,
                'disable_thinking': self.config.disable_thinking,
                'prompt_sha256': sha256_text(call.prompt),
                'prompt': call.prompt,
            },
            'response': response,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open('a', encoding='utf-8', newline='\n') as file:
            file.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + '\n')


def http_complete(prompt: str, config: LLMConfig, *, opener=None) -> str:
    """向 OpenAI 兼容的 /chat/completions 发一次单轮请求,只返回文本。

    opener 可注入(测试里塞一个假的 urlopen),默认用标准库
    urllib.request.urlopen,因此零新增依赖。
    请求体:model、单条 user message、temperature / top_p / max_tokens、
    stream=False;装置只做单轮 generate / repair,不做多轮会话。
    api_key 只出现在 Authorization 头的 'Bearer ' 后面,不进请求体、
    不进磁带、不进 trace;finally 里关闭响应对象。
    vLLM 上的 Qwen3 默认开 thinking,reasoning 可能把 max_tokens 吃光,
    这时 message.content 会是 null。disable_thinking=True 时加一个厂商
    专属字段关掉它;默认不带,普通 OpenAI 兼容端点不受影响。
    content 不是非空字符串就当场抛 RuntimeError(带上 finish_reason 与
    token 数):绝不能把 null 写进磁带,再让 extract_sql 在后面崩掉。
    """
    opener = opener or urllib.request.urlopen
    payload = {
        'model': config.model,
        'messages': [{'role': 'user', 'content': prompt}],
        'temperature': config.temperature,
        'top_p': config.top_p,
        'max_tokens': config.max_tokens,
        'stream': False,
    }
    if config.disable_thinking:
        payload['chat_template_kwargs'] = {'enable_thinking': False}
    request = urllib.request.Request(
        config.base_url.rstrip('/') + '/chat/completions',
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json',
                 'Authorization': 'Bearer ' + config.api_key},
        method='POST',
    )
    response = opener(request)
    try:
        body = json.loads(response.read().decode('utf-8'))
    finally:
        close = getattr(response, 'close', None)
        if close is not None:
            close()
    choice = body['choices'][0]
    content = (choice.get('message') or {}).get('content')
    if not isinstance(content, str) or not content.strip():
        usage = body.get('usage') or {}
        raise RuntimeError(
            f'LLM 返回空 content (finish_reason={choice.get("finish_reason")}, '
            f'completion_tokens={usage.get("completion_tokens")});'
            ' 可能被 thinking 耗尽,请调大 LLM_MAX_TOKENS 或设置 LLM_DISABLE_THINKING=1')
    return content

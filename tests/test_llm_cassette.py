# tests/test_llm_cassette.py
# ---------------------------------------------------------------------------
# 迭代 2 新增测试:llm.py 的 JSONL 磁带(record / replay)、严格 key、
# 冲突检测、凭据隔离,以及唯一的真实 HTTP 适配器 http_complete()。
# 全部离线:录制时用 live=lambda 注入脚本回答,回放时把 urlopen 换成
# 一调就炸的函数,以此证明「replay 不联网」。SECRET 是故意放进去的假
# 口令,用来扫描磁带文本里有没有把它写进去。
# ---------------------------------------------------------------------------
import json
from pathlib import Path

import pytest

import repair_lab.llm as llm
from repair_lab.llm import (
    Call,
    Cassette,
    CassetteConflict,
    CassetteMiss,
    LLMConfig,
    config_from_cassette,
    http_complete,
)

PROMPT = '请生成 SQL: 查询 orders 的金额'
SECRET = 'SECRET_KEY_SHOULD_NEVER_BE_PERSISTED'


def cfg(**kwargs):
    """造一份 record 用的 LLMConfig:带假端点、假密钥、固定模型/温度;
    需要改哪一项就用 kwargs 覆盖。"""
    values = dict(base_url='http://example.invalid/v1', api_key=SECRET,
                  model='test-model', temperature=0.0)
    values.update(kwargs)
    return LLMConfig(**values)


def call(**kwargs):
    """造一次默认 generate 调用;需要改成 repair / 换 prompt / 换轮次时
    用 kwargs 覆盖,这样每条测试只写差异部分。"""
    values = dict(role='generate', config=None, case_id='q1', round=1, prompt=PROMPT)
    values.update(kwargs)
    return Call(**values)


def test_record_then_replay_returns_the_same_response(tmp_path):
    # 最基本的链路:record 写一行,replay 只查这一行,拿到的回答必须一样。
    path = tmp_path / 'cassette.jsonl'
    record = Cassette(path, cfg(), mode='record', live=lambda prompt: 'SELECT amt FROM orders')
    assert record.complete(call()) == 'SELECT amt FROM orders'

    replay = Cassette(path, config_from_cassette(path), mode='replay')
    assert replay.complete(call()) == 'SELECT amt FROM orders'


def test_identical_key_is_reused_without_a_second_llm_call(tmp_path):
    # 同一个 key 问两次:live 只能被调用一次,磁带也只能有一行。
    # 这正是 A/B/C 共用一次 generate 的实现基础。
    path = tmp_path / 'cassette.jsonl'
    prompts = []

    def live(prompt):
        prompts.append(prompt)
        return 'SELECT amt FROM orders'

    record = Cassette(path, cfg(), mode='record', live=live)
    assert record.complete(call()) == record.complete(call())

    assert prompts == [PROMPT]
    assert len(path.read_text(encoding='utf-8').strip().splitlines()) == 1


def test_generate_key_ignores_the_feedback_config(tmp_path):
    # generate 阶段的 key 不含 config:把 config 从 None 换成 'C',
    # 算出来的 key 必须相同,三种配置才能保证从同一条 SQL 起步。
    record = Cassette(tmp_path / 'cassette.jsonl', cfg(), mode='record', live=lambda p: 'ok')

    assert record.key(call(role='generate', config=None)) == record.key(call(role='generate', config='C'))


def test_replay_raises_cassette_miss_when_prompt_changes(tmp_path):
    # 严格 hash:prompt 只多一个空格,key 就变了,回放必须抛 CassetteMiss
    # 并提示「回放失败」,而不是模糊匹配到旧答案。
    path = tmp_path / 'cassette.jsonl'
    Cassette(path, cfg(), mode='record', live=lambda p: 'ok').complete(call())

    replay = Cassette(path, config_from_cassette(path), mode='replay')
    with pytest.raises(CassetteMiss, match='回放失败'):
        replay.complete(call(prompt=PROMPT + ' ' ))


def test_replay_never_touches_the_network(monkeypatch, tmp_path):
    # 把 urlopen 换成「一调用就 AssertionError」的函数,回放仍要成功;
    # 这条用例证明离线回放不依赖网络、也不需要 API key。
    path = tmp_path / 'cassette.jsonl'
    Cassette(path, cfg(), mode='record', live=lambda p: 'SELECT amt FROM orders').complete(call())

    def forbidden(*args, **kwargs):
        raise AssertionError('replay 不应访问网络')

    monkeypatch.setattr(llm.urllib.request, 'urlopen', forbidden)
    replay = Cassette(path, config_from_cassette(path), mode='replay')
    assert replay.complete(call()) == 'SELECT amt FROM orders'


def test_cassette_never_persists_credentials(tmp_path):
    # 磁带里既不能有假口令,也不能有端点域名;同时核对写入的字段:
    # 完整 prompt、prompt 的 sha256、model / temperature、回答本身。
    path = tmp_path / 'cassette.jsonl'
    Cassette(path, cfg(), mode='record', live=lambda p: 'ok').complete(call())

    text = path.read_text(encoding='utf-8')
    assert SECRET not in text
    assert 'example.invalid' not in text
    entry = json.loads(text.strip().splitlines()[0])
    assert entry['call']['prompt'] == PROMPT
    assert entry['call']['prompt_sha256'] == llm.sha256_text(PROMPT)
    assert entry['call']['model'] == 'test-model'
    assert entry['call']['temperature'] == 0.0
    assert entry['response'] == 'ok'


def test_duplicate_key_with_conflicting_response_is_rejected(tmp_path):
    # 手工造一份「同 key 两个不同回答」的磁带,构造 Cassette 时就要抛
    # CassetteConflict,不让这种不可信的磁带参与实验。
    path = tmp_path / 'cassette.jsonl'
    lines = [
        {'key': 'k1', 'call': {'model': 'test-model', 'temperature': 0.0}, 'response': 'A'},
        {'key': 'k1', 'call': {'model': 'test-model', 'temperature': 0.0}, 'response': 'B'},
    ]
    path.write_text('\n'.join(json.dumps(x) for x in lines) + '\n', encoding='utf-8')

    with pytest.raises(CassetteConflict, match='k1'):
        Cassette(path, cfg(), mode='replay')


def test_config_from_cassette_has_no_credentials(tmp_path):
    # 从磁带恢复出来的配置只有 model / temperature(这里换成 m-9 / 0.25),
    # base_url 与 api_key 必须是空字符串:回放不需要、也不该持有凭据。
    path = tmp_path / 'cassette.jsonl'
    Cassette(path, cfg(model='m-9', temperature=0.25), mode='record', live=lambda p: 'ok').complete(call())

    recovered = config_from_cassette(path)
    assert (recovered.model, recovered.temperature) == ('m-9', 0.25)
    assert recovered.api_key == '' and recovered.base_url == ''


def test_config_from_env_reads_environment_only(monkeypatch):
    # from_env() 读三个必需变量 + 可选温度;base_url 尾部的 '/' 要去掉,
    # 因为 http_complete() 会统一拼 '/chat/completions'。
    monkeypatch.setenv('LLM_BASE_URL', 'http://example.invalid/v1/')
    monkeypatch.setenv('LLM_API_KEY', 'KEY')
    monkeypatch.setenv('LLM_MODEL', 'Qwen')
    monkeypatch.setenv('LLM_TEMPERATURE', '0.2')

    config = LLMConfig.from_env()
    assert config.base_url == 'http://example.invalid/v1'
    assert config.api_key == 'KEY'
    assert config.model == 'Qwen'
    assert config.temperature == 0.2


def test_config_from_env_requires_the_three_required_variables(monkeypatch):
    # 三个必需变量全删掉后要报缺 LLM_BASE_URL(错误信息里明确列出缺谁),
    # 避免「以为在录制、其实什么都没调」的静默失败。
    for key in ('LLM_BASE_URL', 'LLM_API_KEY', 'LLM_MODEL'):
        monkeypatch.delenv(key, raising=False)

    with pytest.raises(ValueError, match='LLM_BASE_URL'):
        LLMConfig.from_env()


def test_http_complete_posts_one_openai_compatible_request(monkeypatch):
    # 用假的 urlopen 捕获请求:核对 URL、Authorization 头、请求体里的
    # model / messages / temperature,并确认能从响应里取出回答文本。
    captured = {}

    class FakeResponse:
        """模拟 urlopen 的返回对象:给一段 OpenAI 格式的 JSON,并带 close()。"""
        def read(self):
            return json.dumps({'choices': [{'message': {'content': 'SELECT 1'}}]}).encode('utf-8')

        def close(self):
            pass

    def fake_urlopen(request, timeout=None):
        captured['url'] = request.full_url
        captured['auth'] = request.get_header('Authorization')
        captured['body'] = json.loads(request.data.decode('utf-8'))
        return FakeResponse()

    monkeypatch.setattr(llm.urllib.request, 'urlopen', fake_urlopen)
    assert http_complete('PROMPT', cfg()) == 'SELECT 1'

    assert captured['url'] == 'http://example.invalid/v1/chat/completions'
    assert captured['auth'] == 'Bearer ' + SECRET
    assert captured['body']['model'] == 'test-model'
    assert captured['body']['messages'] == [{'role': 'user', 'content': 'PROMPT'}]
    assert captured['body']['temperature'] == 0.0


class _FakeResponse:
    """按传入的 OpenAI 响应 dict 返回 JSON,并带 close()。"""

    def __init__(self, body):
        self._body = body

    def read(self):
        return json.dumps(self._body).encode('utf-8')

    def close(self):
        pass


def _capture_urlopen(monkeypatch, body):
    """把 urlopen 换成捕获请求体的假实现,返回可检查的 dict。"""
    captured = {}

    def fake_urlopen(request, timeout=None):
        captured['body'] = json.loads(request.data.decode('utf-8'))
        return _FakeResponse(body)

    monkeypatch.setattr(llm.urllib.request, 'urlopen', fake_urlopen)
    return captured


def test_env_max_tokens_changes_request_body(monkeypatch):
    # max_tokens 之前写死 1024;Qwen3 开 thinking 时可能被 reasoning 耗尽。
    # 要能从环境调大,且默认值仍是 1024。
    for name in ('LLM_BASE_URL', 'LLM_API_KEY', 'LLM_MODEL'):
        monkeypatch.setenv(name, {'LLM_BASE_URL': 'http://example.invalid/v1',
                                  'LLM_API_KEY': 'KEY', 'LLM_MODEL': 'Qwen'}[name])
    monkeypatch.delenv('LLM_MAX_TOKENS', raising=False)
    captured = _capture_urlopen(monkeypatch, {'choices': [{'message': {'content': 'OK'}}]})
    assert http_complete('PROMPT', LLMConfig.from_env()) == 'OK'
    assert captured['body']['max_tokens'] == 1024

    monkeypatch.setenv('LLM_MAX_TOKENS', '2048')
    assert http_complete('PROMPT', LLMConfig.from_env()) == 'OK'
    assert captured['body']['max_tokens'] == 2048


def test_env_disable_thinking_changes_request_body(monkeypatch):
    # vLLM 上的 Qwen3 默认开 thinking;关闭它要显式带 chat_template_kwargs。
    # 这是可选开关,默认请求体里不能多出这个厂商专属字段。
    for name in ('LLM_BASE_URL', 'LLM_API_KEY', 'LLM_MODEL'):
        monkeypatch.setenv(name, {'LLM_BASE_URL': 'http://example.invalid/v1',
                                  'LLM_API_KEY': 'KEY', 'LLM_MODEL': 'Qwen'}[name])
    monkeypatch.delenv('LLM_DISABLE_THINKING', raising=False)
    captured = _capture_urlopen(monkeypatch, {'choices': [{'message': {'content': 'OK'}}]})
    assert http_complete('PROMPT', LLMConfig.from_env()) == 'OK'
    assert 'chat_template_kwargs' not in captured['body']

    monkeypatch.setenv('LLM_DISABLE_THINKING', '1')
    assert http_complete('PROMPT', LLMConfig.from_env()) == 'OK'
    assert captured['body']['chat_template_kwargs'] == {'enable_thinking': False}


def test_http_complete_rejects_null_content_instead_of_persisting_it(monkeypatch):
    # content 为 null 时必须当场报错;不能把 null 写进磁带,再让 extract_sql
    # 在下一轮以 AttributeError 崩掉,还要留下一条需要手工清理的坏记录。
    _capture_urlopen(monkeypatch, {
        'choices': [{'message': {'content': None, 'reasoning': 'thinking...'},
                     'finish_reason': 'length'}],
        'usage': {'completion_tokens': 1024},
    })
    with pytest.raises(RuntimeError, match='空 content'):
        http_complete('PROMPT', cfg())

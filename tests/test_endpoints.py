# tests/test_endpoints.py
# ---------------------------------------------------------------------------
# 迭代 3 第二步:bgem3 / bge-rerank 端点客户端。全程注入式 poster,不联网。
# ---------------------------------------------------------------------------
import json
import urllib.request

import pytest

from repair_lab.endpoints import EndpointConfig, embed, http_post, rerank

ENV = {
    'LLM_EMBED_BASE_URL': 'http://embed.test/v1',
    'LLM_EMBED_MODEL': 'BAAI/bgem3',
    'LLM_EMBED_API_KEY': 'empty',
    'LLM_RERANK_BASE_URL': 'http://rerank.test/v1',
    'LLM_RERANK_MODEL': 'reranker-v2-m3',
    'LLM_RERANK_API_KEY': 'empty',
}


def test_config_from_env_reads_six_variables_without_exposing_keys():
    config = EndpointConfig.from_env(ENV)
    assert config.embed_base == 'http://embed.test/v1'
    assert config.embed_model == 'BAAI/bgem3'
    assert config.rerank_base == 'http://rerank.test/v1'
    assert config.rerank_model == 'reranker-v2-m3'
    assert 'empty' not in repr(config)
    assert 'api_key' not in repr(config)
    with pytest.raises(ValueError, match='LLM_EMBED_BASE_URL'):
        EndpointConfig.from_env({})


def test_embed_and_rerank_payloads_are_stable():
    config, calls = EndpointConfig.from_env(ENV), []

    def poster(url, payload, api_key, timeout):
        calls.append((url, payload, api_key, timeout))
        if url.endswith('/embeddings'):
            return {'data': [{'embedding': [1.0, 0.0]}, {'embedding': [0.0, 1.0]}]}
        return {'results': [{'index': 0, 'relevance_score': 0.9},
                            {'index': 1, 'relevance_score': 0.1}]}

    assert embed(config, ['a', 'b'], poster=poster) == ((1.0, 0.0), (0.0, 1.0))
    assert rerank(config, 'q', ['x', 'y'], poster=poster) == (0.9, 0.1)
    assert calls[0][0] == 'http://embed.test/v1/embeddings'
    assert calls[0][1] == {'model': 'BAAI/bgem3', 'input': ['a', 'b']}
    assert calls[0][2] == 'empty'
    assert calls[1][0] == 'http://rerank.test/v1/rerank'
    assert calls[1][1] == {'model': 'reranker-v2-m3', 'query': 'q', 'documents': ['x', 'y']}


def test_embed_rejects_short_or_malformed_responses():
    config = EndpointConfig.from_env(ENV)
    with pytest.raises(ValueError, match='embeddings'):
        embed(config, ['a'], poster=lambda *args: {'data': []})
    with pytest.raises(ValueError, match='embedding'):
        embed(config, ['a'], poster=lambda *args: {'data': [{'embedding': 'x'}]})


def test_rerank_rejects_missing_indices_and_duplicates():
    config = EndpointConfig.from_env(ENV)
    with pytest.raises(ValueError, match='index'):
        rerank(config, 'q', ['x', 'y'], poster=lambda *args: {
            'results': [{'index': 0, 'relevance_score': 1.0}]})
    with pytest.raises(ValueError, match='index'):
        rerank(config, 'q', ['x', 'y'], poster=lambda *args: {
            'results': [{'index': 0, 'relevance_score': 1.0},
                        {'index': 0, 'relevance_score': 0.5}]})


def test_http_post_uses_json_body_and_bearer_header(monkeypatch):
    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"ok": true}'

    def fake_urlopen(request, timeout):
        captured['url'] = request.full_url
        captured['body'] = request.data
        captured['headers'] = dict(request.headers)
        captured['timeout'] = timeout
        return Response()

    monkeypatch.setattr(urllib.request, 'urlopen', fake_urlopen)
    assert http_post('http://embed.test/v1/embeddings', {'input': ['a']}, 'token', 7) == {'ok': True}
    assert captured['url'] == 'http://embed.test/v1/embeddings'
    assert json.loads(captured['body']) == {'input': ['a']}
    assert captured['headers']['Authorization'] == 'Bearer token'
    assert captured['headers']['Content-type'] == 'application/json'
    assert captured['timeout'] == 7

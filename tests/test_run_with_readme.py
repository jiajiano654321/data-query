# tests/test_run_with_readme.py
# ---------------------------------------------------------------------------
# record 模式的小入口:从 config.local.md 读「所有」LLM_* 配置行注入环境变量。
# 测试一律用 tmp_path 里的假配置,绝不碰仓库里那份含明文凭据的 config.local.md;
# 假口令 DB_SECRET / FAKE_KEY 只用来断言「没有出现在输出 / 注入结果里」。
# ---------------------------------------------------------------------------
import pytest

from repair_lab import run_with_readme as runner

# 故意混入非 LLM 配置、注释、空行、带引号的值、值里带 '=' 的情况。
FAKE_README = """\
# 本地配置(测试用假值)
SR_CONFIG=host=db;password=DB_SECRET
LLM_BASE_URL=http://example.invalid/v1
LLM_API_KEY="FAKE_KEY=with=equals"
LLM_MODEL=Fake-Model
LLM_MAX_TOKENS=8192
LLM_DISABLE_THINKING=1

LLM_TEMPERATURE=0.2  # 行尾注释
LLM_NOTE
"""

EXPECTED = {
    'LLM_BASE_URL': 'http://example.invalid/v1',
    'LLM_API_KEY': 'FAKE_KEY=with=equals',
    'LLM_MODEL': 'Fake-Model',
    'LLM_MAX_TOKENS': '8192',
    'LLM_DISABLE_THINKING': '1',
    'LLM_TEMPERATURE': '0.2',
}


def _write(tmp_path, text=FAKE_README):
    path = tmp_path / 'config.local.md'
    path.write_text(text, encoding='utf-8')
    return path


def test_parse_reads_every_llm_line_and_ignores_other_config():
    # 「读所有 LLM_*」的核心:新增的可选参数不用改解析代码就能被读到,
    # 而 SR_CONFIG 这类非 LLM 配置一律不进结果。
    assert runner.parse_llm_env(FAKE_README) == EXPECTED


def test_parse_handles_crlf_and_single_quotes():
    text = "LLM_A=1\r\nLLM_B='two'\r\nLLM_C=\r\n"
    assert runner.parse_llm_env(text) == {'LLM_A': '1', 'LLM_B': 'two', 'LLM_C': ''}


def test_parse_ignores_comments_lines_without_equals_and_non_llm_keys():
    text = '# LLM_HIDDEN=1\nSR_CONFIG=secret\nLLM_NOTE\n  LLM_SPACED = 7 \n'
    assert runner.parse_llm_env(text) == {'LLM_SPACED': '7'}


def test_inject_fills_all_llm_keys_and_skips_non_llm_config(tmp_path):
    path, env = _write(tmp_path), {}
    names = runner.inject(path, env)

    assert names == sorted(EXPECTED)
    assert env == EXPECTED
    assert 'SR_CONFIG' not in env and 'DB_SECRET' not in str(env.values())


def test_inject_does_not_override_existing_env_by_default(tmp_path):
    # shell 里临时设的值优先,便于一次实验单独改某个参数而不动配置文件。
    path = _write(tmp_path)
    env = {'LLM_MAX_TOKENS': '4096'}

    runner.inject(path, env)
    assert env['LLM_MAX_TOKENS'] == '4096'
    assert env['LLM_MODEL'] == 'Fake-Model'


def test_inject_override_true_lets_readme_win(tmp_path):
    path = _write(tmp_path)
    env = {'LLM_MAX_TOKENS': '4096'}

    runner.inject(path, env, override=True)
    assert env['LLM_MAX_TOKENS'] == '8192'


def test_inject_missing_file_raises_without_leaking_values(tmp_path):
    with pytest.raises(ValueError, match='找不到配置文件'):
        runner.inject(tmp_path / 'nope.md', {})


def test_inject_without_any_llm_line_raises(tmp_path):
    path = _write(tmp_path, 'SR_CONFIG=host=db;password=DB_SECRET\n')
    with pytest.raises(ValueError, match='LLM_'):
        runner.inject(path, {})


def test_main_forwards_argv_and_prints_only_variable_names(monkeypatch, tmp_path, capsys):
    # 入口只做两件事:注入 + 转调 cli.main();输出里只能有变量名,不能有值。
    monkeypatch.setattr(runner, 'CONFIG', _write(tmp_path))
    captured = {}

    def fake_cli_main(argv):
        captured['argv'] = argv
        return 0

    monkeypatch.setattr(runner, 'cli_main', fake_cli_main)
    env = {}
    assert runner.main(['--mode', 'record', '--run-id', 'x'], env=env) == 0
    assert captured['argv'] == ['--mode', 'record', '--run-id', 'x']

    out = capsys.readouterr().out
    assert 'LLM_MAX_TOKENS' in out and 'LLM_DISABLE_THINKING' in out
    assert 'FAKE_KEY' not in out and 'DB_SECRET' not in out
    assert 'example.invalid' not in out
    assert env['LLM_MAX_TOKENS'] == '8192'

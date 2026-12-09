# tests/test_cli_e2e.py
# ---------------------------------------------------------------------------
# 迭代 2 新增测试:从 CLI 入口跑 record -> replay 的端到端,检查产物布局、
# 逐字节复现、失败路径、凭据隔离、非法 id 拦截,以及 trace.py 的两个
# 落盘工具函数。同样全离线:record 用 scripted_live 注入回答,replay 只查
# 磁带。
# lab 夹具会把 prompts/ 复制到 tmp_path,因为有些用例要故意改坏模板,
# 不能污染仓库里那四份草稿。
# ---------------------------------------------------------------------------
import json
import shutil
from pathlib import Path

import pytest

import repair_lab.llm as llm
from repair_lab.cli import main
from repair_lab.llm import LLMConfig, read_entries
from repair_lab.trace import sha256_tree, write_json

ROOT = Path(__file__).parent.parent
MIN = ROOT / 'tests' / 'fixtures' / 'semantic_min'
PROMPTS = ROOT / 'prompts'
BROKEN = 'SELECT amount FROM orders'
FIXED = 'SELECT amt FROM orders'
# 两条 case,用来验证 A/B/C 目录下各写两个 <case_id>.json。
CASES = [
    {'id': 'q_amount', 'question': '查询 orders 的金额', 'models': ['orders', 'other']},
    {'id': 'q_total', 'question': '查询 orders 的总金额', 'models': ['orders', 'other']},
]


@pytest.fixture
def lab(tmp_path):
    """在临时目录里造一套完整输入:两条 case、复制来的四份模板、
    以及一个空的磁带目录。每条测试独享一份,互不干扰。"""
    cases = tmp_path / 'cases.json'
    cases.write_text(json.dumps(CASES, ensure_ascii=False), encoding='utf-8')
    prompts = tmp_path / 'prompts'
    shutil.copytree(PROMPTS, prompts)
    return {
        'cases': cases,
        'prompts': prompts,
        'cassettes': tmp_path / 'cassettes',
    }


def cli_args(lab, mode, out, *, config='all', run_id='run-1'):
    """拼一组完整命令行参数:固定用小语义层、emit=bare、rounds=3,
    保证和录制时的编译参数一致;差异只由调用方按需覆盖。"""
    return [
        '--mode', mode,
        '--run-id', run_id,
        '--config', config,
        '--cases', str(lab['cases']),
        '--prompts', str(lab['prompts']),
        '--cassettes', str(lab['cassettes']),
        '--out', str(out),
        '--semantic-root', str(MIN),
        '--emit', 'bare',
        '--rounds', '3',
    ]


def scripted_live(prompt):
    """假 LLM:repair prompt 里带 '上一轮 SQL' 就给修好的 SQL,
    generate prompt 则给坏 SQL,于是每个 case 都在第 2 轮修好。"""
    return FIXED if '上一轮 SQL' in prompt else BROKEN


def record(lab, out, **kwargs):
    """跑一次 record:注入 scripted_live 和配置,完全不碰环境变量/网络。"""
    return main(cli_args(lab, 'record', out, **kwargs),
                live=scripted_live, llm_config=LLMConfig(model='demo-model', temperature=0.0))


def replay(lab, out, **kwargs):
    """跑一次 replay:不传 live、不传 llm_config,model/temperature
    由 CLI 自己从磁带恢复,以此验证「离线回放零凭据」。"""
    return main(cli_args(lab, 'replay', out, **kwargs))


def json_files(root):
    """列出一个 run 目录下所有 .json 的相对路径(排序后),
    便于比较两次运行的产物集合。"""
    return sorted(p.relative_to(root).as_posix() for p in root.rglob('*.json'))


def test_write_json_is_byte_stable_and_lf_only(tmp_path):
    # 两个 key 顺序不同的 dict 写出的字节必须完全一样(靠 sort_keys),
    # 而且以 LF 结尾、不含 CRLF —— 这是产物可逐字节对比的基础。
    first, second = tmp_path / 'a.json', tmp_path / 'b.json'
    write_json(first, {'b': 1, 'a': '中文'})
    write_json(second, {'a': '中文', 'b': 1})

    assert first.read_bytes() == second.read_bytes()
    assert first.read_bytes().endswith(b'\n')
    assert b'\r\n' not in first.read_bytes()


def test_sha256_tree_is_deterministic_and_detects_edits(tmp_path):
    # 同一目录两次哈希相同;改掉子目录里一个文件的内容后哈希必须变化,
    # 这样 manifest 里的输入指纹才真的能发现输入被改过。
    tree = tmp_path / 'tree'
    (tree / 'sub').mkdir(parents=True)
    (tree / 'a.txt').write_text('a', encoding='utf-8')
    (tree / 'sub' / 'b.txt').write_text('b', encoding='utf-8')

    before = sha256_tree(tree)
    assert before == sha256_tree(tree)
    (tree / 'sub' / 'b.txt').write_text('c', encoding='utf-8')
    assert sha256_tree(tree) != before


def test_record_then_replay_yields_identical_traces(lab, tmp_path):
    # 端到端核心断言:record 的 per-case trace 与第一次 replay 逐字节一致;
    # 两次独立 replay 的全部产物(含 manifest/summary)也逐字节一致。
    recorded = tmp_path / 'recorded'
    replays = [tmp_path / 'replay1', tmp_path / 'replay2']

    assert record(lab, recorded) == 0
    assert replay(lab, replays[0]) == 0
    assert replay(lab, replays[1]) == 0

    run = 'run-1'
    assert json_files(recorded / run) == json_files(replays[0] / run)
    for relative in json_files(recorded / run):
        if relative.startswith(('A/', 'B/', 'C/')):
            assert (recorded / run / relative).read_bytes() == (replays[0] / run / relative).read_bytes()
    assert (replays[0] / run).joinpath('manifest.json').read_bytes() == \
           (replays[1] / run).joinpath('manifest.json').read_bytes()
    for relative in json_files(replays[0] / run):
        assert (replays[0] / run / relative).read_bytes() == (replays[1] / run / relative).read_bytes()


def test_replay_needs_no_credentials_and_never_opens_network(monkeypatch, lab, tmp_path):
    # 清空三个 LLM 环境变量、把 urlopen 换成一调用就炸的函数,回放仍要
    # 返回 0:证明 replay 既不读凭据也不打开网络。
    for name in ('LLM_BASE_URL', 'LLM_API_KEY', 'LLM_MODEL'):
        monkeypatch.delenv(name, raising=False)

    assert record(lab, tmp_path / 'recorded') == 0

    def forbidden(*args, **kwargs):
        raise AssertionError('replay 不应访问网络')

    monkeypatch.setattr(llm.urllib.request, 'urlopen', forbidden)
    assert replay(lab, tmp_path / 'replayed') == 0


def test_changed_prompt_makes_replay_fail_loudly(lab, tmp_path, capsys):
    # 录完后给 repair_B 模板加一句话:prompt hash 变了 -> 磁带 key 对不上
    # -> 退出码 1 且 stderr 明确写「回放失败」,绝不悄悄复用旧答案。
    assert record(lab, tmp_path / 'recorded') == 0
    repair_b = lab['prompts'] / 'repair_B.txt'
    repair_b.write_text(repair_b.read_text(encoding='utf-8') + '\n请额外输出解释。\n', encoding='utf-8')

    assert replay(lab, tmp_path / 'replayed') == 1
    assert '回放失败' in capsys.readouterr().err


def test_all_configs_write_a_b_c_dirs_with_manifest_and_summary(lab, tmp_path):
    # 核对完整产物形状:A/B/C 三个目录、每目录两个 case 文件;
    # manifest 的字段与四个 64 位输入指纹、且没有 timestamp;
    # summary 只有计数(这里两条 case 都在第 2 轮修好)。
    assert record(lab, tmp_path / 'recorded') == 0
    out = tmp_path / 'replayed'
    assert replay(lab, out) == 0

    run = out / 'run-1'
    assert sorted(p.name for p in run.iterdir() if p.is_dir()) == ['A', 'B', 'C']
    for name in 'ABC':
        assert sorted(p.name for p in (run / name).glob('*.json')) == ['q_amount.json', 'q_total.json']

    manifest = json.loads((run / 'manifest.json').read_text(encoding='utf-8'))
    assert manifest['mode'] == 'replay'
    assert manifest['run_id'] == 'run-1'
    assert manifest['configs'] == ['A', 'B', 'C']
    assert manifest['case_ids'] == ['q_amount', 'q_total']
    assert manifest['model'] == 'demo-model'
    assert manifest['temperature'] == 0.0
    assert manifest['options'] == {'dialect': 'hive', 'emit': 'bare', 'max_rounds': 3}
    assert 'timestamp' not in manifest
    assert all(len(manifest[key]) == 64 for key in (
        'semantic_root_sha256', 'cases_sha256', 'prompts_sha256', 'cassette_sha256'))

    summary = json.loads((run / 'summary.json').read_text(encoding='utf-8'))
    assert set(summary) == {'A', 'B', 'C'}
    assert summary['B'] == {
        'cases': 2,
        'final_ok': 2,
        'ok_at_round': {'1': 0, '2': 2, '3': 0},
        'first_round_errors': 2,
        'failed_cases': [],
    }


def test_single_config_writes_only_that_dir(lab, tmp_path):
    # --config A 时只写 A 目录,manifest 里的 configs 也只有 ['A']。
    assert record(lab, tmp_path / 'recorded', config='A') == 0
    assert replay(lab, tmp_path / 'replayed', config='A') == 0

    run = tmp_path / 'replayed' / 'run-1'
    assert sorted(p.name for p in run.iterdir() if p.is_dir()) == ['A']
    assert json.loads((run / 'manifest.json').read_text(encoding='utf-8'))['configs'] == ['A']


def test_cassette_and_traces_never_contain_credentials(lab, tmp_path):
    # 磁带要确实有内容,但文本里不能出现 api_key / Bearer;所有 trace
    # 里也不能出现 api_key。凭据只能存在于 HTTP 头的构造代码里。
    assert record(lab, tmp_path / 'recorded') == 0

    cassette = lab['cassettes'] / 'run-1.jsonl'
    assert read_entries(cassette)
    assert 'api_key' not in cassette.read_text(encoding='utf-8')
    assert 'Bearer' not in cassette.read_text(encoding='utf-8')
    for path in (tmp_path / 'recorded' / 'run-1').rglob('*.json'):
        assert 'api_key' not in path.read_text(encoding='utf-8')


def test_unsafe_case_id_is_rejected_before_writing_files(lab, tmp_path, capsys):
    # case id 写成 '../escape' 会被当路径拒绝:返回 1、stderr 提示 case id,
    # 而且 A/ 目录根本不该被创建(校验发生在写任何文件之前)。
    lab['cases'].write_text(json.dumps([
        {'id': '../escape', 'question': '问题', 'models': ['orders']},
    ], ensure_ascii=False), encoding='utf-8')

    assert record(lab, tmp_path / 'recorded', config='A') == 1
    assert 'case id' in capsys.readouterr().err
    assert not (tmp_path / 'recorded' / 'run-1' / 'A').exists()


def test_unsafe_run_id_is_rejected(lab, tmp_path, capsys):
    # run_id 同样会拼进路径,'../escape' 必须在拼路径之前被拒绝。
    assert record(lab, tmp_path / 'recorded', run_id='../escape') == 1
    assert 'run_id' in capsys.readouterr().err

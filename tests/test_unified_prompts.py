# tests/test_unified_prompts.py
# ---------------------------------------------------------------------------
# 迭代 2 补录：三份 repair 模板逐字相同,A/B/C 只靠 {feedback} 分叉。
# 旧模板封存在 docs/archive/prompts-2026-12-07/,供旧磁带离线回放；
# 指纹按相对路径算,换个目录放同样的四份文件仍得到同一个 hash。
# ---------------------------------------------------------------------------
from pathlib import Path

from repair_lab.loop import PROMPT_FILES, load_prompts, render_prompt
from repair_lab.trace import sha256_tree

ROOT = Path(__file__).parent.parent
PROMPTS = ROOT / 'prompts'
ARCHIVE = ROOT / 'docs' / 'archive' / 'prompts-2026-12-07'
CONFIGS = ('A', 'B', 'C')
FIRST_LINE = '你上一轮写的模型 SQL 编译失败了。请修复这条 SQL。'
OLD_PROMPTS_SHA256 = 'd276fccd42246af6f9d92327621b5381a75d35cf420f409fba3444e8bbb9ca73'


def test_three_repair_templates_are_byte_identical():
    data = [(PROMPTS / PROMPT_FILES[f'repair_{name}']).read_bytes()
            for name in CONFIGS]
    assert data[0] == data[1] == data[2]
    assert data[0].decode('utf-8').splitlines()[0] == FIRST_LINE


def test_rendered_prompts_differ_only_in_feedback():
    prompts = load_prompts(PROMPTS)
    common = dict(question='Q', schema_context='CTX',
                  sql='SELECT bad FROM t', round=2)
    feedback = {name: f'FB-{name}' for name in CONFIGS}
    rendered = {
        name: render_prompt(prompts[f'repair_{name}'],
                            feedback=feedback[name], **common)
        for name in CONFIGS
    }
    assert len(set(rendered.values())) == 3
    assert len({text.replace(feedback[name], '{feedback}')
                for name, text in rendered.items()}) == 1
    for name in CONFIGS:
        assert rendered[name].count(feedback[name]) == 1


def test_old_templates_are_archived_and_generate_is_unchanged():
    assert sorted(p.name for p in ARCHIVE.iterdir()) == [
        'generate.txt', 'repair_A.txt', 'repair_B.txt', 'repair_C.txt']
    assert sha256_tree(ARCHIVE) == OLD_PROMPTS_SHA256
    assert sha256_tree(PROMPTS) != OLD_PROMPTS_SHA256
    assert (ARCHIVE / 'generate.txt').read_bytes() == (PROMPTS / 'generate.txt').read_bytes()
    for name in CONFIGS:
        filename = PROMPT_FILES[f'repair_{name}']
        assert (ARCHIVE / filename).read_bytes() != (PROMPTS / filename).read_bytes()

# agent_lab/run.py
# ---------------------------------------------------------------------------
# 这个文件 = 「一个循环」+「给人看的打印」。
#
# 最重要的边界：代码里没有步骤表。所谓「7 步轨迹」只是期望看到的形状
# （查候选表 → 看详情 → 写 SQL → 编译 → 改一版 → 编译/跑库 → 收工），
# 不是程序里的流程。程序只做三件事：
#   1) 把工具清单和题目交给模型；
#   2) 每轮拿一张便条 -> json.loads -> dispatch() -> 把结果变成一条观察；
#   3) 把观察追加进 messages 再问模型，直到 type == 'finish' 或走满上限。
# 用哪个工具、按什么顺序、什么时候停，全由模型看着上一步观察自己定。
# 跑偏 / 绕圈都照原样打印，不改 prompt 去追好看结果。
#
# 保险丝 MAX_STEPS = 12：到了就停并打印「达上限」。
# 异常 / 解析失败 / 截断：记一行、把报错类型念回给模型，不重试。
#
# 打印是给这轮交付物看的（长文本截断到 300 字符）；
# agent_lab/trajectory_E2-11.json 存的是每步 action + observation 全文。
# ---------------------------------------------------------------------------
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sql_compiler import compile_sql

from .chat import chat
from .tools import ROOT, ACTIONS, build_context, dispatch

# 只跑这一道题，不跑 198 题、不做尺子/报告/指标统计。
CASE_ID = 'E2-11'
CASES = ROOT / 'cases' / 'es2_official.20261214.json'
TRAJECTORY = Path(__file__).resolve().parent / 'trajectory_E2-11.json'
MAX_STEPS = 12

# system 说明 = 给模型看的「便条格式说明书」：
#   七个动作的名字 + 每个动作的 JSON 形状 + 每次只写一行 JSON 的规矩。
# 故意不写「先做 A 再做 B」之类的建议顺序，也不给题目答案或提示表，
# 否则就变成程序在替模型排动作了。
# 末尾那句 \\n 是让模型把 SQL 里的换行写成 JSON 转义，保证便条是一行。
SYSTEM = """你是一个自己决定下一步的 SQL Agent。每一步只看已有观察，自己选一个动作。
可用动作（7 个），JSON 形状如下：
1. {"type": "select_tables"} —— 返回带排名与分值的候选表清单。
2. {"type": "inspect_table", "table": "<表名>", "detail": "<brief 或 full，可省略>"} —— 省略 detail 或写 full 返回这张表的富信息文本（列名、说明、样本值等）；写 brief 返回轻量骨架（表说明、核心场景、列名、类型、列说明）。
3. {"type": "write_sql", "sql": "<SQL 文本>"} —— 记下当前 SQL，返回「已收下」；SQL 里表名写语义短名。
4. {"type": "compile"} —— 编译当前 SQL，返回 ok / phase / error / hints。
5. {"type": "execute_equiv"} —— 当前 SQL 转译后交给只读 DuckDB，返回执行状态 / 报错。
6. {"type": "finish", "sql": "<最终 SQL>"} —— 结束循环，交出最终 SQL。
7. {"type": "choose_tables", "tables": ["<表名>",...], "reason": "<逐张理由，引题干词或表的说明文字>"} —— 记下选定的语义表名清单与理由（纯记录，不校验、不裁剪，不影响后续动作），返回「已选定 + 清单 + 理由」观察。
每次只输出一行 JSON 动作对象，不要解释、不要 Markdown 代码块；SQL 里的换行用 \\n 转义，保持单行。
"""


def clip(text: str, limit: int = 300) -> str:
    """打印用的截断：长文本只显示前 300 字符，轨迹文件里仍是全文。

    顺手把真实换行替换成可见的 ' \\n ' 标记，让每一步的观察在终端里
    占一行；这只是显示效果，不改变传给模型的观察文本。
    """
    one_line = text.replace('\r', ' ').replace('\n', ' \\n ')
    return one_line if len(one_line) <= limit else one_line[:limit] + ' ...[截断]'


def error_text(exc: Exception) -> str:
    """把异常压成一行「报错类型」，这句会原样念回给模型。

    只对我们自己这几类（ValueError / RuntimeError / KeyError / TypeError）
    附上短说明，比如 unknown model、JSONDecodeError、Truncated；
    HTTP / 网络异常不回显原始文本 —— urllib 的报错可能带 URL 和请求头，
    会把端点地址带进会话和轨迹里。
    """
    name = type(exc).__name__
    detail = ''
    if isinstance(exc, (ValueError, RuntimeError, KeyError, TypeError)):
        detail = str(exc)[:160]
    return f'报错类型: {name}' + (f': {detail}' if detail else '')


def type_of(step: dict) -> str:
    """从一条轨迹记录里取动作名，供「动作序列」那行打印 / 写摘要用。

    解析失败或调用报错的那一轮没有有效 action，记成「报错」，
    这样动作序列如实反映发生过什么，不会把绕圈悄悄抹掉。
    """
    action = step['action']
    return action.get('type', '?') if isinstance(action, dict) else '报错'


def main(argv=None) -> int:
    # Windows 控制台默认可能是 cp936，中文观察里的生僻字会炸 UnicodeEncodeError；
    # 把 stdout 明确设为 utf-8，errors='replace' 兜住极少数编不出来的字符。
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

    # 运行入口只把「跑哪题 / 轨迹写哪」参数化；SYSTEM、循环、动作空间都不动。
    parser = argparse.ArgumentParser(description='跑一道题，把完整轨迹写到指定路径')
    parser.add_argument('--case-id', default=CASE_ID)
    parser.add_argument('--out', type=Path, default=TRAJECTORY)
    args = parser.parse_args(argv)
    case_id, out = args.case_id, args.out

    # ---- 开跑前：取题目、装好工具箱 -----------------------------------------
    cases = json.loads(CASES.read_text(encoding='utf-8'))
    case = next(c for c in cases if c['id'] == case_id)
    question = case['question']
    ctx = build_context(question)      # 只读输入一次性加载，循环里只复用

    # 会话的起点：一条 system 说明书 + 一条写着题目的 user 消息。
    # 之后每轮只追加一条 {'role':'user','content':'观察: <结果>'}；
    # 不追加 assistant 便条 —— 模型靠着这一串观察就能看到自己干过什么，
    # 每轮把整个 messages 数组重发（见 chat.py）。
    messages = [{'role': 'system', 'content': SYSTEM},
                {'role': 'user', 'content': f'题目: {question}\n请输出下一步动作（一行 JSON）。'}]
    steps: list[dict] = []
    print(f'题目({case_id}): {question}')
    print('可用动作: ' + ', '.join(ACTIONS) + f';MAX_STEPS={MAX_STEPS}')

    # ---- 那个循环：一轮 = 一张便条 + 一条观察 ---------------------------------
    for step in range(1, MAX_STEPS + 1):
        print(f'\n=== step {step} ===')
        note, action = None, None      # 先占好位：chat 抛异常时轨迹里记 None
        try:
            # 1) 问模型，拿回一行 JSON 文本；便条原样打印给人看。
            note = chat(messages)
            print('便条: ' + note)
            # 2) 解析。写坏了（多解释、Markdown 代码块、非对象）就抛，
            #    下面统一记一行并把报错类型念回给模型，不重试这一轮。
            action = json.loads(note)
            if not isinstance(action, dict):
                raise ValueError('动作必须是 JSON 对象')
            # 3) 分派。finish 要结束循环，所以在这里单独收口，
            #    其余六个动作交给 tools.dispatch() 调现成函数 / 纯记录。
            if action.get('type') == 'finish':
                ctx.final_sql = action['sql']
                ctx.stop_reason = 'finish'
                observation = '结束循环，返回最终 SQL'
            else:
                observation = dispatch(action, ctx)
        except Exception as exc:  # noqa: BLE001  异常/解析失败/截断记一行，不重试
            line = error_text(exc)
            print('异常: ' + line)
            observation = line
        # 4) 观察打印（截断到 300 字符），但递给模型的是【全文】。
        print('观察: ' + clip(observation))
        messages.append({'role': 'user', 'content': '观察: ' + observation})
        steps.append({'step': step, 'note': note, 'action': action,
                      'observation': observation})
        if ctx.stop_reason == 'finish':
            break
    else:
        # for 正常走完（没 break）说明 12 步用完还没 finish，就是保险丝到了。
        ctx.stop_reason = '达上限'
        print('\n达上限')

    # ---- 收工：用 compile_sql 验一下 finish 带回来的 SQL ----------------------
    # 没 finish 时退而验「当前 SQL」，并在打印里明说这是对当前 SQL 验的，
    # 不假装有一条 finish SQL。
    target_sql = ctx.final_sql if ctx.final_sql is not None else ctx.sql
    check = compile_sql(target_sql, ctx.layer)
    print('\n=== 收工 ===')
    print('总步数: ' + str(len(steps)))
    print('动作序列: ' + ' -> '.join(type_of(s) for s in steps))
    print('finish 的 SQL: ' + (ctx.final_sql if ctx.final_sql is not None else '无（达上限）'))
    print('用 compile_sql 验一下: ok=' + str(check.get('ok'))
          + ('' if check.get('ok') else
             f" phase={check.get('phase')} error={check.get('error')}"))
    if ctx.final_sql is None:
        print('（ok 是对当前 SQL 验的，本次没有 finish）')

    # ---- 落盘完整轨迹 -------------------------------------------------------
    # steps 里每步都存便条、解析出的 action 和观察全文；
    # summary 只是把上面打印过的四件事再写成一个对象，不是新指标。
    # ensure_ascii=False 让中文可读，newline='\n' 避免 Windows 上写出 CRLF。
    payload = {
        'case_id': case_id,
        'question': question,
        'max_steps': MAX_STEPS,
        'steps': steps,
        'summary': {
            'total_steps': len(steps),
            'action_sequence': [type_of(s) for s in steps],
            'finish_sql': ctx.final_sql,
            'compile_ok': check.get('ok'),
            'stop_reason': ctx.stop_reason,
        },
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n',
                   encoding='utf-8', newline='\n')
    print('完整轨迹: ' + out.as_posix())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

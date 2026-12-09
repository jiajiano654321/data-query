# repair_lab/run_with_readme.py
# ---------------------------------------------------------------------------
# record 模式的小入口:从仓库根目录 config.local.md 读「所有」LLM_* 配置行,
# 注入到本进程的 os.environ,再转调 repair_lab.cli.main()。以前录制时是临时
# 脚本只挑三个必需变量,新增的可选配置(LLM_MAX_TOKENS / LLM_DISABLE_THINKING
# 等)得手工补 setenv,容易漏;这里统一按前缀读,以后配置里加任何 LLM_* 行都会
# 自动生效,不用改代码。
#
# 凭据安全:真实配置放在 config.local.md(已由 .gitignore 排除),版本库里只有
# 脱敏模板 config.example.md。本模块只认行首的 LLM_ 前缀,值只在这个进程的
# 内存和 HTTP 头里出现 —— 不打印、不写文件、不进磁带 / trace / manifest。
# 对外只报变量名。模块名沿用历史称呼,配置文件已不再是 readme.md。
#
# 用法(替代 python -m repair_lab.cli 的 record 命令):
#   .venv/Scripts/python.exe -m repair_lab.run_with_readme \
#     --mode record --run-id my-run --config all --cases cases/s2gs_official.json
# replay 不需要凭据,直接用 python -m repair_lab.cli 即可。
# ---------------------------------------------------------------------------
from __future__ import annotations

import os
import sys
from pathlib import Path

from .cli import main as cli_main

# 本地配置在仓库根目录;写成模块级常量,测试可以 monkeypatch 成假文件,
# 免得测试进程把真实明文口令读进来。想用模板或别的路径,给 inject(path=...) 传值。
CONFIG = Path(__file__).resolve().parents[1] / 'config.local.md'


def parse_llm_env(text: str) -> dict[str, str]:
    """从配置文本里取出所有 LLM_*=值 的行,返回 {变量名: 值}。

    规则尽量土:逐行 strip,只认行首就是 LLM_ 且含 '=' 的行(SR_CONFIG 和
    注释一律跳过),按第一个 '=' 切,这样值里带 '=' 也不会被截断;成对引号
    去掉,行尾 ' # 注释' 去掉。空值保留成 '',因为 LLM_DISABLE_THINKING=
    这种「显式留空」和「不写这一行」在 from_env() 里都是关,语义一致。
    值不打印、不记录,调用方只把变量名暴露给外部。
    """
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith('LLM_') or '=' not in line:
            continue
        name, value = (part.strip() for part in line.split('=', 1))
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        elif ' #' in value:
            value = value.split(' #', 1)[0].strip()
        out[name] = value
    return out


def inject(path=None, env=None, *, override: bool = False) -> list[str]:
    """把本地配置的 LLM_* 注入 env,返回实际注入的变量名(只有名字)。

    path 默认 CONFIG(可 monkeypatch),env 默认 os.environ;传一个 dict 就能
    完全离线地测试。默认「已有环境变量优先」:shell 里临时设的某一项能盖过
    配置文件,方便一次实验单独调参数;override=True 时反过来。
    缺文件 / 一行 LLM_* 都没读到就报错,避免「以为注入了、其实一个都没有」
    的静默失败。三个必需变量是否齐全交给 LLMConfig.from_env() 校验,这里不重复。
    """
    target = os.environ if env is None else env
    file = Path(CONFIG if path is None else path)
    if not file.is_file():
        raise ValueError(f'找不到配置文件: {file}')
    values = parse_llm_env(file.read_text(encoding='utf-8'))
    if not values:
        raise ValueError(f'{file.name} 里没有找到任何 LLM_* 配置行')

    names = []
    for name, value in sorted(values.items()):
        if override or name not in target:
            target[name] = value
            names.append(name)
    return names


def main(argv=None, *, env=None) -> int:
    """入口:注入 -> 打印变量名(不打印值) -> 转调 cli.main(argv)。

    env 只给测试用:传 dict 就不碰真实 os.environ。正常运行时 env=None,
    注入的就是本进程环境,cli.py 里的 LLMConfig.from_env() 会直接读到。
    """
    args = list(sys.argv[1:] if argv is None else argv)
    names = inject(env=env)
    print('已从 config.local.md 注入: ' + ', '.join(names))
    return cli_main(args)


if __name__ == '__main__':
    raise SystemExit(main())

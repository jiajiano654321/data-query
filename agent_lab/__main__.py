# agent_lab/__main__.py
# 只做一件事：把 `python -m agent_lab` 转给 run.py 里的 main()。
# 这样不用记 `python -m agent_lab.run` 这种长命令；
# main() 返回 0 表示正常结束，raise SystemExit 把这个退出码交给 shell。
from .run import main

raise SystemExit(main())

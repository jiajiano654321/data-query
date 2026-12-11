"""exec_lab —— 执行等价判据：把 gold SQL 与模型 SQL 都在 DuckDB 上跑一遍比结果。

纯离线、自包含：自带一套人造迷你样本库（data/），只读 case 与盘上 trace 的
末轮 SQL，不调 LLM、不进 prompt / 磁带 key / trace，不 import repair_lab 的
cli / loop / trace / llm，也不碰 sample_lab 的真实抽样库。
"""

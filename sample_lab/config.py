"""抽样参数、路径与源库配置。所有可调参数集中在这里。"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ---- 抽样参数（"仅跑通"口径：尽量小） ----
# 窗口选在题目最密集的区间（清单 38 题用 20261023-20261029），使样本落在多数题目的
# dt BETWEEN 区间内 —— 否则题目查询返回空，对拍无意义。
WINDOW = ("20261023", "20261029")   # dt 分区窗口，闭区间
N_DID = 500                         # 全局设备集大小
PER_TABLE_LIMIT = 20000             # did 键表每表行数上限
DIM_RANDOM_LIMIT = 2000             # 无法做 FK 补全的表，随机取多少行
FK_MAX_VALUES = 3000                # FK 补全时 IN(...) 的取值上限
WORKERS = 4                         # 并发抽取的线程数（各自一条连接）
SYNTH_ROWS = 2000                   # 给 0 行表生成的测试数据行数

# ---- 路径 ----
OUT_DIR = ROOT / "data" / "local_sample"
CSV_DIR = OUT_DIR / "csv"
DB_FILE = OUT_DIR / "aw_hive.duckdb"     # 文件名即 catalog 名，故用 aw_hive
MANIFEST = OUT_DIR / "manifest.json"

SEMANTIC_MODELS = ROOT / "semantic_schema" / "models"
QUESTIONS_MD = ROOT / "200道问题SQL清单-修订.md"

# check 时视为"已知差异"的题号：清单没错，是 DuckDB 比 Hive 严格，不计入失败。
#   Q185：SELECT did, ts, SUM(...) 无 GROUP BY，Hive 非严格模式放行、DuckDB 拒绝。
CHECK_KNOWN_FAIL = {185}

# ---- 合成表里的 join 主键 ----
# 合成维表的主键要和真实事实表对得上（否则 join 恒空）。用真实取值回填，并顺带把类型
# 改成 VARCHAR —— 真实 aoi_id 是字符串且含脏值（如 '860822,425294'），源端 id 是 INT，
# DuckDB 拿 INT 侧去 cast 会直接报错（Hive 是静默转 NULL）。
SYNTH_KEY_HARVEST = {
    # (目标 schema, 目标表, 目标列): (源 schema, 源表, 源列)
    ("final_szlm", "dwd_aoi_info", "id"): ("final_szlm", "dwd_device_history_track_di", "aoi_id"),
}
SYNTH_TYPE_OVERRIDE = {
    ("final_szlm", "dwd_aoi_info", "id"): "VARCHAR",
}

# ---- 目标表来源 ----
# 清单里用到、但不在 models 里的两张表
EXTRA_TABLES = [
    ("aw_hive", "final_szlm", "dim_cell_info"),
    ("aw_hive", "final_szlm", "dim_did_info_kudu"),
]
# 选 did 样本集的锚表（轨迹表，题量最大）
ANCHOR_TABLE = ("aw_hive", "final_szlm", "dwd_device_history_track_di")

# 视为"设备键"的列，用同一个全局 did 集过滤
DID_COLUMNS = ("did", "deviceifa")
# FK 补全时从已抽事实里采集取值的列
JOIN_COLS = (
    "did", "deviceifa", "ip", "aoi_id", "cell_id", "cell", "cell18",
    "bssid", "wifi_bssid", "pkg", "app_id", "appid", "shang_apk",
    "brand", "model", "id",
)


def load_sr_config() -> dict:
    """从 config.local.md 读 SR_CONFIG 字典（仅本地，不入库）。"""
    txt = (ROOT / "config.local.md").read_text(encoding="utf-8")
    m = re.search(r"SR_CONFIG\s*=\s*(\{.*?\})", txt, re.S)
    if not m:
        raise RuntimeError("config.local.md 里找不到 SR_CONFIG")
    return eval(m.group(1))  # 本地可信文件

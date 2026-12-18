"""给 0 行表生成"测试数据"。

结构**照抄源端**（manifest 里的 `duck_columns`，即原表 DESC 结果，不做增删），
值按「列名语义 → 类型」生成，并把日期/国家/月份/设备号等**关键过滤域铺开**
（如 dt 铺满 20260901–20261030、mt 覆盖 202608~202610、did 取自同一批样本设备），
使引用这些表的题目能查到非空结果。

确定性：固定随机种子；日期/国家等按行号轮转，保证每个取值都出现过。
"""
from __future__ import annotations

import csv
import random
import re
from datetime import datetime, timedelta

from . import config

_NUMERIC = {"BIGINT", "INTEGER", "SMALLINT", "TINYINT", "DOUBLE", "FLOAT", "BOOLEAN"}
_RNG = random.Random(20261211)
csv.field_size_limit(1 << 30)       # 原始样本里有超长字段，默认 128KB 上限会炸


def _is_num(typ: str) -> bool:
    return typ in _NUMERIC or typ.startswith("DECIMAL")


# ---- 值域 ----
def _default_dates() -> list[str]:
    """兜底：'YYYYMMDD' 铺满 20260901–20261030。"""
    d0, d1 = datetime(2026, 9, 1), datetime(2026, 10, 30)
    out, d = [], d0
    while d <= d1:
        out.append(d.strftime("%Y%m%d"))
        d += timedelta(days=1)
    return out


def _question_dates() -> list[str]:
    """清单里所有 `BETWEEN 'YYYYMMDD' AND 'YYYYMMDD'` / `= 'YYYYMMDD'` 覆盖到的日期。

    空表往往是被"非样本窗口"的题目查到的（如 20260501、20251023、20260601），
    只铺样本窗口会漏。这里直接按题目用到的窗口铺，保证这些题能查到非空。
    """
    try:
        text = config.QUESTIONS_MD.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return []
    out: set[str] = set()
    for m in re.finditer(r"BETWEEN\s+'(\d{8})'\s+AND\s+'(\d{8})'", text, re.I):
        try:
            d0 = datetime.strptime(m.group(1), "%Y%m%d")
            d1 = datetime.strptime(m.group(2), "%Y%m%d")
        except ValueError:
            continue
        if (d1 - d0).days > 120:          # 防超大区间把池子撑爆
            d1 = d0 + timedelta(days=120)
        d = d0
        while d <= d1:
            out.add(d.strftime("%Y%m%d"))
            d += timedelta(days=1)
    for m in re.finditer(r"=\s*'(\d{8})'", text):
        out.add(m.group(1))
    return sorted(out)


def _question_months(dates: list[str]) -> list[str]:
    """清单里 `mt = 'YYYYMM'` 的字面量 + 日期池里的月份。"""
    out: set[str] = {d[:6] for d in dates}
    try:
        out |= set(re.findall(r"mt\s*=\s*'(\d{6})'", config.QUESTIONS_MD.read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001
        pass
    return sorted(out) or ["202608", "202609", "202610"]


DATES = _question_dates() or _default_dates()
MONTHS = _question_months(DATES)


def _ts_pool() -> list[str]:
    """ISO 时间戳（DuckDB TIMESTAMP 只认 'YYYY-MM-DD HH:MM:SS'）。"""
    out = []
    for d in DATES:
        iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        for h in range(0, 24, 6):
            out.append(f"{iso} {h:02d}:{_RNG.randint(0, 59):02d}:00")
    return out


COUNTRIES = ["中国", "中国", "中国", "印度", "印度", "美国", "印度尼西亚",
             "巴基斯坦", "埃及", "土耳其", "伊拉克", "伊朗", "俄罗斯"]
PROVINCES = ["西藏自治区", "广东省", "北京市", "四川省", "新疆维吾尔自治区",
             "江苏省", "浙江省", "河南省", "云南省", "青海省"]
CITIES = ["拉萨市", "广州市", "北京市", "成都市", "乌鲁木齐市", "南京市",
          "杭州市", "郑州市", "昆明市", "西宁市"]
BRANDS = ["Xiaomi", "OPPO", "vivo", "realme", "Samsung", "HUAWEI",
          "Infinix", "Tecno", "itel", "Apple", "OnePlus", "Honor"]
APPS = ["com.android.chrome", "com.whatsapp", "com.tencent.mm",
        "com.facebook.katana", "org.telegram.messenger", "com.instagram.android",
        "com.zhiliaoapp.musically", "com.tiktok.lite", "com.google.android.youtube"]
MNC = ["00", "01", "03", "07", "11"]
MCC = ["460", "461", "404", "310", "250"]
TYPES = ["gps", "wifi", "cell", "base"]
GENERIC_TOKENS = ["A", "B", "C", "OPEN", "CLOSE", "NORMAL", "HIGH", "LOW"]


def _question_points() -> list[tuple[float, float]]:
    """清单里 ST_DISTANCE_SPHERE(lon, lat, X, Y) 的 (X,Y) 圆心，使距离题能命中。"""
    try:
        text = config.QUESTIONS_MD.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return []
    out = []
    seen = set()
    for m in re.finditer(
            r"ST_DISTANCE_SPHERE\s*\(\s*\S+\s*,\s*\S+\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)",
            text, re.I):
        pt = (float(m.group(2)), float(m.group(1)))          # (lat, lon)
        if pt not in seen:
            seen.add(pt)
            out.append(pt)
    return out


def _q_literals() -> list[str]:
    """清单里的短字符串字面量（如 '政府'、'%社交%'），补给分类列，使 LIKE/比较能命中。"""
    try:
        text = config.QUESTIONS_MD.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return []
    out = set()
    for m in re.finditer(r"'([^'\n]{1,14})'", text):
        s = m.group(1)
        if s.isdigit() or s.startswith("202") or " " in s:
            continue
        if s == "%" or re.search(r"%[YmdHs]", s):     # 日期格式串/裸 %
            continue
        if not any(ch.isalnum() for ch in s) and "%" not in s:
            continue                                  # 纯符号
        out.add(s)
    return sorted(out)


# 经纬度池 = 清单距离题的圆心在前 + 默认点；按「日期块」索引，保证每个 dt 都能配到圆心
_POINTS = (_question_points()
           + [(29.65, 91.13), (39.90, 116.40), (23.13, 113.26), (30.66, 104.06),
              (43.82, 87.62), (51.12, 71.43), (31.23, 121.47), (22.54, 114.06),
              (28.20, 112.98), (34.34, 108.94), (26.65, 106.63), (36.06, 103.83)])
# 分类值池 = 默认 token + 清单字面量（通用兜底）
_CAT_POOL = GENERIC_TOKENS + _q_literals()
# 小分类池 = 清单里的中文短语（行业/场景/品类）；池子小 → 和 dt/国家 的组合更容易撞上
_SMALL_CAT = ([s for s in _q_literals()
               if any("一" <= c <= "鿿" for c in s) and len(s) <= 6]
              or ["政府", "军事", "社交", "教育", "医疗", "金融", "其他"])



def _coerce(v, typ: str):
    """把候选值塞进列类型；冲突时降级，保证 CSV 能被 DuckDB 读取。"""
    if typ == "BOOLEAN":
        return bool(v if isinstance(v, bool) else (hash(str(v)) % 2))
    if _is_num(typ):
        return v if isinstance(v, (int, float)) else abs(hash(str(v))) % 100000
    return "" if v is None else str(v)


def _value(name: str, typ: str, i: int, ctx: dict):
    """按列名语义取值，取不到再按类型兜底。

    分类列用「日期块」索引：dt 每行轮转，country/province/mt 等按 `i // len(dates)`
    递进 —— 这样同一个 dt 会配到各不相同的 country/province，避免两个循环错位导致
    「dt=X 且 country=Y」这类组合一个都不出现。
    """
    n = name.lower()
    d = len(ctx["dates"])
    b = i // d                        # 日期块序号
    keys = ctx.get("keys", {})
    if n in keys and keys[n]:         # 已有真实取值（保证跨表 join 命中）
        return keys[n][i % len(keys[n])]

    if n in ("did", "deviceifa", "device_id", "deviceid", "gid"):
        return ctx["dids"][i % len(ctx["dids"])]
    if n == "dt":
        return ctx["dates"][i % d]
    if n == "mt":
        return MONTHS[b % len(MONTHS)]
    if n in ("day", "date", "stat_date", "statdate", "pd", "cal_date"):
        return ctx["dates"][i % d]
    if n in ("ts", "time", "event_time", "crawl_time", "create_time",
             "update_time", "etl_time", "upload_time", "report_time"):
        return ctx["ts"][i % len(ctx["ts"])]
    if n in ("country", "country_name"):
        return COUNTRIES[b % len(COUNTRIES)]
    if n in ("province", "province_name"):
        return PROVINCES[b % len(PROVINCES)]
    if n in ("city", "city_name"):
        return CITIES[b % len(CITIES)]
    if n in ("lat", "latitude"):
        return round(_POINTS[b % len(_POINTS)][0] + _RNG.uniform(-0.0008, 0.0008), 6)
    if n in ("lon", "lng", "longitude"):
        return round(_POINTS[b % len(_POINTS)][1] + _RNG.uniform(-0.0008, 0.0008), 6)
    if n in ("ip", "client_ip", "server_ip", "ip_addr"):
        return f"{ctx['ipbase'][0]}.{ctx['ipbase'][1]}.{i % 256}.{(i * 7 + 3) % 256}"
    if n in ("bssid", "wifi_bssid"):
        return "aa:bb:cc:%02x:%02x:%02x" % (i % 256, (i * 7) % 256, (i * 13) % 256)
    if n in ("pkg", "package", "app_pkg", "shang_apk", "apk", "p_apk", "app_name", "appname"):
        return _APK_POOL[i % len(_APK_POOL)]
    if n in ("brand", "brand_name"):
        return BRANDS[i % len(BRANDS)]
    if n == "model":
        return BRANDS[i % len(BRANDS)] + "-" + str(1000 + i % 200)
    if n in ("type", "network_type", "net_type", "networktype"):
        return TYPES[b % len(TYPES)]
    if n == "mnc":
        return MNC[i % len(MNC)]
    if n == "mcc":
        return MCC[i % len(MCC)]
    if n in ("industry", "scene", "category", "sec_category", "tag", "label",
             "name", "name_cn", "title", "desc"):
        return _SMALL_CAT[i % len(_SMALL_CAT)]
    if n == "oaid":
        return "oaid%08x" % (i * 2654435761 % (1 << 32))
    if n == "id":
        return i % 5000
    if n in ("aoi_id", "poi_id", "cell", "cell_id", "cell18", "area_id", "geohash",
             "adcode", "lac", "cid"):
        return f"{n[:3].upper()}{i % 10000:05d}"
    if n.endswith("_id") or n in ("app_id", "appid"):
        return i % 5000
    if n in ("cnt", "count", "num", "n", "duration", "times", "frequency",
             "days", "appear_days", "score", "level", "ratio", "value", "amount"):
        return i % 1000

    # ---- 类型兜底 ----
    if _is_num(typ):
        return _RNG.randint(1, 10000)
    if typ == "TIMESTAMP":
        return ctx["ts"][i % len(ctx["ts"])]
    if typ == "DATE":
        return datetime.strptime(ctx["dates"][i % len(ctx["dates"])], "%Y%m%d").strftime("%Y-%m-%d")
    if typ == "BOOLEAN":
        return bool(i % 2)
    return GENERIC_TOKENS[i % len(GENERIC_TOKENS)]


def synth_rows(cols: list[tuple[str, str]], n: int, ctx: dict) -> list[list]:
    """cols: [(name, duck_type), ...]；返回 n 行（外层是行，内层按列序）。"""
    rows = []
    for i in range(n):
        rows.append([_coerce(_value(name, typ, i, ctx), typ) for name, typ in cols])
    return rows


def _ctx(manifest: dict) -> dict:
    ipbase = (_RNG.randint(10, 220), _RNG.randint(0, 255))
    # 真实样本里偶有脏 did（含逗号/引号），塞进整数列会炸 → 过滤掉
    dids = [str(d) for d in (manifest.get("dids") or []) if str(d).strip()
            and not any(ch in str(d) for ch in ',"\n\r\tnull')]
    return {
        "dids": dids or [f"did{i}" for i in range(500)],
        "dates": DATES,
        "ts": _ts_pool(),
        "ipbase": ipbase,
    }


def _regex_tokens() -> list[str]:
    """清单里 `REGEXP 'a|b|c'` 的候选词（如 Q35 的 badam|nur|izdax…），补给包名类列。"""
    try:
        text = config.QUESTIONS_MD.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        return []
    out = []
    for m in re.finditer(r"REGEXP\s+'([^'\n]+)'", text, re.I):
        for tok in re.split(r"[|()\[\]^$.*+?\\]", m.group(1)):
            tok = tok.strip().strip("%")
            if tok and tok not in out and len(tok) <= 24:
                out.append(tok)
    return out


_REGEX_TOKENS = _regex_tokens()
# 包名类列的值池 = 正则候选词 + APP 包名（保证 LIKE/REGEXP 都能命中）
_APK_POOL = _REGEX_TOKENS + APPS


def _read_col(path, col: str, cap: int = 500) -> list[str]:
    """从真实表 CSV 里取某列的去重非空取值（保证合成维表 join 命中）。"""
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as fh:
        rd = csv.reader(fh)
        try:
            hdr = next(rd)
        except StopIteration:
            return []
        if col not in hdr:
            return []
        j = hdr.index(col)
        out, seen = [], set()
        for row in rd:
            if j < len(row) and row[j] and row[j] not in seen:
                seen.add(row[j])
                out.append(row[j])
                if len(out) >= cap:
                    break
    return out


def _keys_for(schema: str, table: str) -> dict:
    keys = {}
    for (ts, tt, tc), (ss, st, sc) in config.SYNTH_KEY_HARVEST.items():
        if (ts, tt) == (schema, table):
            vals = _read_col(config.CSV_DIR / ss / f"{st}.csv", sc)
            if vals:
                keys[tc] = vals
    return keys


def _cols_of(e: dict, schema: str, table: str) -> list[tuple[str, str]]:
    """取表列（名, 类型）；按 config 覆盖个别列类型并同步回 manifest（load 建表同此类型）。"""
    cols = []
    for c in e["duck_columns"]:
        ov = config.SYNTH_TYPE_OVERRIDE.get((schema, table, c[0]))
        if ov and c[1] != ov:
            c[1] = ov
        cols.append((c[0], c[1]))
    return cols


def fill(manifest: dict, n: int | None = None) -> dict:
    """给 rows==0 的表各生成 n 行 CSV，写回 manifest。返回 {表: 行数}。"""
    n = n or config.SYNTH_ROWS
    ctx = _ctx(manifest)
    report: dict[str, object] = {}
    for fq, e in sorted(manifest["tables"].items()):
        if (e.get("rows") and e.get("mode") != "synth") or not e.get("duck_columns"):
            continue                       # 真实数据表 / 被 topup 追加过 → 跳过
        cols = _cols_of(e, e["schema"], e["table"])
        ctx["keys"] = _keys_for(e["schema"], e["table"])
        csv_path = config.CSV_DIR / e["schema"] / f"{e['table']}.csv"
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with open(csv_path, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow([c for c, _ in cols])
            w.writerows(synth_rows(cols, n, ctx))
        e["rows"] = n
        e["csv"] = str(csv_path.relative_to(config.ROOT))
        e["synthetic"] = True
        e["mode"] = "synth"
        e["sql"] = f"-- synthetic {n} rows (structure = source DESC)"
        report[fq] = n
    return report


def topup(manifest: dict, tables: set[str], n: int | None = None) -> dict:
    """给指定表**追加** n 行测试数据（did 取自现有样本集），用于让空结果题有数据。

    与 `fill` 的区别：`fill` 只处理 0 行表、覆盖式写入；`topup` 追加到已有真实数据后面。
    可重复执行：先丢掉上次追加的那 `synthetic_rows` 行再写，保证不越跑越长。
    """
    n = n or config.SYNTH_ROWS
    ctx = _ctx(manifest)
    report: dict[str, object] = {}
    for fq, e in sorted(manifest["tables"].items()):
        if fq.split(".")[-1] not in tables or not e.get("duck_columns"):
            continue
        cols = _cols_of(e, e["schema"], e["table"])
        pos = {c: i for i, (c, _) in enumerate(cols)}
        ctx["keys"] = _keys_for(e["schema"], e["table"])
        csv_path = config.CSV_DIR / e["schema"] / f"{e['table']}.csv"
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        prev = e.get("synthetic_rows") or 0
        if csv_path.exists():
            # 整文件过 csv 解析（能正确处理字段内的引号/换行），再丢掉上次追加的合成行。
            # 注意：不能用 str.splitlines()——它会在字段内的控制符（\x1c 等）处误切。
            with open(csv_path, encoding="utf-8", newline="") as fh:
                recs = list(csv.reader(fh))
            header = recs[0]
            body = recs[1:len(recs) - prev] if prev else recs[1:]
        else:
            header = [c for c, _ in cols]
            body = []
        order = [pos[h] for h in header if h in pos]     # 按 CSV 列序对齐
        with open(csv_path, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(body)
            for r in synth_rows(cols, n, ctx):
                w.writerow([r[o] for o in order])
        e["rows"] = (e.get("rows") or 0) - prev + n
        e["synthetic_rows"] = n
        e["synthetic"] = True
        e["mode"] = "topup"
        report[fq] = n
    return report

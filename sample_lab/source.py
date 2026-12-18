"""StarRocks 只读数据源：连接、DESC 取列、流式查询。

注意：源数据 **混编码**（部分表是 GBK 字节），所以连接用 use_unicode=False 拿原始
bytes，再由 cell_to_text 逐值按 utf-8 -> gbk -> latin1 兜底解码。这样既不会在驱动层
抛 UnicodeDecodeError，也能尽量还原中文。
"""
from __future__ import annotations

import decimal

import pymysql
from pymysql.constants import FIELD_TYPE
from pymysql.converters import conversions
from pymysql.cursors import SSCursor

from . import config


# use_unicode=False 时，DECIMAL 列会被驱动喂成 bytes -> Decimal(bytes) 报错。
# 覆盖成"先解码再转 Decimal"。
def _to_decimal(x):
    if isinstance(x, (bytes, bytearray)):
        x = decode_bytes(bytes(x))
    return decimal.Decimal(str(x))


conversions[FIELD_TYPE.DECIMAL] = _to_decimal
conversions[FIELD_TYPE.NEWDECIMAL] = _to_decimal


def fqn(catalog: str, schema: str, table: str) -> str:
    return f"`{catalog}`.`{schema}`.`{table}`"


def decode_bytes(b: bytes) -> str:
    for enc in ("utf-8", "gbk", "gb18030", "latin1"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


def cell_to_text(v):
    """把驱动返回值转成写 CSV 的文本（None -> 空串）。"""
    if v is None:
        return ""
    if isinstance(v, (bytes, bytearray)):
        return decode_bytes(bytes(v))
    if hasattr(v, "isoformat"):
        return v.isoformat(sep=" ") if hasattr(v, "hour") else v.isoformat()
    return v


class Source:
    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or config.load_sr_config()
        self.conn = None
        self._connect()

    def _connect(self):
        self.conn = pymysql.connect(
            host=self.cfg["host"],
            port=int(self.cfg["port"]),
            user=self.cfg["user"],
            password=self.cfg["password"],
            charset="utf8mb4",
            use_unicode=False,        # 关键：原始字节，自己解码
            connect_timeout=10,
            read_timeout=900,
        )
        with self.conn.cursor() as cur:
            try:
                cur.execute("SET query_timeout = 150")   # 秒
            except Exception:
                pass

    def reconnect(self):
        self.close()
        self._connect()

    def close(self):
        try:
            if self.conn:
                self.conn.close()
        except Exception:
            pass
        self.conn = None

    def query(self, sql: str):
        """一次性取全部行（元数据查询用）。"""
        cur = self.conn.cursor()
        try:
            cur.execute(sql)
            return cur.fetchall()
        finally:
            cur.close()

    def describe(self, catalog: str, schema: str, table: str):
        """返回 [(name, sr_type), ...]；表不存在/读不了返回 None。"""
        cur = self.conn.cursor()
        try:
            cur.execute(f"DESC {fqn(catalog, schema, table)}")
            return [(cell_to_text(r[0]), cell_to_text(r[1])) for r in cur.fetchall()]
        except Exception:
            return None
        finally:
            cur.close()

    def stream(self, sql: str):
        """流式返回行（逐行解码为文本/数值）。"""
        cur = SSCursor(self.conn)
        cur.execute(sql)
        try:
            for row in cur:
                yield tuple(cell_to_text(v) if isinstance(v, (bytes, bytearray)) else v
                            for v in row)
        finally:
            cur.close()

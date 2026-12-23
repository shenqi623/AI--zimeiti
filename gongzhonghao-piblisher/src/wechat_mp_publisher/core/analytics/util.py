"""解析与哈希共用工具。"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")


def now_shanghai() -> datetime:
    return datetime.now(TZ)


def captured_at_str(dt: Optional[datetime] = None) -> str:
    d = dt or now_shanghai()
    return d.strftime("%Y-%m-%d %H:%M:%S")


def parse_date(val: Any) -> Optional[str]:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.date().isoformat()
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, float):
        # Excel serial? handled upstream with xlrd usually
        try:
            from xlrd import xldate_as_datetime

            return xldate_as_datetime(val, 0).date().isoformat()
        except Exception:
            if val == int(val):
                s = str(int(val))
                if len(s) == 8:
                    return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    s = str(val).strip()
    m = re.search(r"(20\d{2})[./\-年](\d{1,2})[./\-月](\d{1,2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None
    m = re.fullmatch(r"(20\d{2})(\d{2})(\d{2})", s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None
    return None


def to_int(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val)
    s = str(val).replace(",", "").replace("%", "").strip()
    m = re.search(r"-?\d+", s)
    if not m:
        return None
    return int(m.group(0))


def to_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).replace(",", "").strip()
    if s.endswith("%"):
        try:
            return float(s[:-1]) / 100.0
        except ValueError:
            return None
    try:
        return float(s)
    except ValueError:
        return None


def to_ratio(val: Any) -> Optional[float]:
    """12.5% → 0.125；已是 0–1 小数则原样。"""
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        if f > 1.0 and f <= 100.0:
            return f / 100.0
        return f
    s = str(val).strip()
    if s.endswith("%"):
        return to_float(s)
    f = to_float(s)
    if f is None:
        return None
    if f > 1.0 and f <= 100.0:
        return f / 100.0
    return f


def cell_text(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and val == int(val):
        return str(int(val))
    return str(val).strip()


def metrics_hash(row: dict[str, Any], *, exclude: set[str] | None = None) -> str:
    skip = exclude or {"captured_at"}
    payload = {k: row[k] for k in sorted(row) if k not in skip and not k.startswith("_")}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def detect_file_kind(path) -> str:
    """biff_xls | html_xls | csv | unknown"""
    from pathlib import Path

    p = Path(path)
    raw = p.read_bytes()[:64]
    if raw.startswith(b"\xd0\xcf\x11\xe0"):
        return "biff_xls"
    head = raw.lstrip().lower()
    if head.startswith(b"<html") or head.startswith(b"<!doctype html"):
        return "html_xls"
    if p.suffix.lower() in {".csv", ".tsv"}:
        return "csv"
    # sniff text
    try:
        text = p.read_bytes()[:200].decode("utf-8", errors="ignore").lstrip().lower()
        if text.startswith("<html") or "用户增长" in text:
            return "html_xls"
    except Exception:
        pass
    return "unknown"

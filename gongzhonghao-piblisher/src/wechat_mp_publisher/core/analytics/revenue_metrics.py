"""Revenue metrics. Money stays in integer fen. Never average daily eCPM."""
from __future__ import annotations

from typing import Optional


def ratio(numerator, denominator) -> Optional[float]:
    if numerator is None or denominator in (None, 0):
        return None
    return numerator / denominator


def fen_to_yuan(fen) -> Optional[float]:
    if fen is None:
        return None
    return int(fen) / 100


def yuan_to_fen(yuan) -> Optional[int]:
    if yuan is None or yuan == "":
        return None
    return int(round(float(yuan) * 100))


def ecpm_fen(income_fen, impressions) -> tuple[Optional[int], str]:
    if income_fen is None:
        return None, "收入缺失"
    if impressions is None:
        return None, "曝光缺失"
    if impressions == 0:
        return None, "分母为零"
    return int(round(income_fen / impressions * 1000)), ""


def income_per_1000_readers(income_fen, read_uv) -> tuple[Optional[float], str]:
    if income_fen is None:
        return None, "收入缺失"
    if read_uv is None:
        return None, "阅读缺失"
    if read_uv == 0:
        return None, "分母为零"
    return income_fen / read_uv * 1000, ""


def aggregate_ecpm(rows) -> tuple[Optional[int], str]:
    income = 0
    impressions = 0
    seen = False
    for row in rows:
        if row.get("estimated_income_fen") is None or row.get("ad_impressions") is None:
            continue
        seen = True
        income += int(row["estimated_income_fen"])
        impressions += int(row["ad_impressions"])
    if not seen:
        return None, "无可汇总收入或曝光"
    return ecpm_fen(income, impressions)


def keep_confirmed(old, new, *, confirmed_statuses=("已确认", "已结算")):
    """Empty or pending values must not overwrite confirmed numbers."""
    if old is None:
        return new
    if new is None:
        return old
    if isinstance(old, dict) and old.get("income_status") in confirmed_statuses:
        if new.get("income_status") not in confirmed_statuses and new.get("estimated_income_fen") in (None, ""):
            return old
    return new


STATUS_ZERO = "真实零值"
STATUS_PENDING = "尚未出数"
STATUS_DENIED = "无权限"
STATUS_UNSUPPORTED = "不支持"
STATUS_FAILED = "采集失败"
STATUS_ESTIMATED = "预估"
STATUS_SETTLED = "已结算"

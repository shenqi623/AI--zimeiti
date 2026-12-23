"""Revenue anomaly observation. Short history stays observational."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from .revenue_board import ACCOUNT_SLOT, day_income
from .revenue_metrics import STATUS_PENDING

CONFIG = Path(__file__).resolve().parents[4] / "wechat.revenue.toml"


def load_config() -> dict:
    data = {
        "min_history_days": 7,
        "impression_drop_ratio": 0.5,
        "settlement_gap_fen": 1,
        "account_slot_mismatch_fen": 1,
    }
    if not CONFIG.exists():
        return data
    text = CONFIG.read_text(encoding="utf8")
    for line in text.splitlines():
        if "=" not in line or line.strip().startswith("#") or line.strip().startswith("["):
            continue
        key, value = [x.strip() for x in line.split("=", 1)]
        if key in data:
            data[key] = float(value) if "." in value else int(value) if value.isdigit() else value
    return data


def detect(rows, *, as_of: str, account_reads: dict | None = None, settlement: dict | None = None) -> list[dict]:
    cfg = load_config()
    account_reads = account_reads or {}
    settlement = settlement or {}
    days = sorted({r["stat_date"] for r in rows if r.get("ad_slot_id") != ACCOUNT_SLOT})
    history_ok = len([d for d in days if day_income(rows, d) is not None]) >= int(cfg["min_history_days"])
    alerts = []
    pending = [r for r in rows if r.get("stat_date") == as_of and r.get("income_status") == STATUS_PENDING]
    if pending:
        alerts.append({"type": "收入数据尚未出数", "level": "观察", "detail": as_of})
    latest = next((d for d in reversed(days) if day_income(rows, d) is not None), None)
    if latest:
        prev = str(date.fromisoformat(latest) - timedelta(days=1))
        today_rows = [r for r in rows if r.get("stat_date") == latest and r.get("ad_slot_id") != ACCOUNT_SLOT]
        prev_rows = [r for r in rows if r.get("stat_date") == prev and r.get("ad_slot_id") != ACCOUNT_SLOT]
        today_imp = sum(r.get("ad_impressions") or 0 for r in today_rows)
        prev_imp = sum(r.get("ad_impressions") or 0 for r in prev_rows)
        if history_ok and prev_imp and today_imp < prev_imp * float(cfg["impression_drop_ratio"]):
            alerts.append({"type": "广告曝光异常下降", "level": "告警", "detail": f"{prev_imp}->{today_imp}"})
        elif prev_imp and today_imp < prev_imp * float(cfg["impression_drop_ratio"]):
            alerts.append({"type": "广告曝光异常下降", "level": "观察", "detail": "历史样本不足，只记录观察"})
        reads_today = (account_reads.get(latest) or {}).get("read_uv")
        reads_prev = (account_reads.get(prev) or {}).get("read_uv")
        income_today = day_income(rows, latest)
        income_prev = day_income(rows, prev)
        if reads_today and reads_prev and income_today is not None and income_prev is not None:
            if reads_today > reads_prev and income_today < income_prev:
                alerts.append({
                    "type": "阅读增长但收入下降",
                    "level": "告警" if history_ok else "观察",
                    "detail": f"阅读 {reads_prev}->{reads_today}，收入 {income_prev}->{income_today}",
                })
        for row in today_rows:
            prev_slot = next((r for r in prev_rows if r.get("ad_slot_id") == row.get("ad_slot_id")), None)
            if prev_slot and (prev_slot.get("ad_impressions") or 0) > 0 and (row.get("ad_impressions") or 0) == 0:
                alerts.append({"type": "广告位突然无曝光", "level": "观察" if not history_ok else "告警",
                               "detail": row.get("ad_slot_name")})
        all_row = next((r for r in rows if r.get("stat_date") == latest and r.get("ad_slot_id") == ACCOUNT_SLOT), None)
        if all_row and income_today is not None and all_row.get("estimated_income_fen") is not None:
            if abs(int(all_row["estimated_income_fen"]) - int(income_today)) >= int(cfg["account_slot_mismatch_fen"]):
                alerts.append({"type": "广告位数据与账号汇总不一致", "level": "告警",
                               "detail": f"slots={income_today} all={all_row['estimated_income_fen']}"})
    if settlement:
        estimated = settlement.get("revenue_all", settlement.get("estimated_income_fen"))
        settled = settlement.get("settled_revenue_all", settlement.get("settled_income_fen"))
        if estimated is not None and settled is not None and abs(int(estimated) - int(settled)) >= int(cfg["settlement_gap_fen"]):
            alerts.append({"type": "结算金额与预估金额存在差异", "level": "观察",
                           "detail": f"预估{estimated} 已结算{settled}"})
        revisions = settlement.get("revisions") or []
        if revisions:
            alerts.append({"type": "收入数据发生历史修正", "level": "观察",
                           "detail": "；".join(str(x) for x in revisions[:5])})
    return alerts

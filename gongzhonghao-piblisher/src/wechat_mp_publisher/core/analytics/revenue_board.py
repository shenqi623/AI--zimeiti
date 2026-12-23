"""Account revenue dashboard. Totals first; never average slot eCPM or add ALL rows twice."""
from __future__ import annotations

from datetime import date, timedelta

from .revenue_metrics import (
    STATUS_PENDING,
    aggregate_ecpm,
    fen_to_yuan,
    income_per_1000_readers,
    ratio,
)

ACCOUNT_SLOT = "ALL"
PRECISE_YUAN = {"每千阅读人数收入", "每千阅读次数收入"}


def _fund_note(value, fallback: str) -> str:
    if value is None:
        return "尚无记录"
    if value == 0:
        return "真实零值"
    return fallback


def _slot_rows(rows):
    return [r for r in rows if r.get("ad_slot_id") != ACCOUNT_SLOT and r.get("income_status") != STATUS_PENDING]


def _sum(rows, field):
    values = [r.get(field) for r in rows if r.get(field) is not None]
    return sum(values) if values else None


def day_income(rows, day: str):
    chosen = [r for r in _slot_rows(rows) if r.get("stat_date") == day]
    if not chosen:
        pending = [r for r in rows if r.get("stat_date") == day and r.get("income_status") == STATUS_PENDING]
        return None if pending or not chosen else 0
    if any(r.get("estimated_income_fen") is None for r in chosen):
        return None
    return sum(int(r["estimated_income_fen"]) for r in chosen)


def window_income(rows, end: str, days: int):
    start = str(date.fromisoformat(end) - timedelta(days=days - 1))
    total = 0
    seen = False
    cursor = date.fromisoformat(start)
    last = date.fromisoformat(end)
    while cursor <= last:
        value = day_income(rows, str(cursor))
        if value is None:
            return None
        total += value
        seen = True
        cursor += timedelta(days=1)
    return total if seen else None


def dashboard(rows, *, as_of: str, account_reads: dict | None = None, fans: dict | None = None,
              funds: dict | None = None) -> dict:
    account_reads = account_reads or {}
    fans = fans or {}
    funds = funds or {}
    confirmed_days = sorted({r["stat_date"] for r in _slot_rows(rows)})
    latest = confirmed_days[-1] if confirmed_days else None
    yesterday = latest
    prev = str(date.fromisoformat(latest) - timedelta(days=1)) if latest else None
    y_income = day_income(rows, yesterday) if yesterday else None
    p_income = day_income(rows, prev) if prev else None
    last7 = window_income(rows, latest, 7) if latest else None
    prev7_end = str(date.fromisoformat(latest) - timedelta(days=7)) if latest else None
    prev7 = window_income(rows, prev7_end, 7) if prev7_end else None
    last30 = window_income(rows, latest, 30) if latest else None
    month_start = latest[:8] + "01" if latest else None
    month = None
    last_month = None
    first_confirmed = confirmed_days[0] if confirmed_days else None
    if month_start:
        month = 0
        cursor = date.fromisoformat(max(month_start, first_confirmed or month_start))
        end = date.fromisoformat(latest)
        missing = False
        while cursor <= end:
            value = day_income(rows, str(cursor))
            if value is None:
                missing = True
                break
            month += value
            cursor += timedelta(days=1)
        if missing:
            month = None
        prev_month_end = date.fromisoformat(month_start) - timedelta(days=1)
        prev_month_prefix = prev_month_end.isoformat()[:7]
        prev_month_days = [d for d in confirmed_days if d.startswith(prev_month_prefix)]
        if prev_month_days:
            last_month = 0
            for day in prev_month_days:
                value = day_income(rows, day)
                if value is None:
                    last_month = None
                    break
                last_month += value
    slot_rows = _slot_rows(rows)
    total_income = _sum(slot_rows, "estimated_income_fen")
    total_req = _sum(slot_rows, "ad_requests")
    total_imp = _sum(slot_rows, "ad_impressions")
    total_clk = _sum(slot_rows, "ad_clicks")
    ecpm, _ = aggregate_ecpm(slot_rows)
    latest_rows = [r for r in slot_rows if r.get("stat_date") == latest] if latest else []
    latest_income = day_income(rows, latest) if latest else None
    latest_imp = _sum(latest_rows, "ad_impressions")
    latest_req = _sum(latest_rows, "ad_requests")
    latest_clk = _sum(latest_rows, "ad_clicks")
    latest_ecpm, _ = aggregate_ecpm(latest_rows)
    reads = (account_reads.get(latest) or {}).get("read_uv") if latest else None
    read_pv = (account_reads.get(latest) or {}).get("read_pv") if latest else None
    per_reader, _ = income_per_1000_readers(latest_income, reads)
    per_pv, _ = income_per_1000_readers(latest_income, read_pv)
    peak_day = None
    peak_income = None
    for day in confirmed_days:
        value = day_income(rows, day)
        if value is None:
            continue
        if peak_income is None or value > peak_income:
            peak_income, peak_day = value, day
    daily_avg = None
    if confirmed_days:
        values = [day_income(rows, d) for d in confirmed_days]
        if all(v is not None for v in values):
            daily_avg = sum(values) / len(values)
    slots = {}
    prev_slot_rows = [r for r in slot_rows if r.get("stat_date") == prev] if prev else []
    for row in latest_rows:
        name = row.get("ad_slot_name") or row.get("ad_slot_id")
        prev_row = next((r for r in prev_slot_rows if r.get("ad_slot_id") == row.get("ad_slot_id")), None)
        prev_income = None if not prev_row else prev_row.get("estimated_income_fen")
        today_income = row.get("estimated_income_fen")
        mom = None
        if today_income is not None and prev_income not in (None, 0):
            mom = (today_income - prev_income) / prev_income
        trend7 = []
        if latest:
            cursor = date.fromisoformat(latest) - timedelta(days=6)
            end = date.fromisoformat(latest)
            while cursor <= end:
                day = str(cursor)
                match = next((r for r in slot_rows if r.get("stat_date") == day and r.get("ad_slot_id") == row.get("ad_slot_id")), None)
                trend7.append(None if not match else match.get("estimated_income_fen"))
                cursor += timedelta(days=1)
        slots[name] = {
            "拉取量": row.get("ad_requests"),
            "曝光量": row.get("ad_impressions"),
            "点击量": row.get("ad_clicks"),
            "点击率": row.get("ad_ctr"),
            "eCPM分": row.get("ecpm_fen"),
            "预估收入分": today_income,
            "收入占比": ratio(today_income, latest_income),
            "环比变化": mom,
            "最近7天收入": trend7,
        }
    metrics = [
        ("核心收入", "最新收入统计日期", latest, "", "最近一个已出数自然日"),
        ("核心收入", "昨日预估收入", y_income, "分", "按广告位加总，不含 ALL"),
        ("核心收入", "前日预估收入", p_income, "分", ""),
        ("核心收入", "收入环比", None if y_income is None or not p_income else (y_income - p_income) / p_income, "比例", "前日为 0 或缺失时留空"),
        ("核心收入", "最近7天收入", last7, "分", "窗口内任一日尚未出数则留空"),
        ("核心收入", "前7天收入", prev7, "分", ""),
        ("核心收入", "最近30天收入", last30, "分", "历史不足 30 天则留空"),
        ("核心收入", "本月收入", month, "分", "从本月首个已出数日起累计"),
        ("核心收入", "上月收入", last_month, "分", "上月无已出数收入时留空"),
        ("核心收入", "累计预估收入", total_income, "分", "不含尚未出数和 ALL"),
        ("核心收入", "日均收入", daily_avg, "分",
         f"统计区间 {confirmed_days[0]} 至 {confirmed_days[-1]}，有效统计 {len(confirmed_days)} 天" if confirmed_days else "尚无已出数日期"),
        ("核心收入", "单日最高收入", peak_income, "分", peak_day or ""),
        ("广告效率", "广告拉取次数", latest_req, "次", latest or ""),
        ("广告效率", "广告曝光次数", latest_imp, "次", ""),
        ("广告效率", "广告点击次数", latest_clk, "次", ""),
        ("广告效率", "广告点击率", ratio(latest_clk, latest_imp), "比例", "点击/曝光"),
        ("广告效率", "曝光量与拉取量之比", ratio(latest_imp, latest_req), "比例", "不是填充率，除非平台明确该口径"),
        ("广告效率", "综合eCPM", latest_ecpm, "分", "总收入/总曝光*1000，不平均广告位 eCPM"),
        ("广告效率", "每千阅读人数收入", per_reader, "分", "账号阅读人数口径"),
        ("广告效率", "每千阅读次数收入", per_pv, "分", "无阅读次数则空"),
        ("广告效率", "每千阅读人数广告曝光量", None if not reads or latest_imp is None else latest_imp / reads * 1000, "次", ""),
        ("用户增长", "账号阅读人数", reads, "人", "归入用户增长，不计入资金"),
        ("用户增长", "新增关注", (fans.get(latest) or {}).get("new_followers") if latest else None, "人", "归入用户增长，不计入资金"),
        ("用户增长", "取消关注", (fans.get(latest) or {}).get("unfollows") if latest else None, "人", "后台未提供则留空"),
        ("用户增长", "净增关注", (fans.get(latest) or {}).get("net_followers") if latest else None, "人", "新增关注减取消关注"),
        ("用户增长", "每千阅读新增关注", None if not reads or not latest or (fans.get(latest) or {}).get("new_followers") is None else (fans.get(latest) or {}).get("new_followers") / reads * 1000, "人", "新增关注/阅读人数*1000"),
        ("财务状态", "累计预估收入", total_income, "分", "与核心收入同一口径，不含 ALL"),
        ("财务状态", "累计已结算收入", funds.get("settled_income_fen"), "分", _fund_note(funds.get("settled_income_fen"), "官方接口已返回时真实零值记 0")),
        ("财务状态", "累计已到账金额", funds.get("received_fen"), "分", _fund_note(funds.get("received_fen"), "不得用预估收入代替")),
        ("财务状态", "当前可提现余额", funds.get("available_balance_fen"), "分", _fund_note(funds.get("available_balance_fen"), "时点数据，禁止按日累加")),
        ("财务状态", "累计已提现金额", funds.get("withdrawn_fen"), "分", _fund_note(funds.get("withdrawn_fen"), "不得由收入推算")),
        ("财务状态", "财务数据核验状态", funds.get("verify_status") or "状态冲突，待核验", "", "页面状态待核验时不推断资料未完善"),
    ]
    for name, item in slots.items():
        metrics.append(("广告位置", f"{name}拉取量", item["拉取量"], "次", latest or ""))
        metrics.append(("广告位置", f"{name}曝光量", item["曝光量"], "次", ""))
        metrics.append(("广告位置", f"{name}点击量", item["点击量"], "次", ""))
        metrics.append(("广告位置", f"{name}点击率", item["点击率"], "比例", ""))
        metrics.append(("广告位置", f"{name}eCPM", item["eCPM分"], "分", ""))
        metrics.append(("广告位置", f"{name}预估收入", item["预估收入分"], "分", ""))
        metrics.append(("广告位置", f"{name}收入占比", item["收入占比"], "比例", ""))
        metrics.append(("广告位置", f"{name}环比变化", item["环比变化"], "比例", "前日为 0 或缺失时留空"))
        trend7 = item["最近7天收入"]
        trend7_sum = None if any(v is None for v in trend7) or not trend7 else sum(trend7)
        metrics.append(("广告位置", f"{name}最近7天收入", trend7_sum, "分", "窗口内任一日缺失则留空，保持数值"))
    from .revenue_anomaly import detect
    for alert in detect(rows, as_of=as_of, account_reads=account_reads, settlement=funds):
        metrics.append(("异常监测", alert["type"], alert["level"], "", alert.get("detail") or ""))
    metrics.append(("收入趋势", "最近7天趋势天数", min(7, len(confirmed_days)), "天", "从已有数据日起扩展"))
    metrics.append(("收入趋势", "最近30天趋势天数", min(30, len(confirmed_days)), "天", "历史不足则按实际天数"))
    metrics.append(("收入趋势", "最近90天趋势天数", min(90, len(confirmed_days)), "天", "不预填无数据月份"))
    return {
        "as_of": as_of,
        "latest": latest,
        "metrics": [
            {"section": s, "metric": m, "value": v, "unit": u, "note": n}
            for s, m, v, u, n in metrics
        ],
        "yuan": {
            "昨日预估收入": fen_to_yuan(y_income),
            "累计预估收入": fen_to_yuan(total_income),
            "综合eCPM": fen_to_yuan(latest_ecpm),
            "每千阅读人数收入": None if per_reader is None else per_reader / 100,
        },
        "slots": slots,
        "trend": trend_rows(rows, account_reads, fans, latest, 90),
        "trend_7": trend_rows(rows, account_reads, fans, latest, 7),
        "trend_30": trend_rows(rows, account_reads, fans, latest, 30),
        "trend_90": trend_rows(rows, account_reads, fans, latest, 90),
    }


MONEY_METRICS = {
    "昨日预估收入", "前日预估收入", "最近7天收入", "前7天收入", "最近30天收入",
    "本月收入", "上月收入", "累计预估收入", "累计已结算收入", "累计已到账金额",
    "当前可提现余额", "累计已提现金额", "日均收入", "单日最高收入", "综合eCPM",
    "每千阅读人数收入", "每千阅读次数收入",
}


def sheet_metrics(board: dict) -> list[dict]:
    """Display money in yuan; storage stays in fen. Unknown stays empty, real zero stays 0."""
    out = []
    for item in board.get("metrics") or []:
        row = dict(item)
        name = row.get("metric") or ""
        value = row.get("value")
        money = row.get("unit") == "分" or name in MONEY_METRICS or name.endswith("预估收入") or name.endswith("eCPM") or name.endswith("最近7天收入")
        if money and isinstance(value, (int, float)):
            digits = 4 if name in PRECISE_YUAN else 2
            row["value"] = round(float(value) / 100, digits)
            row["unit"] = "元"
        elif money and value is None:
            row["unit"] = "元"
            if not row.get("note"):
                row["note"] = "尚无记录"
        out.append(row)
    return out


def trend_rows(rows, account_reads, fans, latest, days: int):
    if not latest:
        return []
    start = date.fromisoformat(latest) - timedelta(days=days - 1)
    observed = [r.get("stat_date") for r in rows if r.get("stat_date")]
    if observed:
        start = max(start, date.fromisoformat(min(observed)))
    out = []
    cursor = start
    end = date.fromisoformat(latest)
    while cursor <= end:
        day = str(cursor)
        income = day_income(rows, day)
        slot_rows = [r for r in _slot_rows(rows) if r.get("stat_date") == day]
        reads = (account_reads.get(day) or {}).get("read_uv")
        follow = (fans.get(day) or {}).get("new_followers")
        imp = _sum(slot_rows, "ad_impressions")
        clk = _sum(slot_rows, "ad_clicks")
        ecpm, _ = aggregate_ecpm(slot_rows) if slot_rows else (None, "")
        per, _ = income_per_1000_readers(income, reads)
        pending = any(r.get("stat_date") == day and r.get("income_status") == STATUS_PENDING for r in rows)
        out.append({
            "stat_date": day,
            "read_uv": reads,
            "new_followers": follow,
            "ad_impressions": None if pending else imp,
            "ad_clicks": None if pending else clk,
            "estimated_income_fen": income,
            "income_per_1000_readers": per,
            "ecpm_fen": None if pending else ecpm,
            "income_status": "尚未出数" if pending else ("已出数" if income is not None else ""),
        })
        cursor += timedelta(days=1)
    return out


def regression_20261222(rows, read_uv=12594, new_followers=18) -> dict:
    latest_rows = [r for r in _slot_rows(rows) if r.get("stat_date") == "2026-12-22"]
    income = day_income(rows, "2026-12-22")
    req = _sum(latest_rows, "ad_requests")
    imp = _sum(latest_rows, "ad_impressions")
    clk = _sum(latest_rows, "ad_clicks")
    ecpm, _ = aggregate_ecpm(latest_rows)
    per, _ = income_per_1000_readers(income, read_uv)
    comment = next((r for r in latest_rows if r.get("ad_slot_id") == "5156210557287366"), {})
    return {
        "拉取": req,
        "曝光": imp,
        "点击": clk,
        "收入分": income,
        "点击率": ratio(clk, imp),
        "eCPM元": fen_to_yuan(ecpm),
        "每千阅读人数收入元": None if per is None else per / 100,
        "留言区收入占比": ratio(comment.get("estimated_income_fen"), income),
        "新增关注": new_followers,
        "阅读人数": read_uv,
    }

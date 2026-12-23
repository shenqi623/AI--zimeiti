"""粉丝日报口径校验。"""

from __future__ import annotations

from typing import Any, Optional


def validate_fans_rows(rows: list[dict[str, Any]]) -> list[str]:
    """返回告警列表；不修改后台原值。"""
    alerts: list[str] = []
    ordered = sorted(rows, key=lambda r: r.get("stat_date") or "")
    prev: Optional[dict[str, Any]] = None
    for row in ordered:
        d = row.get("stat_date")
        new = row.get("new_followers")
        un = row.get("unfollows")
        net = row.get("net_followers")
        total = row.get("total_followers")
        if new is not None and un is not None and net is not None:
            if int(new) - int(un) != int(net):
                alerts.append(
                    f"{d}: new-unfollow={int(new)-int(un)} 与后台净增 {net} 不一致（保留原值）"
                )
        if prev and prev.get("total_followers") is not None and total is not None:
            if new is not None and un is not None:
                expected = int(prev["total_followers"]) + int(new) - int(un)
                if expected != int(total):
                    alerts.append(
                        f"{d}: 相邻累计差额核对失败 "
                        f"(期望 {expected} 实际 {total}，保留原值）"
                    )
            elif net is not None:
                expected = int(prev["total_followers"]) + int(net)
                if expected != int(total):
                    alerts.append(
                        f"{d}: 相邻累计与净增核对失败 "
                        f"(期望 {expected} 实际 {total}，保留原值）"
                    )
        # 至少一项人数
        if all(row.get(k) is None for k in (
            "total_followers", "new_followers", "unfollows", "net_followers"
        )):
            alerts.append(f"{d}: 粉丝日报缺少人数指标")
        prev = row
    return alerts


def seven_day_summary(rows: list[dict[str, Any]], *, end_date: str) -> dict[str, Any]:
    """近 7 个自然日汇总；缺日或缺指标则对应项留空。"""
    by = {r["stat_date"]: r for r in rows if r.get("stat_date")}
    from datetime import date, timedelta

    end = date.fromisoformat(end_date)
    days = [(end - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    if any(d not in by for d in days):
        return {
            "new_followers": None,
            "unfollows": None,
            "net_followers": None,
            "complete": False,
        }
    news, uns, nets = [], [], []
    for d in days:
        r = by[d]
        if r.get("new_followers") is None or r.get("unfollows") is None:
            return {
                "new_followers": None,
                "unfollows": None,
                "net_followers": None,
                "complete": False,
            }
        news.append(int(r["new_followers"]))
        uns.append(int(r["unfollows"]))
        if r.get("net_followers") is not None:
            nets.append(int(r["net_followers"]))
        else:
            nets.append(int(r["new_followers"]) - int(r["unfollows"]))
    return {
        "new_followers": sum(news),
        "unfollows": sum(uns),
        "net_followers": sum(nets),
        "complete": True,
    }

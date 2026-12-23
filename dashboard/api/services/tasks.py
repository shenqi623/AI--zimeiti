from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from publisher_store import database

from dashboard.api.platforms import ENABLED_PLATFORMS, enabled_params, sql_enabled_clause

SHANGHAI = ZoneInfo("Asia/Shanghai")

ATTENTION = {"needs_manual_check", "partial_success", "failed", "awaiting_publication"}
PRIORITY_STATUSES = ("needs_manual_check", "partial_success", "failed", "awaiting_publication", "scheduled")


def _parse_details(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}


def _scheduled_at(details: dict, updated_at: str | None = None) -> str | None:
    for key in ("scheduled_at", "scheduledAt", "publish_at", "go_live_at"):
        value = details.get(key)
        if value:
            return str(value)
    return None


def allowed_actions(platform: str, status: str, details: dict) -> list[str]:
    actions: list[str] = []
    if status == "needs_manual_check":
        actions.extend(["check_status", "review_manually"])
        if platform == "douyin":
            actions.append("verify")
    if status == "failed" and platform == "douyin":
        actions.append("retry")
    if status == "awaiting_publication" and platform in {"toutiao", "weitoutiao", "baijiahao"}:
        actions.append("confirm_publication")
    if status == "partial_success" and platform.startswith("wechat"):
        article_ok = bool((details.get("article") or details.get("wechat_article") or {}).get("ok")
                          if isinstance(details.get("article") or details.get("wechat_article"), dict)
                          else details.get("article_ok"))
        image_ok = bool((details.get("image") or details.get("tietu") or {}).get("ok")
                        if isinstance(details.get("image") or details.get("tietu"), dict)
                        else details.get("image_ok"))
        # Prefer explicit draft fields when present
        if details.get("article_media_id") and not details.get("image_media_id"):
            actions.append("retry_image_draft")
        elif article_ok and not image_ok:
            actions.append("retry_image_draft")
        actions.append("review_manually")
    if status == "scheduled" and platform == "douyin":
        actions.append("verify")
    # Deduplicate while preserving order
    seen = set()
    ordered = []
    for action in actions:
        if action not in seen:
            seen.add(action)
            ordered.append(action)
    return ordered


def _comment_plan(details: dict) -> dict | None:
    status = details.get("comment_status")
    if not status and not details.get("comment_due_at") and not details.get("comment_at"):
        return None
    return {
        "status": status,
        "dueAt": details.get("comment_due_at") or details.get("comment_at"),
        "lastError": details.get("comment_error") or details.get("last_error"),
        "registered": bool(details.get("comment_job") or details.get("comment_registered") or status),
    }


def _wechat_drafts(platform: str, details: dict) -> dict | None:
    if not platform.startswith("wechat"):
        return None
    article = None
    image = None
    if "article_media_id" in details or platform == "wechat_article":
        mid = details.get("article_media_id") or details.get("media_id")
        article = {"ok": bool(mid) or details.get("article_ok"), "mediaId": mid}
    if "image_media_id" in details or "tietu_media_id" in details or platform == "wechat_tietu":
        mid = details.get("image_media_id") or details.get("tietu_media_id") or (
            details.get("media_id") if platform == "wechat_tietu" else None
        )
        image = {"ok": bool(mid) or details.get("image_ok"), "mediaId": mid}
    if details.get("partial"):
        article = article or {"ok": True, "mediaId": details.get("article_media_id")}
        image = image or {"ok": False, "mediaId": None}
    if article is None and image is None:
        mid = details.get("media_id")
        if mid:
            target = "article" if platform == "wechat_article" else "image"
            return {target: {"ok": True, "mediaId": mid}}
        return None
    out = {}
    if article is not None:
        out["article"] = article
    if image is not None:
        out["image"] = image
    return out or None


def _publication(platform: str, details: dict) -> dict | None:
    if platform not in {"toutiao", "weitoutiao", "baijiahao"}:
        return None
    confirmed = details.get("published_at") or details.get("publication_confirmed_at")
    wait_until = details.get("baijiahao_wait_until") or details.get("wait_until")
    remaining = details.get("remaining_hours")
    if confirmed is None and wait_until is None and remaining is None:
        if details.get("awaiting_publication"):
            return {"confirmedAt": None, "waitUntil": None, "remainingHours": None}
        return None
    if remaining is None and confirmed and wait_until:
        try:
            left = datetime.fromisoformat(str(wait_until)) - datetime.now().astimezone()
            remaining = max(0, int(left.total_seconds() // 3600))
        except ValueError:
            remaining = None
    return {
        "confirmedAt": confirmed,
        "waitUntil": wait_until,
        "remainingHours": remaining,
    }


def _evidence(details: dict) -> list[dict]:
    items = []
    for key in ("screenshot", "screenshot_path", "report_path", "state_path"):
        if details.get(key):
            items.append({"kind": key, "label": key.replace("_", " ").title(), "path": str(details[key])})
    if details.get("error"):
        items.append({"kind": "error", "label": "Last error", "note": str(details["error"])})
    return items


def serialize_task(row, events: list | None = None) -> dict:
    details = _parse_details(row["details"] if not isinstance(row, dict) else row.get("details"))
    if isinstance(row, dict):
        platform = row["platform"]
        status = row["status"]
        updated = row.get("updated_at") or row.get("updatedAt") or ""
        task = {
            "id": row["id"],
            "platform": platform,
            "account": row.get("account") or "Unknown",
            "item": row.get("item") or "Unknown",
            "title": row.get("title") or "Unknown",
            "status": status,
            "updatedAt": updated,
        }
    else:
        platform = row["platform"]
        status = row["status"]
        updated = row["updated_at"]
        task = {
            "id": row["id"],
            "platform": platform,
            "account": row["account"] or "Unknown",
            "item": row["item"] or "Unknown",
            "title": row["title"] or "Unknown",
            "status": status,
            "updatedAt": updated,
        }
    scheduled = _scheduled_at(details)
    task.update({
        "scheduledAt": scheduled,
        "details": {
            "bodyPreview": details.get("body") or details.get("bodyPreview"),
            "scheduled_at": scheduled,
            **{k: v for k, v in details.items() if k not in {"cookie", "cookies", "token", "app_secret", "app_token"}},
        },
        "allowedActions": allowed_actions(platform, status, details),
        "evidence": _evidence(details),
        "events": events or [],
        "commentPlan": _comment_plan(details),
        "wechatDrafts": _wechat_drafts(platform, details),
        "publication": _publication(platform, details),
    })
    return task


def list_tasks(
    *,
    q: str | None = None,
    date: str | None = None,
    account: str | None = None,
    platform: str | None = None,
    status: str | None = None,
    hour: int | None = None,
) -> list[dict]:
    if platform and platform not in ENABLED_PLATFORMS:
        return []
    clauses = [sql_enabled_clause("platform")]
    params: list[Any] = list(enabled_params())
    if account:
        clauses.append("account = ?")
        params.append(account)
    if platform:
        clauses.append("platform = ?")
        params.append(platform)
    if status:
        clauses.append("status = ?")
        params.append(status)
    if q:
        clauses.append("(title LIKE ? OR CAST(id AS TEXT) LIKE ? OR item LIKE ?)")
        like = f"%{q}%"
        params.extend([like, like, like])
    sql = f"SELECT * FROM tasks WHERE {' AND '.join(clauses)}"
    with database() as db:
        rows = [dict(r) for r in db.execute(sql, params)]
    for row in rows:
        row["details"] = _parse_details(row["details"])
    out = []
    for row in rows:
        scheduled = _scheduled_at(row["details"])
        if date:
            stamp = scheduled or row["updated_at"]
            if not stamp or not str(stamp).startswith(date):
                continue
        if hour is not None:
            if not scheduled:
                continue
            try:
                when = datetime.fromisoformat(scheduled)
                if when.astimezone(SHANGHAI).hour != hour:
                    continue
            except ValueError:
                continue
        out.append(serialize_task(row))
    def sort_key(task: dict):
        pri = 0 if task["status"] in ATTENTION else 1
        return (pri, task.get("scheduledAt") or "9999", -task["id"])
    out.sort(key=sort_key)
    return out


def get_task(task_id: int) -> dict | None:
    with database() as db:
        row = db.execute(
            f"SELECT * FROM tasks WHERE id=? AND {sql_enabled_clause('platform')}",
            (task_id, *enabled_params()),
        ).fetchone()
        if not row:
            return None
        events = [
            {
                "id": ev["id"],
                "taskId": ev["task_id"],
                "status": ev["status"],
                "details": _parse_details(ev["details"]),
                "changedAt": ev["changed_at"],
                "label": ev["status"],
            }
            for ev in db.execute(
                "SELECT * FROM events WHERE task_id=? ORDER BY id DESC LIMIT 50",
                (task_id,),
            )
        ]
    data = dict(row)
    data["details"] = _parse_details(data["details"])
    return serialize_task(data, events)


def bootstrap() -> dict:
    from dashboard.api.config import safe_mode
    from dashboard.api.services.settings_store import load_settings

    settings = load_settings()
    with database() as db:
        rows = [
            dict(r)
            for r in db.execute(
                f"SELECT status, updated_at FROM tasks WHERE {sql_enabled_clause('platform')}",
                enabled_params(),
            )
        ]
    needs = sum(1 for r in rows if r["status"] in ATTENTION)
    scheduled = sum(1 for r in rows if r["status"] == "scheduled")
    drafts = sum(1 for r in rows if r["status"] == "draft")
    last = max((r["updated_at"] for r in rows), default=None)
    return {
        "onboarded": bool(settings.get("onboarded")),
        "lastSyncAt": last,
        "safeMode": safe_mode(),
        "counts": {
            "needsReview": needs,
            "scheduled": scheduled,
            "draftSaved": drafts,
        },
    }


def timeline(date: str | None = None) -> list[dict]:
    day = date or datetime.now(SHANGHAI).date().isoformat()
    tasks = list_tasks(date=day)
    buckets: dict[int, list[int]] = {}
    for task in tasks:
        scheduled = task.get("scheduledAt")
        if not scheduled:
            continue
        try:
            hour = datetime.fromisoformat(scheduled).astimezone(SHANGHAI).hour
        except ValueError:
            continue
        buckets.setdefault(hour, []).append(task["id"])
    return [
        {"hour": hour, "count": len(ids), "taskIds": ids}
        for hour, ids in sorted(buckets.items())
    ]


def list_accounts() -> list[dict]:
    with database() as db:
        rows = db.execute(
            f"""SELECT platform, account, MAX(updated_at) AS last_checked
                FROM tasks WHERE {sql_enabled_clause('platform')}
                GROUP BY platform, account ORDER BY platform, account""",
            enabled_params(),
        ).fetchall()
    result = []
    for row in rows:
        result.append({
            "platform": row["platform"],
            "account": row["account"] or "Unknown",
            "displayName": row["account"] or "Unknown",
            "connection": "unknown",
            "lastCheckedAt": row["last_checked"],
            "note": "Connection checks are not available for this channel yet.",
        })
    return result


def list_activity(limit: int = 100) -> list[dict]:
    with database() as db:
        rows = db.execute(
            f"""SELECT e.id, e.task_id, e.status, e.details, e.changed_at,
                       t.platform, t.title
                FROM events e
                JOIN tasks t ON t.id = e.task_id
                WHERE {sql_enabled_clause('t.platform')}
                ORDER BY e.id DESC LIMIT ?""",
            (*enabled_params(), limit),
        ).fetchall()
    return [
        {
            "id": f"ev-{row['id']}",
            "at": row["changed_at"],
            "action": "Status change",
            "result": row["status"],
            "taskId": row["task_id"],
            "platform": row["platform"],
            "title": row["title"] or "Unknown",
        }
        for row in rows
    ]


def calendar(from_date: str | None = None, to_date: str | None = None) -> list[dict]:
    start = from_date or datetime.now(SHANGHAI).date().isoformat()
    end = to_date or (datetime.now(SHANGHAI).date() + timedelta(days=6)).isoformat()
    tasks = list_tasks()
    by_day: dict[str, list[dict]] = {}
    account_slots: dict[tuple[str, str], list[str]] = {}
    for task in tasks:
        stamp = task.get("scheduledAt") or task.get("updatedAt")
        if not stamp:
            continue
        day = str(stamp)[:10]
        if day < start or day > end:
            continue
        time = None
        try:
            time = datetime.fromisoformat(stamp).astimezone(SHANGHAI).strftime("%H:%M")
        except ValueError:
            time = None
        key = (task["account"], day)
        account_slots.setdefault(key, []).append(time or "")
        wait = (task.get("publication") or {}).get("waitUntil")
        by_day.setdefault(day, []).append({
            "id": task["id"],
            "time": time,
            "title": task["title"],
            "platform": task["platform"],
            "account": task["account"],
            "status": task["status"],
            "conflict": False,
            "waitUntil": wait,
        })
    for day, items in by_day.items():
        counts: dict[str, int] = {}
        for item in items:
            counts[item["account"]] = counts.get(item["account"], 0) + 1
        for item in items:
            item["conflict"] = counts.get(item["account"], 0) > 1 and item["time"] is not None
        items.sort(key=lambda x: x.get("time") or "99:99")
    return [{"date": day, "items": items} for day, items in sorted(by_day.items())]

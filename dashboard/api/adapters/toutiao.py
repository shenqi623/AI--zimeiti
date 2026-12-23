from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dashboard.api.adapters.common import AdapterResult, guarded

SHANGHAI = ZoneInfo("Asia/Shanghai")
DEFAULT_WAIT_HOURS = 72


def preview(account: str, content_path: str, title: str = "", scheduled_at: str | None = None) -> AdapterResult:
    root = Path(content_path) if content_path else None
    errors = []
    if not account:
        errors.append("Account is required.")
    if not root or not root.exists():
        errors.append("Content folder was not found.")
    return AdapterResult(
        ok=not errors,
        code="validation" if errors else "ok",
        message="; ".join(errors),
        data={
            "platform": "toutiao",
            "account": account,
            "content_path": str(root) if root else "",
            "title": title or (root.name if root else ""),
            "scheduled_at": scheduled_at,
        },
    )


@guarded("toutiao.confirm")
def confirm(**kwargs) -> AdapterResult:
    return AdapterResult(ok=False, code="not_implemented", message="Live Toutiao submit is disabled in this build path.")


def confirm_publication(published_at: str, wait_hours: int = DEFAULT_WAIT_HOURS) -> AdapterResult:
    try:
        when = datetime.fromisoformat(published_at)
    except ValueError:
        return AdapterResult(ok=False, code="invalid_time", message="Publication time must be ISO 8601.")
    now = datetime.now().astimezone()
    if when.tzinfo is None:
        when = when.replace(tzinfo=SHANGHAI)
    if when > now:
        return AdapterResult(ok=False, code="future_time", message="Publication time cannot be in the future.")
    wait_until = when + timedelta(hours=wait_hours)
    remaining = max(0, int((wait_until - now).total_seconds() // 3600))
    return AdapterResult(
        ok=True,
        code="ok",
        message="Publication time recorded.",
        data={
            "published_at": when.isoformat(timespec="seconds"),
            "wait_until": wait_until.isoformat(timespec="seconds"),
            "remaining_hours": remaining,
            "can_submit_baijiahao": remaining == 0,
        },
    )


def assert_wait_elapsed(published_at: str, wait_hours: int = DEFAULT_WAIT_HOURS) -> AdapterResult:
    result = confirm_publication(published_at, wait_hours)
    if not result.ok:
        return result
    if not result.data.get("can_submit_baijiahao"):
        return AdapterResult(
            ok=False,
            code="wait_active",
            message=f"Baijiahao submit blocked until {result.data['wait_until']}.",
            data=result.data,
        )
    return result


@guarded("toutiao.baijiahao")
def submit_baijiahao(**kwargs) -> AdapterResult:
    return AdapterResult(ok=False, code="not_implemented", message="Live Baijiahao submit is disabled in this build path.")

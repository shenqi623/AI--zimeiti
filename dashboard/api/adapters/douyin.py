from __future__ import annotations

from pathlib import Path

from dashboard.api.adapters.common import AdapterResult, guarded


def preview(account: str, content_path: str, title: str = "", scheduled_at: str | None = None) -> AdapterResult:
    """Read-only content validation. Never opens a browser fill."""
    root = Path(content_path) if content_path else None
    errors = []
    if not account:
        errors.append("Account is required.")
    if not root or not root.exists():
        errors.append("Content folder was not found.")
    elif root.is_file():
        errors.append("Content path must be a folder.")
    summary = {
        "platform": "douyin",
        "account": account,
        "content_path": str(root) if root else "",
        "title": title or (root.name if root else ""),
        "scheduled_at": scheduled_at,
        "images": sorted(p.name for p in root.glob("*.png"))[:12] if root and root.exists() else [],
    }
    return AdapterResult(ok=not errors, code="validation" if errors else "ok", message="; ".join(errors), data=summary)


@guarded("douyin.confirm")
def confirm(**kwargs) -> AdapterResult:
    return AdapterResult(ok=False, code="not_implemented", message="Live Douyin submit is disabled in this build path.")


@guarded("douyin.verify")
def verify(task_id: int, account: str, date: str, post: str) -> AdapterResult:
    return AdapterResult(ok=True, data={"task_id": task_id, "account": account, "date": date, "post": post})


@guarded("douyin.retry")
def retry(task_id: int, account: str, date: str, post: str) -> AdapterResult:
    return AdapterResult(ok=True, data={"task_id": task_id, "account": account, "date": date, "post": post})

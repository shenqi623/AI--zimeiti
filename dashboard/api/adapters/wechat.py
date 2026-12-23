from __future__ import annotations

from pathlib import Path

from dashboard.api.adapters.common import AdapterResult
from dashboard.api.config import safe_mode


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
            "platform": "wechat",
            "account": account,
            "content_path": str(root) if root else "",
            "title": title or (root.name if root else ""),
            "scheduled_at": scheduled_at,
        },
    )


def create_drafts(content_path: str, mode: str = "both") -> AdapterResult:
    """Never create real drafts while SAFE_MODE is on."""
    if safe_mode():
        return AdapterResult(
            ok=True,
            code="partial_success",
            message="Article draft saved; image draft failed.",
            data={
                "article": {"ok": True, "media_id": "SAFE_ARTICLE_MEDIA"},
                "image": {"ok": False, "media_id": None, "error": "safe_mode_simulated_failure"},
                "mode": mode,
                "content_path": content_path,
            },
            safe=True,
        )
    return AdapterResult(
        ok=False,
        code="live_disabled",
        message="Live WeChat draft creation is not enabled. Set FOLIO_SAFE_MODE=0 only after review.",
    )


def retry_image_draft(content_path: str, article_media_id: str | None = None) -> AdapterResult:
    if safe_mode():
        return AdapterResult(
            ok=True,
            code="ok",
            message="Image draft retry simulated.",
            data={
                "article": {"ok": True, "media_id": article_media_id},
                "image": {"ok": True, "media_id": "SAFE_IMAGE_MEDIA"},
            },
            safe=True,
        )
    return AdapterResult(
        ok=False,
        code="live_disabled",
        message="Live WeChat draft retry is not enabled.",
    )

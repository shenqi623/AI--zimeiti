from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Header, HTTPException, Request

from publisher_store import database, resolve as store_resolve

from dashboard.api.adapters import douyin, toutiao, wechat
from dashboard.api.adapters.common import consume_token, issue_token, validate_token
from dashboard.api.config import safe_mode
from dashboard.api.platforms import is_enabled
from dashboard.api import schemas
from dashboard.api.services import jobs as job_service
from dashboard.api.services import tasks as task_service

router = APIRouter(prefix="/api")


def _origin_ok(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    return origin.startswith("http://127.0.0.1") or origin.startswith("http://localhost")


def _require_local(request: Request):
    if not _origin_ok(request):
        raise HTTPException(status_code=403, detail={
            "code": "forbidden_origin",
            "message": "Only local Folio origins are allowed.",
        })


@router.post("/accounts/check")
def check_account(body: dict, request: Request):
    _require_local(request)
    platform = body.get("platform")
    account = body.get("account")
    if not platform or not is_enabled(platform):
        raise HTTPException(status_code=400, detail={"code": "platform_disabled", "message": "Platform is not enabled."})
    return {
        "platform": platform,
        "account": account,
        "connection": "unknown",
        "lastCheckedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
        "note": "Connection checks are not available for this channel yet." if safe_mode() else None,
    }


@router.post("/tasks/preview")
def preview_task(body: schemas.PreviewIn, request: Request):
    _require_local(request)
    if not is_enabled(body.platform):
        raise HTTPException(status_code=400, detail={"code": "platform_disabled", "message": "Platform is not enabled."})
    adapter = {
        "douyin": douyin,
        "toutiao": toutiao,
        "weitoutiao": toutiao,
        "baijiahao": toutiao,
        "wechat_article": wechat,
        "wechat_tietu": wechat,
    }[body.platform]
    result = adapter.preview(body.account, body.content_path, body.title, body.scheduled_at)
    payload = body.model_dump()
    token = issue_token(payload) if result.ok else None
    return {
        "ok": result.ok,
        "token": token,
        "summary": result.data,
        "errors": [] if result.ok else [result.message or "Validation failed."],
        "safeMode": safe_mode(),
    }


@router.post("/tasks/confirm")
def confirm_task(body: schemas.ConfirmIn, request: Request):
    _require_local(request)
    if not is_enabled(body.platform):
        raise HTTPException(status_code=400, detail={"code": "platform_disabled", "message": "Platform is not enabled."})
    payload = {
        "platform": body.platform,
        "account": body.account,
        "content_path": body.content_path,
        "title": body.title,
        "scheduled_at": body.scheduled_at,
    }
    if not validate_token(body.token, payload):
        raise HTTPException(status_code=409, detail={
            "code": "token_invalid",
            "message": "Confirmation expired. Review the task again.",
            "nextStep": "Run preview again before confirming.",
        })

    def worker():
        if body.platform.startswith("wechat"):
            result = wechat.create_drafts(body.content_path)
        elif body.platform == "douyin":
            result = douyin.confirm(**payload)
        else:
            result = toutiao.confirm(**payload)
        consume_token(body.token)
        return {"ok": result.ok, "code": result.code, "message": result.message, "data": result.data, "safe": result.safe}

    job = job_service.enqueue("confirm", worker)
    return {"ok": True, "jobId": job.id, "taskIds": [], "safeMode": safe_mode()}


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    job = job_service.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Job not found."})
    return {
        "id": job.id,
        "action": job.action,
        "status": job.status,
        "result": job.result,
        "error": job.error,
        "createdAt": job.created_at,
        "updatedAt": job.updated_at,
    }


@router.post("/tasks/{task_id}/resolve")
def resolve_task(task_id: int, body: schemas.ResolveIn, request: Request):
    _require_local(request)
    if not body.confirmed:
        raise HTTPException(status_code=400, detail={
            "code": "confirmation_required",
            "message": "Manual confirmation is required before resolving.",
        })
    task = task_service.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Task not found."})
    if "review_manually" not in task["allowedActions"] and task["status"] != "needs_manual_check":
        raise HTTPException(status_code=409, detail={
            "code": "action_not_allowed",
            "message": "Resolve is not allowed for this task.",
        })
    try:
        store_resolve(task_id, body.result, body.remote_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail={
            "code": "resolve_rejected",
            "message": "We couldn’t complete this action. Check Activity for details.",
            "nextStep": str(exc),
        }) from exc
    return {"ok": True, "id": task_id, "result": body.result}


@router.post("/tasks/{task_id}/verify")
def verify_task(task_id: int, request: Request):
    _require_local(request)
    task = task_service.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Task not found."})
    if "verify" not in task["allowedActions"] and "check_status" not in task["allowedActions"]:
        raise HTTPException(status_code=409, detail={"code": "action_not_allowed", "message": "Verify is not allowed."})
    if task["platform"] != "douyin":
        raise HTTPException(status_code=409, detail={"code": "unsupported", "message": "Verify is only available for Douyin."})
    date, post = task["item"].split("/", 1)
    result = douyin.verify(task_id, task["account"], date, post)
    return {"ok": result.ok, "id": task_id, "status": "verified" if result.ok else task["status"], "safe": result.safe, "message": result.message}


@router.post("/tasks/{task_id}/retry")
def retry_task(task_id: int, request: Request):
    _require_local(request)
    task = task_service.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Task not found."})
    if "retry" not in task["allowedActions"]:
        raise HTTPException(status_code=409, detail={"code": "action_not_allowed", "message": "Only confirmed failures can be retried."})
    date, post = task["item"].split("/", 1)

    def worker():
        return douyin.retry(task_id, task["account"], date, post).__dict__

    job = job_service.enqueue("retry", worker)
    return {"ok": True, "id": task_id, "jobId": job.id, "safeMode": safe_mode()}


@router.post("/tasks/{task_id}/confirm-publication")
def confirm_publication(task_id: int, body: schemas.ConfirmPublicationIn, request: Request):
    _require_local(request)
    task = task_service.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Task not found."})
    if "confirm_publication" not in task["allowedActions"] and task["platform"] not in {"toutiao", "weitoutiao", "baijiahao"}:
        raise HTTPException(status_code=409, detail={"code": "action_not_allowed", "message": "Confirm publication is not allowed."})
    result = toutiao.confirm_publication(body.published_at)
    if not result.ok:
        raise HTTPException(status_code=400, detail={"code": result.code, "message": result.message})
    with database() as db:
        row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        details = json.loads(row["details"] or "{}")
        details.update({
            "published_at": result.data["published_at"],
            "wait_until": result.data["wait_until"],
            "remaining_hours": result.data["remaining_hours"],
            "awaiting_publication": False,
        })
        db.execute(
            "UPDATE tasks SET status=?, details=?, updated_at=? WHERE id=?",
            (
                "submitted",
                json.dumps(details, ensure_ascii=False),
                datetime.now().astimezone().isoformat(timespec="seconds"),
                task_id,
            ),
        )
    return {"ok": True, "id": task_id, **result.data}


@router.post("/tasks/{task_id}/retry-image-draft")
def retry_image_draft(task_id: int, request: Request):
    _require_local(request)
    task = task_service.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Task not found."})
    if "retry_image_draft" not in task["allowedActions"]:
        raise HTTPException(status_code=409, detail={"code": "action_not_allowed", "message": "Image draft retry is not allowed."})
    article_id = None
    drafts = task.get("wechatDrafts") or {}
    if drafts.get("article"):
        article_id = drafts["article"].get("mediaId")
    path = str((task.get("details") or {}).get("content_path") or "")
    result = wechat.retry_image_draft(path, article_id)
    return {"ok": result.ok, "id": task_id, "data": result.data, "safe": result.safe}

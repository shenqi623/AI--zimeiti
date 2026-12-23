from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from dashboard.api import schemas
from dashboard.api.config import safe_mode
from dashboard.api.services import settings_store, tasks as task_service

router = APIRouter(prefix="/api")


@router.get("/health")
def health():
    return {"ok": True, "safeMode": safe_mode()}


@router.get("/bootstrap", response_model=schemas.BootstrapOut)
def bootstrap():
    return task_service.bootstrap()


@router.get("/tasks", response_model=list[schemas.TaskOut])
def list_tasks(
    q: str | None = None,
    date: str | None = None,
    account: str | None = None,
    platform: str | None = None,
    status: str | None = None,
    hour: int | None = Query(default=None),
):
    return task_service.list_tasks(
        q=q, date=date, account=account, platform=platform, status=status, hour=hour,
    )


@router.get("/tasks/{task_id}", response_model=schemas.TaskOut)
def get_task(task_id: int):
    task = task_service.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail={
            "code": "not_found",
            "message": "Task not found.",
        })
    return task


@router.get("/timeline", response_model=list[schemas.TimelineBucketOut])
def timeline(date: str | None = None):
    return task_service.timeline(date)


@router.get("/accounts", response_model=list[schemas.AccountOut])
def accounts():
    return task_service.list_accounts()


@router.get("/events", response_model=list[schemas.ActivityOut])
def events():
    return task_service.list_activity()


@router.get("/calendar", response_model=list[schemas.CalendarDayOut])
def calendar(from_: str | None = Query(default=None, alias="from"), to: str | None = None):
    return task_service.calendar(from_, to)


@router.get("/settings", response_model=schemas.SettingsOut)
def get_settings():
    return settings_store.load_settings()


@router.put("/settings", response_model=schemas.SettingsOut)
def put_settings(body: schemas.SettingsIn):
    return settings_store.save_settings(body.model_dump())

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class TaskOut(BaseModel):
    id: int
    platform: str
    account: str
    item: str
    title: str
    status: str
    scheduledAt: Optional[str] = None
    updatedAt: str
    details: dict[str, Any] = Field(default_factory=dict)
    allowedActions: list[str] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)
    commentPlan: Optional[dict[str, Any]] = None
    wechatDrafts: Optional[dict[str, Any]] = None
    publication: Optional[dict[str, Any]] = None


class BootstrapOut(BaseModel):
    onboarded: bool
    lastSyncAt: Optional[str] = None
    safeMode: bool
    counts: dict[str, int]


class AccountOut(BaseModel):
    platform: str
    account: str
    displayName: str
    connection: str
    lastCheckedAt: Optional[str] = None
    note: Optional[str] = None


class ActivityOut(BaseModel):
    id: str
    at: str
    action: str
    result: str
    taskId: Optional[int] = None
    platform: Optional[str] = None
    title: Optional[str] = None


class CalendarItem(BaseModel):
    id: int
    time: Optional[str] = None
    title: str
    platform: str
    account: str
    status: str
    conflict: bool = False
    waitUntil: Optional[str] = None


class CalendarDayOut(BaseModel):
    date: str
    items: list[CalendarItem]


class TimelineBucketOut(BaseModel):
    hour: int
    count: int
    taskIds: list[int]


class SettingsIn(BaseModel):
    contentRoots: dict[str, str] = Field(default_factory=dict)
    defaultAccount: str = "deve"
    density: Literal["comfortable", "compact"] = "comfortable"
    reduceMotion: bool = False
    onboarded: bool = False


class SettingsOut(SettingsIn):
    pass


class ResolveIn(BaseModel):
    result: Literal["submitted", "failed"]
    remote_id: Optional[str] = None
    confirmed: bool = False


class ConfirmPublicationIn(BaseModel):
    published_at: str


class PreviewIn(BaseModel):
    platform: str
    account: str
    content_path: str = ""
    title: str = ""
    scheduled_at: Optional[str] = None


class ConfirmIn(PreviewIn):
    token: str


class ErrorOut(BaseModel):
    code: str
    message: str
    eventId: Optional[str] = None
    nextStep: Optional[str] = None

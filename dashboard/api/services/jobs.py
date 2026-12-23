from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable


@dataclass
class Job:
    id: str
    action: str
    status: str = "queued"
    result: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now().astimezone().isoformat(timespec="seconds"))
    updated_at: str = field(default_factory=lambda: datetime.now().astimezone().isoformat(timespec="seconds"))


_LOCK = threading.Lock()
_JOBS: dict[str, Job] = {}


def get_job(job_id: str) -> Job | None:
    with _LOCK:
        return _JOBS.get(job_id)


def enqueue(action: str, worker: Callable[[], dict[str, Any]]) -> Job:
    job = Job(id=str(uuid.uuid4()), action=action)

    def run():
        with _LOCK:
            job.status = "running"
            job.updated_at = datetime.now().astimezone().isoformat(timespec="seconds")
        try:
            result = worker()
            with _LOCK:
                job.status = "completed"
                job.result = result
                job.updated_at = datetime.now().astimezone().isoformat(timespec="seconds")
        except Exception as exc:  # noqa: BLE001 - surface to UI
            with _LOCK:
                job.status = "failed"
                job.error = str(exc)
                job.updated_at = datetime.now().astimezone().isoformat(timespec="seconds")

    with _LOCK:
        _JOBS[job.id] = job
    thread = threading.Thread(target=run, name=f"folio-job-{job.id}", daemon=True)
    thread.start()
    return job

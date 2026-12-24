"""Independent revenue job. Failure must not affect the 09:00 article scrape."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ..paths import default_data_dir, project_root
from ..storage import ACCOUNT, exclusive
from .phase6_schema import connect_isolated, guard_write
from .phase7_schema import migrate
from .revenue import ROOT as PHASE6_ROOT
from .revenue import collect_range, persist_collected, save_json, yesterday

TZ = ZoneInfo("Asia/Shanghai")


def phase7_dir() -> Path:
    override = os.getenv("WECHAT_REVENUE_STATE_DIR", "").strip()
    path = Path(override) if override else default_data_dir() / "phase7"
    path.mkdir(parents=True, exist_ok=True)
    return path


CONFIG = project_root() / "wechat.revenue.toml"


def load_schedule() -> dict:
    data = {
        "first_collect": "09:30",
        "retry_pending": "14:00",
        "final_check": "20:00",
        "history_repair_days": 7,
        "task_name": "wechat-mp-revenue-daily",
    }
    if CONFIG.exists():
        for line in CONFIG.read_text(encoding="utf8").splitlines():
            if "=" not in line or line.strip().startswith(("#", "[")):
                continue
            key, value = [x.strip() for x in line.split("=", 1)]
            if key in data:
                data[key] = int(value) if value.isdigit() else value
    return data


def job_kind(now: datetime | None = None) -> str:
    now = now or datetime.now(TZ)
    stamp = now.strftime("%H:%M")
    cfg = load_schedule()
    if stamp < cfg["retry_pending"]:
        return "first"
    if stamp < cfg["final_check"]:
        return "retry_pending"
    return "final_check"


def already_confirmed(db, account: str, day: str) -> bool:
    row = db.execute(
        "SELECT COUNT(*) FROM mp_revenue_daily WHERE account=? AND stat_date=? AND income_status IN ('预估','真实零值','已结算') AND ad_slot_id<>'ALL'",
        (account, day),
    ).fetchone()
    return bool(row and row[0])


def run_job(db_path: Path, *, apply: bool = False, kind: str | None = None) -> dict:
    started = time.monotonic()
    started_at = datetime.now(TZ).isoformat(timespec="seconds")
    kind = kind or job_kind()
    day = yesterday()
    result = {
        "kind": kind,
        "day": str(day),
        "started_at": started_at,
        "api_calls": 0,
        "retries": 0,
        "status": "失败",
        "reason": "",
    }
    lock_cm = None
    try:
        waited = 0
        while True:
            try:
                lock_cm = exclusive("wechat-release")
                lock_cm.__enter__()
                break
            except RuntimeError:
                if waited >= 1800:
                    raise
                time.sleep(15)
                waited += 15
                result["retries"] = int(result.get("retries") or 0) + 1
        result["lock_wait_sec"] = waited
        if apply:
            from .phase6_schema import is_production, production_write_allowed
            guard_write(db_path, allow_production=production_write_allowed() and is_production(db_path))
        db = connect_isolated(db_path) if apply or db_path.exists() else None
        try:
            if db is not None:
                migrate(db)
                if kind in ("retry_pending", "final_check") and already_confirmed(db, ACCOUNT, str(day)):
                    result.update(status="跳过", reason="昨日收入已确认，避免高频重复采集")
                    return result
            start = day
            if kind == "history_repair":
                start = day - timedelta(days=int(load_schedule().get("history_repair_days") or 7) - 1)
            elif kind == "weekly_reconcile":
                start = day - timedelta(days=29)
            collected = collect_range(ACCOUNT, start, day, dry_run=not apply)
            result["api_calls"] = 2
            result["pending_days"] = collected.get("pending_days")
            result["rows"] = len(collected.get("rows") or [])
            save_json(phase7_dir() / f"revenue-job-{day}-{kind}.json", collected)
            if apply and db is not None:
                persist_collected(db, ACCOUNT, collected)
                db.execute(
                    """INSERT OR REPLACE INTO mp_revenue_jobs(
                        job_id, account, kind, started_at, finished_at, elapsed_sec, api_calls, retries, status, reason, checkpoint)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (f"{day}-{kind}", ACCOUNT, kind, started_at, datetime.now(TZ).isoformat(timespec="seconds"),
                     round(time.monotonic() - started, 2), result["api_calls"], result["retries"],
                     "成功", "", str(day)),
                )
                db.commit()
            result["status"] = "成功"
        finally:
            if db is not None:
                db.close()
    except Exception as exc:
        result["reason"] = type(exc).__name__ + ": " + str(exc)[:160]
        result["status"] = "失败"
    finally:
        if lock_cm is not None:
            lock_cm.__exit__(None, None, None)
    result["elapsed_sec"] = round(time.monotonic() - started, 2)
    result["finished_at"] = datetime.now(TZ).isoformat(timespec="seconds")
    state = phase7_dir()
    (state / "revenue-job-last.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    return result

"""Read-only production fingerprints. Whole-file hash plus WeChat business tables."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from wechat_mp_publisher.core.paths import default_data_dir
from wechat_mp_publisher.core.storage import PRODUCTION

WECHAT_TABLES = (
    "mp_works",
    "mp_work_aliases",
    "mp_snapshots",
    "mp_daily_channels",
    "mp_account_daily",
    "mp_fans_daily",
    "mp_audience",
    "mp_collection_runs",
    "mp_revenue_daily",
    "mp_revenue_jobs",
    "mp_revenue_revisions",
    "mp_inc_state",
    "mp_sync_state",
    "mp_review_queue",
)
OTHER_TABLES = ("events", "tasks")


def _file_sha(path: Path) -> dict:
    data = path.read_bytes()
    return {
        "path": str(path),
        "size": path.stat().st_size,
        "mtime": path.stat().st_mtime,
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _table_digest(db: sqlite3.Connection, name: str) -> dict:
    exists = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    if not exists:
        return {"exists": False}
    rows = db.execute(f"SELECT * FROM {name}").fetchall()
    payload = json.dumps(rows, ensure_ascii=False, default=str, separators=(",", ":"))
    return {
        "exists": True,
        "rows": len(rows),
        "sha256": hashlib.sha256(payload.encode("utf8")).hexdigest(),
    }


def fingerprint(db_path: Path | None = None) -> dict:
    path = Path(db_path or PRODUCTION)
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        wechat = {name: _table_digest(db, name) for name in WECHAT_TABLES}
        other = {name: _table_digest(db, name) for name in OTHER_TABLES}
    finally:
        db.close()
    data = default_data_dir()
    shadow = data / "shadow5" / "2026-12-24"
    state_files = {}
    for rel in (
        "phase7/revenue-job-last.json",
        "shadow5/ledger.json",
        "shadow5/2026-12-24/report.json",
        "shadow5/2026-12-24/plan.json",
    ):
        item = data / rel
        state_files[rel] = _file_sha(item) if item.is_file() else {"exists": False, "path": str(item)}
    return {
        "db_file": _file_sha(path),
        "wechat_tables": wechat,
        "other_tables": other,
        "state_files": state_files,
        "shadow_dir_exists": shadow.is_dir(),
    }


def wechat_unchanged(before: dict, after: dict) -> bool:
    return before.get("wechat_tables") == after.get("wechat_tables")

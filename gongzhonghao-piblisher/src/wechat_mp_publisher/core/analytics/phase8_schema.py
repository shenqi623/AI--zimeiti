"""Phase 8 schema: trend recovery watermarks and schedule queues."""
from __future__ import annotations

from .phase7_schema import VERSION as PHASE7_VERSION
from .phase7_schema import migrate as migrate7

VERSION = 3

TABLES = (
    "mp_trend_state",
    "mp_trend_files",
    "mp_schedule_queue",
)


def migrate(db) -> int:
    migrate7(db)
    db.execute("""CREATE TABLE IF NOT EXISTS mp_trend_state (
        account TEXT PRIMARY KEY,
        last_successful_trend_start TEXT,
        last_successful_trend_end TEXT,
        last_successful_trend_at TEXT,
        last_successful_observation_date TEXT,
        last_successful_sync_at TEXT,
        last_successful_article_at TEXT,
        trend_data_status TEXT,
        missing_date_ranges TEXT,
        recovery_status TEXT,
        retry_count INTEGER,
        last_active_ids TEXT,
        note TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_trend_files (
        account TEXT NOT NULL,
        query_start TEXT NOT NULL,
        query_end TEXT NOT NULL,
        path TEXT NOT NULL,
        queried_at TEXT,
        cutoff TEXT,
        status TEXT,
        sha256 TEXT,
        PRIMARY KEY(account, query_start, query_end, path))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_schedule_queue (
        account TEXT NOT NULL,
        work_id TEXT NOT NULL,
        queued_at TEXT NOT NULL,
        priority INTEGER,
        reasons TEXT,
        status TEXT,
        PRIMARY KEY(account, work_id, queued_at))""")
    db.execute("INSERT OR IGNORE INTO mp_phase6_version(version, applied_at) VALUES(?, datetime('now'))", (VERSION,))
    return VERSION


def rollback(db) -> None:
    for name in reversed(TABLES):
        db.execute(f"DROP TABLE IF EXISTS {name}")

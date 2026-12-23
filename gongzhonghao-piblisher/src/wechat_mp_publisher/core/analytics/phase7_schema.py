"""Phase 7 schema extensions. Production writes stay locked."""
from __future__ import annotations

from .phase6_schema import VERSION as PHASE6_VERSION
from .phase6_schema import connect_isolated, current_version, guard_write, is_production, migrate as migrate6

VERSION = 2

TABLES = (
    "mp_classification_history",
    "mp_fund_snapshots",
    "mp_withdrawals",
    "mp_revenue_jobs",
    "mp_phase7_migrations",
)


def migrate(db) -> int:
    migrate6(db)
    db.execute("""CREATE TABLE IF NOT EXISTS mp_classification_history (
        account TEXT NOT NULL,
        work_id TEXT NOT NULL,
        changed_at TEXT NOT NULL,
        field TEXT NOT NULL,
        old_value TEXT,
        new_value TEXT,
        source TEXT,
        version TEXT,
        PRIMARY KEY(account, work_id, changed_at, field))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_fund_snapshots (
        account TEXT NOT NULL,
        captured_at TEXT NOT NULL,
        available_balance_fen INTEGER,
        settled_income_fen INTEGER,
        withdrawn_fen INTEGER,
        received_fen INTEGER,
        source TEXT,
        note TEXT,
        PRIMARY KEY(account, captured_at))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_withdrawals (
        account TEXT NOT NULL,
        withdrawal_id TEXT NOT NULL,
        amount_fen INTEGER,
        status TEXT,
        apply_time TEXT,
        completed_time TEXT,
        actual_received_fen INTEGER,
        captured_at TEXT,
        source TEXT,
        note TEXT,
        PRIMARY KEY(account, withdrawal_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_revenue_jobs (
        job_id TEXT PRIMARY KEY,
        account TEXT NOT NULL,
        kind TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        elapsed_sec REAL,
        api_calls INTEGER,
        retries INTEGER,
        status TEXT,
        reason TEXT,
        checkpoint TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_phase7_migrations (
        batch_id TEXT PRIMARY KEY,
        created_at TEXT,
        status TEXT,
        db_fingerprint_before TEXT,
        db_fingerprint_after TEXT,
        note TEXT)""")
    db.execute("CREATE TABLE IF NOT EXISTS mp_phase6_version(version INTEGER PRIMARY KEY, applied_at TEXT)")
    db.execute("INSERT OR IGNORE INTO mp_phase6_version(version, applied_at) VALUES(?, datetime('now'))", (VERSION,))
    return VERSION


def rollback(db) -> None:
    for name in reversed(TABLES):
        db.execute(f"DROP TABLE IF EXISTS {name}")


def current_phase7(db) -> int:
    row = db.execute("SELECT MAX(version) FROM mp_phase6_version").fetchone() if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='mp_phase6_version'"
    ).fetchone() else None
    return int((row[0] if row else 0) or 0)

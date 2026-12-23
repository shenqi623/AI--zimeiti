"""Phase 6 schema: idempotent, rollbackable. Production writes stay locked."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from ..storage import PRODUCTION

VERSION = 1

TABLES = (
    "mp_phase6_version",
    "mp_classifications",
    "mp_classification_audit",
    "mp_longtail",
    "mp_longtail_windows",
    "mp_revenue_daily",
    "mp_revenue_work",
    "mp_settlements",
    "mp_revenue_revisions",
    "mp_revenue_meta",
    "mp_shadow_audit",
)


def is_production(path) -> bool:
    resolved = Path(path).resolve()
    if resolved == PRODUCTION:
        return True
    try:
        return resolved.exists() and PRODUCTION.exists() and resolved.samefile(PRODUCTION)
    except OSError:
        return False


def production_write_allowed() -> bool:
    return os.getenv("WECHAT_PHASE6_ALLOW_PRODUCTION") == "1"


def guard_write(path, *, allow_production: bool = False) -> Path:
    resolved = Path(path).resolve()
    if is_production(resolved) and not allow_production:
        raise ValueError("未经确认禁止修改生产数据库")
    if allow_production and not production_write_allowed():
        raise ValueError("生产库写入需要显式环境开关")
    return resolved


def current_version(db) -> int:
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='mp_phase6_version'").fetchone():
        return 0
    row = db.execute("SELECT MAX(version) FROM mp_phase6_version").fetchone()
    return int(row[0] or 0)


def migrate(db) -> int:
    db.execute("CREATE TABLE IF NOT EXISTS mp_phase6_version(version INTEGER PRIMARY KEY, applied_at TEXT)")
    if current_version(db) >= VERSION:
        return current_version(db)
    db.execute("""CREATE TABLE IF NOT EXISTS mp_classifications (
        account TEXT NOT NULL,
        work_id TEXT NOT NULL,
        title TEXT,
        content_category TEXT,
        content_subcategory TEXT,
        topic_angle TEXT,
        visual_feature TEXT,
        hotspot_type TEXT,
        classification_status TEXT NOT NULL,
        classification_source TEXT,
        classification_version TEXT,
        classified_at TEXT,
        manual INTEGER NOT NULL DEFAULT 0,
        pending_reason TEXT,
        updated_at TEXT,
        PRIMARY KEY(account, work_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_classification_audit (
        account TEXT NOT NULL,
        work_id TEXT NOT NULL,
        audit_date TEXT NOT NULL,
        title TEXT,
        missing_fields TEXT,
        classification_source TEXT,
        pending_reason TEXT,
        handle_status TEXT,
        PRIMARY KEY(account, work_id, audit_date))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_longtail (
        account TEXT NOT NULL,
        work_id TEXT NOT NULL,
        as_of TEXT NOT NULL,
        title TEXT,
        publish_date TEXT,
        first_read_date TEXT,
        first_surge_date TEXT,
        days_since_publish INTEGER,
        peak_daily_read_uv INTEGER,
        last_growth_date TEXT,
        yesterday_read_delta INTEGER,
        yesterday_like_delta INTEGER,
        yesterday_share_delta INTEGER,
        yesterday_save_delta INTEGER,
        yesterday_follow_delta INTEGER,
        secondary_surge_count INTEGER,
        secondary_surge_dates TEXT,
        surge_reason TEXT,
        surge_threshold INTEGER,
        window_kind TEXT,
        note TEXT,
        PRIMARY KEY(account, work_id, as_of))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_longtail_windows (
        account TEXT NOT NULL,
        work_id TEXT NOT NULL,
        as_of TEXT NOT NULL,
        window_name TEXT NOT NULL,
        window_kind TEXT NOT NULL,
        observe_date TEXT,
        read_uv INTEGER,
        like_uv INTEGER,
        share_uv INTEGER,
        save_uv INTEGER,
        follow_uv INTEGER,
        note TEXT,
        PRIMARY KEY(account, work_id, as_of, window_name, window_kind))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_revenue_daily (
        account TEXT NOT NULL,
        stat_date TEXT NOT NULL,
        ad_slot_id TEXT NOT NULL,
        ad_slot_name TEXT,
        ad_requests INTEGER,
        ad_impressions INTEGER,
        ad_clicks INTEGER,
        ad_ctr REAL,
        ad_fill_rate REAL,
        ecpm_fen INTEGER,
        estimated_income_fen INTEGER,
        income_status TEXT NOT NULL,
        captured_at TEXT,
        source TEXT,
        note TEXT,
        PRIMARY KEY(account, stat_date, ad_slot_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_revenue_work (
        account TEXT NOT NULL,
        stat_date TEXT NOT NULL,
        work_id TEXT NOT NULL,
        platform_work_id TEXT,
        title TEXT,
        ad_slot_id TEXT NOT NULL,
        read_uv INTEGER,
        read_pv INTEGER,
        ad_impressions INTEGER,
        ad_clicks INTEGER,
        estimated_income_fen INTEGER,
        income_per_1000_readers REAL,
        follow_uv INTEGER,
        content_category TEXT,
        content_subcategory TEXT,
        topic_angle TEXT,
        attribution_status TEXT,
        captured_at TEXT,
        note TEXT,
        PRIMARY KEY(account, stat_date, work_id, ad_slot_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_settlements (
        account TEXT NOT NULL,
        settlement_id TEXT NOT NULL,
        period_start TEXT,
        period_end TEXT,
        estimated_income_fen INTEGER,
        confirmed_income_fen INTEGER,
        deduction_fen INTEGER,
        actual_received_fen INTEGER,
        settlement_status TEXT,
        payment_date TEXT,
        captured_at TEXT,
        note TEXT,
        PRIMARY KEY(account, settlement_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_revenue_revisions (
        account TEXT NOT NULL,
        kind TEXT NOT NULL,
        record_key TEXT NOT NULL,
        captured_at TEXT NOT NULL,
        source TEXT,
        payload TEXT,
        PRIMARY KEY(account, kind, record_key, captured_at))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_revenue_meta (
        account TEXT PRIMARY KEY,
        opened_at TEXT,
        opened_source TEXT,
        capability_json TEXT,
        captured_at TEXT,
        note TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS mp_shadow_audit (
        day TEXT PRIMARY KEY,
        report TEXT,
        recalc TEXT,
        diff TEXT,
        audited_at TEXT)""")
    db.execute("INSERT OR IGNORE INTO mp_phase6_version(version, applied_at) VALUES(?, datetime('now'))", (VERSION,))
    return VERSION


def rollback(db) -> None:
    for name in reversed(TABLES):
        db.execute(f"DROP TABLE IF EXISTS {name}")


def connect_isolated(path) -> sqlite3.Connection:
    db = sqlite3.connect(str(path))
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db

"""Phase 7 production migration planner. Apply stays locked without explicit authorization."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ..storage import PRODUCTION, exclusive
from .phase6_schema import TABLES as PHASE6_TABLES
from .phase6_schema import connect_isolated, current_version, guard_write, is_production, migrate as migrate6
from .phase7_schema import TABLES as PHASE7_TABLES
from .phase7_schema import VERSION as PHASE7_VERSION
from .phase7_schema import migrate as migrate7, rollback as rollback7
from .phase8_schema import TABLES as PHASE8_TABLES
from .phase8_schema import VERSION, migrate as migrate8, rollback as rollback8

TZ = ZoneInfo("Asia/Shanghai")
ROOT = Path(__file__).resolve().parents[4] / ".wechat-mp-data" / "phase7"
ISOLATED = ROOT / "isolated" / "publisher.db"
LOCK = ROOT / "migrate.lock"


def journal_path(path: Path) -> Path:
    ROOT.mkdir(parents=True, exist_ok=True)
    return ROOT / f"migrate-journal-{path.resolve().name}.json"


def now_str() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def table_names(db) -> list[str]:
    return [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY 1")]


def business_counts(db) -> dict:
    names = [n for n in table_names(db) if n.startswith("mp_") or n.startswith("wechat_")]
    out = {}
    for name in names:
        out[name] = db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
    return out


def copy_production_readonly(dest: Path = ISOLATED) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(PRODUCTION.as_uri() + "?mode=ro", uri=True)
    dst = sqlite3.connect(str(dest))
    src.backup(dst)
    dst.close()
    src.close()
    return dest


def backup_db(path: Path) -> Path:
    stamp = datetime.now(TZ).strftime("%Y%m%d%H%M%S")
    folder = ROOT / "backup"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{path.name}.{stamp}.bak"
    shutil.copy2(path, target)
    return target


def acquire_lock():
    ROOT.mkdir(parents=True, exist_ok=True)
    if LOCK.exists():
        raise RuntimeError("迁移锁已存在，禁止并发执行")
    LOCK.write_text(now_str(), encoding="utf8")
    return LOCK


def release_lock():
    LOCK.unlink(missing_ok=True)


def load_journal(path: Path | None = None) -> dict:
    target = journal_path(path) if path is not None else ROOT / "migrate-journal.json"
    if target.exists():
        return json.loads(target.read_text(encoding="utf8"))
    return {}


def save_journal(data: dict, path: Path | None = None) -> None:
    target = journal_path(path) if path is not None else ROOT / "migrate-journal.json"
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def diff_tables(path: Path) -> list[dict]:
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    names = set(table_names(db))
    db.close()
    rows = []
    for name in list(PHASE6_TABLES) + list(PHASE7_TABLES) + list(PHASE8_TABLES):
        rows.append({
            "table": name,
            "exists": int(name in names),
            "action": "keep" if name in names else "create",
        })
    return rows


def write_diff_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["table", "exists", "action"])
        writer.writeheader()
        writer.writerows(rows)


def dry_run(path: Path) -> dict:
    return {
        "mode": "dry-run",
        "path": str(path),
        "production": is_production(path),
        "fingerprint": fingerprint(path) if path.exists() else None,
        "diff": diff_tables(path) if path.exists() else [],
        "note": "不修改数据库",
    }


def apply(path: Path, *, allow_production: bool = False, batch_id: str | None = None) -> dict:
    guard_write(path, allow_production=allow_production)
    acquire_lock()
    try:
        journal = load_journal(path)
        if journal.get("status") == "applied" and journal.get("path") == str(path) and journal.get("fingerprint_after") and int(journal.get("version") or 0) >= VERSION:
            return {**journal, "idempotent": True}
        before_fp = fingerprint(path)
        backup = backup_db(path)
        db = connect_isolated(path)
        try:
            before_counts = business_counts(db)
            migrate6(db)
            migrate7(db)
            migrate8(db)
            db.commit()
            after_counts = business_counts(db)
            integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            db.close()
        after_fp = fingerprint(path)
        for name, count in before_counts.items():
            if name in PHASE6_TABLES or name in PHASE7_TABLES or name in PHASE8_TABLES or name == "mp_phase6_version":
                continue
            if after_counts.get(name) != count:
                raise RuntimeError("业务数据行数变化: " + name)
        batch = batch_id or hashlib.sha256((str(path) + before_fp + now_str()).encode()).hexdigest()
        result = {
            "status": "applied",
            "batch_id": batch,
            "path": str(path),
            "backup": str(backup),
            "fingerprint_before": before_fp,
            "fingerprint_after": after_fp,
            "integrity": integrity,
            "counts_before": before_counts,
            "counts_after": after_counts,
            "version": VERSION,
            "at": now_str(),
        }
        save_journal(result, path)
        return result
    except Exception:
        journal = load_journal(path)
        journal["status"] = "partial"
        journal["error_at"] = now_str()
        save_journal(journal, path)
        raise
    finally:
        release_lock()


def resume(path: Path, *, allow_production: bool = False) -> dict:
    journal = load_journal(path)
    if journal.get("status") == "applied":
        return verify(path)
    return apply(path, allow_production=allow_production, batch_id=journal.get("batch_id"))


def rollback(path: Path, *, allow_production: bool = False, force_drop: bool = False) -> dict:
    guard_write(path, allow_production=allow_production)
    acquire_lock()
    try:
        db = connect_isolated(path)
        try:
            for name in list(PHASE8_TABLES) + list(PHASE7_TABLES):
                if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone():
                    count = db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                    if count and not force_drop:
                        raise RuntimeError("新增表已有业务数据，回滚需 force_drop: " + name)
            rollback8(db)
            rollback7(db)
            db.commit()
        finally:
            db.close()
        result = {"status": "rolled_back", "path": str(path), "at": now_str(), "fingerprint": fingerprint(path)}
        save_journal(result, path)
        return result
    finally:
        release_lock()


def verify(path: Path) -> dict:
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        names = set(table_names(db))
        missing = [n for n in list(PHASE6_TABLES) + list(PHASE7_TABLES) + list(PHASE8_TABLES) if n not in names]
        counts = business_counts(db)
    finally:
        db.close()
    journal = load_journal(path)
    fp = fingerprint(path)
    return {
        "integrity": integrity,
        "missing": missing,
        "fingerprint": fp,
        "journal_match": (not journal.get("fingerprint_after")) or journal.get("fingerprint_after") == fp,
        "counts": counts,
        "ok": integrity == "ok" and not missing,
    }


def production_plan() -> dict:
    ROOT.mkdir(parents=True, exist_ok=True)
    prod = dry_run(PRODUCTION)
    write_diff_csv(ROOT / "生产数据库迁移差异清单.csv", prod["diff"])
    docs = Path(__file__).resolve().parents[4] / "docs"
    write_diff_csv(docs / "生产数据库迁移差异清单.csv", prod["diff"])
    if ISOLATED.exists():
        iso = ISOLATED
    else:
        iso = copy_production_readonly()
    isolated_dry = dry_run(iso)
    return {"production": prod, "isolated_copy": isolated_dry, "isolated_path": str(iso)}

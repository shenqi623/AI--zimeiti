"""Content classification. Never overwrite manual values or change weights."""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .phase6_schema import migrate

TZ = ZoneInfo("Asia/Shanghai")
VERSION = "phase10-v1"
REQUIRED = ("content_category", "content_subcategory", "topic_angle", "hotspot_type")
OPTIONAL = ("visual_feature",)
FIELDS = REQUIRED + OPTIONAL + (
    "classification_status", "classification_source", "classification_version", "classified_at",
)
MANUAL_SOURCES = {"manual", "import", "sheets_01", "sheets_20"}
ISOLATED_IDS = {"wx_20261207_03", "wx_20261209_05"}


def now_str() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def _blank(value) -> bool:
    return value is None or str(value).strip() == ""


def missing_fields(row: dict) -> list[str]:
    return [name for name in REQUIRED if _blank(row.get(name))]


def status_for(row: dict) -> str:
    if row.get("classification_status") == "已确认" and not missing_fields(row):
        return "已确认"
    if missing_fields(row):
        return "待确认"
    return row.get("classification_status") or "待确认"


def is_isolated(work_id: str, work: dict | None = None) -> bool:
    note = str((work or {}).get("note") or "")
    return work_id in ISOLATED_IDS or note.startswith(("ISOLATED:", "ISOLATED_DUP:", "REVIEW_DUP:"))


def visual_optional_empty(row: dict) -> bool:
    return _blank(row.get("visual_feature"))


def load_sheet_map(rows: list[dict]) -> dict[str, dict]:
    out = {}
    for row in rows:
        wid = str(row.get("work_id") or "").strip()
        if not wid:
            continue
        category = str(row.get("category") or row.get("content_category") or "").strip()
        angle = str(row.get("angle") or row.get("content_subcategory") or "").strip()
        topic = str(row.get("topic_angle") or "").strip()
        visual = str(row.get("visual_feature") or "").strip()
        hotspot = str(row.get("hotspot_type") or "").strip()
        filled = bool(category or angle or topic or visual or hotspot)
        out[wid] = {
            "content_category": category or None,
            "content_subcategory": angle or None,
            "topic_angle": topic or None,
            "visual_feature": visual or None,
            "hotspot_type": hotspot or None,
            "classification_source": "sheets_01" if filled else None,
            "manual": 1 if filled else 0,
        }
    return out


def load_import(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def existing(db, account: str) -> dict[str, dict]:
    migrate(db)
    return {r["work_id"]: dict(r) for r in db.execute(
        "SELECT * FROM mp_classifications WHERE account=?", (account,))}


def upsert(db, account: str, work_id: str, payload: dict, *, source: str, manual: bool) -> str:
    migrate(db)
    old = db.execute(
        "SELECT * FROM mp_classifications WHERE account=? AND work_id=?",
        (account, work_id),
    ).fetchone()
    if old and old["manual"] and not manual:
        return "kept_manual"
    row = dict(old) if old else {
        "account": account, "work_id": work_id, "manual": 0,
        "classification_version": VERSION,
    }
    for key in ("title", "content_category", "content_subcategory", "topic_angle",
                "visual_feature", "hotspot_type"):
        if key in payload and not _blank(payload[key]):
            if old and old["manual"] and not _blank(old[key]) and not manual:
                continue
            row[key] = str(payload[key]).strip()
    if manual:
        row["manual"] = 1
    row["classification_source"] = source
    row["classification_version"] = VERSION
    row["classification_status"] = "已确认" if manual and not missing_fields(row) else status_for(row)
    if row["classification_status"] != "已确认":
        row["classification_status"] = "待确认"
        row["pending_reason"] = payload.get("pending_reason") or (
            "缺少" + "、".join(missing_fields(row)) if missing_fields(row) else "待人工确认"
        )
    else:
        row["pending_reason"] = payload.get("pending_reason")
        if old and old["classification_status"] == "已确认" and old["classified_at"]:
            row["classified_at"] = old["classified_at"]
        else:
            row["classified_at"] = payload.get("classified_at") or now_str()
    row["updated_at"] = now_str()
    db.execute(
        """INSERT INTO mp_classifications(
            account, work_id, title, content_category, content_subcategory, topic_angle,
            visual_feature, hotspot_type, classification_status, classification_source,
            classification_version, classified_at, manual, pending_reason, updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(account, work_id) DO UPDATE SET
            title=excluded.title,
            content_category=excluded.content_category,
            content_subcategory=excluded.content_subcategory,
            topic_angle=excluded.topic_angle,
            visual_feature=excluded.visual_feature,
            hotspot_type=excluded.hotspot_type,
            classification_status=excluded.classification_status,
            classification_source=excluded.classification_source,
            classification_version=excluded.classification_version,
            classified_at=excluded.classified_at,
            manual=excluded.manual,
            pending_reason=excluded.pending_reason,
            updated_at=excluded.updated_at""",
        (account, work_id, row.get("title"), row.get("content_category"),
         row.get("content_subcategory"), row.get("topic_angle"), row.get("visual_feature"),
         row.get("hotspot_type"), row["classification_status"], row.get("classification_source"),
         row.get("classification_version"), row.get("classified_at"), int(row.get("manual") or 0),
         row.get("pending_reason"), row["updated_at"]),
    )
    return "updated"


def sync_works(db, account: str, works: dict, sheet_map: dict | None = None) -> dict:
    migrate(db)
    sheet_map = sheet_map or {}
    stats = {"kept_manual": 0, "updated": 0, "pending": 0, "confirmed": 0}
    saved = existing(db, account)
    for wid, work in works.items():
        current = saved.get(wid) or {}
        sheet = sheet_map.get(wid) or {}
        payload = {"title": work.get("title")}
        source = current.get("classification_source") or "inventory"
        manual = bool(current.get("manual"))
        if current.get("manual"):
            stats["kept_manual"] += 1
            payload.update({k: current.get(k) for k in FIELDS if k in current})
            upsert(db, account, wid, payload, source=source, manual=True)
        else:
            if not _blank(work.get("category")):
                payload["content_category"] = work["category"]
                source = "db_category"
                manual = True
            elif sheet.get("manual"):
                payload.update({k: sheet.get(k) for k in ("content_category", "content_subcategory")})
                source = "sheets_01"
                manual = True
            if not _blank(work.get("angle")) and _blank(payload.get("content_subcategory")):
                payload["content_subcategory"] = work["angle"]
            gaps = missing_fields({**current, **payload})
            if gaps:
                payload["pending_reason"] = (
                    "缺少可靠分类来源" if "content_category" in gaps else "核心分类待确认"
                )
            result = upsert(db, account, wid, payload, source=source, manual=manual)
            stats[result] = stats.get(result, 0) + 1
        row = db.execute(
            "SELECT classification_status FROM mp_classifications WHERE account=? AND work_id=?",
            (account, wid),
        ).fetchone()
        stats["confirmed" if row["classification_status"] == "已确认" else "pending"] += 1
    return stats


def import_manual(db, account: str, rows: list[dict]) -> dict:
    migrate(db)
    stats = {"imported": 0, "skipped": 0}
    for row in rows:
        wid = str(row.get("work_id") or "").strip()
        if not wid:
            stats["skipped"] += 1
            continue
        upsert(db, account, wid, row, source="import", manual=True)
        stats["imported"] += 1
    return stats


def audit(db, account: str, works: dict, audit_date: str) -> list[dict]:
    migrate(db)
    saved = existing(db, account)
    missing = []
    for wid, work in works.items():
        row = saved.get(wid) or {}
        if is_isolated(wid, work):
            record = {
                "work_id": wid,
                "title": work.get("title"),
                "missing_fields": "",
                "classification_source": row.get("classification_source") or "",
                "pending_reason": "隔离作品不参与分类调权",
                "handle_status": "不参与调权",
                "content_category": row.get("content_category") or "",
                "eligible_for_weight": 0,
            }
            db.execute(
                """INSERT INTO mp_classification_audit(
                    account, work_id, audit_date, title, missing_fields, classification_source,
                    pending_reason, handle_status)
                   VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(account, work_id, audit_date) DO UPDATE SET
                    title=excluded.title, missing_fields=excluded.missing_fields,
                    classification_source=excluded.classification_source,
                    pending_reason=excluded.pending_reason, handle_status=excluded.handle_status""",
                (account, wid, audit_date, record["title"], record["missing_fields"],
                 record["classification_source"], record["pending_reason"], record["handle_status"]),
            )
            continue
        gaps = missing_fields(row) if row else list(REQUIRED)
        handle = "待确认" if gaps or row.get("classification_status") != "已确认" else "完整"
        pending = row.get("pending_reason") or ("未建档" if not row else "")
        record = {
            "work_id": wid,
            "title": work.get("title"),
            "missing_fields": "、".join(gaps) if gaps else "",
            "classification_source": row.get("classification_source") or "",
            "pending_reason": pending,
            "handle_status": handle,
            "content_category": row.get("content_category") or "",
            "eligible_for_weight": int(handle == "完整"),
        }
        db.execute(
            """INSERT INTO mp_classification_audit(
                account, work_id, audit_date, title, missing_fields, classification_source,
                pending_reason, handle_status)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(account, work_id, audit_date) DO UPDATE SET
                title=excluded.title, missing_fields=excluded.missing_fields,
                classification_source=excluded.classification_source,
                pending_reason=excluded.pending_reason, handle_status=excluded.handle_status""",
            (account, wid, audit_date, record["title"], record["missing_fields"],
             record["classification_source"], record["pending_reason"], record["handle_status"]),
        )
        if handle != "完整":
            missing.append(record)
    return missing


def write_missing_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["work_id", "title", "missing_fields", "classification_source",
              "pending_reason", "handle_status", "content_category"]
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def weight_eligible(row: dict) -> bool:
    if is_isolated(str(row.get("work_id") or ""), row):
        return False
    return row.get("classification_status") == "已确认" and not missing_fields(row)

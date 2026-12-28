"""Classification sync. ChatGPT fills categories; this module stores, matches and verifies."""
from __future__ import annotations

import csv
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .classification import (
    FIELDS,
    ISOLATED_IDS,
    OPTIONAL,
    REQUIRED,
    VERSION,
    _blank,
    existing,
    is_isolated,
    missing_fields,
    now_str,
    upsert,
)
from .incremental import clean_title
from .phase7_schema import migrate

TZ = ZoneInfo("Asia/Shanghai")
SYNC_VERSION = "phase10-v1"
PROTECTED = REQUIRED + OPTIONAL
FILL_FIELDS = REQUIRED + OPTIONAL
IDENTITY_PENDING = "平台身份待核验"


def _history(db, account, work_id, field, old, new, source):
    migrate(db)
    if (old or "") == (new or ""):
        return
    db.execute(
        """INSERT OR IGNORE INTO mp_classification_history(
            account, work_id, changed_at, field, old_value, new_value, source, version)
           VALUES(?,?,?,?,?,?,?,?)""",
        (account, work_id, now_str(), field, old, new, source, SYNC_VERSION),
    )


def detect_conflict(old: dict, incoming: dict) -> list[str]:
    conflicts = []
    if not old:
        return conflicts
    for key in PROTECTED:
        left, right = old.get(key), incoming.get(key)
        if _blank(left) or _blank(right):
            continue
        if str(left).strip() != str(right).strip():
            conflicts.append(key)
    return conflicts


def apply_row(db, account: str, work_id: str, payload: dict, *, source: str, manual: bool) -> str:
    migrate(db)
    old = existing(db, account).get(work_id) or {}
    if old.get("classification_status") == "已确认":
        for key in PROTECTED:
            if _blank(payload.get(key)) and not _blank(old.get(key)):
                payload[key] = old[key]
    conflicts = detect_conflict(old, payload) if old.get("manual") else []
    if conflicts and not manual:
        return "conflict:" + "、".join(conflicts)
    if old.get("manual") and not manual:
        return "kept_manual"
    for key in PROTECTED:
        if key in payload:
            _history(db, account, work_id, key, old.get(key), payload.get(key), source)
    return upsert(db, account, work_id, payload, source=source, manual=manual)


def import_rows(db, account: str, rows: list[dict]) -> dict:
    stats = {"imported": 0, "skipped": 0, "conflict": 0, "kept_manual": 0}
    for row in rows:
        wid = str(row.get("work_id") or "").strip()
        if not wid:
            stats["skipped"] += 1
            continue
        result = apply_row(db, account, wid, row, source="import", manual=True)
        if result.startswith("conflict"):
            stats["conflict"] += 1
        elif result == "kept_manual":
            stats["kept_manual"] += 1
        else:
            stats["imported"] += 1
    return stats


def export_template(works: dict, saved: dict, sheet_map: dict, path: Path, isolated: list[dict] | None = None) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "work_id", "platform_work_id", "title", "publish_date", "publish_time",
        "content_category", "content_subcategory", "topic_angle",
        "visual_feature", "hotspot_type", "classification_status",
        "classification_source", "classification_version", "classified_at", "note",
    ]
    isolated = isolated or []
    isolated_ids = {r["work_id"] for r in isolated}
    main = []
    for wid, work in sorted(works.items()):
        if wid in isolated_ids or (work.get("note") or "").startswith(("ISOLATED:", "ISOLATED_DUP:", "REVIEW_DUP:")):
            continue
        row = saved.get(wid) or {}
        sheet = sheet_map.get(wid) or {}
        main.append({
            "work_id": wid,
            "platform_work_id": work.get("msgid") or work.get("platform_work_id") or "",
            "title": work.get("title") or "",
            "publish_date": work.get("publish_date") or "",
            "publish_time": work.get("publish_time") or "",
            "content_category": row.get("content_category") or sheet.get("content_category") or work.get("category") or "",
            "content_subcategory": row.get("content_subcategory") or sheet.get("content_subcategory") or work.get("angle") or "",
            "topic_angle": row.get("topic_angle") or "",
            "visual_feature": row.get("visual_feature") or "",
            "hotspot_type": row.get("hotspot_type") or "",
            "classification_status": row.get("classification_status") or "待确认",
            "classification_source": row.get("classification_source") or "",
            "classification_version": row.get("classification_version") or "",
            "classified_at": row.get("classified_at") or "",
            "note": "请ChatGPT填写分类，程序不自动生成" if (work.get("msgid") or work.get("platform_work_id")) else "请ChatGPT填写分类，程序不自动生成；平台作品ID待核验",
        })
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(main)
        if isolated:
            writer.writerow({k: "" for k in fields} | {"work_id": "", "title": "以下隔离或重复作品不参与分类调权"})
            for item in isolated:
                writer.writerow({
                    "work_id": item.get("work_id"),
                    "platform_work_id": item.get("msgid") or item.get("platform_work_id") or "",
                    "title": item.get("title"),
                    "publish_date": item.get("publish_date"),
                    "publish_time": item.get("publish_time"),
                    "note": item.get("note") or "隔离/重复",
                    "classification_status": "不参与调权",
                })
    return {"rows": len(main), "isolated": len(isolated), "path": str(path)}


def verify(db, account: str, works: dict) -> dict:
    saved = existing(db, account)
    missing = []
    confirmed = 0
    conflicts = []
    for wid, work in works.items():
        row = saved.get(wid) or {}
        gaps = missing_fields(row) if row else list(REQUIRED)
        if row.get("classification_status") == "已确认" and not gaps:
            confirmed += 1
        else:
            missing.append({"work_id": wid, "title": work.get("title"), "missing": gaps})
        if row and detect_conflict(row, work):
            conflicts.append(wid)
    return {
        "works": len(works),
        "confirmed": confirmed,
        "pending": len(missing),
        "conflicts": conflicts,
        "missing": missing,
        "version": SYNC_VERSION,
        "base_version": VERSION,
    }


def backfill_works(db, account: str) -> dict:
    """Copy confirmed classification into local works only when category is empty. Never overwrite manual sheet values."""
    migrate(db)
    updated = 0
    for row in db.execute("SELECT work_id, content_category, content_subcategory, classification_status FROM mp_classifications WHERE account=?", (account,)):
        if row["classification_status"] != "已确认":
            continue
        current = db.execute("SELECT category, angle FROM mp_works WHERE account=? AND work_id=?", (account, row["work_id"])).fetchone()
        if not current:
            continue
        category = current["category"] if current["category"] else row["content_category"]
        angle = current["angle"] if current["angle"] else row["content_subcategory"]
        if category != current["category"] or angle != current["angle"]:
            db.execute("UPDATE mp_works SET category=?, angle=? WHERE account=? AND work_id=?",
                       (category, angle, account, row["work_id"]))
            updated += 1
    return {"updated": updated}


def key_of(header) -> str:
    return str(header).split()[0] if str(header).strip() else ""


def parse_grid(grid: list) -> list[dict]:
    if not grid:
        return []
    headers = [key_of(h) for h in grid[0]]
    rows = []
    for raw in grid[1:]:
        item = {headers[i]: (raw[i] if i < len(raw) else "") for i in range(len(headers))}
        if str(item.get("work_id") or "").strip():
            rows.append(item)
    return rows


def norm_date(value) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    text = str(value).strip()
    if "T" in text:
        text = text.split("T")[0]
    if " " in text:
        text = text.split()[0]
    if text.replace(".", "", 1).isdigit():
        serial = float(text)
        if serial > 20000:
            base = datetime(1899, 12, 30)
            return (base + timedelta(days=int(serial))).date().isoformat()
    return text[:10]


def norm_id(value) -> str:
    text = str(value or "").strip()
    if text.endswith(".0") and text.replace(".", "", 1).isdigit():
        return text[:-2]
    return text


def fill_payload(row: dict) -> dict:
    payload = {}
    for key in FILL_FIELDS:
        value = row.get(key)
        if key == "content_category" and _blank(value):
            value = row.get("category")
        if key == "content_subcategory" and _blank(value):
            value = row.get("angle")
        payload[key] = None if _blank(value) else str(value).strip()
    return payload


def identity_issues(sheet_row: dict, work: dict) -> list[str]:
    issues = []
    if clean_title(str(sheet_row.get("title") or "")) != clean_title(str(work.get("title") or "")):
        issues.append("标题不一致")
    sheet_date = norm_date(sheet_row.get("publish_date"))
    work_date = norm_date(work.get("publish_date"))
    if sheet_date and work_date and sheet_date != work_date:
        issues.append("发表日期不一致")
    sheet_pid = norm_id(sheet_row.get("platform_work_id") or sheet_row.get("msgid"))
    work_pid = norm_id(work.get("msgid") or work.get("platform_work_id"))
    if sheet_pid and work_pid and sheet_pid != work_pid:
        issues.append("平台ID冲突")
    return issues


def identity_pending(sheet_row: dict, work: dict) -> bool:
    return not norm_id(work.get("msgid")) or not norm_id(sheet_row.get("platform_work_id"))


def confirmed_conflict(old: dict, incoming: dict) -> list[str]:
    if not old or old.get("classification_status") != "已确认":
        return []
    return detect_conflict(old, incoming)


def sheet20_record(work: dict, saved: dict, online: dict, *, isolated: bool = False,
                   identity_conflict: list[str] | None = None,
                   class_conflict: list[str] | None = None,
                   pending_identity: bool = False) -> dict:
    fills = {key: (online.get(key) if not _blank(online.get(key)) else "") for key in FILL_FIELDS}
    if isolated:
        return {
            "work_id": work.get("work_id") or online.get("work_id"),
            "platform_work_id": work.get("msgid") or online.get("platform_work_id") or "",
            "title": online.get("title") or work.get("title") or "",
            "publish_date": online.get("publish_date") or work.get("publish_date") or "",
            "publish_time": work.get("publish_time") or online.get("publish_time") or "",
            **fills,
            "classification_source": online.get("classification_source") or saved.get("classification_source") or "",
            "classification_status": "不参与调权",
            "missing_fields": "",
            "pending_reason": "隔离作品不参与分类调权",
            "classified_at": online.get("classified_at") or saved.get("classified_at") or "",
            "handle_status": "不参与调权",
        }
    gaps = missing_fields(fills)
    status = saved.get("classification_status") or "待确认"
    handle = "待确认"
    pending = saved.get("pending_reason") or ""
    if identity_conflict:
        handle = "身份冲突"
        status = "待确认"
        pending = "身份冲突：" + "、".join(identity_conflict)
    elif class_conflict:
        handle = "分类冲突"
        status = "待确认"
        pending = "分类冲突：" + "、".join(class_conflict)
    elif not gaps and status == "已确认":
        handle = "完整"
        pending = IDENTITY_PENDING if pending_identity else ""
    else:
        pending = pending or ("缺少" + "、".join(gaps) if gaps else "待人工确认")
        if pending_identity:
            pending = (pending + "；" if pending else "") + IDENTITY_PENDING
    return {
        "work_id": work.get("work_id") or online.get("work_id"),
        "platform_work_id": (
            (online.get("platform_work_id") or work.get("msgid") or "")
            if identity_conflict else
            (work.get("msgid") or online.get("platform_work_id") or "")
        ),
        "title": online.get("title") or work.get("title") or "",
        "publish_date": online.get("publish_date") or work.get("publish_date") or "",
        "publish_time": (
            (online.get("publish_time") or work.get("publish_time") or "")
            if identity_conflict else
            (work.get("publish_time") or online.get("publish_time") or "")
        ),
        **fills,
        "classification_source": saved.get("classification_source") or online.get("classification_source") or "",
        "classification_status": status if not gaps else "待确认",
        "missing_fields": "、".join(gaps),
        "pending_reason": pending,
        "classified_at": saved.get("classified_at") or online.get("classified_at") or "",
        "handle_status": handle,
    }


def refresh_sheet20(backend, records: list[dict]) -> dict:
    from . import phase6_sheets as p6
    existing_rows = backend.read_all(p6.SHEET_20)
    if not existing_rows:
        raise ValueError("缺少工作表 " + p6.SHEET_20)
    headers = [key_of(h) for h in existing_rows[0]]
    index = {}
    for i, raw in enumerate(existing_rows[1:], 2):
        item = {headers[j]: (raw[j] if j < len(raw) else "") for j in range(len(headers))}
        wid = str(item.get("work_id") or "").strip()
        if wid:
            index[wid] = (i, item, raw)
    pending_updates = []
    pending_adds = []
    added = updated = unchanged = 0
    for record in records:
        wid = str(record.get("work_id") or "").strip()
        values = p6.row_values(p6.SHEET_20, record)
        if wid in index:
            row_no, old, raw = index[wid]
            for field in FILL_FIELDS:
                if not _blank(old.get(field)):
                    values[headers.index(field)] = old.get(field)
                elif field == "visual_feature":
                    values[headers.index(field)] = ""
            if p6._same_row(raw, values):
                unchanged += 1
            else:
                pending_updates.append((row_no, values))
                updated += 1
        else:
            pending_adds.append(values)
            added += 1
    p6._flush_updates(backend, p6.SHEET_20, pending_updates)
    if pending_adds:
        backend.append_rows(p6.SHEET_20, pending_adds)
    return {"sheet": p6.SHEET_20, "added": added, "updated": updated, "unchanged": unchanged}


def update_sheet01(backend, updates: dict[str, dict]) -> dict:
    grid = backend.read_all("01 作品")
    if not grid:
        return {"updated": 0}
    headers = [key_of(h) for h in grid[0]]
    try:
        cat_i = headers.index("category")
        ang_i = headers.index("angle")
        id_i = headers.index("work_id")
    except ValueError:
        return {"updated": 0, "note": "01表缺少分类列"}
    pending = []
    updated = 0
    for i, raw in enumerate(grid[1:], 2):
        wid = str(raw[id_i] if id_i < len(raw) else "").strip()
        item = updates.get(wid)
        if not item:
            continue
        row = list(raw) + [""] * max(0, len(headers) - len(raw))
        changed = False
        if not _blank(item.get("content_category")) and str(row[cat_i] or "") != str(item["content_category"]):
            row[cat_i] = item["content_category"]
            changed = True
        if not _blank(item.get("content_subcategory")) and str(row[ang_i] or "") != str(item["content_subcategory"]):
            row[ang_i] = item["content_subcategory"]
            changed = True
        if changed:
            pending.append((i, row[:max(len(raw), len(headers))]))
            updated += 1
    from . import phase6_sheets as p6
    p6._flush_updates(backend, "01 作品", pending)
    return {"updated": updated}


def production_sync(db, account: str, backend, *, apply: bool = False) -> dict:
    from .classification import audit
    from . import phase6_sheets as p6

    if apply:
        migrate(db)
        saved = existing(db, account)
    else:
        saved = {r["work_id"]: dict(r) for r in db.execute(
            "SELECT * FROM mp_classifications WHERE account=?", (account,))}
    works = {r["work_id"]: dict(r) for r in db.execute("SELECT * FROM mp_works WHERE account=?", (account,))}
    grid20 = backend.read_all(p6.SHEET_20) if p6.SHEET_20 in backend.worksheet_titles() else []
    rows20 = parse_grid(grid20)
    by_id = {}
    duplicates = []
    for row in rows20:
        wid = str(row.get("work_id") or "").strip()
        if wid in by_id:
            duplicates.append(wid)
        by_id[wid] = row

    stats = {
        "read": len(rows20),
        "synced": 0,
        "complete": 0,
        "conflict": 0,
        "identity_conflict": 0,
        "identity_pending": 0,
        "isolated": 0,
        "pending_new": 0,
        "visual_optional": 0,
        "kept_sheet": 0,
        "unchanged": 0,
        "conflicts": [],
        "identity_conflicts": [],
        "isolated_ids": [],
        "pending_ids": [],
    }
    sheet01_updates = {}
    refresh_rows = []
    seen = set()

    for wid, online in by_id.items():
        work = works.get(wid) or {"work_id": wid, "title": online.get("title"), "publish_date": online.get("publish_date")}
        isolated = is_isolated(wid, works.get(wid) or online)
        if isolated:
            stats["isolated"] += 1
            stats["isolated_ids"].append(wid)
            refresh_rows.append(sheet20_record(work, saved.get(wid) or {}, online, isolated=True))
            continue
        if wid in duplicates or wid not in works:
            stats["identity_conflict"] += 1
            stats["identity_conflicts"].append(wid)
            refresh_rows.append(sheet20_record(work, saved.get(wid) or {}, online, identity_conflict=["work_id无法唯一匹配"]))
            continue
        issues = identity_issues(online, works[wid])
        pending_id = identity_pending(online, works[wid])
        if pending_id:
            stats["identity_pending"] += 1
        payload = fill_payload(online)
        old = saved.get(wid) or {}
        class_conflict = confirmed_conflict(old, payload)
        if issues:
            stats["identity_conflict"] += 1
            stats["identity_conflicts"].append(wid)
            refresh_rows.append(sheet20_record(works[wid], old, online, identity_conflict=issues, pending_identity=pending_id))
            continue
        if class_conflict:
            stats["conflict"] += 1
            stats["conflicts"].append({"work_id": wid, "fields": class_conflict})
            refresh_rows.append(sheet20_record(works[wid], old, online, class_conflict=class_conflict, pending_identity=pending_id))
            continue
        complete = not missing_fields(payload)
        if _blank(payload.get("visual_feature")):
            stats["visual_optional"] += 1
        if apply:
            payload["title"] = works[wid].get("title")
            if pending_id:
                payload["pending_reason"] = IDENTITY_PENDING if complete else None
            result = apply_row(db, account, wid, payload, source="sheets_20", manual=True)
            if str(result).startswith("conflict"):
                stats["conflict"] += 1
                stats["conflicts"].append({"work_id": wid, "fields": str(result)})
                refresh_rows.append(sheet20_record(works[wid], old, online, class_conflict=[str(result)], pending_identity=pending_id))
                continue
            if complete:
                stats["synced"] += 1
                sheet01_updates[wid] = payload
            else:
                stats["pending_new"] += 1
                stats["pending_ids"].append(wid)
        elif complete:
            stats["synced"] += 1
        seen.add(wid)

    saved = existing(db, account)
    for wid, work in works.items():
        if wid in by_id:
            online = by_id[wid]
            if any(r.get("work_id") == wid for r in refresh_rows):
                continue
            row = saved.get(wid) or {}
            pending_id = identity_pending(online, work)
            refresh_rows.append(sheet20_record(work, row, online, pending_identity=pending_id))
            if row.get("classification_status") == "已确认" and not missing_fields(row):
                stats["complete"] += 1
            continue
        if is_isolated(wid, work):
            stats["isolated"] += 1
            stats["isolated_ids"].append(wid)
            continue
        stats["pending_new"] += 1
        stats["pending_ids"].append(wid)
        if apply:
            upsert(db, account, wid, {"title": work.get("title"), "pending_reason": "新作品待分类"}, source="inventory", manual=False)
        refresh_rows.append(sheet20_record(
            work, (existing(db, account) if apply else saved).get(wid) or {},
            {"work_id": wid, "title": work.get("title"), "publish_date": work.get("publish_date"),
             "publish_time": work.get("publish_time"), "platform_work_id": work.get("msgid") or ""},
            pending_identity=not norm_id(work.get("msgid")),
        ))

    extra = {}
    if apply:
        extra["backfill"] = backfill_works(db, account)
        extra["audit"] = len(audit(db, account, works, datetime.now(TZ).date().isoformat()))
        extra["sheet01"] = update_sheet01(backend, sheet01_updates)
        extra["sheet20"] = refresh_sheet20(backend, refresh_rows)
        extra["docs"] = p6.patch_classification_docs(backend)
        db.commit()
    stats["complete"] = sum(
        1 for wid, work in works.items()
        if not is_isolated(wid, work)
        and (existing(db, account).get(wid) or {}).get("classification_status") == "已确认"
        and not missing_fields(existing(db, account).get(wid) or {})
    ) if apply else stats["synced"]
    stats["extra"] = extra
    stats["version"] = SYNC_VERSION
    return stats

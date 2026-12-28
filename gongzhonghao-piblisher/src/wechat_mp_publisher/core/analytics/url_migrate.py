"""Independent URL migration. Decoupled from incremental strategy replay."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ..paths import default_data_dir, project_root
from ..storage import ACCOUNT, PRODUCTION
from .classification import ISOLATED_IDS
from .governance import SID
from .incremental import readonly
from .phase6_schema import is_production
from .schema import SHEET_01
from .url_sync import load_inventory, plan_url_fill, sync_inventory_urls

TZ = ZoneInfo("Asia/Shanghai")
DEFAULT_DAY = "2026-12-25"
DEFAULT_BATCH = "urlfill_20261225_batch1"
TODAY_WORK = "wx_20261225_01"
INVENTORY_RELATIVE = (
    Path("runs") / "20261225_090002" / "inventory.json",
    Path("downloads") / "20261225_090210" / "inventory.json",
    Path("shadow5") / "2026-12-25" / "inventory.json",
)
HOLD_MARKS = ("ISOLATED", "ISOLATED_DUP", "REVIEW_DUP")
APPROVED_JOINT_FINGERPRINT = "50545293c4426b4563cf6eebdc6a5f6e48df8edc27a38b146e5cca526cb59115"
APPROVED_CONFLICTS = (
    "wx_20261213_01",
    "wx_20261213_02",
    "wx_20261213_03",
    "wx_20261214_01",
    "wx_20261214_02",
    "wx_20261218_01",
    "wx_20261218_05",
)
APPROVED_PLAN = project_root() / "docs" / "第八阶段最终修正-20261225" / "03 首批无冲突迁移计划.csv"


def now_str() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def blank(value) -> bool:
    return not str(value or "").strip()


def norm(value) -> str:
    return str(value or "").strip()


def migrate_dir(day: str = DEFAULT_DAY) -> Path:
    path = default_data_dir() / "phase8_dev" / day / "url_migrate"
    path.mkdir(parents=True, exist_ok=True)
    return path


def batch_dir(day: str = DEFAULT_DAY, batch_id: str = DEFAULT_BATCH) -> Path:
    path = migrate_dir(day) / batch_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(Path(path).read_bytes())
    return digest.hexdigest()


def payload_sha256(payload) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(raw.encode("utf8")).hexdigest()


def db_url_fingerprint(path: Path) -> dict:
    db = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)
    try:
        rows = list(db.execute(
            "SELECT work_id, IFNULL(msgid,''), IFNULL(url,'') FROM mp_works WHERE account=? ORDER BY work_id",
            (ACCOUNT,),
        ))
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        db.close()
    encoded = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    return {
        "works": len(rows),
        "urls": sum(1 for row in rows if str(row[2]).strip()),
        "sha256": hashlib.sha256(encoded.encode("utf8")).hexdigest(),
        "integrity": integrity,
    }


def sheet_url_fingerprint(rows: list[dict]) -> dict:
    slim = sorted((norm(row.get("work_id")), norm(row.get("url"))) for row in rows if norm(row.get("work_id")))
    return {"rows": len(slim), "sha256": payload_sha256(slim)}


def source_fingerprint(db_path: Path, sheet_rows: list[dict]) -> dict:
    db_fp = db_url_fingerprint(db_path)
    sheet_fp = sheet_url_fingerprint(sheet_rows)
    return {
        "db": db_fp,
        "sheet": sheet_fp,
        "sha256": payload_sha256({"db": db_fp["sha256"], "sheet": sheet_fp["sha256"]}),
    }


def backup_db(src: Path, dest: Path) -> dict:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    source = sqlite3.connect(Path(src).as_uri() + "?mode=ro", uri=True)
    target = sqlite3.connect(str(dest))
    try:
        source.backup(target)
        integrity = target.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        target.close()
        source.close()
    if integrity != "ok":
        raise RuntimeError(f"数据库备份完整性失败: {integrity}")
    return {"path": str(dest), "sha256": file_sha256(dest), "integrity": integrity, "fingerprint": db_url_fingerprint(dest)}


def read_sheet_01() -> list[dict]:
    from wechat_mp_publisher.core.config import load_dotenv_files
    from .google_proxy import apply_system_proxy_for_google
    from .sheets import open_backend

    load_dotenv_files()
    apply_system_proxy_for_google()
    os.environ.setdefault("SPREADSHEET_ID", SID)
    backend = open_backend(spreadsheet_id=SID)
    grid = backend.read_all(SHEET_01)
    if not grid:
        return []
    header = [str(cell) for cell in grid[0]]
    rows = []
    for index, raw in enumerate(grid[1:], 2):
        item = {header[i]: raw[i] if i < len(raw) else "" for i in range(len(header))}
        if item.get("work_id"):
            item["_sheet_row"] = index
            rows.append(item)
    return rows


def load_sheet_rows(path: Path | None = None) -> list[dict]:
    if path is None:
        return read_sheet_01()
    return json.loads(Path(path).read_text(encoding="utf8"))


def save_sheet_rows(rows: list[dict], dest: Path) -> dict:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8")
    return {"rows": len(rows), "sha256": file_sha256(dest), "path": str(dest), "fingerprint": sheet_url_fingerprint(rows)}


def backup_sheet_urls(rows: list[dict], dest: Path) -> dict:
    dest.parent.mkdir(parents=True, exist_ok=True)
    slim = [{
        "sheet_row": row.get("_sheet_row") or "",
        "work_id": row.get("work_id"),
        "url": row.get("url") or "",
        "title": row.get("title") or "",
        "publish_time": row.get("publish_time") or "",
        "note": row.get("note") or "",
    } for row in rows]
    dest.write_text(json.dumps(slim, ensure_ascii=False, indent=2), encoding="utf8")
    return {"rows": len(slim), "sha256": file_sha256(dest), "path": str(dest)}


def inventory_paths() -> list[Path]:
    root = default_data_dir()
    return [root / rel for rel in INVENTORY_RELATIVE if (root / rel).is_file()]


def load_inventories() -> dict:
    files = []
    by_msgid = {}
    for path in inventory_paths():
        rows = load_inventory(path)
        files.append({"path": str(path), "sha256": file_sha256(path), "rows": len(rows)})
        mapped = {}
        for row in rows:
            mid = norm(row.get("msgid"))
            if mid:
                mapped.setdefault(mid, []).append(row)
        by_msgid[str(path)] = mapped
    return {"files": files, "by_path": by_msgid}


def primary_inventory() -> list[dict]:
    paths = inventory_paths()
    if not paths:
        raise FileNotFoundError("缺少冻结发表清单 inventory.json")
    return load_inventory(paths[0])


def load_works(db_path: Path) -> tuple[list[dict], dict]:
    db = readonly(db_path)
    try:
        works = [dict(row) for row in db.execute(
            "SELECT work_id, msgid, url, title, publish_date, publish_time, note FROM mp_works WHERE account=? ORDER BY work_id",
            (ACCOUNT,),
        )]
        holds = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='mp_inc_state'").fetchone():
            for row in db.execute("SELECT work_id, state FROM mp_inc_state"):
                holds[row["work_id"]] = json.loads(row["state"] or "{}")
        aliases = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='mp_work_aliases'").fetchone():
            aliases = [dict(row) for row in db.execute(
                "SELECT work_id, alias_kind, alias_value, updated_at FROM mp_work_aliases WHERE account=?",
                (ACCOUNT,),
            )]
    finally:
        db.close()
    return works, {"holds": holds, "aliases": aliases}


def isolated_mark(work_id: str, work: dict | None, hold: str, sheet_row: dict | None) -> str:
    note = norm((work or {}).get("note") or (sheet_row or {}).get("note"))
    if work_id in ISOLATED_IDS:
        return "历史隔离行"
    if hold:
        return f"历史隔离 hold={hold}"
    if note.startswith(HOLD_MARKS) or note.startswith(("ISOLATED:", "ISOLATED_DUP:", "REVIEW_DUP:")):
        return f"历史隔离 note={note}"
    return ""


def owners_of(url: str, mapping: dict[str, list[str]], work_id: str) -> list[str]:
    if not url:
        return []
    return [wid for wid in mapping.get(url, []) if wid != work_id]


def audit_bidirectional(db_path: Path, sheet_rows: list[dict], inventory: list[dict] | None = None) -> dict:
    inventory = inventory if inventory is not None else primary_inventory()
    works, meta = load_works(db_path)
    holds = meta["holds"]
    inv_by_msgid: dict[str, list[dict]] = {}
    inv_by_url: dict[str, list[dict]] = {}
    for row in inventory:
        mid = norm(row.get("msgid"))
        url = norm(row.get("url"))
        if mid:
            inv_by_msgid.setdefault(mid, []).append(row)
        if url:
            inv_by_url.setdefault(url, []).append(row)
    db_by_id = {row["work_id"]: row for row in works}
    sheet_by_id = {norm(row.get("work_id")): row for row in sheet_rows}
    db_msgid_owners: dict[str, list[str]] = {}
    db_url_owners: dict[str, list[str]] = {}
    sheet_url_owners: dict[str, list[str]] = {}
    for row in works:
        if norm(row.get("msgid")):
            db_msgid_owners.setdefault(norm(row.get("msgid")), []).append(row["work_id"])
        if norm(row.get("url")):
            db_url_owners.setdefault(norm(row.get("url")), []).append(row["work_id"])
    for row in sheet_rows:
        if norm(row.get("url")):
            sheet_url_owners.setdefault(norm(row.get("url")), []).append(norm(row.get("work_id")))

    ids = sorted(set(db_by_id) | set(sheet_by_id) | ISOLATED_IDS)
    rows = []
    batches = {
        "db_only": [],
        "both_empty": [],
        "conflict": [],
        "unchanged": [],
        "missing_msgid": [],
        "isolated": [],
        "today": [],
        "other": [],
    }
    for wid in ids:
        work = db_by_id.get(wid) or {}
        sheet = sheet_by_id.get(wid) or {}
        hold = norm((holds.get(wid) or {}).get("hold"))
        mark = isolated_mark(wid, work, hold, sheet)
        db_msgid = norm(work.get("msgid"))
        db_url = norm(work.get("url"))
        sheet_url = norm(sheet.get("url"))
        inv_hits = inv_by_msgid.get(db_msgid) or []
        inv = inv_hits[0] if len(inv_hits) == 1 else {}
        inv_url = norm(inv.get("url"))
        inv_title = norm(inv.get("title"))
        inv_time = norm(inv.get("publish_time"))
        planned = inv_url if db_msgid and len(inv_hits) == 1 else ""
        other_db = owners_of(planned or sheet_url or db_url, db_url_owners, wid)
        other_sheet = owners_of(planned or sheet_url, sheet_url_owners, wid)
        sheet_url_inv = inv_by_url.get(sheet_url) or []
        reasons = []
        work_msgid_ok = True
        msgid_url_ok = True
        if wid in db_by_id and db_msgid:
            if len(db_msgid_owners.get(db_msgid) or []) != 1:
                work_msgid_ok = False
                reasons.append("数据库msgid不唯一")
            if len(inv_hits) != 1:
                work_msgid_ok = False
                msgid_url_ok = False
                reasons.append(f"清单msgid命中{len(inv_hits)}条")
            else:
                if inv_title and inv_title != norm(work.get("title")):
                    reasons.append("数据库标题与清单不一致")
                if inv_time and norm(work.get("publish_time")) and inv_time != norm(work.get("publish_time")):
                    reasons.append("数据库发布时间与清单不一致")
                if not inv_url:
                    msgid_url_ok = False
                    reasons.append("清单URL为空")
        if sheet and work and norm(sheet.get("title")) and norm(work.get("title")) and norm(sheet.get("title")) != norm(work.get("title")):
            reasons.append("表01标题与数据库不一致")
        if sheet_url and sheet_url_inv and len(sheet_url_inv) == 1:
            owner_mid = norm(sheet_url_inv[0].get("msgid"))
            if db_msgid and owner_mid and owner_mid != db_msgid:
                reasons.append(f"表01链接属于其他msgid {owner_mid}")
        if planned:
            planned_sheet_owners = owners_of(planned, sheet_url_owners, wid)
            planned_db_owners = owners_of(planned, db_url_owners, wid)
            if planned_sheet_owners:
                reasons.append("计划URL已被其他表01作品使用:" + ",".join(planned_sheet_owners))
            if planned_db_owners:
                reasons.append("计划URL已被其他数据库作品使用:" + ",".join(planned_db_owners))
        if sheet_url and owners_of(sheet_url, sheet_url_owners, wid):
            reasons.append("表01链接被其他作品重复使用")
        if db_url and owners_of(db_url, db_url_owners, wid):
            reasons.append("数据库链接被其他作品重复使用")

        category = "其他"
        action = "保持不动"
        if mark:
            batches["isolated"].append(wid)
        if mark and wid not in db_by_id:
            category = "历史隔离"
            action = "单独标记，不参与自动绑定"
        elif wid == TODAY_WORK:
            category = "今日新作"
            action = "不加入旧迁移批次"
            batches["today"].append(wid)
        elif wid in db_by_id and not db_msgid:
            category = "缺msgid"
            action = "历史隔离，单独标记且不自动绑定" if mark else "保持不动"
            batches["missing_msgid"].append(wid)
        elif db_url:
            category = "已有数据库链接"
            action = "禁止覆盖"
            if sheet_url and sheet_url != db_url:
                reasons.append("已有数据库链接与表01不一致")
            batches["unchanged"].append(wid)
        elif db_msgid and planned:
            sheet_conflict = bool(sheet_url and sheet_url != planned)
            occupy_conflict = bool(owners_of(planned, sheet_url_owners, wid) or owners_of(planned, db_url_owners, wid))
            identity_conflict = (not work_msgid_ok) or (not msgid_url_ok) or any("不一致" in item for item in reasons)
            if sheet_conflict or occupy_conflict or identity_conflict:
                category = "冲突"
                action = "排除出首批，进入身份核验"
                batches["conflict"].append(wid)
            elif sheet_url == planned:
                category = "首批只补数据库"
                action = "数据库补空链接，表01保持原正确链接"
                batches["db_only"].append(wid)
            elif not sheet_url:
                category = "首批库表同补"
                action = "数据库和表01空链接同时补齐"
                batches["both_empty"].append(wid)
            else:
                category = "其他"
                batches["other"].append(wid)
        else:
            batches["other"].append(wid)

        three_way = "未形成三方对照"
        if db_url and sheet_url and planned and db_url == sheet_url == planned:
            three_way = "数据库、清单、表01一致"
        elif not db_url and sheet_url and planned and sheet_url == planned:
            three_way = "数据库空，表01与清单一致"
        elif not db_url and not sheet_url and planned:
            three_way = "数据库和表01皆空，清单有原始链接"
        elif sheet_url and planned and sheet_url != planned:
            three_way = "表01链接与清单不一致"
        elif not db_msgid:
            three_way = "缺正式msgid，不自动绑定"

        rows.append({
            "work_id": wid,
            "db_msgid": db_msgid,
            "inventory_msgid_hits": len(inv_hits),
            "work_id_msgid_ok": work_msgid_ok if db_msgid else "",
            "msgid_url_ok": msgid_url_ok if db_msgid else "",
            "db_url": db_url,
            "inventory_url": planned,
            "sheet_url": sheet_url,
            "sheet_row": sheet.get("_sheet_row") or "",
            "url_used_by_other_db": ",".join(other_db),
            "url_used_by_other_sheet": ",".join(owners_of(planned, sheet_url_owners, wid) if planned else other_sheet),
            "db_title": norm(work.get("title")),
            "sheet_title": norm(sheet.get("title")),
            "inventory_title": inv_title,
            "db_publish_time": norm(work.get("publish_time")),
            "inventory_publish_time": inv_time,
            "sheet_publish_time": norm(sheet.get("publish_time")),
            "isolated_mark": mark,
            "in_db": wid in db_by_id,
            "in_sheet": wid in sheet_by_id,
            "three_way": three_way,
            "category": category,
            "action": action,
            "reasons": "；".join(reasons),
        })

    first_batch = [row for row in rows if row["work_id"] in set(batches["db_only"] + batches["both_empty"])]
    return {
        "rows": rows,
        "batches": {key: sorted(value) for key, value in batches.items()},
        "counts": {key: len(value) for key, value in batches.items()},
        "first_batch": first_batch,
        "first_batch_count": len(first_batch),
        "rule": "禁止只校验目标单元格是否为空；必须核验 work_id-msgid、msgid-URL、跨作品URL占用及三方一致性",
    }


def compare_sheet_db(sheet_rows: list[dict], db_path: Path) -> list[dict]:
    db = sqlite3.connect(Path(db_path).as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        works = {row["work_id"]: dict(row) for row in db.execute(
            "SELECT work_id, msgid, url, title FROM mp_works WHERE account=?", (ACCOUNT,)
        )}
    finally:
        db.close()
    sheet = {row.get("work_id"): row for row in sheet_rows}
    ids = sorted(set(works) | set(sheet))
    out = []
    for wid in ids:
        db_url = norm((works.get(wid) or {}).get("url"))
        sheet_url = norm((sheet.get(wid) or {}).get("url"))
        out.append({
            "work_id": wid,
            "db_url": db_url,
            "sheet_url": sheet_url,
            "consistent": db_url == sheet_url,
            "in_db": wid in works,
            "in_sheet": wid in sheet,
        })
    return out


def build_production_plan(inventory_path: Path) -> dict:
    db = readonly(PRODUCTION)
    try:
        plan = plan_url_fill(db, ACCOUNT, load_inventory(inventory_path))
    finally:
        db.close()
    plan["scope"] = "仅已有正式msgid且URL为空的作品，且须通过跨作品URL占用检查"
    plan["hold_missing_msgid"] = True
    plan["overwrite_existing"] = False
    return plan


def conflict_evidence(audit: dict, db_path: Path) -> list[dict]:
    works, meta = load_works(db_path)
    work_by_id = {row["work_id"]: row for row in works}
    aliases = meta["aliases"]
    inventories = load_inventories()
    inv_url_owner = {}
    primary = primary_inventory()
    for row in primary:
        if norm(row.get("url")):
            inv_url_owner[norm(row.get("url"))] = row
    out = []
    for row in audit["rows"]:
        if row["category"] != "冲突":
            continue
        wid = row["work_id"]
        records = []
        for path, mapped in inventories["by_path"].items():
            hits = mapped.get(row["db_msgid"]) or []
            hit = hits[0] if len(hits) == 1 else {}
            records.append({
                "source": path,
                "hits": len(hits),
                "msgid": norm(hit.get("msgid")),
                "title": norm(hit.get("title")),
                "publish_time": norm(hit.get("publish_time")),
                "url": norm(hit.get("url")),
            })
        sheet_owner = inv_url_owner.get(row["sheet_url"]) or {}
        planned_sheet_owners = [item["work_id"] for item in audit["rows"] if item["sheet_url"] == row["inventory_url"] and item["work_id"] != wid]
        out.append({
            "work_id": wid,
            "db": {
                "msgid": row["db_msgid"],
                "title": row["db_title"],
                "publish_time": row["db_publish_time"],
                "url": row["db_url"],
            },
            "aliases": [item for item in aliases if item["work_id"] == wid and item["alias_kind"] in ("msgid", "title")],
            "inventories": records,
            "inventories_agree": len({(item["msgid"], item["title"], item["publish_time"], item["url"]) for item in records}) == 1 and records and records[0]["hits"] == 1,
            "sheet": {
                "title": row["sheet_title"],
                "publish_time": row["sheet_publish_time"],
                "url": row["sheet_url"],
                "sheet_row": row["sheet_row"],
            },
            "sheet_url_original_owner": {
                "msgid": norm(sheet_owner.get("msgid")),
                "title": norm(sheet_owner.get("title")),
                "publish_time": norm(sheet_owner.get("publish_time")),
                "url": norm(sheet_owner.get("url")),
            },
            "planned_url_current_sheet_owners": planned_sheet_owners,
            "reasons": row["reasons"],
            "conclusion": "数据库与后台原始发表记录的msgid、标题、发布时间、原始链接一致；表01链接归属冲突。首批不写入，不覆盖，不自动改绑。",
            "work": work_by_id.get(wid) or {},
        })
    return out


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def acquire_lock(folder: Path) -> Path:
    lock = folder / "migrate.lock"
    if lock.exists():
        raise RuntimeError("迁移锁已存在，禁止并发执行")
    lock.write_text(now_str(), encoding="utf8")
    return lock


def release_lock(folder: Path) -> None:
    (folder / "migrate.lock").unlink(missing_ok=True)


def journal_path(folder: Path) -> Path:
    return folder / "journal.json"


def load_journal(folder: Path) -> dict:
    path = journal_path(folder)
    if path.exists():
        return json.loads(path.read_text(encoding="utf8"))
    return {}


def save_journal(folder: Path, data: dict) -> None:
    journal_path(folder).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def refuse_production_write(db_path: Path, sheet_live: bool) -> None:
    if is_production(db_path) or Path(db_path).resolve() == PRODUCTION:
        raise RuntimeError("本轮禁止向生产库写入URL迁移")
    if sheet_live:
        raise RuntimeError("本轮禁止向生产表写入URL迁移")


def prepare_isolated(folder: Path, source_db: Path, sheet_rows: list[dict]) -> dict:
    db_backup = backup_db(source_db, folder / "publisher.db.bak")
    sheet_backup = backup_sheet_urls(sheet_rows, folder / "sheet01_url_backup.json")
    iso_db = folder / "isolated.db"
    backup_db(Path(db_backup["path"]), iso_db)
    iso_sheet = folder / "isolated_sheet01.json"
    save_sheet_rows(sheet_rows, iso_sheet)
    return {"db_backup": db_backup, "sheet_backup": sheet_backup, "isolated_db": str(iso_db), "isolated_sheet": str(iso_sheet)}


def current_db_url(db, work_id: str) -> tuple[str, str]:
    row = db.execute(
        "SELECT IFNULL(msgid,''), IFNULL(url,'') FROM mp_works WHERE account=? AND work_id=?",
        (ACCOUNT, work_id),
    ).fetchone()
    if not row:
        return "", ""
    return norm(row[0]), norm(row[1])


def sheet_index(rows: list[dict]) -> dict[str, dict]:
    return {norm(row.get("work_id")): row for row in rows}


def duplicate_urls(db_path: Path, sheet_rows: list[dict]) -> dict:
    works, _ = load_works(db_path)
    db_map: dict[str, list[str]] = {}
    sheet_map: dict[str, list[str]] = {}
    for row in works:
        if norm(row.get("url")):
            db_map.setdefault(norm(row.get("url")), []).append(row["work_id"])
    for row in sheet_rows:
        if norm(row.get("url")):
            sheet_map.setdefault(norm(row.get("url")), []).append(norm(row.get("work_id")))
    return {
        "db": {url: ids for url, ids in db_map.items() if len(ids) > 1},
        "sheet": {url: ids for url, ids in sheet_map.items() if len(ids) > 1},
    }


def dry_run(day: str = DEFAULT_DAY, batch_id: str = DEFAULT_BATCH, *, db_path: Path | None = None, sheet_rows: list[dict] | None = None) -> dict:
    folder = batch_dir(day, batch_id)
    source_db = Path(db_path) if db_path else PRODUCTION
    live_sheet = sheet_rows is None and db_path is None
    sheet_rows = sheet_rows if sheet_rows is not None else read_sheet_01()
    before = source_fingerprint(PRODUCTION if live_sheet else source_db, sheet_rows)
    prepared = prepare_isolated(folder, source_db, sheet_rows)
    audit = audit_bidirectional(source_db, sheet_rows)
    evidence = conflict_evidence(audit, source_db)
    write_csv(folder / "url_bidirectional_audit.csv", audit["rows"])
    write_csv(folder / "batch1_plan.csv", [{
        "work_id": row["work_id"],
        "msgid": row["db_msgid"],
        "title": row["db_title"],
        "publish_time": row["db_publish_time"],
        "planned_url": row["inventory_url"],
        "db_url_before": row["db_url"],
        "sheet_url_before": row["sheet_url"],
        "sheet_row": row["sheet_row"],
        "batch": row["category"],
        "action": row["action"],
    } for row in audit["first_batch"]])
    write_csv(folder / "conflict_works.csv", [row for row in audit["rows"] if row["category"] == "冲突"])
    (folder / "conflict_evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf8")
    after_prod = source_fingerprint(PRODUCTION, read_sheet_01()) if live_sheet else before
    journal = {
        "batch_id": batch_id,
        "day": day,
        "status": "dry-run",
        "production_written": False,
        "source_db": str(source_db),
        "source_fingerprint": before,
        "production_fingerprint_after_dry_run": after_prod if live_sheet else None,
        "production_unchanged": (before["sha256"] == after_prod["sha256"]) if live_sheet else True,
        "counts": audit["counts"],
        "first_batch_count": audit["first_batch_count"],
        "prepared": prepared,
        "updated_at": now_str(),
        "items": {},
    }
    save_journal(folder, journal)
    (folder / "dry_run.json").write_text(json.dumps({
        "batch_id": batch_id,
        "counts": audit["counts"],
        "first_batch_count": audit["first_batch_count"],
        "source_fingerprint": before,
        "production_unchanged": journal["production_unchanged"],
        "rule": audit["rule"],
    }, ensure_ascii=False, indent=2), encoding="utf8")
    return {
        "mode": "dry-run",
        "batch_id": batch_id,
        "folder": str(folder),
        "counts": audit["counts"],
        "first_batch_count": audit["first_batch_count"],
        "conflicts": audit["batches"]["conflict"],
        "source_fingerprint": before,
        "production_written": False,
        "production_unchanged": journal["production_unchanged"],
        "backups": prepared,
    }


def _ensure_plan(day: str, batch_id: str, db_path: Path | None, sheet_rows: list[dict] | None) -> tuple[Path, dict, dict]:
    folder = batch_dir(day, batch_id)
    journal = load_journal(folder)
    if not journal or not (folder / "batch1_plan.csv").exists():
        dry_run(day, batch_id, db_path=db_path, sheet_rows=sheet_rows)
        journal = load_journal(folder)
    plan_rows = list(csv.DictReader((folder / "batch1_plan.csv").open(encoding="utf-8-sig")))
    return folder, journal, {"rows": plan_rows}


def recheck_source(journal: dict, db_path: Path | None, sheet_rows: list[dict] | None) -> dict:
    source_db = Path(db_path) if db_path else PRODUCTION
    live = sheet_rows is None and db_path is None
    current_sheet = sheet_rows if sheet_rows is not None else read_sheet_01()
    current = source_fingerprint(source_db if not live else PRODUCTION, current_sheet if not live else read_sheet_01())
    expected = journal.get("source_fingerprint") or {}
    if expected.get("sha256") != current.get("sha256"):
        raise RuntimeError("执行前指纹已变化，停止迁移")
    return current


def apply_batch(
    day: str = DEFAULT_DAY,
    batch_id: str = DEFAULT_BATCH,
    *,
    db_path: Path | None = None,
    sheet_rows: list[dict] | None = None,
    fail_after: int = 0,
    resume: bool = False,
) -> dict:
    folder, journal, plan = _ensure_plan(day, batch_id, db_path, sheet_rows)
    iso_db = Path(journal["prepared"]["isolated_db"])
    iso_sheet_path = Path(journal["prepared"]["isolated_sheet"])
    refuse_production_write(iso_db, sheet_live=False)
    if journal.get("status") == "applied" and not resume:
        return {"mode": "apply", "batch_id": batch_id, "already_applied": True, "filled_db": 0, "filled_sheet": 0, "production_written": False}
    if journal.get("status") == "partial" and not resume:
        raise RuntimeError("存在部分成功记录，请使用 resume")
    if resume and journal.get("status") not in ("partial", "applied"):
        raise RuntimeError("没有可恢复的部分成功记录")
    lock = acquire_lock(folder)
    try:
        if db_path is None and sheet_rows is None:
            recheck_source(journal, None, None)
        iso_sheet = load_sheet_rows(iso_sheet_path)
        by_sheet = sheet_index(iso_sheet)
        db = sqlite3.connect(iso_db)
        db.row_factory = sqlite3.Row
        filled_db = 0
        filled_sheet = 0
        skipped = 0
        items = journal.setdefault("items", {})
        processed = 0
        try:
            audit_now = audit_bidirectional(iso_db, iso_sheet)
            allowed = {row["work_id"]: row for row in audit_now["first_batch"]}
            for row in plan["rows"]:
                wid = row["work_id"]
                item = items.get(wid) or {"db": "pending", "sheet": "pending" if row["batch"] == "首批库表同补" else "not_required"}
                msgid, current_url = current_db_url(db, wid)
                sheet_row = by_sheet.get(wid) or {}
                sheet_url = norm(sheet_row.get("url"))
                planned = row["planned_url"]
                if item.get("db") == "written" and current_url == planned and (item.get("sheet") in ("written", "not_required")):
                    skipped += 1
                    continue
                if wid not in allowed and not (current_url == planned and (row["batch"] != "首批库表同补" or sheet_url == planned)):
                    item["status"] = "blocked_after_recheck"
                    items[wid] = item
                    skipped += 1
                    continue
                if msgid != row["msgid"]:
                    item["status"] = "msgid_changed"
                    items[wid] = item
                    skipped += 1
                    continue
                if current_url and current_url != planned:
                    item["status"] = "protected_later_db_url"
                    items[wid] = item
                    skipped += 1
                    continue
                occupied = db.execute(
                    "SELECT work_id FROM mp_works WHERE account=? AND work_id<>? AND TRIM(IFNULL(url,''))=?",
                    (ACCOUNT, wid, planned),
                ).fetchone()
                sheet_occupied = [other for other, rec in by_sheet.items() if other != wid and norm(rec.get("url")) == planned]
                if occupied or sheet_occupied:
                    item["status"] = "cross_work_url_conflict"
                    items[wid] = item
                    skipped += 1
                    continue
                if not current_url:
                    db.execute(
                        "UPDATE mp_works SET url=? WHERE account=? AND work_id=? AND msgid=? AND TRIM(IFNULL(url,''))=''",
                        (planned, ACCOUNT, wid, row["msgid"]),
                    )
                    db.commit()
                    item["db"] = "written"
                    item["prev_db"] = ""
                    item["url"] = planned
                    filled_db += 1
                elif current_url == planned:
                    item["db"] = "written"
                    item["url"] = planned
                if row["batch"] == "首批库表同补":
                    if sheet_url and sheet_url != planned:
                        item["status"] = "protected_later_sheet_url"
                        items[wid] = item
                        skipped += 1
                        continue
                    if not sheet_url:
                        sheet_row["url"] = planned
                        save_sheet_rows(iso_sheet, iso_sheet_path)
                        item["sheet"] = "written"
                        item["prev_sheet"] = ""
                        filled_sheet += 1
                    elif sheet_url == planned:
                        item["sheet"] = "written"
                items[wid] = item
                journal["status"] = "partial"
                journal["updated_at"] = now_str()
                save_journal(folder, journal)
                processed += 1
                if fail_after and processed >= fail_after:
                    raise RuntimeError(f"隔离演练在第{fail_after}篇后模拟失败")
        finally:
            db.close()
        journal["status"] = "applied"
        journal["updated_at"] = now_str()
        save_journal(folder, journal)
        result = verify_batch(day, batch_id, db_path=iso_db, sheet_rows=load_sheet_rows(iso_sheet_path), isolated_only=True)
        result.update({
            "mode": "resume" if resume else "apply",
            "filled_db": filled_db,
            "filled_sheet": filled_sheet,
            "skipped": skipped,
            "already_applied": False,
            "production_written": False,
        })
        return result
    finally:
        release_lock(folder)


def resume_batch(day: str = DEFAULT_DAY, batch_id: str = DEFAULT_BATCH, **kwargs) -> dict:
    return apply_batch(day, batch_id, resume=True, **kwargs)


def verify_batch(
    day: str = DEFAULT_DAY,
    batch_id: str = DEFAULT_BATCH,
    *,
    db_path: Path | None = None,
    sheet_rows: list[dict] | None = None,
    isolated_only: bool = False,
) -> dict:
    folder = batch_dir(day, batch_id)
    journal = load_journal(folder)
    iso_db = Path(db_path) if db_path else Path((journal.get("prepared") or {}).get("isolated_db") or "")
    iso_sheet = sheet_rows if sheet_rows is not None else load_sheet_rows(Path(journal["prepared"]["isolated_sheet"]))
    plan_rows = list(csv.DictReader((folder / "batch1_plan.csv").open(encoding="utf-8-sig")))
    works, _ = load_works(iso_db)
    by_db = {row["work_id"]: row for row in works}
    by_sheet = sheet_index(iso_sheet)
    diffs = []
    ok = True
    for row in plan_rows:
        db_url = norm((by_db.get(row["work_id"]) or {}).get("url"))
        sheet_url = norm((by_sheet.get(row["work_id"]) or {}).get("url"))
        db_ok = db_url == row["planned_url"]
        sheet_ok = sheet_url == row["planned_url"]
        if not db_ok or not sheet_ok:
            ok = False
        diffs.append({
            "work_id": row["work_id"],
            "planned_url": row["planned_url"],
            "db_url": db_url,
            "sheet_url": sheet_url,
            "db_ok": db_ok,
            "sheet_ok": sheet_ok,
            "batch": row["batch"],
        })
    dups = duplicate_urls(iso_db, iso_sheet)
    if dups["db"] or dups["sheet"]:
        ok = False
    production = None
    production_unchanged = True
    if not isolated_only and db_path is None:
        live_sheet = read_sheet_01()
        production = source_fingerprint(PRODUCTION, live_sheet)
        expected = (journal.get("source_fingerprint") or {}).get("sha256")
        production_unchanged = production["sha256"] == expected
        if not production_unchanged:
            ok = False
    write_csv(folder / "verify_diff.csv", diffs)
    payload = {
        "mode": "verify",
        "batch_id": batch_id,
        "ok": ok,
        "first_batch_count": len(plan_rows),
        "db_filled": sum(1 for row in diffs if row["db_ok"]),
        "sheet_matched": sum(1 for row in diffs if row["sheet_ok"]),
        "duplicate_urls": dups,
        "production_unchanged": production_unchanged,
        "production_fingerprint": production,
        "isolated_fingerprint": source_fingerprint(iso_db, iso_sheet),
        "production_written": False,
    }
    (folder / "verify.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    return payload


def rollback_batch(
    day: str = DEFAULT_DAY,
    batch_id: str = DEFAULT_BATCH,
    *,
    db_path: Path | None = None,
    sheet_path: Path | None = None,
) -> dict:
    folder = batch_dir(day, batch_id)
    journal = load_journal(folder)
    if not journal:
        raise RuntimeError("没有可回滚的迁移批次")
    iso_db = Path(db_path) if db_path else Path(journal["prepared"]["isolated_db"])
    iso_sheet_path = Path(sheet_path) if sheet_path else Path(journal["prepared"]["isolated_sheet"])
    refuse_production_write(iso_db, sheet_live=False)
    lock = acquire_lock(folder)
    try:
        iso_sheet = load_sheet_rows(iso_sheet_path)
        by_sheet = sheet_index(iso_sheet)
        db = sqlite3.connect(iso_db)
        rolled_db = 0
        rolled_sheet = 0
        protected = []
        try:
            for wid, item in (journal.get("items") or {}).items():
                planned = item.get("url") or ""
                msgid, current_url = current_db_url(db, wid)
                if item.get("db") == "written":
                    if current_url == planned:
                        db.execute(
                            "UPDATE mp_works SET url=? WHERE account=? AND work_id=? AND url=?",
                            (item.get("prev_db") or "", ACCOUNT, wid, planned),
                        )
                        rolled_db += 1
                        item["db"] = "rolled_back"
                    elif current_url:
                        protected.append({"work_id": wid, "store": "db", "current_url": current_url})
                        item["db"] = "protected"
                if item.get("sheet") == "written":
                    sheet_row = by_sheet.get(wid) or {}
                    current_sheet = norm(sheet_row.get("url"))
                    if current_sheet == planned:
                        sheet_row["url"] = item.get("prev_sheet") or ""
                        rolled_sheet += 1
                        item["sheet"] = "rolled_back"
                    elif current_sheet:
                        protected.append({"work_id": wid, "store": "sheet", "current_url": current_sheet})
                        item["sheet"] = "protected"
            db.commit()
        finally:
            db.close()
        save_sheet_rows(iso_sheet, iso_sheet_path)
        journal["status"] = "rolled_back"
        journal["updated_at"] = now_str()
        journal["rollback"] = {"rolled_db": rolled_db, "rolled_sheet": rolled_sheet, "protected": protected, "whole_db_restore": False}
        save_journal(folder, journal)
        restored = source_fingerprint(iso_db, iso_sheet)
        expected = journal.get("source_fingerprint") or {}
        return {
            "mode": "rollback",
            "batch_id": batch_id,
            "rolled_db": rolled_db,
            "rolled_sheet": rolled_sheet,
            "protected": protected,
            "whole_db_restore": False,
            "restored_fingerprint": restored,
            "source_fingerprint": expected,
            "restored": restored.get("sha256") == expected.get("sha256") and not protected,
            "production_written": False,
        }
    finally:
        release_lock(folder)


def future_sync_chain(path: Path) -> dict:
    from publisher_store import database, upsert_mp_work

    if path.exists():
        path.unlink()
    previous = os.environ.get("PUBLISHER_DB")
    os.environ["PUBLISHER_DB"] = str(path.resolve())
    try:
        with database(path=path) as db:
            upsert_mp_work(db, ACCOUNT, work_id="new", publish_date="2026-12-26", title="新作品", msgid="9_1", url="")
            upsert_mp_work(db, ACCOUNT, work_id="kept", publish_date="2026-12-20", title="旧作品", msgid="8_1", url="https://example.com/kept")
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        inventory = [
            {"msgid": "9_1", "url": "https://example.com/new", "title": "新作品", "publish_date": "2026-12-26"},
            {"msgid": "8_1", "url": "https://example.com/other", "title": "旧作品", "publish_date": "2026-12-20"},
        ]
        first = sync_inventory_urls(db, ACCOUNT, inventory)
        db.commit()
        second = sync_inventory_urls(db, ACCOUNT, inventory)
        db.commit()
        new_url = db.execute("SELECT url FROM mp_works WHERE work_id='new'").fetchone()[0]
        kept_url = db.execute("SELECT url FROM mp_works WHERE work_id='kept'").fetchone()[0]
        db.close()
    finally:
        if previous is None:
            os.environ.pop("PUBLISHER_DB", None)
        else:
            os.environ["PUBLISHER_DB"] = previous
    return {
        "first": first,
        "second": second,
        "new_url": new_url,
        "kept_url": kept_url,
        "ok": first["filled"] == 1 and second["filled"] == 0 and new_url == "https://example.com/new" and kept_url == "https://example.com/kept",
    }


def rehearse_isolated(day: str = DEFAULT_DAY, batch_id: str = DEFAULT_BATCH) -> dict:
    before = source_fingerprint(PRODUCTION, read_sheet_01())
    dry = dry_run(day, batch_id)
    first = apply_batch(day, batch_id)
    second = apply_batch(day, batch_id)
    rolled = rollback_batch(day, batch_id)
    folder = batch_dir(day, batch_id)
    try:
        apply_batch(day, batch_id, fail_after=20)
        partial_error = ""
    except RuntimeError as exc:
        partial_error = str(exc)
    journal = load_journal(folder)
    partial_status = journal.get("status")
    partial_written = sum(1 for item in (journal.get("items") or {}).values() if item.get("db") == "written")
    resumed = resume_batch(day, batch_id)
    verified = verify_batch(day, batch_id)
    rolled_again = rollback_batch(day, batch_id)
    reapplied = apply_batch(day, batch_id)
    after = source_fingerprint(PRODUCTION, read_sheet_01())
    payload = {
        "production_written": False,
        "before_fingerprint": before,
        "after_production_fingerprint": after,
        "production_unchanged": before["sha256"] == after["sha256"],
        "dry_run": dry,
        "first_apply": {k: first.get(k) for k in ("ok", "filled_db", "filled_sheet", "db_filled", "sheet_matched", "duplicate_urls")},
        "second_apply": {k: second.get(k) for k in ("already_applied", "filled_db", "filled_sheet")},
        "rollback": rolled,
        "partial_error": partial_error,
        "partial_status": partial_status,
        "partial_written": partial_written,
        "resume": {k: resumed.get(k) for k in ("ok", "filled_db", "filled_sheet", "db_filled", "sheet_matched")},
        "verify": verified,
        "rollback_again": rolled_again,
        "reapply": {k: reapplied.get(k) for k in ("ok", "filled_db", "filled_sheet", "db_filled", "sheet_matched", "duplicate_urls")},
        "future_sync": future_sync_chain(folder / "future_sync.db"),
        "generated_at": now_str(),
    }
    (folder / "isolated_rehearsal.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    (migrate_dir(day) / "url_migration_plan.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    return payload


def production_journal_path(folder: Path) -> Path:
    return folder / "journal_production.json"


def load_production_journal(folder: Path) -> dict:
    path = production_journal_path(folder)
    if path.exists():
        return json.loads(path.read_text(encoding="utf8"))
    return {}


def save_production_journal(folder: Path, data: dict) -> None:
    production_journal_path(folder).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def require_production_authorize(batch_id: str, authorize: str) -> None:
    if batch_id != DEFAULT_BATCH or authorize != batch_id:
        raise RuntimeError("缺少显式生产授权，默认拒绝生产写入")


def load_approved_plan() -> list[dict]:
    if not APPROVED_PLAN.is_file():
        raise FileNotFoundError(f"缺少已审核迁移计划: {APPROVED_PLAN}")
    return list(csv.DictReader(APPROVED_PLAN.open(encoding="utf-8-sig")))


def occupying_jobs() -> list[dict]:
    import subprocess

    script = (
        "Get-CimInstance Win32_Process | Where-Object { "
        "$_.Name -match 'python|pwsh|powershell' -and "
        "$_.CommandLine -match 'wechat|publisher|shadow|scrape|waiting-retry|stats-scrape|phase8-url-migrate apply' "
        "} | Select-Object ProcessId, Name, CommandLine | ConvertTo-Json -Compress"
    )
    raw = subprocess.check_output(
        ["powershell.exe", "-NoProfile", "-Command", script],
        text=True,
        encoding="utf8",
        errors="replace",
    ).strip()
    if not raw:
        return []
    data = json.loads(raw)
    rows = data if isinstance(data, list) else [data]
    current = os.getpid()
    kept = []
    for row in rows:
        pid = int(row.get("ProcessId") or 0)
        cmd = str(row.get("CommandLine") or "")
        if pid == current:
            continue
        if "Get-CimInstance Win32_Process" in cmd and "ConvertTo-Json" in cmd:
            continue
        kept.append(row)
    return kept


def business_fingerprint(path: Path) -> dict:
    db = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)
    try:
        integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
        foreign = [tuple(row) for row in db.execute("PRAGMA foreign_key_check")]
        tables = [row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY 1"
        )]
        payload = {}
        for name in tables:
            if name == "mp_works":
                rows = list(db.execute(
                    "SELECT work_id, account, IFNULL(msgid,''), IFNULL(title,''), IFNULL(publish_date,''), IFNULL(publish_time,''), IFNULL(note,''), IFNULL(format,'') FROM mp_works ORDER BY work_id"
                ))
            else:
                rows = list(db.execute(f"SELECT * FROM {name}"))
            payload[name] = {
                "rows": len(rows),
                "sha256": payload_sha256([[("" if cell is None else cell) for cell in row] for row in rows]),
            }
    finally:
        db.close()
    return {
        "integrity": integrity,
        "foreign_key_violations": foreign,
        "tables": payload,
        "sha256": payload_sha256(payload),
    }


def snapshot_protected(db_path: Path, sheet_rows: list[dict]) -> dict:
    works, meta = load_works(db_path)
    by_sheet = sheet_index(sheet_rows)
    holds = meta["holds"]
    original = []
    missing = []
    conflicts = []
    isolated = []
    today = None
    for work in works:
        wid = work["work_id"]
        item = {
            "work_id": wid,
            "msgid": norm(work.get("msgid")),
            "db_url": norm(work.get("url")),
            "sheet_url": norm((by_sheet.get(wid) or {}).get("url")),
        }
        hold = norm((holds.get(wid) or {}).get("hold"))
        if wid == TODAY_WORK:
            today = item
        elif wid in APPROVED_CONFLICTS:
            conflicts.append(item)
        elif hold or isolated_mark(wid, work, hold, by_sheet.get(wid)):
            isolated.append(item)
        if not norm(work.get("msgid")):
            missing.append(item)
        elif norm(work.get("url")):
            original.append(item)
    for wid in ISOLATED_IDS:
        if wid not in {row["work_id"] for row in works}:
            isolated.append({
                "work_id": wid,
                "msgid": "",
                "db_url": "",
                "sheet_url": norm((by_sheet.get(wid) or {}).get("url")),
            })
    return {
        "original_urls": original,
        "conflicts": conflicts,
        "missing_msgid": missing,
        "isolated": isolated,
        "today": today,
    }


def open_live_backend():
    from wechat_mp_publisher.core.config import load_dotenv_files
    from .google_proxy import apply_system_proxy_for_google
    from .sheets import open_backend

    load_dotenv_files()
    apply_system_proxy_for_google()
    os.environ.setdefault("SPREADSHEET_ID", SID)
    return open_backend(spreadsheet_id=SID)


def write_live_url_cell(work_id: str, sheet_row: int, new_url: str, *, expect_current: str) -> dict:
    from .sheets import _col_letter, _sheets_retry

    backend = open_live_backend()
    grid = backend.read_all(SHEET_01)
    if not grid:
        raise RuntimeError("表01为空，停止写入")
    headers = [str(cell) for cell in grid[0]]
    try:
        id_i = headers.index("work_id")
        url_i = headers.index("url")
    except ValueError as exc:
        raise RuntimeError("表01缺少 work_id 或 url 列") from exc
    target = None
    for index, raw in enumerate(grid[1:], 2):
        wid = str(raw[id_i] if id_i < len(raw) else "").strip()
        if wid == work_id:
            target = index
            current = str(raw[url_i] if url_i < len(raw) else "").strip()
            break
    if target is None:
        raise RuntimeError(f"表01找不到 {work_id}")
    if sheet_row and int(sheet_row) != target:
        raise RuntimeError(f"{work_id} 表01行号已变化: 计划{sheet_row} 当前{target}")
    if current != expect_current:
        raise RuntimeError(f"{work_id} 表01目标单元格原值已变化")
    a1 = f"{_col_letter(url_i + 1)}{target}"
    ws = backend._ws_get(SHEET_01)
    backend.invalidate(SHEET_01)
    _sheets_retry(lambda: ws.update(a1, [[new_url]], value_input_option="RAW"))
    backend.invalidate(SHEET_01)
    readback = backend.read_all(SHEET_01)
    raw = readback[target - 1]
    written = str(raw[url_i] if url_i < len(raw) else "").strip()
    if written != new_url:
        raise RuntimeError(f"{work_id} 表01回读不一致")
    return {"work_id": work_id, "sheet_row": target, "cell": a1, "url": written}


def plan_diffs(approved: list[dict], live_rows: list[dict], sheet_rows: list[dict], db_path: Path) -> list[dict]:
    works, _ = load_works(db_path)
    by_db = {row["work_id"]: row for row in works}
    by_sheet = sheet_index(sheet_rows)
    live = {row["work_id"]: row for row in live_rows}
    diffs = []
    approved_ids = sorted(row["work_id"] for row in approved)
    live_ids = sorted(row["work_id"] for row in live_rows)
    if approved_ids != live_ids or len(approved) != 54:
        diffs.append({"work_id": "", "reason": f"首批范围变化 approved={len(approved)} live={len(live_rows)}"})
    for row in approved:
        wid = row["work_id"]
        db = by_db.get(wid) or {}
        sheet = by_sheet.get(wid) or {}
        current = live.get(wid) or {}
        reasons = []
        if norm(db.get("msgid")) != row["msgid"]:
            reasons.append("msgid变化")
        if norm(db.get("url")) != norm(row.get("db_url_before")):
            reasons.append("数据库目标原值变化")
        if norm(sheet.get("url")) != norm(row.get("sheet_url_before")):
            reasons.append("表01目标原值变化")
        if str(sheet.get("_sheet_row") or "") != str(row.get("sheet_row") or ""):
            reasons.append("表01行号变化")
        if current.get("planned_url") and current.get("planned_url") != row["planned_url"]:
            reasons.append("计划URL变化")
        if current.get("batch") and current.get("batch") != row["batch"]:
            reasons.append("批次类别变化")
        if reasons:
            diffs.append({"work_id": wid, "reason": "；".join(reasons)})
    return diffs


def production_precheck(day: str = DEFAULT_DAY, batch_id: str = DEFAULT_BATCH) -> dict:
    folder = batch_dir(day, batch_id)
    sheet_rows = read_sheet_01()
    fingerprint = source_fingerprint(PRODUCTION, sheet_rows)
    audit = audit_bidirectional(PRODUCTION, sheet_rows)
    approved = load_approved_plan()
    live_plan = [{
        "work_id": row["work_id"],
        "msgid": row["db_msgid"],
        "planned_url": row["inventory_url"],
        "db_url_before": row["db_url"],
        "sheet_url_before": row["sheet_url"],
        "sheet_row": row["sheet_row"],
        "batch": row["category"],
    } for row in audit["first_batch"]]
    diffs = plan_diffs(approved, live_plan, sheet_rows, PRODUCTION)
    jobs = occupying_jobs()
    dups = duplicate_urls(PRODUCTION, sheet_rows)
    conflicts = audit["batches"]["conflict"]
    backup_db_info = backup_db(PRODUCTION, folder / "production_precheck_publisher.db.bak")
    backup_sheet_info = backup_sheet_urls(sheet_rows, folder / "production_precheck_sheet01_url_backup.json")
    business = business_fingerprint(PRODUCTION)
    protected = snapshot_protected(PRODUCTION, sheet_rows)
    ok = (
        fingerprint["sha256"] == APPROVED_JOINT_FINGERPRINT
        and not diffs
        and not jobs
        and not dups["db"]
        and not dups["sheet"]
        and conflicts == list(APPROVED_CONFLICTS)
        and audit["counts"]["db_only"] == 35
        and audit["counts"]["both_empty"] == 19
        and audit["first_batch_count"] == 54
        and business["integrity"] == "ok"
        and not business["foreign_key_violations"]
    )
    payload = {
        "mode": "precheck",
        "batch_id": batch_id,
        "ok": ok,
        "fingerprint": fingerprint,
        "approved_fingerprint": APPROVED_JOINT_FINGERPRINT,
        "fingerprint_match": fingerprint["sha256"] == APPROVED_JOINT_FINGERPRINT,
        "plan_diffs": diffs,
        "occupying_jobs": jobs,
        "duplicate_urls": dups,
        "conflicts": conflicts,
        "counts": audit["counts"],
        "first_batch_count": audit["first_batch_count"],
        "db_backup": backup_db_info,
        "sheet_backup": backup_sheet_info,
        "business_fingerprint": {"integrity": business["integrity"], "foreign_key_violations": business["foreign_key_violations"], "sha256": business["sha256"]},
        "protected": {
            "original_urls": len(protected["original_urls"]),
            "conflicts": len(protected["conflicts"]),
            "missing_msgid": len(protected["missing_msgid"]),
            "today": (protected["today"] or {}).get("work_id"),
        },
        "production_written": False,
        "generated_at": now_str(),
    }
    (folder / "production_precheck.json").write_text(json.dumps({**payload, "protected_snapshot": protected, "business": business}, ensure_ascii=False, indent=2), encoding="utf8")
    if not ok:
        (folder / "production_precheck_diff.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    return payload


def apply_production(day: str = DEFAULT_DAY, batch_id: str = DEFAULT_BATCH, *, authorize: str = "", resume: bool = False) -> dict:
    require_production_authorize(batch_id, authorize)
    folder = batch_dir(day, batch_id)
    journal = load_production_journal(folder)
    if journal.get("status") == "applied" and not resume:
        verified = verify_production(day, batch_id)
        return {
            "mode": "apply",
            "batch_id": batch_id,
            "already_applied": True,
            "filled_db": 0,
            "filled_sheet": 0,
            "production_written": False,
            "verify": verified,
        }
    if journal.get("status") == "partial" and not resume:
        raise RuntimeError("存在部分成功记录，请使用 resume")
    if resume and journal.get("status") not in ("partial", "applied"):
        raise RuntimeError("没有可恢复的部分成功记录")
    if not resume:
        precheck = production_precheck(day, batch_id)
        if not precheck["ok"]:
            raise RuntimeError("生产执行前检查未通过，已停止写入")
    else:
        precheck = json.loads((folder / "production_precheck.json").read_text(encoding="utf8"))
    lock = acquire_lock(folder)
    filled_db = 0
    filled_sheet = 0
    skipped = 0
    try:
        approved = load_approved_plan()
        live_sheet = read_sheet_01()
        if not resume:
            current_fp = source_fingerprint(PRODUCTION, live_sheet)
            if current_fp["sha256"] != APPROVED_JOINT_FINGERPRINT:
                raise RuntimeError("执行前指纹已变化，停止迁移")
        before_business = business_fingerprint(PRODUCTION)
        protected_before = snapshot_protected(PRODUCTION, live_sheet)
        journal = {
            "batch_id": batch_id,
            "status": "partial" if resume else "partial",
            "authorize": authorize,
            "production_written": True,
            "before_fingerprint": source_fingerprint(PRODUCTION, live_sheet),
            "before_business": {"sha256": before_business["sha256"], "integrity": before_business["integrity"]},
            "protected_before": protected_before,
            "precheck": {k: precheck.get(k) for k in ("ok", "fingerprint", "db_backup", "sheet_backup")},
            "items": journal.get("items") or {},
            "updated_at": now_str(),
        }
        save_production_journal(folder, journal)
        db = sqlite3.connect(PRODUCTION)
        db.row_factory = sqlite3.Row
        by_sheet = sheet_index(live_sheet)
        items = journal.setdefault("items", {})
        try:
            audit_now = audit_bidirectional(PRODUCTION, live_sheet)
            allowed = {row["work_id"] for row in audit_now["first_batch"]}
            if not resume and allowed != {row["work_id"] for row in approved}:
                raise RuntimeError("执行前首批范围已变化，停止迁移")
            for row in approved:
                wid = row["work_id"]
                planned = row["planned_url"]
                item = items.get(wid) or {
                    "db": "pending",
                    "sheet": "pending" if row["batch"] == "首批库表同补" else "not_required",
                    "url": planned,
                    "prev_db": "",
                    "prev_sheet": "",
                }
                msgid, current_url = current_db_url(db, wid)
                sheet_row = by_sheet.get(wid) or {}
                sheet_url = norm(sheet_row.get("url"))
                if item.get("db") == "written" and current_url == planned and item.get("sheet") in ("written", "not_required"):
                    skipped += 1
                    continue
                if wid not in allowed and not (current_url == planned and (row["batch"] != "首批库表同补" or sheet_url == planned)):
                    raise RuntimeError(f"{wid} 执行前复核未通过，停止迁移")
                if msgid != row["msgid"]:
                    raise RuntimeError(f"{wid} msgid 已变化，停止迁移")
                if current_url and current_url != planned:
                    raise RuntimeError(f"{wid} 数据库链接已被后续改写，停止迁移")
                occupied = db.execute(
                    "SELECT work_id FROM mp_works WHERE account=? AND work_id<>? AND TRIM(IFNULL(url,''))=?",
                    (ACCOUNT, wid, planned),
                ).fetchone()
                sheet_occupied = [other for other, rec in by_sheet.items() if other != wid and norm(rec.get("url")) == planned]
                if occupied or sheet_occupied:
                    raise RuntimeError(f"{wid} 出现跨作品URL冲突，停止迁移")
                if not current_url:
                    db.execute(
                        "UPDATE mp_works SET url=? WHERE account=? AND work_id=? AND msgid=? AND TRIM(IFNULL(url,''))=''",
                        (planned, ACCOUNT, wid, row["msgid"]),
                    )
                    db.commit()
                    item["db"] = "written"
                    item["url"] = planned
                    filled_db += 1
                elif current_url == planned:
                    item["db"] = "written"
                    item["url"] = planned
                if row["batch"] == "首批库表同补":
                    if sheet_url and sheet_url != planned:
                        raise RuntimeError(f"{wid} 表01链接已被后续改写，停止迁移")
                    if not sheet_url:
                        write_live_url_cell(wid, int(row["sheet_row"]), planned, expect_current="")
                        sheet_row["url"] = planned
                        item["sheet"] = "written"
                        filled_sheet += 1
                    elif sheet_url == planned:
                        item["sheet"] = "written"
                items[wid] = item
                journal["items"] = items
                journal["status"] = "partial"
                journal["updated_at"] = now_str()
                save_production_journal(folder, journal)
        finally:
            db.close()
        journal["status"] = "applied"
        journal["updated_at"] = now_str()
        save_production_journal(folder, journal)
    finally:
        release_lock(folder)
    verified = verify_production(day, batch_id)
    verified.update({
        "mode": "resume" if resume else "apply",
        "filled_db": filled_db,
        "filled_sheet": filled_sheet,
        "skipped": skipped,
        "already_applied": False,
        "production_written": True,
    })
    return verified


def verify_production(day: str = DEFAULT_DAY, batch_id: str = DEFAULT_BATCH) -> dict:
    folder = batch_dir(day, batch_id)
    approved = load_approved_plan()
    sheet_rows = read_sheet_01()
    works, _ = load_works(PRODUCTION)
    by_db = {row["work_id"]: row for row in works}
    by_sheet = sheet_index(sheet_rows)
    diffs = []
    ok = True
    for row in approved:
        db_url = norm((by_db.get(row["work_id"]) or {}).get("url"))
        sheet_url = norm((by_sheet.get(row["work_id"]) or {}).get("url"))
        db_ok = db_url == row["planned_url"]
        sheet_ok = sheet_url == row["planned_url"]
        msgid_ok = norm((by_db.get(row["work_id"]) or {}).get("msgid")) == row["msgid"]
        if not (db_ok and sheet_ok and msgid_ok):
            ok = False
        diffs.append({
            "work_id": row["work_id"],
            "msgid": row["msgid"],
            "planned_url": row["planned_url"],
            "db_url": db_url,
            "sheet_url": sheet_url,
            "sheet_row": (by_sheet.get(row["work_id"]) or {}).get("_sheet_row") or row.get("sheet_row"),
            "batch": row["batch"],
            "db_ok": db_ok,
            "sheet_ok": sheet_ok,
            "msgid_ok": msgid_ok,
            "joint_ok": db_ok and sheet_ok and msgid_ok,
        })
    dups = duplicate_urls(PRODUCTION, sheet_rows)
    fingerprint = source_fingerprint(PRODUCTION, sheet_rows)
    business = business_fingerprint(PRODUCTION)
    protected = snapshot_protected(PRODUCTION, sheet_rows)
    journal = load_production_journal(folder)
    before_protected = journal.get("protected_before") or {}
    after_by_id = {row["work_id"]: row for row in works}
    sheet_after = sheet_index(sheet_rows)

    def same_rows(before_rows):
        for row in before_rows or []:
            current = after_by_id.get(row["work_id"]) or {}
            sheet = sheet_after.get(row["work_id"]) or {}
            if row["work_id"] in after_by_id and norm(current.get("url")) != row["db_url"]:
                return False
            if norm(sheet.get("url")) != row["sheet_url"]:
                return False
            if row["work_id"] in after_by_id and norm(current.get("msgid")) != row["msgid"]:
                return False
        return True

    unchanged = {
        "original_urls": same_rows(before_protected.get("original_urls")) and len(before_protected.get("original_urls") or []) == 6,
        "conflicts": same_rows(before_protected.get("conflicts")) and len(before_protected.get("conflicts") or []) == 7,
        "missing_msgid": same_rows(before_protected.get("missing_msgid")) and len(before_protected.get("missing_msgid") or []) == 28,
        "today": same_rows([before_protected["today"]] if before_protected.get("today") else []) and (before_protected.get("today") or {}).get("work_id") == TODAY_WORK,
    }
    if dups["db"] or dups["sheet"]:
        ok = False
    if fingerprint["db"]["works"] != 96 or fingerprint["db"]["urls"] != 60:
        ok = False
    if business["integrity"] != "ok" or business["foreign_key_violations"]:
        ok = False
    if journal.get("before_business") and business["sha256"] != journal["before_business"]["sha256"]:
        ok = False
    if not all(unchanged.values()):
        ok = False
    write_csv(folder / "production_verify_diff.csv", diffs)
    payload = {
        "mode": "verify",
        "batch_id": batch_id,
        "ok": ok,
        "works": fingerprint["db"]["works"],
        "urls": fingerprint["db"]["urls"],
        "joint_ok": sum(1 for row in diffs if row["joint_ok"]),
        "duplicate_urls": dups,
        "unchanged": unchanged,
        "fingerprint": fingerprint,
        "business": {"integrity": business["integrity"], "foreign_key_violations": business["foreign_key_violations"], "sha256": business["sha256"]},
        "before_business_sha256": (journal.get("before_business") or {}).get("sha256"),
        "production_written": bool(journal.get("production_written")),
        "generated_at": now_str(),
    }
    (folder / "production_verify.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    (folder / "production_protected_after.json").write_text(json.dumps(protected, ensure_ascii=False, indent=2), encoding="utf8")
    return payload


def rollback_production(day: str = DEFAULT_DAY, batch_id: str = DEFAULT_BATCH, *, authorize: str = "") -> dict:
    require_production_authorize(batch_id, authorize)
    folder = batch_dir(day, batch_id)
    journal = load_production_journal(folder)
    if not journal:
        raise RuntimeError("没有可回滚的生产迁移批次")
    lock = acquire_lock(folder)
    rolled_db = 0
    rolled_sheet = 0
    protected = []
    try:
        db = sqlite3.connect(PRODUCTION)
        try:
            live_sheet = read_sheet_01()
            by_sheet = sheet_index(live_sheet)
            for wid, item in (journal.get("items") or {}).items():
                planned = item.get("url") or ""
                _, current_url = current_db_url(db, wid)
                if item.get("db") == "written":
                    if current_url == planned:
                        db.execute(
                            "UPDATE mp_works SET url=? WHERE account=? AND work_id=? AND url=?",
                            (item.get("prev_db") or "", ACCOUNT, wid, planned),
                        )
                        rolled_db += 1
                        item["db"] = "rolled_back"
                    elif current_url:
                        protected.append({"work_id": wid, "store": "db", "current_url": current_url})
                        item["db"] = "protected"
                if item.get("sheet") == "written":
                    current_sheet = norm((by_sheet.get(wid) or {}).get("url"))
                    sheet_row = int((by_sheet.get(wid) or {}).get("_sheet_row") or 0)
                    if current_sheet == planned:
                        write_live_url_cell(wid, sheet_row, item.get("prev_sheet") or "", expect_current=planned)
                        rolled_sheet += 1
                        item["sheet"] = "rolled_back"
                    elif current_sheet:
                        protected.append({"work_id": wid, "store": "sheet", "current_url": current_sheet})
                        item["sheet"] = "protected"
            db.commit()
        finally:
            db.close()
        journal["status"] = "rolled_back"
        journal["updated_at"] = now_str()
        journal["rollback"] = {
            "rolled_db": rolled_db,
            "rolled_sheet": rolled_sheet,
            "protected": protected,
            "whole_db_restore": False,
        }
        save_production_journal(folder, journal)
        after = source_fingerprint(PRODUCTION, read_sheet_01())
        return {
            "mode": "rollback",
            "batch_id": batch_id,
            "rolled_db": rolled_db,
            "rolled_sheet": rolled_sheet,
            "protected": protected,
            "whole_db_restore": False,
            "fingerprint": after,
            "production_written": True,
        }
    finally:
        release_lock(folder)

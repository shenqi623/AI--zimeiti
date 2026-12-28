"""URL sync keyed by official account and msgid. Never fuzzy-match titles."""
from __future__ import annotations

import json
from pathlib import Path

from publisher_store import upsert_mp_work

from ..storage import PRODUCTION, db_path
from .incremental import clean_title
from .phase6_schema import is_production, production_write_allowed


def load_inventory(path: Path) -> list[dict]:
    rows = json.loads(Path(path).read_text(encoding="utf8"))
    if not isinstance(rows, list):
        raise ValueError("inventory 不是列表")
    return rows


def _works(db, account: str) -> list[dict]:
    return [dict(row) for row in db.execute("SELECT * FROM mp_works WHERE account=?", (account,))]


def plan_url_fill(db, account: str, inventory: list[dict]) -> dict:
    works = _works(db, account)
    by_msgid = {}
    for row in inventory:
        mid = str(row.get("msgid") or "").strip()
        if not mid:
            continue
        by_msgid.setdefault(mid, []).append(row)
    confirmed, missing_msgid, conflicts, unchanged = [], [], [], []
    bound = {str(work.get("msgid") or ""): work["work_id"] for work in works if work.get("msgid")}
    url_owners = {}
    for work in works:
        owned = str(work.get("url") or "").strip()
        if owned:
            url_owners.setdefault(owned, []).append(work["work_id"])
    for work in works:
        current = str(work.get("url") or "").strip()
        mid = str(work.get("msgid") or "").strip()
        if not mid:
            missing_msgid.append(_verify_missing_msgid(work, works, inventory, bound))
            continue
        hits = by_msgid.get(mid) or []
        if len(hits) != 1:
            conflicts.append({"work_id": work["work_id"], "msgid": mid, "reason": f"清单命中{len(hits)}条"})
            continue
        url = str(hits[0].get("url") or "").strip()
        if current and url and current != url:
            conflicts.append({"work_id": work["work_id"], "msgid": mid, "reason": "已有URL与清单不一致，禁止覆盖", "db_url": current, "inventory_url": url})
            continue
        if current:
            unchanged.append(work["work_id"])
            continue
        if not url:
            conflicts.append({"work_id": work["work_id"], "msgid": mid, "reason": "清单URL为空"})
            continue
        owners = [wid for wid in url_owners.get(url, []) if wid != work["work_id"]]
        if owners:
            conflicts.append({
                "work_id": work["work_id"],
                "msgid": mid,
                "reason": "计划URL已被其他作品使用",
                "inventory_url": url,
                "owners": owners,
            })
            continue
        confirmed.append({
            "work_id": work["work_id"],
            "msgid": mid,
            "url": url,
            "action": "fill_empty_url",
        })
    return {
        "account": account,
        "confirmed": confirmed,
        "missing_msgid": missing_msgid,
        "conflicts": conflicts,
        "unchanged": unchanged,
        "rule": "只按账户和msgid补空URL，不覆盖已有URL，不用模糊标题绑定",
    }


def _verify_missing_msgid(work, works, inventory, bound) -> dict:
    title = clean_title(work.get("title"))
    day = work.get("publish_date")
    same_db = [item for item in works if item.get("publish_date") == day and clean_title(item.get("title")) == title]
    hits = [row for row in inventory if row.get("publish_date") == day and clean_title(row.get("title")) == title]
    result = {
        "work_id": work["work_id"],
        "title": work.get("title"),
        "publish_date": day,
        "db_msgid": "",
        "inventory_msgid": "",
        "inventory_url": "",
        "status": "无法核验",
        "reason": "",
    }
    if len(same_db) != 1 or len(hits) != 1:
        result["reason"] = f"同日同名不唯一 db={len(same_db)} inventory={len(hits)}"
        return result
    mid = str(hits[0].get("msgid") or "").strip()
    url = str(hits[0].get("url") or "").strip()
    result["inventory_msgid"] = mid
    result["inventory_url"] = url
    if not mid or not url:
        result["reason"] = "清单缺少msgid或URL"
        return result
    owner = bound.get(mid)
    if owner and owner != work["work_id"]:
        result["status"] = "冲突"
        result["reason"] = f"清单msgid已绑定 {owner}"
        return result
    result["status"] = "可绑定候选"
    result["reason"] = "同日精确标题唯一，且清单msgid未被其他作品占用。写入键仍是账户+msgid，不是标题。"
    return result


def apply_url_fill(db, account: str, plan: dict, *, bind_verified_msgid: bool = False) -> dict:
    path = db_path()
    if is_production(path) and not production_write_allowed():
        raise RuntimeError("禁止向生产库写入URL修复")
    filled = 0
    bound = 0
    skipped = 0
    for row in plan.get("confirmed") or []:
        current = db.execute(
            "SELECT url, msgid FROM mp_works WHERE account=? AND work_id=?",
            (account, row["work_id"]),
        ).fetchone()
        if not current or str(current["msgid"] or "") != row["msgid"]:
            skipped += 1
            continue
        if str(current["url"] or "").strip():
            skipped += 1
            continue
        occupied = db.execute(
            "SELECT work_id FROM mp_works WHERE account=? AND work_id<>? AND TRIM(IFNULL(url,''))=?",
            (account, row["work_id"], row["url"]),
        ).fetchone()
        if occupied:
            skipped += 1
            continue
        work = db.execute(
            "SELECT publish_date, title FROM mp_works WHERE account=? AND work_id=?",
            (account, row["work_id"]),
        ).fetchone()
        upsert_mp_work(db, account, work_id=row["work_id"], publish_date=work["publish_date"], title=work["title"], url=row["url"], msgid=row["msgid"])
        filled += 1
    if bind_verified_msgid:
        for row in plan.get("missing_msgid") or []:
            if row.get("status") != "可绑定候选":
                continue
            current = db.execute(
                "SELECT url, msgid, publish_date, title FROM mp_works WHERE account=? AND work_id=?",
                (account, row["work_id"]),
            ).fetchone()
            if not current or str(current["msgid"] or "").strip() or str(current["url"] or "").strip():
                skipped += 1
                continue
            upsert_mp_work(
                db, account, work_id=row["work_id"], publish_date=current["publish_date"], title=current["title"],
                msgid=row["inventory_msgid"], url=row["inventory_url"],
            )
            bound += 1
    return {"filled": filled, "bound": bound, "skipped": skipped, "production": path == PRODUCTION}


def sync_inventory_urls(db, account: str, inventory: list[dict]) -> dict:
    """Future daily path: fill empty URLs for works already bound by msgid."""
    plan = plan_url_fill(db, account, inventory)
    plan["confirmed"] = [row for row in plan["confirmed"]]
    return apply_url_fill(db, account, plan, bind_verified_msgid=False)

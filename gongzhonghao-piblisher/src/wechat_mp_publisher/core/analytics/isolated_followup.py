"""Download remaining isolated-plan works and recompute per-work cost evidence."""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from wechat_mp_publisher.core.paths import default_data_dir
from wechat_mp_publisher.core.storage import ACCOUNT

from .daily_flow import today_local
from .efficiency import compare_plans, _metrics_from_file
from .incremental import clean_title
from .isolated_live import download_missing, prepare_env, snapshot_metrics
from .pipeline import import_paths

TZ = ZoneInfo("Asia/Shanghai")
ROOT = default_data_dir() / "phase6c"


def _index_inventory(rows):
    by_key = {}
    for row in rows:
        by_key[(row.get("publish_date"), clean_title(row.get("title")))] = row
        if row.get("msgid"):
            by_key[row["msgid"]] = row
    return by_key


def run_followup(*, headless: bool = False) -> dict:
    folder = ROOT / today_local().isoformat()
    isolated_db = ROOT / "isolated" / "publisher.db"
    downloads = ROOT / "downloads"
    prepare_env(isolated_db, downloads)
    frozen = json.loads((folder / "shadow" / "plan.json").read_text(encoding="utf8"))
    manifest = json.loads(next((ROOT / "runs").glob("isolated_*/manifest.json")).read_text(encoding="utf8"))
    inventory = manifest.get("inventory") or []
    index = _index_inventory(inventory)
    works = frozen.get("works") or {}
    needed = []
    already_files = {}
    for man in downloads.glob("*/articles_manifest.json"):
        for row in json.loads(man.read_text(encoding="utf8")):
            path = man.parent / row["file"]
            if path.is_file() and row.get("msgid"):
                already_files[row["msgid"]] = path
    for path in downloads.glob("inc_*/*.xls"):
        try:
            parsed = _metrics_from_file(path)
        except Exception:
            continue
        hits = [
            wid for wid, work in works.items()
            if clean_title(work.get("title")) == clean_title(parsed.get("title"))
        ]
        if len(hits) == 1 and works[hits[0]].get("msgid"):
            already_files[works[hits[0]]["msgid"]] = path

    msgid_needed = set()
    unmatched = []
    for wid in frozen.get("plan") or {}:
        work = works.get(wid) or {}
        meta = None
        if work.get("msgid"):
            meta = index.get(work["msgid"])
        if not meta:
            meta = index.get((work.get("publish_date"), clean_title(work.get("title"))))
        if not meta:
            unmatched.append(wid)
            continue
        mid = meta.get("msgid")
        if mid and mid not in already_files:
            msgid_needed.add(mid)
        elif mid:
            already_files[wid] = already_files[mid]

    result = {"needed": sorted(msgid_needed), "unmatched": unmatched, "saved": [], "errors": []}
    if msgid_needed:
        from wechat_mp_publisher.core.mp_browser import MpBrowserSession
        from wechat_mp_publisher.core.mp_session import check_login

        extra_dir = downloads / ("inc_follow_" + datetime.now().strftime("%H%M%S"))
        extra_dir.mkdir(parents=True, exist_ok=True)
        with MpBrowserSession(account_alias="default", headless=headless) as session:
            status = check_login(session.page)
            result["login"] = status.message
            if not status.logged_in:
                result["ok"] = False
                return result
            downloaded = download_missing(session.page, extra_dir, inventory, msgid_needed, set(already_files))
            result.update(downloaded)
        if result.get("saved"):
            imported = import_paths(result["saved"], account=ACCOUNT)
            result["import"] = {"ok": imported.ok, "message": imported.message, "errors": imported.errors}

    after_files = {}
    title_index = {(clean_title(w.get("title")), w.get("publish_date")): wid for wid, w in works.items()}
    msgid_index = {w.get("msgid"): wid for wid, w in works.items() if w.get("msgid")}
    for man in downloads.glob("*/articles_manifest.json"):
        for row in json.loads(man.read_text(encoding="utf8")):
            path = man.parent / row["file"]
            if not path.is_file():
                continue
            wid = msgid_index.get(row.get("msgid")) or title_index.get((clean_title(row.get("title")), row.get("publish_date")))
            if wid:
                after_files[wid] = _metrics_from_file(path)
    for path in downloads.glob("inc_*/*.xls"):
        parsed = _metrics_from_file(path)
        wid = title_index.get((clean_title(parsed["title"]), None))
        # title-only fallback
        hits = [w for w, meta in works.items() if clean_title(meta.get("title")) == clean_title(parsed["title"])]
        if len(hits) == 1:
            after_files[hits[0]] = parsed

    before = snapshot_metrics(isolated_db)
    before_metrics = {}
    for wid, item in before.items():
        prev = item.get("prev") or {}
        before_metrics[wid] = {k: prev.get(k) for k in ("read_uv", "like_uv", "save_uv", "share_uv", "follow_uv")}

    csv_path = folder / "followup_cost.csv"
    compare = compare_plans(
        incremental_csv=folder / "shadow" / "plan_detail.csv",
        legacy_meta=default_data_dir() / "downloads" / "20261224_094640" / "publish_meta.json",
        works_by_msgid=works,
        before_metrics=before_metrics,
        after_files=after_files,
        output_csv=csv_path,
        today=today_local(),
    )
    result["cost"] = compare
    result["after_files"] = len(after_files)
    (folder / "followup.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf8")
    return result


if __name__ == "__main__":
    out = run_followup(headless=False)
    print(json.dumps({k: out.get(k) for k in ("needed", "saved", "errors", "unmatched", "after_files")}, ensure_ascii=False, indent=2))
    print(json.dumps(out.get("cost", {}).get("分类统计"), ensure_ascii=False, indent=2))

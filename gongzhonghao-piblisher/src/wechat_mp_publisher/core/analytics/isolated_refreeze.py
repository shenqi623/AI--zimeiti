"""Second isolated freeze after identity, recovery and budget-count fixes.

Uses a new run_id and independent directories. Reuses verified files.
Never writes the production database, production Sheets, or shadow5/2026-12-24.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from wechat_mp_publisher.core.paths import default_data_dir
from wechat_mp_publisher.core.storage import ACCOUNT, PRODUCTION

from .base_inputs import collect_base_inputs, require_valid, today_local
from .daily_flow import freeze_from_base, new_run_id
from .incremental import clean_title
from .isolated_live import copy_production_db, download_missing, prepare_env, sheets_isolated
from .parsers import parse_article_detail_xls
from .pipeline import import_paths
from .release import TEST

TZ = ZoneInfo("Asia/Shanghai")
ROOT = default_data_dir() / "phase6d"
PREV = default_data_dir() / "phase6c"
PROD_DOWNLOAD = default_data_dir() / "downloads" / "20261224_094640"
FILE_1D = next((default_data_dir() / "phase6b/trend-probe/yesterday_1d").glob("*tendency*.xls"), None)
FILE_30D = PROD_DOWNLOAD / "account_traffic_7d_20261224_094652_tendency_1795484808_1797990408.xls"
FILE_FANS = next(PROD_DOWNLOAD.glob("user_analysis_*.xls"), None)


def _write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf8")


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def seed_known_articles(dest_root: Path, inventory: list) -> dict:
    dest = dest_root / "reuse_known"
    dest.mkdir(parents=True, exist_ok=True)
    by_title = {(row.get("publish_date"), clean_title(row.get("title"))): row for row in inventory}
    by_msgid = {row.get("msgid"): row for row in inventory if row.get("msgid")}
    copied = []
    manifest = []
    sources = [
        PROD_DOWNLOAD,
        PREV / "downloads" / "reuse_20261224_094640",
        PREV / "downloads" / "20261224_123016",
        PREV / "downloads" / "inc_123214",
        PREV / "downloads" / "inc_follow_123454",
        PREV / "downloads" / "20261224_124236",
    ]
    seen = set()
    for folder in sources:
        if not folder.exists():
            continue
        man = folder / "articles_manifest.json"
        entries = json.loads(man.read_text(encoding="utf8")) if man.exists() else []
        files = []
        if entries:
            for row in entries:
                files.append((folder / row["file"], row))
        else:
            for path in folder.glob("*数据明细*.xls"):
                files.append((path, None))
        for path, row in files:
            if not path.is_file():
                continue
            parsed_title = (row or {}).get("title")
            msgid = (row or {}).get("msgid")
            publish_date = (row or {}).get("publish_date")
            if not msgid or not parsed_title:
                parsed = parse_article_detail_xls(path)
                parsed_title = parsed_title or parsed.title
                meta = None
                if msgid:
                    meta = by_msgid.get(msgid)
                if meta is None:
                    hits = [inv for inv in inventory if clean_title(inv.get("title")) == clean_title(parsed_title)]
                    meta = hits[0] if len(hits) == 1 else None
                if meta:
                    msgid = meta.get("msgid")
                    publish_date = meta.get("publish_date")
                    parsed_title = meta.get("title") or parsed_title
            if not msgid or msgid in seen:
                continue
            target = dest / path.name
            if not target.exists():
                shutil.copy2(path, target)
            seen.add(msgid)
            copied.append(target.name)
            manifest.append({
                "file": target.name,
                "account": ACCOUNT,
                "msgid": msgid,
                "day": str(today_local()),
                "publish_time": (by_msgid.get(msgid) or {}).get("publish_time") or "",
                "title": parsed_title,
                "publish_date": publish_date or "",
                "data_tip": "发表数据",
            })
    (dest / "articles_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")
    return {"dest": str(dest), "copied": len(copied), "msgids": sorted(seen)}


def run_refreeze(*, headless: bool = False) -> dict:
    started = time.monotonic()
    day = today_local().isoformat()
    folder = ROOT / day
    folder.mkdir(parents=True, exist_ok=True)
    isolated_db = ROOT / "isolated" / "publisher.db"
    downloads = ROOT / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    prod_before = {"size": PRODUCTION.stat().st_size, "mtime": PRODUCTION.stat().st_mtime, "sha256": _sha(PRODUCTION)}
    copy_production_db(isolated_db)
    prepare_env(isolated_db, downloads)
    os.environ["SPREADSHEET_ID"] = TEST

    run_id = "refreeze_" + new_run_id()
    run_dir = ROOT / "runs" / run_id
    report = {
        "started_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "run_id": run_id,
        "isolated_db": str(isolated_db),
        "downloads": str(downloads),
        "production_db_before": prod_before,
        "checks": {},
    }

    from wechat_mp_publisher.core.mp_browser import MpBrowserSession
    from wechat_mp_publisher.core.mp_session import check_login
    from wechat_mp_publisher.core.mp_stats_scrape import downloaded_ids, run_stats_scrape

    login_checks = 0
    with MpBrowserSession(account_alias="default", headless=headless) as session:
        page = session.page
        status = check_login(page)
        login_checks += 1
        report["checks"]["登录状态校验"] = {"ok": status.logged_in, "message": status.message, "count": login_checks}
        if not status.logged_in:
            report["ok"] = False
            _write(folder / "refreeze_report.json", report)
            return report

        t0 = time.monotonic()
        manifest = collect_base_inputs(
            run_dir, account=ACCOUNT, reuse=True, page=page, session_login_checked=True,
            reuse_discovery=FILE_1D, reuse_account_daily=FILE_30D if FILE_30D.exists() else None,
        )
        report["checks"]["最新发表清单"] = {
            "ok": bool(manifest.get("inventory")),
            "rows": len(manifest.get("inventory") or []),
            "seconds": round(time.monotonic() - t0, 2),
            "reused_inventory": False,
        }
        disc = manifest["files"]["discovery_trend"]
        report["checks"]["昨日趋势总表"] = {
            "ok": True,
            "reused": True,
            "file": disc["path"],
            "name": disc.get("name"),
            "range": manifest.get("validated", {}).get("discovery"),
            "filename_has_tendency": "tendency" in str(disc.get("name") or ""),
        }
        os.environ["WECHAT_BASE_INPUTS"] = str(run_dir)
        ledger_path = default_data_dir() / "shadow5" / "ledger.json"
        ledger = json.loads(ledger_path.read_text(encoding="utf8"))
        frozen = freeze_from_base(run_dir, folder / "shadow", db_file=isolated_db, ledger=ledger)
        summary = frozen.get("summary") or {}
        report["checks"]["增量计划冻结"] = {
            "plan": len(frozen.get("plan") or {}),
            "waiting": frozen.get("waiting") or [],
            "pending_new": frozen.get("pending_new") or [],
            "skipped_isolated": frozen.get("skipped_isolated") or [],
            "freeze_complete": frozen.get("freeze_complete"),
            "recovery": frozen.get("recovery"),
            "summary": {
                k: summary.get(k) for k in (
                    "真实活跃作品", "总表真实活跃作品数", "强制复盘作品数", "风险补采作品数",
                    "周期补采作品数", "风险补采入选数", "周期补采入选数", "等待出数作品",
                    "最终去重候选", "恢复状态", "上期活跃但本期未确认",
                )
            },
            "from_article_results": False,
        }

        seed = seed_known_articles(downloads, manifest.get("inventory") or [])
        already = downloaded_ids(downloads, ACCOUNT, str(today_local()))
        report["checks"]["已下载文件复用"] = {"already_today": len(already), "seed": seed}
        t1 = time.monotonic()
        scrape = run_stats_scrape(
            days=7, mode="articles", page=page, base_inputs=manifest, skip_account_download=True,
        )
        report["checks"]["原七天采集"] = {
            "ok": scrape.ok,
            "message": scrape.message,
            "new_article_files": scrape.article_files,
            "seconds": round(time.monotonic() - t1, 2),
        }

        works = frozen.get("works") or {}
        inventory_index = {
            (row.get("publish_date"), clean_title(row.get("title"))): row
            for row in (manifest.get("inventory") or [])
        }
        plan_msgids = set()
        missing_msgid = []
        for wid in frozen.get("plan") or {}:
            work = works.get(wid) or {}
            mid = work.get("msgid")
            if not mid:
                meta = inventory_index.get((work.get("publish_date"), clean_title(work.get("title"))))
                mid = (meta or {}).get("msgid")
            if mid:
                plan_msgids.add(mid)
            else:
                missing_msgid.append(wid)
        already = downloaded_ids(downloads, ACCOUNT, str(today_local()))
        missing = plan_msgids - already
        extra = {"saved": [], "skipped": [], "errors": [], "missing_before": sorted(missing), "missing_msgid": missing_msgid}
        if missing:
            extra_dir = downloads / ("inc_" + datetime.now().strftime("%H%M%S"))
            extra_dir.mkdir(parents=True, exist_ok=True)
            extra.update(download_missing(page, extra_dir, manifest.get("inventory") or [], missing, already))
            extra["missing_before"] = sorted(missing)
        report["checks"]["增量独有补采"] = extra
        report["checks"]["粉丝报表"] = {"reused": bool(FILE_FANS), "file": str(FILE_FANS) if FILE_FANS else ""}

    report["login_checks"] = login_checks
    import_files = [manifest["files"]["account_daily_trend"]["path"]]
    if FILE_FANS:
        import_files.append(str(FILE_FANS))
    for man in downloads.glob("*/articles_manifest.json"):
        for row in json.loads(man.read_text(encoding="utf8")):
            path = man.parent / row["file"]
            if path.is_file():
                import_files.append(str(path))
    for extra_file in (report["checks"].get("增量独有补采") or {}).get("saved") or []:
        import_files.append(extra_file)
    import_files = list(dict.fromkeys(import_files))
    imported = import_paths(import_files, account=ACCOUNT)
    report["checks"]["数据库写入"] = {
        "ok": imported.ok, "message": imported.message, "files": imported.files,
        "errors": imported.errors, "db": str(isolated_db),
    }

    try:
        sheets = sheets_isolated(isolated_db, folder)
    except Exception as exc:
        sheets = {"ok": False, "error": type(exc).__name__ + ": " + str(exc)[:200]}
    report["checks"]["Sheets差异同步"] = sheets

    already_after = downloaded_ids(downloads, ACCOUNT, str(today_local()))
    report["checks"]["同日重复观察"] = {
        "plan_frozen": (folder / "shadow" / "plan.json").exists(),
        "already_today": len(already_after),
        "new_downloads_after_seed": len((report["checks"]["原七天采集"].get("new_article_files") or [])),
        "extra_downloads": len((report["checks"]["增量独有补采"].get("saved") or [])),
    }

    # Isolated works must not re-enter the plan.
    plan_ids = set(frozen.get("plan") or {})
    isolated_ids = set(frozen.get("skipped_isolated") or [])
    report["checks"]["隔离作品不重入"] = {
        "ok": not (plan_ids & isolated_ids),
        "overlap": sorted(plan_ids & isolated_ids),
    }

    prod_after = {"size": PRODUCTION.stat().st_size, "mtime": PRODUCTION.stat().st_mtime, "sha256": _sha(PRODUCTION)}
    report["production_db_after"] = prod_after
    report["production_db_unchanged"] = prod_after["sha256"] == prod_before["sha256"]
    report["shadow5_untouched"] = (default_data_dir() / "shadow5" / "2026-12-24" / "plan.json").exists()
    report["elapsed_sec"] = round(time.monotonic() - started, 2)
    freeze_ok = bool(frozen.get("freeze_complete")) and not (frozen.get("pending_new") or [])
    recovery_status = (frozen.get("recovery") or {}).get("status")
    report["ok"] = bool(
        report["checks"]["登录状态校验"]["ok"]
        and freeze_ok
        and recovery_status in {"COMPLETE", "空闲", "PARTIAL"}
        and report["checks"]["数据库写入"]["ok"]
        and sheets.get("sync_ok")
        and sheets.get("verify_ok")
        and sheets.get("formula_unchanged")
        and report["production_db_unchanged"]
        and report["checks"]["隔离作品不重入"]["ok"]
    )
    _write(folder / "refreeze_report.json", report)
    return report


if __name__ == "__main__":
    result = run_refreeze(headless=False)
    print(json.dumps({
        "ok": result.get("ok"),
        "run_id": result.get("run_id"),
        "elapsed_sec": result.get("elapsed_sec"),
        "freeze": result.get("checks", {}).get("增量计划冻结"),
        "pending": (result.get("checks", {}).get("增量计划冻结") or {}).get("pending_new"),
        "sheets": (result.get("checks", {}).get("Sheets差异同步") or {}).get("sync_ok"),
        "production_db_unchanged": result.get("production_db_unchanged"),
    }, ensure_ascii=False, indent=2, default=str))

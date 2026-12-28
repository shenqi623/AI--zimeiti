"""Candidate daily flow: one login, shared base inputs, original 7-day article scrape.

Production 09:00 still uses the original script and default scrape flags.
"""
from __future__ import annotations

import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from wechat_mp_publisher.core.mp_browser import MpBrowserSession
from wechat_mp_publisher.core.mp_session import check_login
from wechat_mp_publisher.core.paths import downloads_dir
from wechat_mp_publisher.core.storage import ACCOUNT, PRODUCTION, db_path

from .base_inputs import (
    collect_base_inputs,
    date_windows,
    materialize_for_scrape,
    require_valid,
    runs_root,
    today_local,
)

TZ = ZoneInfo("Asia/Shanghai")


def new_run_id(now: datetime | None = None) -> str:
    return (now or datetime.now(TZ)).strftime("%Y%m%d_%H%M%S")


def run_dir_for(run_id: str) -> Path:
    path = runs_root() / run_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def freeze_from_base(run_dir: Path, shadow_folder: Path, *, db_file: Path, ledger: dict) -> dict:
    """Freeze a plan from verified base inputs. Never rebuilds from article scrape results."""
    from contextlib import closing

    from . import governance as g
    from . import incremental as inc
    from .plan_report import summarize, write_plan_detail
    from .schedule_v2 import VERSION, catalog_ids, recover_gap, schedule_v2
    from .shadow_run import eligible, previous_observe_failed, save, stale_history_ids
    from .trend_recovery import load_state, missing_ranges, state_path
    from .base_inputs import load_manifest

    run_dir = Path(run_dir)
    shadow_folder = Path(shadow_folder)
    shadow_folder.mkdir(parents=True, exist_ok=True)
    if (shadow_folder / "plan.json").exists():
        return json.loads((shadow_folder / "plan.json").read_text(encoding="utf8"))

    manifest = require_valid(load_manifest(run_dir), account=ACCOUNT)
    now = datetime.now(TZ)
    with closing(inc.readonly(db_file)) as db:
        all_works = g.get_works(db)
        states = inc.baseline(db, ACCOUNT, "production")
        works = eligible(all_works, states)
        aliases = {}
        try:
            for wid, kind, value in db.execute("SELECT work_id, alias_kind, alias_value FROM mp_work_aliases"):
                if kind in ("msgid", "appmsgid", "platform"):
                    aliases[value] = wid
            for wid, msgid in db.execute("SELECT work_id, msgid FROM mp_works"):
                if msgid:
                    aliases[msgid] = wid
                    aliases[str(msgid).removesuffix("_1")] = wid
        except Exception:
            aliases = {}

    failed = previous_observe_failed(now.date())
    forced = stale_history_ids(works, ledger.get("scheduled") or {}, now.date(), failed)
    from wechat_mp_publisher.core.paths import shadow_home
    trend_state = load_state(state_path(shadow_home()))
    last_active = set(trend_state.get("last_active_ids") or ledger.get("active") or [])
    from datetime import timedelta
    latest_available = str(now.date() - timedelta(days=1))
    missing = missing_ranges(trend_state.get("last_successful_trend_end") or "", latest_available)

    inventory_rows = manifest.get("inventory") or []
    waiting, inventory, pending_new, skipped_isolated = set(), {}, [], []
    for row in inventory_rows:
        try:
            wid = inc.match(all_works, aliases, row)
        except ValueError:
            pending_new.append(row)
            continue
        if not wid:
            pending_new.append(row)
            continue
        if wid not in works:
            skipped_isolated.append(wid)
            continue
        tip = str(row.get("collection_status") or row.get("data_tip") or "")
        if "等待出数" in tip or "第二日" in tip:
            waiting.add(wid)
        else:
            inventory[wid] = {"opened": True}

    discovery = Path(manifest["files"]["discovery_trend"]["path"])
    info = catalog_ids(discovery, works, aliases)
    daily_active = set(info.get("active") or []) if info.get("day_count") == 1 and info.get("end") == latest_available else set()
    recovery = {"status": "空闲"}
    recovered = set()
    if failed or missing:
        from .trend_catalog import build_index, default_search_roots, recover_dates
        wanted = []
        for start, end in missing or [[latest_available, latest_available]]:
            cursor = datetime.fromisoformat(start).date()
            last = datetime.fromisoformat(end).date()
            while cursor <= last:
                wanted.append(str(cursor))
                cursor += timedelta(days=1)
        index = build_index(default_search_roots(), account=ACCOUNT, freeze_at=now, works=works, aliases=aliases)
        recovery = recover_dates(index, wanted)
        if recovery.get("status") == "DEGRADED":
            files = [discovery, Path(manifest["files"]["account_daily_trend"]["path"])]
            recovery = recover_gap(works, aliases, files, missing or [[latest_available, latest_available]],
                                   trend_state.get("last_successful_trend_end") or "")
        recovered = set(recovery.get("recovered_ids") or [])
        daily_active |= set(recovery.get("daily_active_ids") or [])
    risk = set()
    if (failed or missing) and not daily_active:
        risk |= last_active
    tasks, backlog, details = schedule_v2(
        works, ledger.get("scheduled") or {}, now, daily_active=daily_active,
        interval_active=set(), last_active=last_active, recovered=recovered, risk=risk,
        waiting=waiting, inventory=inventory,
    )
    write_plan_detail(shadow_folder / "plan_detail.csv", details)
    payload = dict(
        day=str(now.date()), at=now.isoformat(), works=works, plan=tasks, backlog=backlog,
        baseline=g.digest(ledger), forced=sorted(forced), previous_observe_failed=failed,
        recovered=sorted(recovered), recovery=recovery, trend_state=trend_state, planner=VERSION,
        summary=summarize(details, recovery, info),
        activity={"daily": sorted(daily_active), "interval": [], "last_active": sorted(last_active)},
        pending_new=pending_new, waiting=sorted(waiting),
        skipped_isolated=sorted(set(skipped_isolated)),
        freeze_complete=bool(info.get("day_count") == 1 and info.get("end") == latest_available) and not pending_new,
        inputs={
            "base_inputs": str(run_dir),
            "trend_file": str(discovery),
            "account_daily_file": manifest["files"]["account_daily_trend"]["path"],
            "inventory_at": manifest.get("inventory_at") or "",
            "used_history_file": False,
            "from_article_results": False,
        },
    )
    save(shadow_folder / "plan.json", payload)
    return payload


def scrape_after_base(manifest: dict, *, article_days: int = 7, fans_days: int = 7,
                      headless: bool = False, page=None, max_articles: int = 200) -> dict:
    from wechat_mp_publisher.core.mp_stats_scrape import run_stats_scrape

    dest_parent = downloads_dir()
    result = run_stats_scrape(
        days=article_days,
        mode="all",
        headless=headless,
        max_articles=max_articles,
        base_inputs=manifest,
        page=page,
        fans_days=fans_days,
        skip_account_download=True,
    )
    return {
        "ok": result.ok,
        "message": result.message,
        "account_files": result.account_files,
        "article_files": result.article_files,
        "fans_files": result.fans_files,
        "errors": result.errors,
        "assessment": result.assessment,
        "dest_parent": str(dest_parent),
    }


def run_unified_collect(
    *,
    run_id: str | None = None,
    headless: bool = False,
    reuse: bool = True,
    article_days: int = 7,
    fans_days: int = 7,
    reuse_inventory=None,
    reuse_discovery=None,
    reuse_account_daily=None,
    freeze_folder: Path | None = None,
    freeze_db: Path | None = None,
    ledger: dict | None = None,
) -> dict:
    """One browser session: login, base inputs, optional freeze, 7-day scrape, fans."""
    run_id = run_id or new_run_id()
    run_dir = run_dir_for(run_id)
    windows = date_windows(article_days=article_days, fans_days=fans_days)
    report = {
        "run_id": run_id,
        "run_dir": str(run_dir),
        "windows": windows,
        "login_checks": 0,
        "inventory_fetches": 0,
        "trend_downloads": 0,
        "database": str(db_path()),
    }
    with MpBrowserSession(account_alias="default", headless=headless) as session:
        page = session.page
        status = check_login(page)
        report["login_checks"] = 1
        report["login"] = {"ok": status.logged_in, "message": status.message}
        if not status.logged_in:
            report["ok"] = False
            report["error"] = status.message
            return report
        reused_manifest = None
        if reuse:
            from .base_inputs import load_manifest, reuse_if_valid
            if load_manifest(run_dir):
                reused_manifest = reuse_if_valid(run_dir, account=ACCOUNT)
        if reused_manifest:
            manifest = reused_manifest
            report["inventory_fetches"] = 0
            report["trend_downloads"] = 0
        else:
            manifest = collect_base_inputs(
                run_dir, account=ACCOUNT, headless=headless, reuse=False, page=page,
                session_login_checked=True, reuse_inventory=reuse_inventory,
                reuse_discovery=reuse_discovery, reuse_account_daily=reuse_account_daily,
            )
            report["inventory_fetches"] = 0 if reuse_inventory is not None else 1
            report["trend_downloads"] = (
                (0 if reuse_discovery else 1) + (0 if reuse_account_daily else 1)
            )
        report["base_inputs"] = {
            "ok": manifest.get("ok"),
            "reused": manifest.get("reused"),
            "validated": manifest.get("validated"),
            "files": {k: v.get("sha256") for k, v in (manifest.get("files") or {}).items()},
        }
        frozen = None
        if freeze_folder is not None:
            if ledger is None:
                from wechat_mp_publisher.core.paths import shadow_home
                ledger_path = shadow_home() / "ledger.json"
                ledger = json.loads(ledger_path.read_text(encoding="utf8")) if ledger_path.is_file() else {}
            frozen = freeze_from_base(run_dir, freeze_folder, db_file=freeze_db or db_path(), ledger=ledger)
            report["freeze"] = {
                "plan": len(frozen.get("plan") or {}),
                "waiting": frozen.get("waiting") or [],
                "from_article_results": False,
            }
        scrape = scrape_after_base(
            manifest, article_days=article_days, fans_days=fans_days, headless=headless, page=page,
        )
        report["scrape"] = scrape
        report["ok"] = bool(manifest.get("ok") and scrape.get("ok"))
        report["duplicate_login"] = report["login_checks"] > 1
        report["duplicate_discovery_trend"] = report["trend_downloads"] > 2
    (run_dir / "unified_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    return report


def seed_article_reuse(src_folder: Path, dest_root: Path | None = None) -> dict:
    """Copy today's already downloaded article files so a retry does not re-download them."""
    src_folder = Path(src_folder)
    dest_root = Path(dest_root or downloads_dir())
    dest = dest_root / f"reuse_{src_folder.name}"
    dest.mkdir(parents=True, exist_ok=True)
    copied = []
    for path in src_folder.iterdir():
        if path.is_file() and path.suffix.lower() in {".xls", ".json"}:
            shutil.copy2(path, dest / path.name)
            copied.append(path.name)
    return {"dest": str(dest), "copied": copied, "count": len(copied)}

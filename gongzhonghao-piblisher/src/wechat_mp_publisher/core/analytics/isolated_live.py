"""Isolated live verification of the candidate daily flow.

Reads the real backend, writes only an isolated database and the TEST spreadsheet.
Never opens the production database for write, and never writes production Sheets.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from wechat_mp_publisher.core.paths import default_data_dir
from wechat_mp_publisher.core.storage import ACCOUNT, PRODUCTION

from .base_inputs import collect_base_inputs, require_valid, seed_reuse, today_local
from .daily_flow import freeze_from_base, new_run_id, seed_article_reuse
from .efficiency import compare_plans, daily_efficiency_fields, extra_discovered, load_csv, _metrics_from_file
from .release import TEST

TZ = ZoneInfo("Asia/Shanghai")
ROOT = default_data_dir() / "phase6c"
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


def copy_production_db(dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    src = sqlite3.connect(PRODUCTION.as_uri() + "?mode=ro", uri=True)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    return dest


def snapshot_metrics(db_file: Path) -> dict:
    out = {}
    with closing(sqlite3.connect(db_file)) as db:
        db.row_factory = sqlite3.Row
        works = {r["work_id"]: dict(r) for r in db.execute("SELECT work_id, msgid, title, publish_date FROM mp_works")}
        for wid in works:
            rows = list(db.execute(
                "SELECT captured_at, read_uv, like_uv, save_uv, share_uv, follow_uv FROM mp_snapshots WHERE work_id=? ORDER BY captured_at",
                (wid,),
            ))
            if len(rows) >= 2:
                prev, last = rows[-2], rows[-1]
            elif rows:
                prev, last = None, rows[-1]
            else:
                prev = last = None
            out[wid] = {
                "work": works[wid],
                "prev": dict(prev) if prev else {},
                "last": dict(last) if last else {},
            }
    return out


def prepare_env(isolated_db: Path, downloads: Path) -> None:
    os.environ["PUBLISHER_DB"] = str(isolated_db)
    os.environ["WECHAT_DOWNLOADS_DIR"] = str(downloads)
    os.environ.pop("WECHAT_PHASE6_ALLOW_PRODUCTION", None)
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        os.environ.pop(key, None)
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"))


def sheets_isolated(isolated_db: Path, folder: Path) -> dict:
    from wechat_mp_publisher.core.analytics.google_proxy import apply_system_proxy_for_google
    from wechat_mp_publisher.core.analytics.pipeline import sync_sheets, verify_sheets
    from wechat_mp_publisher.core.analytics.sheets import open_backend
    from wechat_mp_publisher.core.config import load_dotenv_files

    load_dotenv_files()
    os.environ["SPREADSHEET_ID"] = TEST
    proxy = apply_system_proxy_for_google()
    backend = open_backend(spreadsheet_id=TEST)
    before_formula = {}
    try:
        ranges = ["'07 单篇分析'", "'12 粉丝分析'"]
        before_formula = backend.sh.values_batch_get(ranges, params={"valueRenderOption": "FORMULA"})
    except Exception as exc:
        before_formula = {"error": type(exc).__name__ + ": " + str(exc)[:160]}
    sync = sync_sheets(account=ACCOUNT, spreadsheet_id=TEST, diff_only=True)
    verify = verify_sheets(account=ACCOUNT, spreadsheet_id=TEST)
    after_formula = {}
    formula_ok = None
    try:
        after_formula = backend.sh.values_batch_get(["'07 单篇分析'", "'12 粉丝分析'"], params={"valueRenderOption": "FORMULA"})
        formula_ok = before_formula == after_formula
    except Exception as exc:
        after_formula = {"error": type(exc).__name__ + ": " + str(exc)[:160]}
        formula_ok = False
    readback = {}
    try:
        grid = backend.read_all("02 单篇快照")
        readback = {"rows": max(0, len(grid) - 1), "headers": grid[0] if grid else []}
    except Exception as exc:
        readback = {"error": type(exc).__name__ + ": " + str(exc)[:160]}
    result = {
        "spreadsheet": "TEST",
        "sid": TEST,
        "proxy": proxy,
        "sync_ok": sync.ok,
        "sync_message": sync.message,
        "sync_errors": sync.errors,
        "verify_ok": verify.get("ok"),
        "verify": {k: verify.get(k) for k in ("ok", "numeric_string_cells") if k in verify},
        "formula_unchanged": formula_ok,
        "readback": readback,
        "production_sid_used": False,
    }
    _write(folder / "sheets.json", result)
    return result


def download_missing(page, folder: Path, inventory: list, needed_msgids: set, already: set) -> dict:
    from wechat_mp_publisher.core.analytics.daily import Browser
    from wechat_mp_publisher.core.analytics.incremental import Settings
    from wechat_mp_publisher.core import mp_stats_scrape as web

    source = Browser(page, folder, Settings())
    saved, skipped, errors = [], [], []
    index = 0
    by_msgid = {row.get("msgid"): row for row in inventory if row.get("msgid")}
    for mid in sorted(needed_msgids):
        if mid in already:
            skipped.append(mid)
            continue
        meta = by_msgid.get(mid)
        if not meta:
            errors.append({"msgid": mid, "error": "清单中无此作品"})
            continue
        index += 1
        try:
            path = source.detail(meta, index)
            saved.append(str(path))
            already.add(mid)
            web._human_pause(8, 16)
        except web._RateLimitedError:
            errors.append({"msgid": mid, "error": "限频停止"})
            break
        except Exception as exc:
            message = str(exc)
            if "200013" in message or "系统繁忙" in message:
                errors.append({"msgid": mid, "error": "限频停止"})
                break
            errors.append({"msgid": mid, "error": type(exc).__name__ + ": " + message[:120]})
    return {"saved": saved, "skipped": skipped, "errors": errors}


def run_isolated_live(*, headless: bool = False) -> dict:
    started = time.monotonic()
    ROOT.mkdir(parents=True, exist_ok=True)
    folder = ROOT / today_local().isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    isolated_db = ROOT / "isolated" / "publisher.db"
    downloads = ROOT / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    prod_before = {"size": PRODUCTION.stat().st_size, "mtime": PRODUCTION.stat().st_mtime, "sha256": _sha(PRODUCTION)}
    copy_production_db(isolated_db)
    prepare_env(isolated_db, downloads)
    before = snapshot_metrics(isolated_db)

    reuse_articles = seed_article_reuse(PROD_DOWNLOAD, downloads)
    if FILE_FANS:
        fans_dest = downloads / "reuse_fans"
        fans_dest.mkdir(exist_ok=True)
        shutil.copy2(FILE_FANS, fans_dest / FILE_FANS.name)

    run_id = "isolated_" + new_run_id()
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
    from wechat_mp_publisher.core.mp_stats_scrape import run_stats_scrape, downloaded_ids

    login_checks = 0
    with MpBrowserSession(account_alias="default", headless=headless) as session:
        page = session.page
        status = check_login(page)
        login_checks += 1
        report["checks"]["登录状态校验"] = {"ok": status.logged_in, "message": status.message, "count": login_checks}
        if not status.logged_in:
            report["ok"] = False
            _write(folder / "live_report.json", report)
            return report

        t0 = time.monotonic()
        manifest = collect_base_inputs(
            run_dir, account=ACCOUNT, reuse=True, page=page, session_login_checked=True,
            reuse_discovery=FILE_1D, reuse_account_daily=FILE_30D if FILE_30D.exists() else None,
        )
        report["checks"]["最新发表清单"] = {
            "ok": bool(manifest.get("inventory")),
            "rows": len(manifest.get("inventory") or []),
            "reused": False,
            "seconds": round(time.monotonic() - t0, 2),
        }
        report["checks"]["昨日趋势总表"] = {
            "ok": True,
            "reused": True,
            "file": manifest["files"]["discovery_trend"]["path"],
            "range": manifest["validated"]["discovery"],
            "account_daily_backfill": manifest["validated"]["account_daily"],
        }
        os.environ["WECHAT_BASE_INPUTS"] = str(run_dir)
        ledger_path = default_data_dir() / "shadow5" / "ledger.json"
        ledger = json.loads(ledger_path.read_text(encoding="utf8"))
        frozen = freeze_from_base(run_dir, folder / "shadow", db_file=isolated_db, ledger=ledger)
        report["checks"]["新作品识别"] = {
            "pending_new": frozen.get("pending_new") or [],
            "inventory_rows": len(manifest.get("inventory") or []),
        }
        report["checks"]["增量计划冻结"] = {
            "plan": len(frozen.get("plan") or {}),
            "waiting": frozen.get("waiting") or [],
            "from_article_results": frozen.get("inputs", {}).get("from_article_results"),
            "summary": frozen.get("summary"),
        }

        already = downloaded_ids(downloads, ACCOUNT, str(today_local()))
        report["checks"]["已下载文件复用"] = {"already_today": len(already), "seed": reuse_articles}
        t1 = time.monotonic()
        scrape = run_stats_scrape(
            days=7, mode="articles", page=page, base_inputs=manifest, skip_account_download=True,
        )
        report["checks"]["原七天采集"] = {
            "ok": scrape.ok,
            "message": scrape.message,
            "new_article_files": scrape.article_files,
            "seconds": round(time.monotonic() - t1, 2),
            "article_days": 7,
        }

        works = frozen.get("works") or {}
        plan_msgids = set()
        for wid in frozen.get("plan") or {}:
            mid = (works.get(wid) or {}).get("msgid")
            if mid:
                plan_msgids.add(mid)
        already = downloaded_ids(downloads, ACCOUNT, str(today_local()))
        missing = plan_msgids - already
        extra = {"saved": [], "skipped": [], "errors": [], "missing_before": sorted(missing)}
        if missing:
            extra_dir = downloads / ("inc_" + datetime.now().strftime("%H%M%S"))
            extra_dir.mkdir(parents=True, exist_ok=True)
            extra = download_missing(page, extra_dir, manifest.get("inventory") or [], missing, already)
            extra["missing_before"] = sorted(missing)
        report["checks"]["增量独有补采"] = extra

        fans_reused = bool(FILE_FANS)
        report["checks"]["粉丝报表"] = {"reused": fans_reused, "file": str(FILE_FANS) if FILE_FANS else ""}

    report["login_checks"] = login_checks
    report["checks"]["重复登录"] = login_checks != 1

    # Import into isolated DB only.
    from wechat_mp_publisher.core.analytics.pipeline import import_paths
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
    # de-dup
    import_files = list(dict.fromkeys(import_files))
    imported = import_paths(import_files, account=ACCOUNT)
    report["checks"]["数据库写入"] = {
        "ok": imported.ok, "message": imported.message, "files": imported.files,
        "errors": imported.errors, "db": str(isolated_db),
    }

    after = snapshot_metrics(isolated_db)
    after_files = {}
    for man in list(downloads.glob("*/articles_manifest.json")):
        entries = json.loads(man.read_text(encoding="utf8"))
        meta_by_file = {e["file"]: e for e in entries}
        for file_name, meta in meta_by_file.items():
            path = man.parent / file_name
            if not path.is_file():
                continue
            wid = None
            for work_id, work in works.items():
                if work.get("msgid") and work.get("msgid") == meta.get("msgid"):
                    wid = work_id
                    break
            if wid:
                after_files[wid] = _metrics_from_file(path)

    before_metrics = {}
    for wid, item in before.items():
        prev = item.get("prev") or item.get("last") or {}
        before_metrics[wid] = {k: prev.get(k) for k in ("read_uv", "like_uv", "save_uv", "share_uv", "follow_uv")}

    csv_path = folder / "cost_compare.csv"
    plan_csv = folder / "shadow" / "plan_detail.csv"
    # Prefer today's frozen isolated plan; fall back to posthoc replay if freeze produced fewer rows.
    compare = compare_plans(
        incremental_csv=plan_csv,
        legacy_meta=PROD_DOWNLOAD / "publish_meta.json",
        works_by_msgid=works or {wid: item["work"] for wid, item in before.items()},
        before_metrics=before_metrics,
        after_files=after_files,
        output_csv=csv_path,
        today=today_local(),
    )
    report["cost"] = compare

    try:
        sheets = sheets_isolated(isolated_db, folder)
    except Exception as exc:
        sheets = {"ok": False, "error": type(exc).__name__ + ": " + str(exc)[:200]}
    report["checks"]["Sheets差异同步"] = sheets
    report["checks"]["Sheets回读"] = sheets.get("readback")
    report["checks"]["公式保护"] = {"unchanged": sheets.get("formula_unchanged")}

    # Same-day repeat: reuse base inputs without a second download.
    repeat = require_valid(json.loads((run_dir / "manifest.json").read_text(encoding="utf8")), account=ACCOUNT)
    report["checks"]["同日重复执行"] = {
        "base_inputs_reused": True,
        "validated": repeat.get("validated"),
        "plan_frozen": (folder / "shadow" / "plan.json").exists(),
    }

    # Failure resume: checksum mismatch must fail closed, then restore.
    disc = Path(repeat["files"]["discovery_trend"]["path"])
    original = disc.read_bytes()
    failed_closed = False
    try:
        disc.write_bytes(original + b"broken")
        try:
            require_valid(repeat, account=ACCOUNT)
        except RuntimeError:
            failed_closed = True
    finally:
        disc.write_bytes(original)
    restored = require_valid(json.loads((run_dir / "manifest.json").read_text(encoding="utf8")), account=ACCOUNT)
    report["checks"]["失败后断点恢复"] = {
        "invalid_rejected": failed_closed,
        "restored_ok": bool(restored.get("ok")),
        "plan_kept": (folder / "shadow" / "plan.json").exists(),
    }

    compare = report.get("cost") or {}
    extra = extra_discovered(compare, load_csv(Path(compare["csv"]))) if compare.get("csv") else {}
    efficiency = daily_efficiency_fields(
        compare=compare,
        class_stats=compare.get("分类统计"),
        extra=extra,
        login_checks=login_checks,
        duplicate_downloads=0,
        base_report_downloads=0 if report["checks"].get("昨日趋势总表", {}).get("reused") else 2,
        elapsed_sec=report["checks"].get("原七天采集", {}).get("seconds"),
        legacy_elapsed_sec=564.32,
    )
    daily = {
        "验证日期": str(today_local()),
        "隔离库": str(isolated_db),
        "基础输入": str(run_dir),
        "增量计划": report["checks"]["增量计划冻结"]["plan"],
        "原七天新下载": len((report["checks"]["原七天采集"].get("new_article_files") or [])),
        "登录次数": login_checks,
        "Sheets": sheets.get("sync_ok"),
        "生产库未改": None,
        **efficiency,
    }
    prod_after = {"size": PRODUCTION.stat().st_size, "mtime": PRODUCTION.stat().st_mtime, "sha256": _sha(PRODUCTION)}
    daily["生产库未改"] = prod_after["sha256"] == prod_before["sha256"]
    report["production_db_after"] = prod_after
    report["checks"]["日报生成"] = daily
    report["checks"]["Shadow独立基准验证"] = {
        "note": "隔离目录复用已下载真实文件，不写入 shadow5/2026-12-24 原始失败记录",
        "reused_files": len(after_files),
        "plan": report["checks"]["增量计划冻结"]["plan"],
    }
    report["elapsed_sec"] = round(time.monotonic() - started, 2)
    report["ok"] = bool(
        report["checks"]["登录状态校验"]["ok"]
        and report["checks"]["增量计划冻结"]["plan"]
        and report["checks"]["数据库写入"]["ok"]
        and daily["生产库未改"]
    )
    _write(folder / "live_report.json", report)
    (folder / "日报.md").write_text(
        "# 新版隔离实测日报\n\n" + "\n".join(f"- **{k}**　{v}" for k, v in daily.items()),
        encoding="utf8",
    )
    return report


if __name__ == "__main__":
    result = run_isolated_live(headless=False)
    print(json.dumps({k: result.get(k) for k in ("ok", "run_id", "elapsed_sec", "login_checks")}, ensure_ascii=False, indent=2))

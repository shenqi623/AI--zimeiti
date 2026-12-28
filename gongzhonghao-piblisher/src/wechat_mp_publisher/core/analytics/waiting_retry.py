"""Retry only works that were waiting for data. Does not rebuild the morning freeze."""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from wechat_mp_publisher.core.paths import default_data_dir, downloads_dir, waiting_home
from wechat_mp_publisher.core.storage import ACCOUNT, PRODUCTION, db_path, exclusive

TZ = ZoneInfo("Asia/Shanghai")
WAITING = "等待出数"
SUCCESS = {"已下载", "今日已下载，未重复采集", "复用已核验文件"}


def ledger_path(day: str | None = None) -> Path:
    stamp = day or datetime.now(TZ).date().isoformat()
    folder = waiting_home() / stamp
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "ledger.json"


def latest_morning_meta(day: str | None = None) -> Path | None:
    stamp = (day or datetime.now(TZ).date().isoformat()).replace("-", "")
    root = default_data_dir() / "downloads"
    found = sorted(root.glob(f"{stamp}_*/publish_meta.json"))
    return found[0] if found else None


def load_meta(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf8"))


def waiting_queue(meta: list[dict]) -> list[dict]:
    rows = []
    for row in meta:
        if row.get("collection_status") == WAITING and row.get("msgid"):
            rows.append({
                "msgid": row.get("msgid"),
                "title": row.get("title"),
                "publish_date": row.get("publish_date"),
                "publish_time": row.get("publish_time"),
                "morning_status": WAITING,
            })
    return rows


def ensure_ledger(meta_path: Path, day: str | None = None) -> dict:
    path = ledger_path(day)
    if path.exists():
        return json.loads(path.read_text(encoding="utf8"))
    meta = load_meta(meta_path)
    payload = {
        "day": day or datetime.now(TZ).date().isoformat(),
        "morning_meta": str(meta_path),
        "morning_observed_at": datetime.fromtimestamp(meta_path.stat().st_mtime, TZ).isoformat(timespec="seconds"),
        "morning_waiting": waiting_queue(meta),
        "retries": [],
        "success_at": {},
        "note": "上午等待状态单独保留。下午出数时间只记录补采当时的真实结果，不倒推上午已经可采。",
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    return payload


def save_ledger(ledger: dict, day: str | None = None) -> Path:
    path = ledger_path(day or ledger.get("day"))
    path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf8")
    return path


def classify_retry(queue: list[dict], results: list[dict], *, final: bool) -> dict:
    by_id = {row.get("msgid"): row for row in results}
    success, still, missing = [], [], []
    for item in queue:
        row = by_id.get(item["msgid"]) or {}
        status = row.get("collection_status") or ""
        if status in SUCCESS:
            success.append(item["msgid"])
        elif status == WAITING or "第二日" in str(row.get("data_tip") or ""):
            still.append(item["msgid"])
        else:
            missing.append({"msgid": item["msgid"], "status": status or "未出现在本轮结果"})
    return {
        "成功补采": success,
        "暂时等待": [] if final else still,
        "最终漏采": still + [x["msgid"] for x in missing] if final else [x["msgid"] for x in missing],
        "未成功明细": missing,
    }


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect_reuse(reuse_dir: Path, queue: list[dict]) -> dict:
    from .parsers import parse_article_detail_xls

    reuse_dir = Path(reuse_dir)
    manifest_path = reuse_dir / "articles_manifest.json"
    if not manifest_path.is_file():
        return {"ok": False, "reason": "复用目录缺少 articles_manifest.json", "files": []}
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))
    by_id = {row.get("msgid"): row for row in manifest}
    wanted = {row["msgid"]: row for row in queue}
    files = []
    ok = True
    for msgid, item in wanted.items():
        entry = by_id.get(msgid)
        if not entry:
            ok = False
            files.append({"msgid": msgid, "ok": False, "reason": "复用目录没有该作品"})
            continue
        path = reuse_dir / entry["file"]
        if not path.is_file():
            ok = False
            files.append({"msgid": msgid, "ok": False, "reason": "复用文件不存在"})
            continue
        parsed = parse_article_detail_xls(path)
        days = sorted({c["stat_date"] for c in parsed.channels})
        title_ok = parsed.title == item.get("title") == entry.get("title")
        date_ok = entry.get("publish_date") == item.get("publish_date")
        stat_ok = bool(days) and days[-1] >= str(item.get("publish_date") or "")
        row_ok = title_ok and date_ok and stat_ok and entry.get("account") in (None, ACCOUNT)
        ok = ok and row_ok
        files.append({
            "ok": row_ok,
            "msgid": msgid,
            "title": parsed.title,
            "publish_date": entry.get("publish_date"),
            "download_day": entry.get("day"),
            "stat_end": days[-1] if days else None,
            "overview_read_uv": parsed.overview.get("read_uv"),
            "sha256": _sha(path),
            "file": str(path),
            "title_ok": title_ok,
            "publish_date_ok": date_ok,
            "stat_ok": stat_ok,
        })
    return {"ok": ok, "dir": str(reuse_dir), "files": files}


def _snapshot_rows(db_file: Path, work_ids: list[str]) -> dict:
    db = sqlite3.connect(Path(db_file).as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    out = {}
    try:
        for wid in work_ids:
            work = db.execute(
                "SELECT work_id, title, publish_date, msgid FROM mp_works WHERE account=? AND work_id=?",
                (ACCOUNT, wid),
            ).fetchone()
            snaps = [dict(r) for r in db.execute(
                "SELECT stat_date, window, read_uv, like_uv, share_uv, follow_uv, captured_at FROM mp_snapshots WHERE account=? AND work_id=? ORDER BY stat_date",
                (ACCOUNT, wid),
            )]
            channels = db.execute(
                "SELECT COUNT(*) FROM mp_daily_channels WHERE account=? AND work_id=?",
                (ACCOUNT, wid),
            ).fetchone()[0]
            out[wid] = {
                "work": dict(work) if work else None,
                "snapshots": snaps,
                "channel_rows": channels,
            }
    finally:
        db.close()
    return out


def plan_reuse(reuse_dir: Path | None = None, *, meta_path: Path | None = None) -> dict:
    """Verify reusable files and simulate the production write on an isolated copy."""
    from .isolated_live import copy_production_db
    from .pipeline import import_paths
    from .prod_fingerprint import fingerprint, wechat_unchanged

    path = meta_path or latest_morning_meta()
    if path is None:
        return {"ok": False, "reason": "没有找到上午发表采集记录"}
    ledger = ensure_ledger(path)
    queue = ledger.get("morning_waiting") or []
    source = Path(reuse_dir) if reuse_dir else (
        default_data_dir() / "phase6c" / "downloads" / "20261224_123016"
    )
    inspected = inspect_reuse(source, queue)
    before_fp = fingerprint(PRODUCTION)
    work_ids = []
    db = sqlite3.connect(PRODUCTION.as_uri() + "?mode=ro", uri=True)
    try:
        for item in queue:
            row = db.execute(
                "SELECT work_id FROM mp_works WHERE account=? AND msgid=?",
                (ACCOUNT, item["msgid"]),
            ).fetchone()
            work_ids.append(row[0] if row else "")
    finally:
        db.close()
    isolated = default_data_dir() / "phase7_deploy" / "reuse_isolated" / "publisher.db"
    copy_production_db(isolated)
    staging = default_data_dir() / "phase7_deploy" / "reuse_isolated" / "files"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)
    copied = []
    for item in inspected.get("files") or []:
        if not item.get("ok"):
            continue
        src = Path(item["file"])
        dest = staging / src.name
        shutil.copy2(src, dest)
        copied.append(dest)
    shutil.copy2(source / "articles_manifest.json", staging / "articles_manifest.json")
    import os
    previous = os.environ.get("PUBLISHER_DB")
    os.environ["PUBLISHER_DB"] = str(isolated)
    try:
        imported = import_paths(copied, account=ACCOUNT, collection={"mode": "waiting-reuse", "articles": []})
        imported_again = import_paths(copied, account=ACCOUNT, collection={"mode": "waiting-reuse-repeat", "articles": []})
    finally:
        if previous is None:
            os.environ.pop("PUBLISHER_DB", None)
        else:
            os.environ["PUBLISHER_DB"] = previous
    after_fp = fingerprint(PRODUCTION)
    before_rows = _snapshot_rows(PRODUCTION, [wid for wid in work_ids if wid])
    after_rows = _snapshot_rows(isolated, [wid for wid in work_ids if wid])
    diffs = []
    for wid in work_ids:
        if not wid:
            continue
        diffs.append({
            "work_id": wid,
            "production_before": before_rows.get(wid),
            "isolated_after": after_rows.get(wid),
            "would_insert_snapshot": not (before_rows.get(wid) or {}).get("snapshots")
            and bool((after_rows.get(wid) or {}).get("snapshots")),
        })
    report = {
        "ok": bool(inspected.get("ok") and imported.ok and imported_again.ok and wechat_unchanged(before_fp, after_fp)),
        "dry_run": True,
        "production_written": False,
        "morning_meta": str(path),
        "morning_waiting": queue,
        "reuse": inspected,
        "import": {"ok": imported.ok, "message": imported.message, "errors": imported.errors},
        "repeat_import": {"ok": imported_again.ok, "message": imported_again.message, "errors": imported_again.errors},
        "production_unchanged": wechat_unchanged(before_fp, after_fp),
        "diffs": diffs,
        "isolated_db": str(isolated),
        "note": "上午等待记录和原始 Shadow 失败记录保持原样。下午补采不得倒填为上午已采集。",
    }
    out = default_data_dir() / "phase7_deploy" / "four_backfill_plan.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf8")
    report["plan"] = str(out)
    return report


def _hold_lock():
    waited = 0
    while True:
        try:
            cm = exclusive("wechat-release")
            cm.__enter__()
            return cm, waited
        except RuntimeError:
            if waited >= 1800:
                raise
            time.sleep(15)
            waited += 15


def _already_success(ledger: dict) -> set[str]:
    done = set(ledger.get("success_at") or {})
    for retry in ledger.get("retries") or []:
        if retry.get("ok"):
            done.update(retry.get("成功补采") or [])
    return done


def today_files(msgids: set[str], day: str | None = None) -> list[str]:
    stamp = day or datetime.now(TZ).date().isoformat()
    found = []
    seen = set()
    for manifest in downloads_dir().glob("*/articles_manifest.json"):
        try:
            entries = json.loads(manifest.read_text(encoding="utf8"))
        except (OSError, ValueError):
            continue
        for row in entries:
            msgid = row.get("msgid")
            if msgid not in msgids or row.get("day") != stamp or msgid in seen:
                continue
            path = manifest.parent / str(row.get("file") or "")
            if path.is_file():
                found.append(str(path))
                seen.add(msgid)
    return found


def _copy_reuse(reuse_dir: Path, queue: list[dict], dest: Path) -> list[dict]:
    inspected = inspect_reuse(reuse_dir, queue)
    if not inspected.get("ok"):
        raise RuntimeError("复用文件未通过身份或统计日期核验")
    dest.mkdir(parents=True, exist_ok=True)
    results = []
    manifest = []
    source_manifest = json.loads((Path(reuse_dir) / "articles_manifest.json").read_text(encoding="utf8"))
    by_id = {row["msgid"]: row for row in source_manifest}
    for item in queue:
        entry = dict(by_id[item["msgid"]])
        src = Path(reuse_dir) / entry["file"]
        shutil.copy2(src, dest / src.name)
        entry["file"] = src.name
        manifest.append(entry)
        results.append({
            "msgid": item["msgid"],
            "title": item.get("title"),
            "collection_status": "复用已核验文件",
            "file": str(dest / src.name),
        })
    (dest / "articles_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")
    return results


def run_retry(
    meta_path: Path | None = None,
    *,
    final: bool = False,
    headless: bool = False,
    reuse_dir: Path | None = None,
    sync: bool = True,
    account: str = ACCOUNT,
) -> dict:
    """Download or reuse only the morning waiting queue. Does not rewrite the freeze plan."""
    from wechat_mp_publisher.core.analytics.phase6_schema import is_production, production_write_allowed
    from wechat_mp_publisher.core.analytics.pipeline import import_paths, sync_sheets
    from wechat_mp_publisher.core.mp_stats_scrape import run_stats_scrape

    path = meta_path or latest_morning_meta()
    if path is None:
        return {"ok": False, "reason": "没有找到上午发表采集记录"}
    current_db = db_path()
    if is_production(current_db) and not production_write_allowed():
        return {"ok": False, "reason": "等待出数 Apply 默认禁止写入生产库"}
    ledger = ensure_ledger(path)
    queue = ledger.get("morning_waiting") or []
    done = _already_success(ledger)
    pending = [row for row in queue if row["msgid"] not in done]
    if not queue:
        return {"ok": True, "message": "没有等待出数作品", "downloaded": []}
    lock, waited = _hold_lock()
    try:
        files: list[str] = []
        results: list[dict] = []
        skipped = []
        if not pending:
            skipped = [row["msgid"] for row in queue]
            classified = {
                "成功补采": skipped,
                "暂时等待": [],
                "最终漏采": [],
                "未成功明细": [],
            }
            retry = {
                "at": datetime.now(TZ).isoformat(timespec="seconds"),
                "final": final,
                "ok": True,
                "message": "已成功作品自动跳过，未重复下载",
                "article_files": [],
                "skipped": skipped,
                "lock_wait_sec": waited,
                **classified,
            }
            ledger.setdefault("retries", []).append(retry)
            save_ledger(ledger)
            return {"ok": True, "retry": retry, "ledger": str(ledger_path()), "imported": False, "synced": False}

        if reuse_dir:
            dest = downloads_dir() / datetime.now(TZ).strftime("%Y%m%d_%H%M%S")
            results = _copy_reuse(Path(reuse_dir), pending, dest)
            files = [row["file"] for row in results]
            scrape_ok = True
            message = "复用已核验文件，未重新下载"
        else:
            result = run_stats_scrape(
                days=7,
                mode="articles",
                headless=headless,
                only_msgids={row["msgid"] for row in pending},
                skip_account_download=True,
            )
            results = (result.assessment or {}).get("articles") or []
            files = list(result.article_files or [])
            if not files:
                files = today_files({row["msgid"] for row in pending})
            scrape_ok = result.ok
            message = result.message
            dest = Path(files[0]).parent if files else None
            if dest and (dest / "articles_manifest.json").exists():
                pass

        classified = classify_retry(pending, results, final=final)
        now = datetime.now(TZ).isoformat(timespec="seconds")
        imported = None
        if files:
            imported = import_paths(files, account=account, collection={"articles": results, "mode": "waiting-retry"})
        if imported and imported.ok:
            for msgid in classified["成功补采"]:
                ledger.setdefault("success_at", {}).setdefault(msgid, now)
        synced = None
        if sync and imported and imported.ok:
            from wechat_mp_publisher.core.config import load_dotenv_files
            load_dotenv_files()
            synced = sync_sheets(account=account)
        retry = {
            "at": now,
            "final": final,
            "ok": bool(scrape_ok and (not classified["成功补采"] or (imported is not None and imported.ok))),
            "message": message,
            "article_files": files,
            "lock_wait_sec": waited,
            "import": None if imported is None else {"ok": imported.ok, "message": imported.message, "errors": imported.errors},
            "sync": None if synced is None else {"ok": synced.ok, "message": synced.message},
            **classified,
        }
        if synced is not None and not synced.ok:
            retry["ok"] = False
        ledger.setdefault("retries", []).append(retry)
        save_ledger(ledger)
        return {
            "ok": retry["ok"],
            "retry": retry,
            "ledger": str(ledger_path()),
            "morning_meta_unchanged": str(path),
        }
    finally:
        lock.__exit__(None, None, None)


def check_only(meta_path: Path | None = None) -> dict:
    path = meta_path or latest_morning_meta()
    if path is None:
        return {"ok": False, "reason": "没有找到上午发表采集记录"}
    ledger = ensure_ledger(path)
    return {
        "ok": True,
        "check_only": True,
        "morning_meta": str(path),
        "morning_waiting": ledger["morning_waiting"],
        "count": len(ledger["morning_waiting"]),
        "ledger": str(ledger_path()),
        "registered_tasks": False,
    }

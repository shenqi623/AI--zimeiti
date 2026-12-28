"""Unified daily base inputs: one inventory, dated trend files, checksums.

Invalid inputs fail closed. Older folders are never used as a silent fallback.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from wechat_mp_publisher.core.paths import default_data_dir

from .trend_inspect import inspect_tendency, validate_range

TZ = ZoneInfo("Asia/Shanghai")
ACCOUNT_ENV = "WECHAT_BASE_INPUTS"


def today_local(now: datetime | None = None) -> date:
    return (now or datetime.now(TZ)).date()


def date_windows(*, today: date | None = None, article_days: int = 7,
                 discovery_days: int = 1, account_daily_days: int = 30,
                 fans_days: int = 7) -> dict:
    today = today or today_local()
    yesterday = today - timedelta(days=1)

    def window(days: int) -> dict:
        start = yesterday - timedelta(days=max(1, days) - 1)
        return {"days": days, "start": str(start), "end": str(yesterday)}

    return {
        "today": str(today),
        "yesterday": str(yesterday),
        "article_publish": {
            "days": article_days,
            "since": str(today - timedelta(days=max(1, article_days))),
            "purpose": "单篇作品发布日期筛选范围",
        },
        "discovery_trend": {**window(discovery_days), "purpose": "增量发现趋势报表统计范围"},
        "account_daily_backfill": {**window(account_daily_days), "purpose": "账号日报及渠道历史回填"},
        "recovery_trend": {
            "purpose": "异常断档恢复范围",
            "note": "按 last_successful_trend_end 到昨日的缺失日期单独计算，不与单篇天数或发现天数混用",
        },
        "fans": {**window(fans_days), "purpose": "原生产粉丝报表范围，保持与现网 --days 一致"},
    }


def runs_root() -> Path:
    from wechat_mp_publisher.core.paths import runtime_dir

    path = runtime_dir() / "runs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write(path: Path, value) -> None:
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def _read(path: Path):
    return json.loads(Path(path).read_text(encoding="utf8"))


def file_record(path: Path, *, role: str, purpose: str, extra: dict | None = None) -> dict:
    path = Path(path)
    rec = {
        "role": role,
        "purpose": purpose,
        "path": str(path),
        "name": path.name,
        "size": path.stat().st_size,
        "sha256": sha256_file(path),
        "mtime": datetime.fromtimestamp(path.stat().st_mtime, TZ).isoformat(timespec="seconds"),
    }
    if extra:
        rec.update(extra)
    return rec


def copy_into(src: Path, dest_dir: Path, name: str | None = None) -> Path:
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / (name or Path(src).name)
    if Path(src).resolve() != target.resolve():
        shutil.copy2(src, target)
    return target


def load_manifest(run_dir: Path) -> dict | None:
    path = Path(run_dir) / "manifest.json"
    if not path.is_file():
        return None
    return _read(path)


def load_base_inputs(folder: Path | None = None) -> dict | None:
    candidates = []
    env = os.getenv(ACCOUNT_ENV, "").strip()
    if env:
        candidates.append(Path(env))
    if folder:
        folder = Path(folder)
        candidates.extend([folder, folder / "base_inputs", folder / "preflight"])
    seen = set()
    for item in candidates:
        key = str(item.resolve()) if item.exists() else str(item)
        if key in seen:
            continue
        seen.add(key)
        manifest = load_manifest(item) if item.is_dir() else None
        if manifest:
            return manifest
        preflight = item / "preflight.json" if item.is_dir() else item
        if preflight.is_file() and preflight.name == "preflight.json":
            data = _read(preflight)
            data.setdefault("ok", False)
            data["legacy_preflight"] = True
            return data
    return None


def require_valid(manifest: dict, *, account: str, today: date | None = None) -> dict:
    today = today or today_local()
    if not manifest or not manifest.get("ok"):
        raise RuntimeError("基础输入无效，禁止静默使用旧文件")
    if manifest.get("account") and manifest.get("account") != account:
        raise RuntimeError("基础输入账户不符，禁止复用")
    if str(manifest.get("day") or "") != str(today):
        raise RuntimeError(f"基础输入日期不符，请求 {today}，文件 {manifest.get('day')}，禁止复用旧文件")
    files = manifest.get("files") or {}
    for role in ("inventory", "discovery_trend", "account_daily_trend"):
        rec = files.get(role) or {}
        path = Path(rec.get("path") or "")
        if not path.is_file():
            raise RuntimeError(f"基础输入缺少 {role}，禁止静默使用旧文件")
        if rec.get("sha256") and sha256_file(path) != rec["sha256"]:
            raise RuntimeError(f"基础输入校验失败 {role}，禁止复用")
    windows = date_windows(today=today)
    discovery = inspect_tendency(Path(files["discovery_trend"]["path"]))
    validate_range(
        Path(files["discovery_trend"]["path"]),
        windows["discovery_trend"]["start"],
        windows["discovery_trend"]["end"],
    )
    account_info = inspect_tendency(Path(files["account_daily_trend"]["path"]))
    validate_range(
        Path(files["account_daily_trend"]["path"]),
        windows["account_daily_backfill"]["start"],
        windows["account_daily_backfill"]["end"],
    )
    inventory = _read(Path(files["inventory"]["path"]))
    if not isinstance(inventory, list) or not inventory:
        raise RuntimeError("发表清单为空或损坏，禁止复用")
    manifest["validated"] = {
        "discovery": {"start": discovery.get("start"), "end": discovery.get("end"), "day_count": discovery.get("day_count")},
        "account_daily": {"start": account_info.get("start"), "end": account_info.get("end"), "day_count": account_info.get("day_count")},
        "inventory_rows": len(inventory),
    }
    return manifest


def reuse_if_valid(run_dir: Path, *, account: str, today: date | None = None) -> dict | None:
    manifest = load_manifest(run_dir)
    if not manifest:
        return None
    checked = require_valid(manifest, account=account, today=today)
    checked["reused"] = True
    checked["login_checks"] = int(checked.get("login_checks") or 0)
    checked["downloads"] = {k: {**(v or {}), "reused": True} for k, v in (checked.get("downloads") or {}).items()}
    return checked


def seed_reuse(run_dir: Path, *, account: str, inventory: list, discovery: Path, account_daily: Path,
               today: date | None = None, source_note: str = "") -> dict:
    """Copy identity-checked files into a run directory. Does not accept stale dates."""
    today = today or today_local()
    windows = date_windows(today=today)
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    inv_path = run_dir / "inventory.json"
    _write(inv_path, inventory)
    disc = copy_into(discovery, run_dir, "trend_discovery_1d_tendency.xls")
    acct = copy_into(account_daily, run_dir, "account_traffic_30d_tendency.xls")
    validate_range(disc, windows["discovery_trend"]["start"], windows["discovery_trend"]["end"])
    validate_range(acct, windows["account_daily_backfill"]["start"], windows["account_daily_backfill"]["end"])
    payload = _manifest(
        run_dir, account=account, today=today, inventory=inventory,
        discovery=disc, account_daily=acct, login_checks=0, reused=True,
        source_note=source_note or "显式复用已核验文件",
    )
    return require_valid(payload, account=account, today=today)


def _manifest(run_dir: Path, *, account: str, today: date, inventory: list, discovery: Path,
              account_daily: Path, login_checks: int, reused: bool, source_note: str = "",
              extra: dict | None = None) -> dict:
    windows = date_windows(today=today)
    files = {
        "inventory": file_record(run_dir / "inventory.json", role="inventory", purpose="当日发表清单"),
        "discovery_trend": file_record(
            discovery, role="discovery_trend", purpose=windows["discovery_trend"]["purpose"],
            extra=inspect_tendency(discovery),
        ),
        "account_daily_trend": file_record(
            account_daily, role="account_daily_trend", purpose=windows["account_daily_backfill"]["purpose"],
            extra=inspect_tendency(account_daily),
        ),
    }
    payload = {
        "ok": True,
        "run_id": Path(run_dir).name,
        "run_dir": str(run_dir),
        "account": account,
        "day": str(today),
        "at": datetime.now(TZ).isoformat(timespec="seconds"),
        "windows": windows,
        "inventory": inventory,
        "inventory_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "trend_file": str(discovery),
        "account_daily_file": str(account_daily),
        "files": files,
        "login_checks": login_checks,
        "reused": reused,
        "source_note": source_note,
        "downloads": {
            "inventory": {"count": 1, "reused": reused},
            "discovery_trend": {"count": 1, "reused": reused, "range": windows["discovery_trend"]},
            "account_daily_trend": {"count": 1, "reused": reused, "range": windows["account_daily_backfill"]},
        },
    }
    if extra:
        payload.update(extra)
    _write(run_dir / "inventory.json", inventory)
    _write(run_dir / "manifest.json", payload)
    _write(run_dir / "preflight.json", {
        "at": payload["at"],
        "ok": True,
        "inventory": inventory,
        "inventory_at": payload["inventory_at"],
        "trend_file": str(discovery),
        "trend": inspect_tendency(discovery),
        "account_daily_file": str(account_daily),
        "requested_start": windows["discovery_trend"]["start"],
        "requested_end": windows["discovery_trend"]["end"],
    })
    return payload


def collect_base_inputs(
    run_dir: Path,
    *,
    account: str,
    headless: bool = False,
    reuse: bool = True,
    page=None,
    session_login_checked: bool = False,
    reuse_inventory: list | None = None,
    reuse_discovery: Path | None = None,
    reuse_account_daily: Path | None = None,
) -> dict:
    """Collect or reuse today's inventory, yesterday trend, and 30-day account daily trend."""
    from wechat_mp_publisher.core.mp_browser import MpBrowserSession
    from wechat_mp_publisher.core.mp_session import check_login
    from wechat_mp_publisher.core import mp_stats_scrape as web
    from .daily import Browser
    from .incremental import Settings

    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    today = today_local()
    windows = date_windows(today=today)
    if reuse:
        existing = load_manifest(run_dir)
        if existing:
            return reuse_if_valid(run_dir, account=account, today=today)

    login_checks = 0
    own_session = page is None
    session_cm = None
    try:
        if own_session:
            session_cm = MpBrowserSession(account_alias="default", headless=headless)
            session = session_cm.__enter__()
            page = session.page
        if not session_login_checked:
            status = check_login(page)
            login_checks += 1
            if not status.logged_in:
                payload = {"ok": False, "error": status.message, "day": str(today), "account": account, "run_dir": str(run_dir)}
                _write(run_dir / "manifest.json", payload)
                raise RuntimeError(status.message)

        if reuse_inventory is not None and reuse_discovery and reuse_account_daily:
            return seed_reuse(
                run_dir, account=account, inventory=reuse_inventory,
                discovery=Path(reuse_discovery), account_daily=Path(reuse_account_daily),
                today=today, source_note="显式复用已核验真实文件",
            )

        source = Browser(page, run_dir, Settings())
        inventory = reuse_inventory if reuse_inventory is not None else source.inventory()
        _write(run_dir / "inventory.json", inventory)

        if reuse_discovery:
            discovery = copy_into(reuse_discovery, run_dir, "trend_discovery_1d_tendency.xls")
            validate_range(discovery, windows["discovery_trend"]["start"], windows["discovery_trend"]["end"])
        else:
            raw = web.scrape_account_traffic(page, dest=run_dir, days=1, select_range=True)
            discovery = copy_into(raw, run_dir, "trend_discovery_1d_tendency.xls")
            validate_range(discovery, windows["discovery_trend"]["start"], windows["discovery_trend"]["end"])

        if reuse_account_daily:
            account_daily = copy_into(reuse_account_daily, run_dir, "account_traffic_30d_tendency.xls")
            validate_range(
                account_daily,
                windows["account_daily_backfill"]["start"],
                windows["account_daily_backfill"]["end"],
            )
        else:
            raw = web.scrape_account_traffic(page, dest=run_dir, days=30, select_range=True)
            account_daily = copy_into(raw, run_dir, "account_traffic_30d_tendency.xls")
            validate_range(
                account_daily,
                windows["account_daily_backfill"]["start"],
                windows["account_daily_backfill"]["end"],
            )

        payload = _manifest(
            run_dir, account=account, today=today, inventory=inventory,
            discovery=discovery, account_daily=account_daily,
            login_checks=login_checks, reused=False,
            extra={"windows": windows},
        )
        return require_valid(payload, account=account, today=today)
    finally:
        if session_cm is not None:
            session_cm.__exit__(None, None, None)


def materialize_for_scrape(manifest: dict, dest: Path) -> list[str]:
    """Copy verified account-daily trend into the scrape folder for import."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    src = Path(manifest["files"]["account_daily_trend"]["path"])
    target = copy_into(src, dest, src.name if src.name.endswith(".xls") else "account_daily_trend.xls")
    inventory_src = Path(manifest["files"]["inventory"]["path"])
    copy_into(inventory_src, dest, "inventory.json")
    sidecar = {
        "base_inputs": manifest.get("run_dir"),
        "account_daily_purpose": "账号日报及渠道历史回填",
        "discovery_trend": manifest["files"]["discovery_trend"]["path"],
        "imported_account_file": str(target),
        "imported_range": manifest.get("validated", {}).get("account_daily"),
    }
    _write(dest / "base_inputs_used.json", sidecar)
    return [str(target)]

"""Download publish inventory and yesterday trend before freezing the incremental plan.

Does not download article details and does not write the production database.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from wechat_mp_publisher.core.mp_browser import MpBrowserSession
from wechat_mp_publisher.core.mp_session import check_login
from wechat_mp_publisher.core import mp_stats_scrape as web

from .daily import Browser
from .incremental import Settings
from .trend_inspect import inspect_tendency, validate_range

TZ = ZoneInfo("Asia/Shanghai")


def run_preflight(dest: Path, *, headless: bool = False, days: int = 1) -> dict:
    """Compatibility wrapper. New daily flow uses collect_base_inputs()."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    if days == 1:
        from wechat_mp_publisher.core.storage import ACCOUNT
        from .base_inputs import collect_base_inputs
        manifest = collect_base_inputs(dest, account=ACCOUNT, headless=headless, reuse=True)
        return {
            "at": manifest.get("at"),
            "ok": manifest.get("ok"),
            "inventory": manifest.get("inventory") or [],
            "inventory_at": manifest.get("inventory_at"),
            "trend_file": manifest.get("trend_file"),
            "trend": (manifest.get("files") or {}).get("discovery_trend") or {},
            "account_daily_file": manifest.get("account_daily_file"),
            "run_id": manifest.get("run_id"),
            "windows": manifest.get("windows"),
            "requested_start": (manifest.get("windows") or {}).get("discovery_trend", {}).get("start"),
            "requested_end": (manifest.get("windows") or {}).get("discovery_trend", {}).get("end"),
        }
    now = datetime.now(TZ)
    yesterday = now.date() - timedelta(days=1)
    start = yesterday - timedelta(days=max(1, days) - 1)
    payload = {
        "at": now.isoformat(timespec="seconds"),
        "requested_start": str(start),
        "requested_end": str(yesterday),
        "inventory": [],
        "trend_file": "",
        "trend": {},
        "ok": False,
    }
    with MpBrowserSession(account_alias="default", headless=headless) as session:
        page = session.page
        status = check_login(page)
        if not status.logged_in:
            payload["error"] = status.message
            _write(dest / "preflight.json", payload)
            raise RuntimeError(status.message)
        source = Browser(page, dest, Settings())
        inventory = source.inventory()
        payload["inventory"] = inventory
        payload["inventory_at"] = datetime.now(TZ).isoformat(timespec="seconds")
        path = web.scrape_account_traffic(page, dest=dest, days=days, select_range=True)
        info = validate_range(path, str(start), str(yesterday))
        payload["trend_file"] = str(path)
        payload["trend"] = inspect_tendency(path)
        payload["trend_validated"] = {
            "start": info.get("start"),
            "end": info.get("end"),
            "day_count": info.get("day_count"),
            "covers_requested": info.get("covers_requested"),
        }
        payload["ok"] = True
    _write(dest / "preflight.json", payload)
    _write(dest / "inventory.json", inventory)
    return payload


def _write(path: Path, value) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(path)


def load_preflight(folder: Path) -> dict | None:
    for candidate in (Path(folder) / "preflight.json", Path(folder) / "preflight" / "preflight.json"):
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf8"))
    return None

"""Same-day repeat of isolated 7-day scrape. Must reuse files and skip downloads."""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from wechat_mp_publisher.core.paths import default_data_dir
from wechat_mp_publisher.core.storage import ACCOUNT, PRODUCTION

from .base_inputs import require_valid, today_local
from .isolated_live import _sha, prepare_env

TZ = ZoneInfo("Asia/Shanghai")
ROOT = default_data_dir() / "phase6c"


def run_repeat(*, headless: bool = False) -> dict:
    from wechat_mp_publisher.core.mp_browser import MpBrowserSession
    from wechat_mp_publisher.core.mp_session import check_login
    from wechat_mp_publisher.core.mp_stats_scrape import downloaded_ids, run_stats_scrape

    folder = ROOT / today_local().isoformat()
    isolated_db = ROOT / "isolated" / "publisher.db"
    downloads = ROOT / "downloads"
    prepare_env(isolated_db, downloads)
    run_dir = next((ROOT / "runs").glob("isolated_*"))
    manifest = require_valid(json.loads((run_dir / "manifest.json").read_text(encoding="utf8")), account=ACCOUNT)
    before_files = {str(p) for p in downloads.rglob("*.xls")}
    already = downloaded_ids(downloads, ACCOUNT, str(today_local()))
    prod_before = _sha(PRODUCTION)
    started = time.monotonic()
    login_checks = 0
    with MpBrowserSession(account_alias="default", headless=headless) as session:
        status = check_login(session.page)
        login_checks += 1
        if not status.logged_in:
            return {"ok": False, "login": status.message}
        scrape = run_stats_scrape(
            days=7, mode="articles", page=session.page, base_inputs=manifest, skip_account_download=True,
        )
    after_files = {str(p) for p in downloads.rglob("*.xls")}
    new_files = sorted(after_files - before_files)
    report = {
        "ok": scrape.ok and not new_files,
        "login_checks": login_checks,
        "already_today_before": len(already),
        "scrape_ok": scrape.ok,
        "message": scrape.message,
        "new_article_files": scrape.article_files,
        "unexpected_new_xls": new_files,
        "seconds": round(time.monotonic() - started, 2),
        "base_inputs_reused": True,
        "production_db_unchanged": _sha(PRODUCTION) == prod_before,
        "at": datetime.now(TZ).isoformat(timespec="seconds"),
    }
    (folder / "same_day_repeat.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    return report


if __name__ == "__main__":
    print(json.dumps(run_repeat(headless=False), ensure_ascii=False, indent=2))

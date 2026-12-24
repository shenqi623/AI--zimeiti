"""Retry only works that were waiting for data. Does not rebuild the morning freeze."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from wechat_mp_publisher.core.paths import default_data_dir, downloads_dir

TZ = ZoneInfo("Asia/Shanghai")
WAITING = "等待出数"


def ledger_path(day: str | None = None) -> Path:
    stamp = day or datetime.now(TZ).date().isoformat()
    folder = default_data_dir() / "waiting" / stamp
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "ledger.json"


def latest_morning_meta(day: str | None = None) -> Path | None:
    stamp = (day or datetime.now(TZ).date().isoformat()).replace("-", "")
    root = downloads_dir()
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
        "note": "上午等待状态单独保留。下午出数时间只记录补采当时的真实结果，不倒推上午已经可采。",
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    return payload


def classify_retry(queue: list[dict], results: list[dict], *, final: bool) -> dict:
    by_id = {row.get("msgid"): row for row in results}
    success, still, missing = [], [], []
    for item in queue:
        row = by_id.get(item["msgid"]) or {}
        status = row.get("collection_status") or ""
        if status in {"已下载", "今日已下载，未重复采集"}:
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


def run_retry(meta_path: Path | None = None, *, final: bool = False, headless: bool = False) -> dict:
    """Download only the morning waiting queue. Caller must authorize any production write."""
    from wechat_mp_publisher.core.mp_stats_scrape import run_stats_scrape

    path = meta_path or latest_morning_meta()
    if path is None:
        return {"ok": False, "reason": "没有找到上午发表采集记录"}
    ledger = ensure_ledger(path)
    queue = ledger.get("morning_waiting") or []
    ids = {row["msgid"] for row in queue}
    if not ids:
        return {"ok": True, "message": "没有等待出数作品", "downloaded": []}
    result = run_stats_scrape(
        days=7,
        mode="articles",
        headless=headless,
        only_msgids=ids,
        skip_account_download=True,
    )
    classified = classify_retry(queue, (result.assessment or {}).get("articles") or [], final=final)
    retry = {
        "at": datetime.now(TZ).isoformat(timespec="seconds"),
        "final": final,
        "ok": result.ok,
        "message": result.message,
        "article_files": result.article_files,
        **classified,
    }
    ledger.setdefault("retries", []).append(retry)
    ledger_path().write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf8")
    return {"ok": result.ok, "retry": retry, "ledger": str(ledger_path()), "account_files": result.account_files, "fans_files": result.fans_files}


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

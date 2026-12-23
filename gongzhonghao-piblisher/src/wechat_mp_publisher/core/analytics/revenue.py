"""流量主收入采集。官方接口优先；不改广告/财务配置，不把未出数写成零。"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ..client import WeChatAPIError, WeChatClient
from ..config import load_credentials, load_dotenv_files
from .phase6_schema import migrate
from .revenue_metrics import (
    STATUS_DENIED,
    STATUS_ESTIMATED,
    STATUS_FAILED,
    STATUS_PENDING,
    STATUS_UNSUPPORTED,
    STATUS_ZERO,
    ecpm_fen,
    ratio,
)

TZ = ZoneInfo("Asia/Shanghai")
SLOT_NAMES = {
    "SLOT_ID_BIZ_BOTTOM": "公众号底部广告",
    "SLOT_ID_BIZ_MID_CONTEXT": "公众号文中广告",
    "SLOT_ID_BIZ_VIDEO_END": "公众号视频后贴",
    "SLOT_ID_BIZ_SPONSOR": "公众号互选广告",
    "SLOT_ID_BIZ_CPS": "公众号返佣商品",
}
OBSERVED_SLOT_NAMES = {
    "5156210557287366": "留言区广告",
    "6133035694593306": "贴图底部推荐流广告",
    "72058780271891663": "文章底部广告",
}
ACCOUNT_SLOT = "ALL"
ROOT = Path(__file__).resolve().parents[4] / ".wechat-mp-data" / "phase6"


def now_str() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def redact(text: str) -> str:
    import re
    value = str(text or "")
    value = re.sub(r"token=[^&\s]+", "token=*", value)
    value = re.sub(r"access_token=[^&\s]+", "access_token=*", value)
    return value


def yesterday() -> date:
    return datetime.now(TZ).date() - timedelta(days=1)


def slot_name(ad_slot, slot_id) -> str:
    key = str(slot_id or "")
    if key in OBSERVED_SLOT_NAMES:
        return OBSERVED_SLOT_NAMES[key]
    if ad_slot:
        return SLOT_NAMES.get(ad_slot, ad_slot)
    return key


def client() -> WeChatClient:
    load_dotenv_files()
    return WeChatClient(load_credentials())


def _safe_error(exc) -> dict:
    if isinstance(exc, WeChatAPIError):
        status = STATUS_DENIED if exc.errcode in (48001, 2009, 61007) else (
            STATUS_UNSUPPORTED if exc.errcode == 45010 else STATUS_FAILED
        )
        if exc.errcode == 45009:
            status = STATUS_FAILED
        return {"ok": False, "errcode": exc.errcode, "errmsg": str(exc.errmsg)[:120], "status": status}
    return {"ok": False, "errcode": None, "errmsg": type(exc).__name__, "status": STATUS_FAILED}


def fetch_pages(api: WeChatClient, action: str, start: str, end: str, extra: dict | None = None) -> dict:
    rows = []
    page = 1
    summary = None
    total = 0
    last = {}
    while True:
        params = {"page": page, "page_size": 20, "start_date": start, "end_date": end}
        if extra:
            params.update(extra)
        last = api._get("/publisher/stat", action=action, **params)
        ret = last.get("ret", last.get("errcode", 0))
        if ret not in (0, None, "0"):
            raise WeChatAPIError(int(ret), str(last.get("err_msg") or last.get("errmsg") or "接口返回失败"), last)
        chunk = last.get("list") or last.get("settlement_list") or []
        rows.extend(chunk)
        total = int(last.get("total_num") or 0)
        summary = last.get("summary")
        if not chunk or len(rows) >= total or page >= 30:
            break
        page += 1
        time.sleep(0.4)
    return {"rows": rows, "summary": summary, "total_num": total, "raw_keys": sorted(last.keys())}


def probe_api() -> dict:
    load_dotenv_files()
    end = yesterday()
    start = end - timedelta(days=20)
    result = {"source": "official_api", "captured_at": now_str(), "actions": {}}
    try:
        api = client()
    except Exception as exc:
        result["actions"]["credentials"] = _safe_error(exc)
        return result
    with api:
        try:
            api.get_access_token()
            result["token"] = "ok"
        except Exception as exc:
            result["actions"]["token"] = _safe_error(exc)
            return result
        for action in ("publisher_adpos_general", "publisher_adunit_general",
                       "publisher_cps_general", "publisher_settlement",
                       "publisher_article_general"):
            try:
                data = fetch_pages(api, action, str(start), str(end))
                fields = sorted({k for row in data["rows"] if isinstance(row, dict) for k in row})
                result["actions"][action] = {
                    "ok": True,
                    "total_num": data["total_num"],
                    "fields": fields,
                    "summary_keys": sorted((data["summary"] or {}).keys()),
                    "raw_keys": data["raw_keys"],
                }
            except Exception as exc:
                result["actions"][action] = _safe_error(exc)
    return result


def discover_browser(*, headless: bool = True) -> dict:
    from ..mp_browser import MpBrowserSession
    from ..mp_session import _looks_logged_in, _on_login_page

    report = {
        "source": "browser_readonly",
        "captured_at": now_str(),
        "logged_in": False,
        "pages": [],
        "menus": [],
        "blocked": "",
    }
    forbidden = ("开启", "关闭", "开通", "保存", "提交", "提现", "绑定", "修改结算", "广告预览")
    targets = ("流量主", "广告管理", "数据统计", "财务管理", "收入变现", "结算")
    with MpBrowserSession(account_alias="default", headless=headless) as session:
        page = session.page
        page.goto("https://mp.weixin.qq.com/", wait_until="domcontentloaded")
        time.sleep(2)
        if _on_login_page(page) or not _looks_logged_in(page):
            report["blocked"] = "后台未登录"
            return report
        report["logged_in"] = True
        body = page.inner_text("body")
        report["menus"] = [name for name in targets if name in body]
        token = ""
        if "token=" in (page.url or ""):
            token = page.url.split("token=")[1].split("&")[0]
        candidates = []
        if token:
            candidates = [
                f"https://mp.weixin.qq.com/cgi-bin/frame?t=ad_system/common_frame&t1=publisher/publisher_report&token={token}&lang=zh_CN",
                f"https://mp.weixin.qq.com/cgi-bin/frame?t=ad_system/common_frame&t1=publisher/publisher_income&token={token}&lang=zh_CN",
                f"https://mp.weixin.qq.com/misc/publisher?action=publisher_home&token={token}&lang=zh_CN",
            ]
        for name in targets:
            loc = page.get_by_text(name, exact=True)
            if loc.count():
                candidates.append(("menu", name))
        seen = set()
        for item in candidates:
            try:
                if isinstance(item, tuple):
                    page.get_by_text(item[1], exact=True).first.click(timeout=4000)
                    time.sleep(2.5)
                    url = redact(page.url)
                    texts = [page.inner_text("body")]
                    for frame in page.frames:
                        try:
                            texts.append(frame.inner_text("body"))
                        except Exception:
                            continue
                    text = "\n".join(texts)[:6000]
                    title = item[1]
                else:
                    page.goto(item, wait_until="domcontentloaded")
                    time.sleep(2.5)
                    url = redact(page.url)
                    texts = [page.inner_text("body")]
                    for frame in page.frames:
                        try:
                            texts.append(frame.inner_text("body"))
                        except Exception:
                            continue
                    text = "\n".join(texts)[:6000]
                    title = redact(item.split("t1=")[-1][:80] if "t1=" in item else item[:80])
                key = (title, url)
                if key in seen:
                    continue
                seen.add(key)
                buttons = []
                for word in ("导出", "下载", "查询", "按日"):
                    if word in text:
                        buttons.append(word)
                report["pages"].append({
                    "title": redact(title),
                    "url": redact(url),
                    "has_export": "导出" in text or "下载表格" in text,
                    "buttons": buttons,
                    "mentions": [w for w in ("广告位", "单篇", "结算", "曝光", "收入", "一图一句", "图片消息",
                                              "底部广告", "文中广告", "流量主", "财务管理", "数据统计") if w in text],
                    "avoided_actions": [w for w in forbidden if w in text],
                    "login_wall": _on_login_page(page),
                    "frame_count": len(page.frames),
                    "text_excerpt": redact(text[:800]),
                })
            except Exception as exc:
                report["pages"].append({"title": str(item)[:80], "error": type(exc).__name__})
            time.sleep(1.2)
    return report


def capability_matrix(api_probe: dict, browser: dict | None = None) -> dict:
    adpos = (api_probe.get("actions") or {}).get("publisher_adpos_general") or {}
    settle = (api_probe.get("actions") or {}).get("publisher_settlement") or {}
    article = (api_probe.get("actions") or {}).get("publisher_article_general") or {}
    pages = (browser or {}).get("pages") or []
    logged = bool((browser or {}).get("logged_in"))
    return {
        "后台是否支持": True if logged or adpos.get("ok") else None,
        "当前账户是否有权限": bool(adpos.get("ok")),
        "是否存在官方接口": True,
        "是否支持文件导出": any(p.get("has_export") for p in pages) if pages else None,
        "是否支持按日查询": bool(adpos.get("ok")),
        "是否支持广告位维度": bool(adpos.get("ok")),
        "是否支持单篇维度": False if (not article.get("ok") or article.get("errcode") == 45010) else bool(article.get("fields")),
        "是否支持历史数据": bool(adpos.get("ok")),
        "数据更新时间": "官方接口按自然日返回；当日与次日未出数时 total_num=0",
        "实际可获取字段": adpos.get("fields") or [],
        "历史最早可查询日期": None,
        "单篇接口状态": article,
        "结算接口状态": settle,
        "浏览器探测": {
            "logged_in": logged,
            "blocked": (browser or {}).get("blocked"),
            "pages": pages,
        },
        "说明": [
            "官方接口收入单位为分。",
            "单篇收入接口无效时不得按阅读比例分摊。",
            "查询窗口 total_num=0 且指标全 0 视为尚未出数，不是真实零值。",
        ],
    }


def income_status(row: dict, *, pending_day: bool) -> str:
    if pending_day:
        return STATUS_PENDING
    income = row.get("income")
    if income is None:
        return STATUS_PENDING
    if int(income) == 0:
        return STATUS_ZERO
    return STATUS_ESTIMATED


def normalize_adpos(row: dict, account: str, captured_at: str, *, pending_day: bool = False) -> dict:
    status = income_status(row, pending_day=pending_day)
    requests = row.get("req_succ_count")
    impressions = row.get("exposure_count")
    clicks = row.get("click_count")
    income = None if pending_day else row.get("income")
    ecpm, reason = ecpm_fen(income, impressions)
    note = reason
    if pending_day:
        note = "尚未出数，保留空值"
        requests = impressions = clicks = None
    return {
        "stat_date": row.get("date"),
        "account_id": account,
        "ad_slot_id": str(row.get("slot_id") or row.get("ad_slot") or ""),
        "ad_slot_name": slot_name(row.get("ad_slot"), row.get("slot_id")),
        "ad_requests": None if requests is None else int(requests),
        "ad_impressions": None if impressions is None else int(impressions),
        "ad_clicks": None if clicks is None else int(clicks),
        "ad_ctr": None if pending_day else row.get("click_rate"),
        "ad_fill_rate": None if pending_day else row.get("exposure_rate"),
        "ecpm_fen": None if pending_day else (int(round(row["ecpm"])) if row.get("ecpm") is not None else ecpm),
        "estimated_income_fen": None if income is None else int(income),
        "income_status": status,
        "captured_at": captured_at,
        "source": "publisher_adpos_general",
        "note": note,
    }


def upsert_daily(db, row: dict) -> str:
    migrate(db)
    old = db.execute(
        "SELECT * FROM mp_revenue_daily WHERE account=? AND stat_date=? AND ad_slot_id=?",
        (row["account_id"], row["stat_date"], row["ad_slot_id"]),
    ).fetchone()
    if old and old["income_status"] in (STATUS_ESTIMATED, STATUS_ZERO) and row["income_status"] == STATUS_PENDING:
        return "kept"
    if old and row["estimated_income_fen"] is None and old["estimated_income_fen"] is not None:
        return "kept"
    db.execute(
        """INSERT INTO mp_revenue_daily(
            account, stat_date, ad_slot_id, ad_slot_name, ad_requests, ad_impressions, ad_clicks,
            ad_ctr, ad_fill_rate, ecpm_fen, estimated_income_fen, income_status, captured_at, source, note)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(account, stat_date, ad_slot_id) DO UPDATE SET
            ad_slot_name=excluded.ad_slot_name, ad_requests=excluded.ad_requests,
            ad_impressions=excluded.ad_impressions, ad_clicks=excluded.ad_clicks,
            ad_ctr=excluded.ad_ctr, ad_fill_rate=excluded.ad_fill_rate, ecpm_fen=excluded.ecpm_fen,
            estimated_income_fen=excluded.estimated_income_fen, income_status=excluded.income_status,
            captured_at=excluded.captured_at, source=excluded.source, note=excluded.note""",
        (row["account_id"], row["stat_date"], row["ad_slot_id"], row["ad_slot_name"],
         row["ad_requests"], row["ad_impressions"], row["ad_clicks"], row["ad_ctr"],
         row["ad_fill_rate"], row["ecpm_fen"], row["estimated_income_fen"], row["income_status"],
         row["captured_at"], row["source"], row["note"]),
    )
    db.execute(
        "INSERT OR REPLACE INTO mp_revenue_revisions(account, kind, record_key, captured_at, source, payload) VALUES(?,?,?,?,?,?)",
        (row["account_id"], "daily", f"{row['stat_date']}|{row['ad_slot_id']}", row["captured_at"],
         row["source"], json.dumps(row, ensure_ascii=False)),
    )
    if old and old["estimated_income_fen"] != row["estimated_income_fen"]:
        return "revised"
    return "written"


def collect_range(account: str, start: date, end: date, *, dry_run: bool = False) -> dict:
    captured = now_str()
    api = client()
    pending_days = []
    rows = []
    with api:
        data = fetch_pages(api, "publisher_adpos_general", str(start), str(end))
        day = start
        present = {r.get("date") for r in data["rows"]}
        while day <= end:
            if str(day) not in present:
                pending_days.append(str(day))
                rows.append(normalize_adpos({"date": str(day), "slot_id": ACCOUNT_SLOT}, account, captured, pending_day=True))
            day += timedelta(days=1)
        for raw in data["rows"]:
            rows.append(normalize_adpos(raw, account, captured))
        settle = fetch_pages(api, "publisher_settlement", str(start), str(end))
    result = {
        "start": str(start),
        "end": str(end),
        "captured_at": captured,
        "rows": rows,
        "pending_days": pending_days,
        "summary": data["summary"],
        "settlement": {
            "total_num": settle["total_num"],
            "revenue_all": None,
            "settled_revenue_all": None,
            "penalty_all": None,
            "list_count": len(settle["rows"]),
        },
        "dry_run": dry_run,
        "work_income": {
            "available": False,
            "reason": "官方接口未提供单篇广告收入，禁止按阅读比例分摊账号收入",
        },
    }
    try:
        with client() as api2:
            raw = api2._get("/publisher/stat", action="publisher_settlement", page=1, page_size=10,
                            start_date=str(start), end_date=str(end))
            result["settlement"].update({
                "revenue_all": raw.get("revenue_all"),
                "settled_revenue_all": raw.get("settled_revenue_all"),
                "penalty_all": raw.get("penalty_all"),
            })
    except Exception as exc:
        result["settlement"]["error"] = _safe_error(exc)
    return result


def persist_collected(db, account: str, collected: dict) -> dict:
    migrate(db)
    stats = {"written": 0, "revised": 0, "kept": 0}
    first_date = None
    for row in collected["rows"]:
        action = upsert_daily(db, row)
        stats[action] = stats.get(action, 0) + 1
        if row["income_status"] != STATUS_PENDING and row.get("stat_date"):
            first_date = row["stat_date"] if first_date is None else min(first_date, row["stat_date"])
    meta = db.execute("SELECT * FROM mp_revenue_meta WHERE account=?", (account,)).fetchone()
    opened = meta["opened_at"] if meta else None
    db.execute(
        """INSERT INTO mp_revenue_meta(account, opened_at, opened_source, capability_json, captured_at, note)
           VALUES(?,?,?,?,?,?)
           ON CONFLICT(account) DO UPDATE SET
            opened_at=COALESCE(mp_revenue_meta.opened_at, excluded.opened_at),
            opened_source=COALESCE(mp_revenue_meta.opened_source, excluded.opened_source),
            captured_at=excluded.captured_at, note=excluded.note""",
        (account, opened, "manual" if opened else None, None, collected["captured_at"],
         "首次出现广告数据的日期不是开通确认时间，开通时间待后台核验"),
    )
    for item in collected.get("settlement_rows") or []:
        db.execute(
            """INSERT INTO mp_settlements(
                account, settlement_id, period_start, period_end, estimated_income_fen,
                confirmed_income_fen, deduction_fen, actual_received_fen, settlement_status,
                payment_date, captured_at, note)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(account, settlement_id) DO UPDATE SET
                confirmed_income_fen=excluded.confirmed_income_fen,
                actual_received_fen=excluded.actual_received_fen,
                settlement_status=excluded.settlement_status,
                captured_at=excluded.captured_at, note=excluded.note""",
            (account, item["settlement_id"], item.get("period_start"), item.get("period_end"),
             item.get("estimated_income_fen"), item.get("confirmed_income_fen"),
             item.get("deduction_fen"), item.get("actual_received_fen"),
             item.get("settlement_status"), item.get("payment_date"),
             collected["captured_at"], item.get("note")),
        )
    settle = collected.get("settlement") or {}
    if settle and not (collected.get("settlement_rows") or []):
        db.execute(
            """INSERT INTO mp_settlements(
                account, settlement_id, period_start, period_end, estimated_income_fen,
                confirmed_income_fen, deduction_fen, actual_received_fen, settlement_status,
                payment_date, captured_at, note)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(account, settlement_id) DO UPDATE SET
                estimated_income_fen=excluded.estimated_income_fen,
                confirmed_income_fen=excluded.confirmed_income_fen,
                deduction_fen=excluded.deduction_fen,
                actual_received_fen=excluded.actual_received_fen,
                settlement_status=excluded.settlement_status,
                captured_at=excluded.captured_at, note=excluded.note""",
            (account, "NONE", collected.get("start"), collected.get("end"),
             settle.get("revenue_all"), settle.get("settled_revenue_all"), settle.get("penalty_all"),
             None,
             "尚无结算单" if not settle.get("total_num") else "已返回结算摘要",
             None, collected["captured_at"],
             "预估收入不等于实际到账；后台未提供到账金额，保持空"),
        )
    return stats


def analysis(db, account: str, as_of: str) -> dict:
    migrate(db)
    rows = [dict(r) for r in db.execute(
        "SELECT * FROM mp_revenue_daily WHERE account=? AND ad_slot_id<>? AND income_status<>?",
        (account, ACCOUNT_SLOT, STATUS_PENDING),
    )]
    yesterday_rows = [r for r in rows if r["stat_date"] == as_of]
    def window(days):
        start = str(date.fromisoformat(as_of) - timedelta(days=days - 1))
        chosen = [r for r in rows if start <= r["stat_date"] <= as_of]
        income = sum(r["estimated_income_fen"] or 0 for r in chosen)
        impressions = sum(r["ad_impressions"] or 0 for r in chosen)
        return {"income_fen": income, "impressions": impressions, "ecpm_fen": ecpm_fen(income, impressions)[0]}
    day = window(1)
    week = window(7)
    month = window(30)
    total_income = sum(r["estimated_income_fen"] or 0 for r in rows)
    total_imp = sum(r["ad_impressions"] or 0 for r in rows)
    settled = db.execute(
        "SELECT SUM(actual_received_fen) FROM mp_settlements WHERE account=?", (account,)
    ).fetchone()[0]
    return {
        "as_of": as_of,
        "yesterday_income_fen": sum(r["estimated_income_fen"] or 0 for r in yesterday_rows) if yesterday_rows else None,
        "income_7d_fen": week["income_fen"],
        "income_30d_fen": month["income_fen"],
        "income_all_fen": total_income,
        "settled_income_fen": settled,
        "ecpm_fen": ecpm_fen(total_income, total_imp)[0],
        "note": "eCPM 按总收入÷总曝光×1000，不平均每日 eCPM。已结算与预估分列。",
        "slots": {},
    }


def save_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

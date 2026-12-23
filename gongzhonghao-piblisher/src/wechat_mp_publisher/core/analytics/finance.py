"""Read-only settlement and withdrawal probe. Never withdraw, settle or edit payout info."""
from __future__ import annotations

import json
import re
import time
from datetime import timedelta
from pathlib import Path

from .revenue import ROOT, client, fetch_pages, now_str, redact, yesterday

PHASE7 = Path(__file__).resolve().parents[4] / ".wechat-mp-data" / "phase7"
PHASE8 = Path(__file__).resolve().parents[4] / ".wechat-mp-data" / "phase8"
SENSITIVE = re.compile(r"\d{12,19}")
FORBIDDEN_CLICKS = ("提现", "立即完善", "保存", "提交", "启用", "关闭", "修改", "绑定", "确认提现")


def mask(text: str) -> str:
    value = redact(text or "")
    value = SENSITIVE.sub(lambda m: m.group(0)[:4] + "****" + m.group(0)[-2:], value)
    value = re.sub(r"身份证[号：: ]*\S+", "身份证号:*", value)
    return value


def probe_settlement_api() -> dict:
    end = yesterday()
    start = end - timedelta(days=40)
    result = {"source": "publisher_settlement", "captured_at": now_str(), "ok": False}
    try:
        api = client()
    except Exception as exc:
        result["error"] = type(exc).__name__
        return result
    with api:
        try:
            data = fetch_pages(api, "publisher_settlement", str(start), str(end))
            raw = api._get("/publisher/stat", action="publisher_settlement", page=1, page_size=10,
                           start_date=str(start), end_date=str(end))
            result.update({
                "ok": True,
                "total_num": data["total_num"],
                "list_count": len(data["rows"]),
                "fields": sorted({k for row in data["rows"] if isinstance(row, dict) for k in row}),
                "summary_keys": sorted((data["summary"] or {}).keys()),
                "revenue_all": raw.get("revenue_all"),
                "settled_revenue_all": raw.get("settled_revenue_all"),
                "penalty_all": raw.get("penalty_all"),
                "raw_keys": sorted(raw.keys()),
            })
        except Exception as exc:
            result["error"] = type(exc).__name__
            result["detail"] = str(exc)[:160]
    return result


def probe_browser(*, headless: bool = False) -> dict:
    from ..mp_browser import MpBrowserSession
    from ..mp_session import _looks_logged_in, _on_login_page

    report = {
        "source": "browser_readonly",
        "captured_at": now_str(),
        "logged_in": False,
        "pages": [],
        "blocked": "",
        "forbidden_actions_seen": [],
        "clicked": [],
    }
    targets = ("财务管理", "收入变现", "广告收入", "概览")
    with MpBrowserSession(account_alias="default", headless=headless) as session:
        page = session.page
        page.goto("https://mp.weixin.qq.com/", wait_until="domcontentloaded")
        time.sleep(2)
        if _on_login_page(page) or not _looks_logged_in(page):
            report["blocked"] = "后台未登录"
            return report
        report["logged_in"] = True
        token = page.url.split("token=")[1].split("&")[0] if "token=" in (page.url or "") else ""
        report["token_present"] = bool(token)
        try:
            report["account_hint"] = mask(page.locator("body").inner_text()[:200])
        except Exception:
            report["account_hint"] = ""
        urls = []
        if token:
            urls = [
                ("概览", f"https://mp.weixin.qq.com/cgi-bin/frame?t=ad_system/common_frame&t1=publisher/publisher_overview&token={token}&lang=zh_CN"),
                ("财务管理", f"https://mp.weixin.qq.com/cgi-bin/frame?t=ad_system/common_frame&t1=publisher/publisher_pay&token={token}&lang=zh_CN"),
                ("收入结算", f"https://mp.weixin.qq.com/cgi-bin/frame?t=ad_system/common_frame&t1=publisher/publisher_pay&token={token}&lang=zh_CN"),
                ("收入数据", f"https://mp.weixin.qq.com/cgi-bin/frame?t=ad_system/common_frame&t1=publisher/publisher_income&token={token}&lang=zh_CN"),
                ("账户设置", f"https://mp.weixin.qq.com/cgi-bin/frame?t=ad_system/common_frame&t1=publisher/publisher_manage&token={token}&lang=zh_CN"),
            ]
        for name in targets:
            loc = page.get_by_text(name, exact=True)
            if loc.count():
                try:
                    loc.first.click(timeout=4000)
                    time.sleep(2)
                except Exception:
                    pass
        for title, url in urls:
            try:
                page.goto(url, wait_until="domcontentloaded")
                time.sleep(5)
                visible = page.evaluate("""() => {
                    const nodes = Array.from(document.querySelectorAll('body *'));
                    const shown = [];
                    const hidden = [];
                    for (const el of nodes) {
                        const text = (el.innerText || '').trim();
                        if (!text || text.length > 80) continue;
                        const style = window.getComputedStyle(el);
                        const rect = el.getBoundingClientRect();
                        const vis = style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
                        if (vis) shown.push(text);
                        else hidden.push(text);
                    }
                    return {shown: shown.slice(0, 80), hidden: hidden.slice(0, 40)};
                }""")
                texts = [page.inner_text("body")]
                frames = []
                for frame in page.frames:
                    try:
                        frames.append({"url": mask(frame.url), "text": frame.inner_text("body")[:800]})
                        texts.append(frame.inner_text("body"))
                    except Exception:
                        continue
                text = mask("\n".join(texts))
                visible_text = mask("\n".join((visible or {}).get("shown") or []))
                hidden_text = mask("\n".join((visible or {}).get("hidden") or []))
                report["pages"].append({
                    "title": title,
                    "url": mask(page.url),
                    "queried_at": now_str(),
                    "mentions": [w for w in (
                        "可提现", "提现", "结算", "到账", "收入", "余额", "已结算",
                        "预估", "财务", "收款", "银行卡", "完善", "无需提现",
                    ) if w in text],
                    "visible_mentions": [w for w in (
                        "账户信息未完善", "立即完善", "无需提现", "可提现", "结算", "已完善",
                    ) if w in visible_text or w in text],
                    "hidden_mentions": [w for w in ("账户信息未完善", "立即完善", "无需提现") if w in hidden_text],
                    "has_withdraw_entry": "提现" in text,
                    "incomplete_finance": "账户信息未完善" in text or "立即完善" in text,
                    "monthly_settle_no_withdraw": "无需提现" in text,
                    "visible_excerpt": visible_text[:800],
                    "text_excerpt": text[:1200],
                    "frames": [{"url": f["url"], "excerpt": mask(f["text"])[:400]} for f in frames[:4]],
                })
                report["forbidden_actions_seen"].extend([w for w in FORBIDDEN_CLICKS if w in text])
            except Exception as exc:
                report["pages"].append({"title": title, "error": type(exc).__name__})
    report["forbidden_actions_seen"] = sorted(set(report["forbidden_actions_seen"]))
    return report


def capability_matrix(api: dict, browser: dict | None = None) -> dict:
    pages = (browser or {}).get("pages") or []
    text = "\n".join(p.get("text_excerpt") or "" for p in pages)
    mentions = {w for p in pages for w in (p.get("mentions") or [])}
    return {
        "收入概况": "可读取" if "收入" in mentions or api.get("revenue_all") is not None else "未确认",
        "财务管理": "页面可见" if any(p.get("title") == "财务管理" and not p.get("error") for p in pages) else "未打开或未渲染",
        "结算记录": "有列表" if api.get("list_count") else "当前无结算单列表",
        "可提现余额": "后台写明无需提现操作，未展示可提现余额" if "无需提现" in text else (
            "页面出现可提现" if "可提现" in text or "余额" in mentions else "后台未提供或未渲染"
        ),
        "提现记录": "后台写明流量主无需提现操作" if "无需提现" in text else (
            "页面出现提现" if "提现" in mentions else "未看到提现记录"
        ),
        "到账记录": "结算流程含已付款/收入到账，当前无到账单据" if "到账" in mentions or "已付款" in text else "未看到到账记录",
        "收入调整记录": "有扣除字段" if api.get("penalty_all") is not None else "未提供",
        "预估收入分": api.get("revenue_all"),
        "已结算收入分": api.get("settled_revenue_all"),
        "扣除分": api.get("penalty_all"),
        "可提现余额分": None,
        "已提现金额分": None,
        "实际到账金额分": None,
        "说明": [
            "余额是时点数据，禁止按日累加。",
            "不得根据预估收入推算提现金额。",
            "后台没有提供的字段保持空。",
            "程序只读，资金操作由用户本人完成。",
            "不保存完整银行卡号或身份证号。",
        ],
        "自动提现": "禁止",
        "自动结算": "禁止",
    }


def save_probe(payload: dict) -> Path:
    PHASE8.mkdir(parents=True, exist_ok=True)
    path = PHASE8 / "finance-probe.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8")
    return path

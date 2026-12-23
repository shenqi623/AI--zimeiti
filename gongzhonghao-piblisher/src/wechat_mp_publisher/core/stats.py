"""已发表作品目录同步 + 每日图文详细数据拉取。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Optional

from .storage import database
from publisher_store import (
    list_wechat_publish_dates,
    upsert_wechat_biz_summary,
    upsert_wechat_daily_stats,
    upsert_wechat_detail_snapshot,
    upsert_wechat_published,
)

from wechat_mp_publisher.core.client import WeChatAPIError, WeChatClient

STATS_DATA_START = date(2025, 11, 1)


def resolve_stat_date(value: Optional[str] = None) -> str:
    """默认昨天；支持 yesterday / YYYY-MM-DD。"""
    raw = (value or "yesterday").strip().lower()
    if raw in {"yesterday", "y", "t-1"}:
        d = date.today() - timedelta(days=1)
    else:
        d = date.fromisoformat(raw)
    if d >= date.today():
        raise ValueError("统计日最大为昨天（微信次日 8 点后才有完整数据）")
    if d < STATS_DATA_START:
        raise ValueError(f"新图文统计仅支持 {STATS_DATA_START.isoformat()} 及之后")
    return d.isoformat()


def _news_title_url(item: dict[str, Any]) -> tuple[str, str]:
    content = item.get("content") or {}
    news = content.get("news_item") or []
    if not news:
        return "", ""
    first = news[0] or {}
    return str(first.get("title") or ""), str(first.get("url") or "")


@dataclass
class PublishedListResult:
    ok: bool
    message: str
    total_count: int = 0
    items: list[dict[str, Any]] = field(default_factory=list)


def fetch_published_list(
    client: WeChatClient,
    *,
    limit: int = 20,
    with_content: bool = False,
) -> PublishedListResult:
    """分页拉取已发表列表（article_id；不含 msgid）。"""
    items: list[dict[str, Any]] = []
    offset = 0
    total = 0
    remaining = max(1, limit)
    try:
        while remaining > 0:
            batch = min(20, remaining)
            data = client.freepublish_batchget(
                offset=offset,
                count=batch,
                no_content=0 if with_content else 1,
            )
            total = int(data.get("total_count") or 0)
            chunk = list(data.get("item") or [])
            if not chunk:
                break
            for it in chunk:
                article_id = str(it.get("article_id") or "")
                title, url = _news_title_url(it) if with_content else ("", "")
                if with_content and not title:
                    # no_content=1 时无正文；列表仍返回 article_id
                    pass
                items.append(
                    {
                        "article_id": article_id,
                        "title": title,
                        "url": url,
                        "update_time": it.get("update_time"),
                    }
                )
            got = int(data.get("item_count") or len(chunk))
            offset += got
            remaining -= got
            if offset >= total or got == 0:
                break
    except WeChatAPIError as exc:
        hint = ""
        if exc.errcode == 48001:
            hint = "（需认证账号开通发布能力）"
        return PublishedListResult(False, f"{exc}{hint}", total_count=total, items=items)
    return PublishedListResult(
        True,
        f"已发表 {total} 条，本次返回 {len(items)} 条",
        total_count=total,
        items=items,
    )


@dataclass
class StatsPullResult:
    ok: bool
    message: str
    stat_date: str = ""
    biz_summary: Optional[dict[str, Any]] = None
    read_count: int = 0
    share_count: int = 0
    detail_articles: int = 0
    publish_dates_scanned: int = 0
    catalog_upserts: int = 0
    errors: list[str] = field(default_factory=list)


def _upsert_from_read_share(
    db,
    account: str,
    stat_date: str,
    read_list: list[dict[str, Any]],
    share_list: list[dict[str, Any]],
) -> tuple[int, int, int]:
    share_map = {
        str(it.get("msgid") or ""): it for it in share_list if it.get("msgid")
    }
    catalog = 0
    for it in read_list:
        msgid = str(it.get("msgid") or "")
        if not msgid:
            continue
        detail = it.get("detail") or {}
        sources = detail.get("read_user_source")
        read_user = detail.get("read_user")
        share_it = share_map.pop(msgid, None)
        share_user = None
        if share_it:
            share_user = (share_it.get("detail") or {}).get("share_user")
        upsert_wechat_daily_stats(
            db,
            account,
            msgid=msgid,
            stat_date=stat_date,
            read_user=read_user,
            share_user=share_user,
            sources=sources,
            raw={"read": it, "share": share_it},
        )
        upsert_wechat_published(db, account, msgid=msgid)
        catalog += 1
    # 仅有分享、无阅读变化的篇目
    for msgid, share_it in share_map.items():
        if not msgid:
            continue
        share_user = (share_it.get("detail") or {}).get("share_user")
        upsert_wechat_daily_stats(
            db,
            account,
            msgid=msgid,
            stat_date=stat_date,
            share_user=share_user,
            raw={"share": share_it},
        )
        upsert_wechat_published(db, account, msgid=msgid)
        catalog += 1
    return len(read_list), len(share_list), catalog


def _scan_detail_for_publish_dates(
    client: WeChatClient,
    db,
    account: str,
    *,
    stat_date: str,
    publish_dates: list[str],
) -> tuple[int, int, list[str]]:
    articles = 0
    catalog = 0
    errors: list[str] = []
    for pub in publish_dates:
        try:
            data = client.datacube_getarticletotaldetail(pub, pub)
        except WeChatAPIError as exc:
            errors.append(f"detail@{pub}: {exc}")
            # 未授权时继续扫只会重复失败
            if exc.errcode == 48001:
                break
            continue
        for it in data.get("list") or []:
            msgid = str(it.get("msgid") or "")
            if not msgid:
                continue
            title = str(it.get("title") or "")
            url = str(it.get("content_url") or "")
            publish_date = str(it.get("ref_date") or pub)
            upsert_wechat_published(
                db,
                account,
                msgid=msgid,
                title=title,
                url=url,
                publish_date=publish_date,
            )
            catalog += 1
            details = list(it.get("detail_list") or [])
            # 优先取统计日当天；否则取最新一天
            chosen = None
            for d in details:
                if str(d.get("stat_date") or "") == stat_date:
                    chosen = d
                    break
            if chosen is None and details:
                chosen = sorted(
                    details, key=lambda x: str(x.get("stat_date") or "")
                )[-1]
            if chosen is None:
                continue
            snap_date = str(chosen.get("stat_date") or stat_date)
            upsert_wechat_detail_snapshot(
                db, account, msgid=msgid, stat_date=snap_date, metrics=chosen
            )
            # 同步日表阅读/分享（累计口径，单独字段已在 metrics）
            upsert_wechat_daily_stats(
                db,
                account,
                msgid=msgid,
                stat_date=snap_date,
                read_user=chosen.get("read_user"),
                share_user=chosen.get("share_user"),
                sources=chosen.get("read_user_source"),
                raw={"detail": chosen},
            )
            articles += 1
    return articles, catalog, errors


def pull_daily_stats(
    client: WeChatClient,
    *,
    stat_date: Optional[str] = None,
    scan_days: int = 30,
) -> StatsPullResult:
    """
    拉取指定统计日（默认昨天）的账号汇总、按篇读/享、以及近 scan_days
    内各发表日的详细累计快照。
    """
    account = client.credentials.app_id
    day = resolve_stat_date(stat_date)
    errors: list[str] = []
    biz: Optional[dict[str, Any]] = None
    read_n = share_n = detail_n = catalog = scanned = 0

    # 确保 wechat_* 表已建
    with database(account):
        pass

    # 1) 账号汇总
    try:
        biz_data = client.datacube_getbizsummary(day, day)
        rows = list(biz_data.get("list") or [])
        if rows:
            biz = rows[0].get("detail") or rows[0]
            with database(account) as db:
                upsert_wechat_biz_summary(db, account, stat_date=day, metrics=biz)
        else:
            biz = {}
    except WeChatAPIError as exc:
        hint = "（需认证）" if exc.errcode == 48001 else ""
        errors.append(f"bizsummary: {exc}{hint}")
        return StatsPullResult(
            False,
            f"统计拉取失败: {exc}{hint}",
            stat_date=day,
            errors=errors,
        )

    # 2) 按篇读 / 享
    read_list: list[dict[str, Any]] = []
    share_list: list[dict[str, Any]] = []
    try:
        read_list = list(
            (client.datacube_getarticleread(day, day).get("list") or [])
        )
    except WeChatAPIError as exc:
        errors.append(f"articleread: {exc}")
    try:
        share_list = list(
            (client.datacube_getarticleshare(day, day).get("list") or [])
        )
    except WeChatAPIError as exc:
        errors.append(f"articleshare: {exc}")

    with database(account) as db:
        read_n, share_n, c1 = _upsert_from_read_share(
            db, account, day, read_list, share_list
        )
        catalog += c1

        # 3) 近 N 天发表日扫详细
        since = (
            date.fromisoformat(day) - timedelta(days=max(1, scan_days) - 1)
        ).isoformat()
        if date.fromisoformat(since) < STATS_DATA_START:
            since = STATS_DATA_START.isoformat()

        known = set(list_wechat_publish_dates(db, account, since_date=since))
        # 无目录时：按日历扫近 N 天发表日（兼容手发回填）
        if not known:
            start = date.fromisoformat(since)
            end = date.fromisoformat(day)
            cur = start
            while cur <= end:
                known.add(cur.isoformat())
                cur += timedelta(days=1)
        publish_dates = sorted(known)
        scanned = len(publish_dates)
        d_articles, c2, derr = _scan_detail_for_publish_dates(
            client, db, account, stat_date=day, publish_dates=publish_dates
        )
        detail_n = d_articles
        catalog += c2
        errors.extend(derr)

    ok = not any(e.startswith("bizsummary") for e in errors)
    if errors and ok:
        msg = f"统计日 {day} 部分成功；警告 {len(errors)} 条"
    elif ok:
        msg = (
            f"统计日 {day} 拉取完成：读 {read_n} 篇、享 {share_n} 篇、"
            f"详细快照 {detail_n}、扫描发表日 {scanned}"
        )
    else:
        msg = f"统计日 {day} 失败: " + "；".join(errors[:3])

    return StatsPullResult(
        ok=ok,
        message=msg,
        stat_date=day,
        biz_summary=biz,
        read_count=read_n,
        share_count=share_n,
        detail_articles=detail_n,
        publish_dates_scanned=scanned,
        catalog_upserts=catalog,
        errors=errors,
    )


def probe_stats_apis(client: WeChatClient) -> list[tuple[str, bool, str]]:
    """doctor 用：探测发布列表与统计权限。"""
    day = (date.today() - timedelta(days=1)).isoformat()
    if date.fromisoformat(day) < STATS_DATA_START:
        day = STATS_DATA_START.isoformat()
    out: list[tuple[str, bool, str]] = []
    try:
        data = client.freepublish_batchget(offset=0, count=1, no_content=1)
        out.append(
            (
                "freepublish/batchget",
                True,
                f"total_count={data.get('total_count', 0)}",
            )
        )
    except WeChatAPIError as exc:
        out.append(("freepublish/batchget", False, str(exc)))
    try:
        data = client.datacube_getbizsummary(day, day)
        n = len(data.get("list") or [])
        out.append(("datacube/getbizsummary", True, f"rows={n} date={day}"))
    except WeChatAPIError as exc:
        out.append(("datacube/getbizsummary", False, str(exc)))
    return out

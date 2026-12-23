"""Read-only daily creator snapshot. Only known endpoints contribute metrics."""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from douyin_publisher import selectors as sel
from douyin_publisher.schedule import TZ_SHANGHAI, now_shanghai
from douyin_publisher.stats_schema import (
    AccountBlock, CommentStat, PostStat, StatsSnapshot, stats_filename,
)

WORKS = "/janus/douyin/creator/pc/work_list"
HOME = "/aweme/janus/creator/data/overview/all"
USER = "/web/api/media/user/info"
COMMENTS = "/web/api/third_party/aweme/api/comment/read/aweme/v1/web/comment/list/select"


def number(value, cast=int):
    try:
        return cast(value)
    except (ValueError, TypeError, OverflowError):
        return None


def stamp(value):
    ts = number(value)
    if ts and ts > 10**12:
        ts //= 1000
    if ts and 10**9 < ts < 4102444800:
        return datetime.fromtimestamp(ts, TZ_SHANGHAI).isoformat()


def work(row):
    item_id = str(row.get("aweme_id") or row.get("item_id") or "")
    if not item_id.isdecimal() or item_id == "0":
        return None
    stats = row.get("statistics") or {}
    timer = row.get("timer") or {}
    scheduled = stamp(timer.get("public_time"))
    pending = row.get("status_value") == 140 or (scheduled and timer.get("status") == 0)
    published = not pending and row.get("status_value") == 102
    return PostStat(
        item_id=item_id, title=(row.get("item_title") or row.get("desc") or "").strip(),
        status="定时发布" if pending else "已发布" if published else "待核对",
        published_at=stamp(row.get("create_time")) if published else None,
        scheduled_at=scheduled,
        image_count=len(row.get("images") or row.get("image_infos") or []) or None,
        plays=number(stats.get("play_count")), likes=number(stats.get("digg_count")),
        saves=number(stats.get("collect_count")), shares=number(stats.get("share_count")),
        comments=number(stats.get("comment_count")),
    )


def overview(account, data):
    block = account.last_7d
    for name, key in dict(plays="play", profile_views="profile", likes="digg",
                          comments="comment", shares="share", new_fans="new_fans").items():
        metric = data.get(key) or {}
        dates = [r.get("date") for r in metric.get("option_list") or []]
        if len(dates) != 7 or not all(dates) or metric.get("status_code", 0):
            continue
        block.period_start, block.period_end = min(dates), max(dates)
        setattr(block, name, number(metric.get("current_count")))


async def navigate(page, url):
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)


async def wait_for(page, predicate, attempts=40):
    for _ in range(attempts):
        if predicate():
            return True
        await page.wait_for_timeout(250)
    return bool(predicate())


def list_exhausted(cap) -> bool:
    if cap.end:
        return True
    return cap.total is not None and len(cap.posts) >= cap.total


async def list_posts(page, cap):
    """翻页直到后台作品列表拉完，不按条数截断。"""
    await navigate(page, sel.MANAGE_URL)
    await wait_for(page, lambda: len(cap.posts) >= min(12, cap.total or 12) or list_exhausted(cap))
    # 仅防止页面异常时空转；正常结束条件是 has_more=false 或已达 platform total
    for _ in range(500):
        count = len(cap.posts)
        if list_exhausted(cap):
            break
        for attempt in range(4):
            await page.wait_for_timeout(700)
            boxes = await page.evaluate("""() => [...document.querySelectorAll('div,main,section,ul,html')]
                .filter(e=> e.clientHeight > 120 && e.scrollHeight > e.clientHeight &&
                   (/auto|scroll/.test(getComputedStyle(e).overflowY) || e===document.scrollingElement))
                .map(e=>{const r=e.getBoundingClientRect();e.scrollTop=e.scrollHeight;
                    return [r.x+r.width/2,r.y+r.height/2,e.className,e.scrollHeight]})""")
            for x,y,*_ in boxes:
                await page.mouse.move(x,y)
                await page.mouse.wheel(0,3000)
            if await wait_for(page, lambda: len(cap.posts) > count or list_exhausted(cap), 8):
                break
            nxt = page.locator('[class*="page-next"], [title="下一页"], [aria-label="下一页"]').first
            if await nxt.is_visible() and await nxt.is_enabled():
                await nxt.click(timeout=2000)
                if await wait_for(page, lambda: len(cap.posts) > count or list_exhausted(cap), 12):
                    break
        if len(cap.posts) == count:
            cap.errors.add("pagination_stalled")
            break
    else:
        if not list_exhausted(cap):
            cap.errors.add("pagination_stalled")
    if not cap.posts:
        raise RuntimeError("未收到有效作品列表，保留已有日报")
    return list(cap.posts.values())



REPLY = "/web/api/third_party/aweme/api/comment/read/aweme/v1/web/comment/list/reply"


class Capture:
    def __init__(self):
        self.posts = {}
        self.account = AccountBlock()
        self.comments = {}
        self.details = {}
        self.total = None
        self.end = False
        self.errors = set()
        self.pending = set()

    def receive(self, response):
        url = urlsplit(response.url)
        path = url.path.rstrip("/")
        if url.hostname != "creator.douyin.com" or path not in {
            WORKS, HOME, USER, COMMENTS, REPLY, METRICS
        }:
            return
        task = asyncio.create_task(self.read(response, path))
        self.pending.add(task)
        task.add_done_callback(self.pending.discard)

    async def read(self, response, path):
        try:
            self.parse(path, await response.json())
        except Exception as exc:
            self.errors.add(f"{path}: {type(exc).__name__}")

    def parse(self, path, data):
        if data.get("status_code", 0):
            self.errors.add(f"{path}: {data['status_code']}")
            return
        if path == METRICS:
            self.metrics(data)
        elif path == WORKS:
            rows = data.get("aweme_list") or []
            if self.end and len(rows) == 1 and data.get("has_more"):
                return
            self.total = number(data.get("total")) or self.total
            for row in rows:
                post = work(row)
                if post and post.item_id not in self.posts:
                    self.posts[post.item_id] = post
            self.metrics(data)
            if data.get("has_more") in (False, 0) and len(self.posts) >= (self.total or 0):
                self.end = True
        elif path == HOME:
            overview(self.account, data["data"])
        elif path == USER:
            fans = number((data.get("user") or {}).get("follower_count"))
            if fans is not None:
                self.account.fans = fans
        elif path in (COMMENTS, REPLY):
            for row in data.get("comments") or []:
                self.comment(row)

    def metrics(self, data):
        for item in data.get("items") or []:
            key = str(item.get("id"))
            if key in self.posts and self.posts[key].published_at and item.get("metrics"):
                apply_metrics(self.posts[key], item["metrics"])
                if all(getattr(self.posts[key], k) is not None for k in RETENTION):
                    self.details[key] = True

    def comment(self, row, parent=None):
        key = str(row.get("aweme_id") or "")
        cid = str(row.get("cid") or "")
        if key not in self.posts or not cid or "text" not in row:
            return
        reply = str(row.get("reply_id") or "0")
        self.comments[cid] = CommentStat(
            post_title=self.posts[key].title, author=(row.get("user") or {}).get("nickname"),
            content=row["text"], time=stamp(row.get("create_time")), item_id=key,
            comment_id=cid, parent_comment_id=parent or (reply if reply != "0" else None),
        )
        for child in row.get("reply_comment") or []:
            self.comment(child, cid)


METRICS = "/web/api/creator/item/mget"


def apply_metrics(post, metrics):
    for field, key in {
        "swipe_away_rate": "bounce_rate_2s", "caption_expand_rate": "description_spread_rate",
        "avg_images_viewed": "image_avg_view_count", "new_fans": "subscribe_count",
        "plays": "view_count", "likes": "like_count", "comments": "comment_count",
        "saves": "favorite_count", "shares": "share_count",
    }.items():
        value = number(metrics.get(key), float if field.endswith("rate") or field.startswith("avg") else int)
        if value is not None and value >= 0 and (not field.endswith("rate") or value <= 1):
            setattr(post, field, value)


async def collect_comments(page, cap, post):
    def count():
        return sum(c.item_id == post.item_id for c in cap.comments.values())

    await page.get_by_text("评论管理", exact=True).last.click(timeout=5000)
    await wait_for(page, lambda: count() > 0, 20)
    # 后台 comment_count 可能少计空内容/图片评论，翻页直到列表不再增加
    for _ in range(30):
        previous = count()
        more = page.get_by_text(re.compile(r"^查看\s*\d+\s*条回复$"))
        if await more.count():
            await more.first.click(timeout=3000)
        else:
            await page.evaluate("""() => {
                for (const el of document.querySelectorAll('div,main')) {
                    if (el.scrollHeight > el.clientHeight && el.clientHeight > 120 &&
                        /auto|scroll/.test(getComputedStyle(el).overflowY))
                        el.scrollTop = el.scrollHeight;
                }
            }""")
        if not await wait_for(page, lambda: count() > previous, 12):
            break


RETENTION = ("swipe_away_rate", "caption_expand_rate", "avg_images_viewed")


def classify_comment_counts(posts, comments):
    """少于后台计数才算漏采；多于计数只记差异，不算采集不完整。"""
    gaps, extras = {}, {}
    for post in posts:
        if post.comments is None:
            continue
        actual = sum(c.item_id == post.item_id for c in comments)
        if actual < post.comments:
            gaps[post.item_id] = {"expected": post.comments, "collected": actual}
        elif actual > post.comments:
            extras[post.item_id] = {"expected": post.comments, "collected": actual}
    return gaps, extras


async def collect_stats(session, cfg, *, date):
    cap = Capture()
    page = session.page
    page.on("response", cap.receive)
    start = now_shanghai()
    try:
        await navigate(page, sel.DATA_HOME_URL)
        await wait_for(page, lambda: cap.account.last_7d.plays is not None and cap.account.fans is not None)
        posts = await list_posts(page, cap)
        for post in posts:
            if not post.published_at:
                continue
            recent = start - datetime.fromisoformat(post.published_at) <= timedelta(days=cfg.stats_detail_days)
            missing_retention = any(getattr(post, k) is None for k in (*RETENTION, "new_fans"))
            if not recent and not post.comments and not missing_retention:
                continue
            if not post.comments and not missing_retention:
                continue
            try:
                await navigate(page, sel.WORK_DETAIL_URL_TMPL.format(item_id=post.item_id))
                if post.item_id not in cap.details:
                    await wait_for(page, lambda: post.item_id in cap.details, 22)
                if post.comments:
                    await collect_comments(page, cap, post)
            except Exception as exc:
                cap.errors.add(f"{post.item_id}: {type(exc).__name__}")
    finally:
        page.remove_listener("response", cap.receive)
        if cap.pending:
            await asyncio.gather(*cap.pending)

    included = {p.item_id for p in posts}
    comments = [c for c in cap.comments.values() if c.item_id in included]
    for post in posts:
        if post.published_at:
            post.age_hours = round((start - datetime.fromisoformat(post.published_at)).total_seconds()/3600, 3)
            post.missing_fields = [k for k in (*RETENTION, "new_fans", "image_count", "plays")
                                   if getattr(post, k) is None]
            post.retention_complete = not any(k in post.missing_fields for k in (*RETENTION, "image_count"))
    gaps, extras = classify_comment_counts(posts, comments)

    snap = StatsSnapshot(date=date, collected_at=start.isoformat(timespec="seconds"),
                         account=cap.account, posts=posts, comments=comments)
    snap.quality = {
        "platform_total": cap.total, "requested": "all",
        "list_complete": bool(posts) and (cap.total is None or len(posts) >= cap.total)
        and "pagination_stalled" not in cap.errors,
        "comment_gaps": gaps, "comment_count_extra": extras, "errors": sorted(cap.errors),
        "missing_overview": [k for k, v in vars(cap.account.last_7d).items() if v is None],
        "finished_at": now_shanghai().isoformat(timespec="seconds"),
    }
    out = cfg.stats_dir / stats_filename(date)
    if out.exists():
        old = json.loads(out.read_text(encoding="utf-8"))
        if sum(bool(p.get("item_id")) for p in old.get("posts", [])) > len(posts) and not snap.quality["list_complete"]:
            raise RuntimeError("本次列表不完整，保留原日报")
    snap.save(out)
    return snap, out

"""work_id 分配与别名绑定。"""

from __future__ import annotations

import re
from typing import Any, Optional

from publisher_store import (
    add_mp_review,
    lookup_mp_alias,
    next_work_seq,
    upsert_mp_alias,
    upsert_mp_work,
)

from wechat_mp_publisher.core.analytics.schema import KNOWN_TITLE_ALIASES


def normalize_title(title: str) -> str:
    t = re.sub(r"\s+", "", (title or "").strip())
    # 发表记录标题常带「原创/已修改」后缀，匹配时去掉
    return re.sub(r"(原创|已修改)$", "", t)


def canonical_platform_id(
    *,
    msgid: Optional[str] = None,
    appmsg_id: Optional[str] = None,
    article_idx: int = 1,
) -> Optional[str]:
    """
    稳定平台作品标识：优先完整 msgid（如 appmsgid_篇序），否则 appmsgid_篇序。
    """
    raw = str(msgid or "").strip()
    if raw:
        return raw
    app = str(appmsg_id or "").strip()
    if not app:
        return None
    idx = article_idx if isinstance(article_idx, int) and article_idx > 0 else 1
    if "_" in app:
        return app
    return f"{app}_{idx}"


def _bind_alias_safe(db, account: str, *, kind: str, value: str, work_id: str) -> bool:
    """绑定别名；若已指向其他 work_id 则记冲突并返回 False，禁止覆盖。"""
    if not value:
        return True
    existing = lookup_mp_alias(db, account, alias_kind=kind, alias_value=value)
    if existing and existing != work_id:
        add_mp_review(
            db,
            account,
            kind="work_id_alias_conflict",
            payload={
                "alias_kind": kind,
                "alias_value": value,
                "existing_work_id": existing,
                "incoming_work_id": work_id,
            },
        )
        return False
    if not existing:
        upsert_mp_alias(db, account, alias_kind=kind, alias_value=value, work_id=work_id)
    return True


def _existing_work_title(db, account: str, work_id: str) -> Optional[str]:
    row = db.execute(
        "SELECT title FROM mp_works WHERE account=? AND work_id=?",
        (account, work_id),
    ).fetchone()
    return row["title"] if row else None


def resolve_work_id(
    db,
    account: str,
    *,
    title: str,
    publish_date: Optional[str],
    format_hint: Optional[str] = None,
    url: Optional[str] = None,
    msgid: Optional[str] = None,
    appmsg_id: Optional[str] = None,
    article_idx: int = 1,
) -> tuple[str, bool]:
    """
    返回 (work_id, created_new)。

    优先级：
    1) 平台 msgid / appmsgid_篇序（持久别名，禁止按列表顺序重号）
    2) 任务书固定标题别名
    3) 标题 / 规范化标题别名
    4) 当日新序号（仅首次）
    """
    title = (title or "").strip()
    if not title:
        raise ValueError("标题为空，无法分配 work_id")

    platform_id = canonical_platform_id(
        msgid=msgid, appmsg_id=appmsg_id, article_idx=article_idx
    )

    # 1) 平台标识
    same = db.execute("SELECT work_id,msgid FROM mp_works WHERE account=? AND title=? AND publish_date=?",
                      (account,title,publish_date)).fetchall()
    if len(same)>1:
        confirmed = [r["work_id"] for r in same if platform_id and r["msgid"]==platform_id]
        if len(confirmed)==1 and lookup_mp_alias(db,account,alias_kind="msgid",alias_value=platform_id)==confirmed[0]:
            return confirmed[0],False
        raise ValueError("同名同日作品需要已验证的平台ID")
    if platform_id:
        by_platform = lookup_mp_alias(
            db, account, alias_kind="msgid", alias_value=platform_id
        )
        # 兼容历史只存裸 appmsgid
        if not by_platform and appmsg_id:
            by_platform = lookup_mp_alias(
                db, account, alias_kind="msgid", alias_value=str(appmsg_id).strip()
            )
        if by_platform:
            old_title = _existing_work_title(db, account, by_platform)
            if old_title and normalize_title(old_title) != normalize_title(title):
                add_mp_review(
                    db,
                    account,
                    kind="work_id_platform_conflict",
                    payload={
                        "work_id": by_platform,
                        "platform_id": platform_id,
                        "existing_title": old_title,
                        "incoming_title": title,
                        "publish_date": publish_date,
                    },
                )
                # 禁止覆盖标题 / 禁止改绑
                return by_platform, False
            _upsert_work_preserve_format(
                db,
                account,
                work_id=by_platform,
                publish_date=publish_date or "",
                title=title,
                format_hint=format_hint,
                url=url,
                msgid=platform_id,
            )
            _bind_alias_safe(
                db, account, kind="title", value=title, work_id=by_platform
            )
            _bind_alias_safe(
                db,
                account,
                kind="title_norm",
                value=normalize_title(title),
                work_id=by_platform,
            )
            return by_platform, False

    # 2) 任务书固定别名
    for known_title, wid in KNOWN_TITLE_ALIASES.items():
        if known_title in title or title in known_title:
            if not publish_date:
                m = re.match(r"wx_(\d{4})(\d{2})(\d{2})_", wid)
                if m:
                    publish_date = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
            _upsert_work_preserve_format(
                db,
                account,
                work_id=wid,
                publish_date=publish_date or "",
                title=title,
                format_hint=format_hint,
                url=url,
                msgid=platform_id,
            )
            _bind_alias_safe(db, account, kind="title", value=title, work_id=wid)
            _bind_alias_safe(
                db, account, kind="title_norm", value=normalize_title(title), work_id=wid
            )
            if platform_id:
                _bind_alias_safe(
                    db, account, kind="msgid", value=platform_id, work_id=wid
                )
            return wid, False

    # 3) 标题别名
    existing = lookup_mp_alias(db, account, alias_kind="title", alias_value=title)
    if not existing:
        existing = lookup_mp_alias(
            db, account, alias_kind="title_norm", alias_value=normalize_title(title)
        )
        if existing:
            add_mp_review(
                db,
                account,
                kind="title_conflict",
                payload={
                    "title": title,
                    "existing_work_id": existing,
                    "publish_date": publish_date,
                },
            )
    if existing:
        # 若该作品已有不同平台 ID，禁止把新平台 ID 覆盖上去
        if platform_id:
            row = db.execute(
                "SELECT msgid FROM mp_works WHERE account=? AND work_id=?",
                (account, existing),
            ).fetchone()
            old_mid = (row["msgid"] if row else None) or ""
            if old_mid and old_mid != platform_id:
                add_mp_review(
                    db,
                    account,
                    kind="work_id_platform_conflict",
                    payload={
                        "work_id": existing,
                        "existing_msgid": old_mid,
                        "incoming_msgid": platform_id,
                        "title": title,
                    },
                )
                platform_id = None
            elif platform_id:
                ok = _bind_alias_safe(
                    db, account, kind="msgid", value=platform_id, work_id=existing
                )
                if not ok:
                    platform_id = None
        _upsert_work_preserve_format(
            db,
            account,
            work_id=existing,
            publish_date=publish_date or "",
            title=title,
            format_hint=format_hint,
            url=url,
            msgid=platform_id,
        )
        return existing, False

    # 4) 新分配（仅首次）
    if not publish_date:
        raise ValueError(f"新作品缺少发表日期，无法分配 work_id: {title}")

    seq = next_work_seq(db, account, publish_date)
    day = publish_date.replace("-", "")
    wid = f"wx_{day}_{seq:02d}"
    _upsert_work_preserve_format(
        db,
        account,
        work_id=wid,
        publish_date=publish_date,
        title=title,
        format_hint=format_hint,
        url=url,
        msgid=platform_id,
    )
    _bind_alias_safe(db, account, kind="title", value=title, work_id=wid)
    _bind_alias_safe(
        db, account, kind="title_norm", value=normalize_title(title), work_id=wid
    )
    if platform_id:
        _bind_alias_safe(db, account, kind="msgid", value=platform_id, work_id=wid)
    return wid, True


def _upsert_work_preserve_format(
    db,
    account: str,
    *,
    work_id: str,
    publish_date: str,
    title: str,
    format_hint: str = "",
    url: Optional[str] = None,
    msgid: Optional[str] = None,
) -> None:
    """
    resolve_work_id 专用写入：空 format_hint 不得覆盖已有体裁。
    （此前 enrich 末尾 resolve 会把 format 冲成空串。）
    """
    kwargs: dict[str, Any] = {}
    if format_hint:
        kwargs["format"] = format_hint
    if url:
        kwargs["url"] = url
    if msgid:
        kwargs["msgid"] = msgid
    upsert_mp_work(
        db,
        account,
        work_id=work_id,
        publish_date=publish_date or "",
        title=title,
        **kwargs,
    )


def coerce_image_count(value: Any) -> Optional[int]:
    """解析 image_count；缺失/无法解析 → None。注意 0 不可用 or 吞掉。"""
    if value is None or value == "":
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


_CN_NUM = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}


def image_count_from_title(title: str = "") -> Optional[int]:
    """
    仅从明确「N张图」措辞推断张数。
    不匹配「这三处/这四项/这三件事」等非图片口径。
    """
    t = title or ""
    m = re.search(r"(?:这)?([0-9]{1,2}|[一二两三四五六七八九十])\s*张图", t)
    if not m:
        return None
    raw = m.group(1)
    if raw.isdigit():
        n = int(raw)
    else:
        n = _CN_NUM.get(raw)
    if n is None or n < 1 or n > 20:
        return None
    return n


# format_source 取值
FORMAT_SOURCE_BACKEND = "backend"
FORMAT_SOURCE_ARTICLE_PAGE = "article_page"
FORMAT_SOURCE_DOM_LIST = "dom_list"
FORMAT_SOURCE_TITLE = "title"
FORMAT_SOURCE_MANUAL = "manual"
FORMAT_SOURCE_UNKNOWN = "unknown"

# format_confidence 取值
FORMAT_CONF_HIGH = "high"
FORMAT_CONF_MEDIUM = "medium"
FORMAT_CONF_LOW = "low"
FORMAT_CONF_NONE = "none"

# 列表页仅封面时的证据标记（不可当作单图定论）
LIST_COVER_ONLY = "list_cover_only"


def _format_from_image_count(n: Optional[int]) -> Optional[str]:
    if n == 1:
        return "一图一句"
    if n is not None and 2 <= n <= 20:
        return "多图贴图"
    return None


def decide_format(
    title: str = "",
    *,
    channel_hint: Optional[str] = None,
    content_kind: Optional[str] = None,
    image_count: Optional[int] = None,
    image_count_evidence: Optional[str] = None,
    image_count_source: Optional[str] = None,
) -> dict[str, Any]:
    """
    体裁判定（可溯源）。三类口径：
    - 一图一句：图片消息，仅 1 张图 + 标题，正文多为话题标签
    - 多图贴图：图片消息，多张图 + 标题 + 短正文/话题
    - 长文：图文消息，封面 + 约 800 字正文（可含配图）

    返回 {format, image_count, format_source, format_confidence}；
    format=None 表示待确认。禁止把发表列表封面缩略图计成单图定论。
    """
    kind = (content_kind or channel_hint or "").strip()
    kind_l = kind.lower()
    title_n = image_count_from_title(title)
    evidence = (image_count_evidence or "").strip()
    count_src = (image_count_source or "").strip()
    raw_n = coerce_image_count(image_count)

    # 列表仅封面：计数不可靠，忽略 raw_n==1
    if evidence == LIST_COVER_ONLY or (
        count_src in {"", FORMAT_SOURCE_DOM_LIST} and evidence.startswith("list_cover")
    ):
        raw_n = None

    if kind in {"文章"} or kind_l in {"article", "appmsg", "news"}:
        return {
            "format": "长文",
            "image_count": None,
            "format_source": FORMAT_SOURCE_BACKEND
            if kind in {"文章"}
            else FORMAT_SOURCE_DOM_LIST,
            "format_confidence": FORMAT_CONF_HIGH,
        }

    is_pic = kind in {"贴图", "图片"} or kind_l in {"image", "newspic", "img"}

    # 1) 标题明示「N张图」——高置信
    if title_n is not None:
        return {
            "format": _format_from_image_count(title_n),
            "image_count": title_n,
            "format_source": FORMAT_SOURCE_TITLE,
            "format_confidence": FORMAT_CONF_HIGH,
        }

    # 2) 正文页 picture_page_info_list ——高置信
    if is_pic and count_src == FORMAT_SOURCE_ARTICLE_PAGE and raw_n is not None:
        return {
            "format": _format_from_image_count(raw_n),
            "image_count": raw_n,
            "format_source": FORMAT_SOURCE_ARTICLE_PAGE,
            "format_confidence": FORMAT_CONF_HIGH,
        }

    # 3) 列表多图缩略图 / 角标 ——中置信
    if is_pic and evidence in {"list_multi_thumbs", "list_text_badge"} and raw_n is not None:
        return {
            "format": _format_from_image_count(raw_n),
            "image_count": raw_n,
            "format_source": FORMAT_SOURCE_DOM_LIST,
            "format_confidence": FORMAT_CONF_MEDIUM,
        }

    # 4) 其它带可靠计数的贴图
    if is_pic and raw_n is not None and evidence not in {LIST_COVER_ONLY, ""}:
        return {
            "format": _format_from_image_count(raw_n),
            "image_count": raw_n,
            "format_source": count_src or FORMAT_SOURCE_DOM_LIST,
            "format_confidence": FORMAT_CONF_MEDIUM,
        }

    # 5) 贴图但无可靠张数 → 待确认（禁止默认一图一句）
    if is_pic:
        return {
            "format": None,
            "image_count": None,
            "format_source": FORMAT_SOURCE_DOM_LIST
            if evidence == LIST_COVER_ONLY
            else FORMAT_SOURCE_UNKNOWN,
            "format_confidence": FORMAT_CONF_NONE,
        }

    return {
        "format": None,
        "image_count": None,
        "format_source": FORMAT_SOURCE_UNKNOWN,
        "format_confidence": FORMAT_CONF_NONE,
    }


def guess_format(
    title: str = "",
    *,
    channel_hint: Optional[str] = None,
    content_kind: Optional[str] = None,
    image_count: Optional[int] = None,
    image_count_evidence: Optional[str] = None,
    image_count_source: Optional[str] = None,
) -> Optional[str]:
    """兼容旧接口：仅返回 format 字符串。"""
    return decide_format(
        title,
        channel_hint=channel_hint,
        content_kind=content_kind,
        image_count=image_count,
        image_count_evidence=image_count_evidence,
        image_count_source=image_count_source,
    ).get("format")


def publish_time_from_send_time(send_time: Optional[str | int]) -> Optional[str]:
    """发表记录 send_time（unix 秒）→ Asia/Shanghai `YYYY-MM-DD HH:MM:SS`。"""
    if send_time is None or send_time == "":
        return None
    try:
        ts = int(send_time)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    from datetime import datetime
    from zoneinfo import ZoneInfo

    return datetime.fromtimestamp(ts, ZoneInfo("Asia/Shanghai")).strftime(
        "%Y-%m-%d %H:%M:%S"
    )

"""任务书附录 A：表头、唯一键、人工保留列。禁止擅自改名。"""

from __future__ import annotations

from typing import Any

SHEET_01 = "01 作品"
SHEET_02 = "02 单篇快照"
SHEET_03 = "03 逐日渠道"
SHEET_04 = "04 读者画像"
SHEET_05 = "05 账号日报"
SHEET_06 = "06 引流明细"
SHEET_10 = "10 粉丝日报"
SHEET_11 = "11 关注来源"

# 禁止写入
FORBIDDEN_SHEETS = {
    "00 复盘看板",
    "07 单篇分析",
    "08 字段字典",
    "09 接入说明",
    "12 粉丝分析",
}

HEADERS: dict[str, list[str]] = {
    SHEET_01: [
        "work_id", "publish_date", "publish_time", "title", "format", "url",
        "is_push", "project_id", "category", "angle", "title_group", "note",
    ],
    SHEET_02: [
        "work_id", "stat_date", "window", "captured_at", "cutoff_at", "read_uv",
        "stay_sec", "listen_uv", "follow_uv", "share_uv", "wow_uv", "like_uv",
        "save_uv", "reward_fen", "comments", "delivery_uv", "message_uv",
        "first_share_uv", "total_share_uv", "share_read_uv", "exposure_uv",
        "finish_rate", "active_sec", "word_count", "read_pv", "note",
    ],
    SHEET_03: ["work_id", "stat_date", "channel", "read_uv", "share_uv"],
    SHEET_04: ["work_id", "stat_date", "dimension", "segment", "ratio"],
    SHEET_05: [
        "stat_date", "read_uv", "recommend_uv", "search_uv", "message_uv",
        "chat_uv", "moments_uv", "home_uv", "other_uv", "share_uv",
        "original_uv", "save_uv", "publish_count",
    ],
    SHEET_06: [
        "from_id", "to_id", "stat_date", "window", "source_pv", "click_pv",
        "entry", "note",
    ],
    SHEET_10: [
        "stat_date", "total_followers", "new_followers", "unfollows",
        "net_followers", "captured_at", "note",
    ],
    SHEET_11: [
        "stat_date", "source", "new_followers", "source_ratio", "captured_at",
        "note",
    ],
}

# 01 人工字段：自动化默认不覆盖已有值
MANUAL_FIELDS_01 = {"project_id", "category", "angle", "title_group", "note"}

# 需要按 stat_date 升序存放的表
DATE_ORDERED_SHEETS = {SHEET_05, SHEET_10}

UNIQUE_KEYS: dict[str, tuple[str, ...]] = {
    SHEET_01: ("work_id",),
    SHEET_02: ("work_id", "stat_date", "window"),
    SHEET_03: ("work_id", "stat_date", "channel"),
    SHEET_04: ("work_id", "stat_date", "dimension", "segment"),
    SHEET_05: ("stat_date",),
    SHEET_06: ("from_id", "to_id", "stat_date", "window", "entry"),
    SHEET_10: ("stat_date",),
    SHEET_11: ("stat_date", "source"),
}

# 数值列（写入时保持真正 number；禁止写成字符串）
NUMERIC_FIELDS: dict[str, set[str]] = {
    SHEET_01: {"is_push"},
    SHEET_02: {
        "read_uv", "stay_sec", "listen_uv", "follow_uv", "share_uv", "wow_uv",
        "like_uv", "save_uv", "reward_fen", "comments", "delivery_uv",
        "message_uv", "first_share_uv", "total_share_uv", "share_read_uv",
        "exposure_uv", "finish_rate", "active_sec", "word_count", "read_pv",
    },
    SHEET_03: {"read_uv", "share_uv"},
    SHEET_04: {"ratio"},
    SHEET_05: {
        "read_uv", "recommend_uv", "search_uv", "message_uv", "chat_uv",
        "moments_uv", "home_uv", "other_uv", "share_uv", "original_uv",
        "save_uv", "publish_count",
    },
    SHEET_06: {"source_pv", "click_pv"},
    SHEET_10: {
        "total_followers", "new_followers", "unfollows", "net_followers",
    },
    SHEET_11: {"new_followers", "source_ratio"},
}

# 浮点列（其余数值列按整数写入）
FLOAT_FIELDS: dict[str, set[str]] = {
    SHEET_02: {"stay_sec", "finish_rate", "active_sec"},
    SHEET_04: {"ratio"},
    SHEET_11: {"source_ratio"},
}

VALID_FORMATS = frozenset({"一图一句", "多图贴图", "长文"})

# 哈希时排除的纯抓取时间字段
HASH_EXCLUDE = {"captured_at"}

# 已知历史别名（任务书）
KNOWN_TITLE_ALIASES: dict[str, str] = {
    "这么多年，大家为什么还没有买飞机": "wx_20261210_01",
    "睿宝辉宝刚出生时，加起来还不到一斤": "wx_20261216_01",
}

CHANNEL_TO_ACCOUNT_FIELD = {
    "全部": "read_uv",
    "推荐": "recommend_uv",
    "搜一搜": "search_uv",
    "公众号消息": "message_uv",
    "聊天会话": "chat_uv",
    "朋友圈": "moments_uv",
    "公众号主页": "home_uv",
    "其他": "other_uv",
}

DIMENSION_LABELS = {
    "性别": "性别",
    "年龄": "年龄",
    "省份/直辖市": "省份或直辖市",
    "地域": "省份或直辖市",
}


def record_key(sheet_name: str, row: dict[str, Any]) -> str:
    keys = UNIQUE_KEYS[sheet_name]
    return "|".join(str(row.get(k) if row.get(k) is not None else "") for k in keys)


def capacity_limits() -> dict[str, int]:
    """工作表可用数据行（不含表头）告警阈值参考。"""
    return {
        SHEET_02: 5999,
        SHEET_05: 2999,
        SHEET_10: 2999,
        SHEET_11: 29999,
        SHEET_03: 19999,
        SHEET_04: 14999,
        SHEET_01: 2999,
        SHEET_06: 2999,
    }

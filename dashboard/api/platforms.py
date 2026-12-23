"""Enabled publisher platforms. Xiaohongshu is permanently excluded from Folio."""

ENABLED_PLATFORMS = frozenset({
    "douyin",
    "toutiao",
    "weitoutiao",
    "baijiahao",
    "wechat_article",
    "wechat_tietu",
})

DISABLED_PLATFORMS = frozenset({"xhs", "xiaohongshu"})

PLATFORM_LABELS = {
    "douyin": "Douyin",
    "toutiao": "Toutiao",
    "weitoutiao": "Micro Posts",
    "baijiahao": "Baijiahao",
    "wechat_article": "WeChat article",
    "wechat_tietu": "WeChat image draft",
}


def is_enabled(platform: str) -> bool:
    return platform in ENABLED_PLATFORMS


def sql_enabled_clause(column: str = "platform") -> str:
    placeholders = ", ".join("?" for _ in ENABLED_PLATFORMS)
    return f"{column} IN ({placeholders})"


def enabled_params() -> tuple[str, ...]:
    return tuple(sorted(ENABLED_PLATFORMS))

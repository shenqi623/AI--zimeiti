"""全局配置加载。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"


@dataclass
class AppConfig:
    account_alias: str = "deve"
    content_root: Path = field(default_factory=lambda: PROJECT_ROOT / "content")
    browser_data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "browser_data")
    state_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "state")
    logs_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "logs")
    screenshots_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "screenshots")
    reports_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "reports")
    stats_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "stats")
    stats_recent_posts: int = 0  # 兼容旧配置；采集已改为拉全量
    stats_detail_days: int = 3
    # Windows 每日自动采集（schtasks）
    stats_schedule_enabled: bool = True
    stats_schedule_time: str = "12:10"

    title_max_chars: int = 20
    body_max_chars: int = 1000
    images_max_count: int = 30
    image_max_bytes: int = 20 * 1024 * 1024
    image_width: int = 1080
    image_height: int = 1440

    schedule_min_ahead_minutes: int = 120
    schedule_safety_minutes: int = 5
    schedule_max_ahead_days: int = 14
    schedule_interval_minutes: int = 88
    default_slots: list[str] = field(
        default_factory=lambda: ["09:00", "10:28", "11:56", "13:24", "14:52"]
    )

    human_verify_timeout_seconds: int = 300
    verify_wait_seconds: int = 300
    post_pause_min: int = 20
    post_pause_max: int = 60
    expect_status: str = "定时发布"
    timezone: str = "Asia/Shanghai"
    headless: bool = False
    # Playwright channel：chrome / msedge / chromium（空则用自带 Chromium）
    browser_channel: str = "chrome"
    # 可选：显式 Chrome 路径；留空则自动探测本机 Google Chrome
    browser_executable_path: str = ""
    # 强制浏览器不走系统代理
    no_proxy: bool = True

    # 发布后自动评论（默认关闭）
    auto_comment_enabled: bool = False
    auto_comment_text: str = (
        "我每日给大家分享热点信息，大家帮忙点点关注吧。"
        "喜欢这篇文章的朋友请点赞和转发，这对于作者是很大的鼓励和帮助！"
    )
    # 相对作品定时发布时间的延迟（分钟）；作品上线后才能评论
    auto_comment_delay_minutes: int = 10
    # Windows 下注册 schtasks 一次性任务
    auto_comment_register_os_task: bool = False

    def ensure_dirs(self) -> None:
        for path in (
            self.content_root,
            self.browser_data_dir,
            self.state_dir,
            self.logs_dir,
            self.screenshots_dir,
            self.reports_dir,
            self.stats_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)

    def account_user_data_dir(self, account_alias: str | None = None) -> Path:
        alias = account_alias or self.account_alias
        path = self.browser_data_dir / alias
        path.mkdir(parents=True, exist_ok=True)
        return path


def _as_path(value: Any, base: Path) -> Path:
    path = Path(str(value))
    if not path.is_absolute():
        path = (base / path).resolve()
    return path


_DEFAULT_COMMENT = (
    "我每日给大家分享热点信息，大家帮忙点点关注吧。"
    "喜欢这篇文章的朋友请点赞和转发，这对于作者是很大的鼓励和帮助！"
)


def _parse_auto_comment(raw: dict[str, Any]) -> dict[str, Any]:
    ac = raw.get("auto_comment")
    if not isinstance(ac, dict):
        ac = {}
    return {
        "auto_comment_enabled": bool(ac.get("enabled", raw.get("auto_comment_enabled", False))),
        "auto_comment_text": str(ac.get("text", raw.get("auto_comment_text", _DEFAULT_COMMENT))),
        "auto_comment_delay_minutes": int(
            ac.get("delay_minutes_after_publish", raw.get("auto_comment_delay_minutes", 10))
        ),
        "auto_comment_register_os_task": bool(
            ac.get("register_os_task", raw.get("auto_comment_register_os_task", False))
        ),
    }


def _parse_stats_schedule(raw: dict[str, Any]) -> dict[str, Any]:
    ss = raw.get("stats_schedule")
    if not isinstance(ss, dict):
        ss = {}
    return {
        "stats_schedule_enabled": bool(ss.get("enabled", raw.get("stats_schedule_enabled", True))),
        "stats_schedule_time": str(ss.get("time", raw.get("stats_schedule_time", "12:10"))),
    }


def load_config(path: Path | str | None = None) -> AppConfig:
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    raw: dict[str, Any] = {}
    if config_path.exists():
        with config_path.open("r", encoding="utf-8") as f:
            loaded = yaml.safe_load(f) or {}
            if not isinstance(loaded, dict):
                raise ValueError(f"配置文件格式错误: {config_path}")
            raw = loaded

    base = config_path.parent.resolve()
    image_size = raw.get("image_size") or {}
    pause = raw.get("post_pause_seconds") or {}

    cfg = AppConfig(
        account_alias=str(raw.get("account_alias", "deve")),
        content_root=_as_path(raw.get("content_root", "./content"), base),
        browser_data_dir=_as_path(raw.get("browser_data_dir", "./browser_data"), base),
        state_dir=_as_path(raw.get("state_dir", "./state"), base),
        logs_dir=_as_path(raw.get("logs_dir", "./logs"), base),
        screenshots_dir=_as_path(raw.get("screenshots_dir", "./screenshots"), base),
        reports_dir=_as_path(raw.get("reports_dir", "./reports"), base),
        stats_dir=_as_path(raw.get("stats_dir", "./stats"), base),
        stats_recent_posts=int(raw.get("stats_recent_posts", 20)),
        stats_detail_days=int(raw.get("stats_detail_days", 3)),
        title_max_chars=int(raw.get("title_max_chars", 20)),
        body_max_chars=int(raw.get("body_max_chars", 1000)),
        images_max_count=int(raw.get("images_max_count", 30)),
        image_max_bytes=int(raw.get("image_max_bytes", 20 * 1024 * 1024)),
        image_width=int(image_size.get("width", 1080)),
        image_height=int(image_size.get("height", 1440)),
        schedule_min_ahead_minutes=int(raw.get("schedule_min_ahead_minutes", 120)),
        schedule_safety_minutes=int(raw.get("schedule_safety_minutes", 5)),
        schedule_max_ahead_days=int(raw.get("schedule_max_ahead_days", 14)),
        schedule_interval_minutes=int(raw.get("schedule_interval_minutes", 88)),
        default_slots=list(raw.get("default_slots") or ["09:00", "10:28", "11:56", "13:24", "14:52"]),
        human_verify_timeout_seconds=int(raw.get("human_verify_timeout_seconds", 300)),
        verify_wait_seconds=int(raw.get("verify_wait_seconds", 300)),
        post_pause_min=int(pause.get("min", 20)),
        post_pause_max=int(pause.get("max", 60)),
        expect_status=str(raw.get("expect_status", "定时发布")),
        timezone=str(raw.get("timezone", "Asia/Shanghai")),
        headless=bool(raw.get("headless", False)),
        browser_channel=str(raw.get("browser_channel", "chrome") or ""),
        browser_executable_path=str(raw.get("browser_executable_path", "") or ""),
        no_proxy=bool(raw.get("no_proxy", True)),
        **_parse_auto_comment(raw),
        **_parse_stats_schedule(raw),
    )
    cfg.ensure_dirs()
    return cfg

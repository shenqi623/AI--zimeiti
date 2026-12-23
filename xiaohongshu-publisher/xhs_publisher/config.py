"""全局配置加载。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path("config.yaml")


@dataclass
class Config:
    account_alias: str = "deve"
    content_root: Path = Path("./content")
    browser_data_dir: Path = Path("./browser_data")
    state_dir: Path = Path("./state")
    logs_dir: Path = Path("./logs")
    screenshots_dir: Path = Path("./screenshots")
    reports_dir: Path = Path("./reports")
    schedule_margin_minutes: int = 5
    # 相邻篇排期间隔（分钟）；降风险默认 180
    schedule_interval_minutes: int = 180
    # 单次 publish 最多篇数
    max_posts_per_run: int = 3
    # 篇间停顿（秒）；降风险默认 1～2 小时
    inter_post_delay_min: int = 3600
    inter_post_delay_max: int = 7200
    # 每篇提交成功后冷却（秒）
    post_publish_cooldown_seconds: int = 180
    human_verify_timeout_seconds: int = 300
    review_wait_timeout_seconds: int = 300
    step_timeout_ms: int = 60000
    timezone: str = "Asia/Shanghai"
    headless: bool = False
    # False：强制不走系统代理（默认）；True：允许继承系统/环境代理
    use_system_proxy: bool = False
    # 是否允许 CDP 穿透点「定时发布」（默认关，降风险）
    allow_cdp_publish_click: bool = False
    # 打开浏览器后先在前台闲逛，再进发布页
    warmup_browse_enabled: bool = True
    warmup_browse_min_seconds: int = 45
    warmup_browse_max_seconds: int = 90
    # 自动自评默认关闭
    auto_comment_enabled: bool = False
    auto_comment_only_when_published: bool = True
    auto_comment_text: str = (
        "我每日给大家分享热点信息，大家帮忙点点关注吧。"
        "喜欢这篇文章的朋友请点赞和转发，这对于作者是很大的鼓励和帮助！"
    )
    auto_comment_schedule_os_task: bool = False
    auto_comment_delay_minutes_after_go_live: int = 30
    project_root: Path = field(default_factory=Path.cwd)

    def browser_user_data_dir(self, account_alias: str | None = None) -> Path:
        alias = account_alias or self.account_alias
        return self.browser_data_dir / alias

    def ensure_dirs(self) -> None:
        for path in (
            self.content_root,
            self.browser_data_dir,
            self.state_dir,
            self.logs_dir,
            self.screenshots_dir,
            self.reports_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


def _as_path(value: Any, base: Path) -> Path:
    path = Path(str(value))
    if not path.is_absolute():
        path = (base / path).resolve()
    return path


def load_config(path: Path | str | None = None) -> Config:
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    project_root = Path.cwd()
    data: dict[str, Any] = {}
    if config_path.exists():
        with config_path.open("r", encoding="utf-8") as f:
            loaded = yaml.safe_load(f) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"配置文件格式错误: {config_path}")
        data = loaded
        project_root = config_path.resolve().parent

    cfg = Config(project_root=project_root)
    if "account_alias" in data:
        cfg.account_alias = str(data["account_alias"])
    for key in (
        "content_root",
        "browser_data_dir",
        "state_dir",
        "logs_dir",
        "screenshots_dir",
        "reports_dir",
    ):
        if key in data:
            setattr(cfg, key, _as_path(data[key], project_root))
    for key in (
        "schedule_margin_minutes",
        "schedule_interval_minutes",
        "max_posts_per_run",
        "inter_post_delay_min",
        "inter_post_delay_max",
        "post_publish_cooldown_seconds",
        "human_verify_timeout_seconds",
        "review_wait_timeout_seconds",
        "step_timeout_ms",
        "warmup_browse_min_seconds",
        "warmup_browse_max_seconds",
    ):
        if key in data:
            setattr(cfg, key, int(data[key]))
    if "timezone" in data:
        cfg.timezone = str(data["timezone"])
    if "headless" in data:
        cfg.headless = bool(data["headless"])
    if "use_system_proxy" in data:
        cfg.use_system_proxy = bool(data["use_system_proxy"])
    if "allow_cdp_publish_click" in data:
        cfg.allow_cdp_publish_click = bool(data["allow_cdp_publish_click"])
    if "warmup_browse_enabled" in data:
        cfg.warmup_browse_enabled = bool(data["warmup_browse_enabled"])
    ac = data.get("auto_comment") or {}
    if isinstance(ac, dict):
        if "enabled" in ac:
            cfg.auto_comment_enabled = bool(ac["enabled"])
        if "only_when_published" in ac:
            cfg.auto_comment_only_when_published = bool(ac["only_when_published"])
        if "text" in ac and ac["text"] is not None:
            cfg.auto_comment_text = str(ac["text"]).strip()
        if "schedule_os_task" in ac:
            cfg.auto_comment_schedule_os_task = bool(ac["schedule_os_task"])
        if "delay_minutes_after_go_live" in ac:
            cfg.auto_comment_delay_minutes_after_go_live = int(
                ac["delay_minutes_after_go_live"]
            )
    return cfg

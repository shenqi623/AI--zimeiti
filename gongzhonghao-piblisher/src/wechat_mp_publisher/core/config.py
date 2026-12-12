from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from pydantic import BaseModel, Field

from wechat_mp_publisher.core.paths import project_root

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib  # type: ignore


class AppConfig(BaseModel):
    """业务默认配置（不含密钥）。"""

    author: str = ""
    digest: str = ""
    need_open_comment: bool = True
    only_fans_can_comment: bool = False
    content_format: str = "markdown"
    content_names: list[str] = Field(
        default_factory=lambda: [
            "文章稿.md",
            "article.md",
            "content.md",
            "正文.md",
            "正文.txt",
            "index.md",
        ]
    )
    cover_names: list[str] = Field(
        default_factory=lambda: [
            # 旧命名：横版封面.jpg；新命名：封面横版.jpg（可能在「封面与配图」下）
            "横版封面.jpg",
            "横版封面.jpeg",
            "横版封面.png",
            "封面横版.jpg",
            "封面横版.jpeg",
            "封面横版.png",
            "cover.jpg",
            "cover.jpeg",
            "cover.png",
            "cover.webp",
            "封面.jpg",
            "封面.png",
            "方版封面.jpg",
            "方版封面.jpeg",
            "方版封面.png",
            "封面方版.jpg",
            "封面方版.jpeg",
            "封面方版.png",
        ]
    )


class Credentials(BaseModel):
    app_id: str
    app_secret: str


def config_path() -> Path:
    return project_root() / "wechat.config.toml"


def load_dotenv_files() -> None:
    root = project_root()
    load_dotenv(root / ".env", override=False)
    load_dotenv(Path.cwd() / ".env", override=False)


def load_credentials() -> Credentials:
    load_dotenv_files()
    app_id = (os.getenv("WECHAT_APP_ID") or "").strip()
    app_secret = (os.getenv("WECHAT_APP_SECRET") or "").strip()
    if not app_id or not app_secret:
        raise RuntimeError(
            "缺少 WECHAT_APP_ID / WECHAT_APP_SECRET。"
            "请复制 .env.example 为 .env 并填写。"
        )
    return Credentials(app_id=app_id, app_secret=app_secret)


def load_config(path: Optional[Path] = None) -> AppConfig:
    p = path or config_path()
    if not p.is_file():
        return AppConfig()
    with p.open("rb") as f:
        data = tomllib.load(f)
    return AppConfig.model_validate(data)


def render_default_config() -> str:
    return """# 微信公众号草稿默认配置（密钥请放 .env，不要写在这里）

author = ""
digest = ""

# 留言
need_open_comment = true
only_fans_can_comment = false

content_format = "markdown"
content_names = ["文章稿.md", "article.md", "content.md", "正文.md", "正文.txt", "index.md"]
cover_names = [
  "横版封面.jpg", "横版封面.jpeg", "横版封面.png",
  "封面横版.jpg", "封面横版.jpeg", "封面横版.png",
  "cover.jpg", "cover.jpeg", "cover.png", "cover.webp",
  "封面.jpg", "封面.png",
  "方版封面.jpg", "方版封面.jpeg", "方版封面.png",
  "封面方版.jpg", "封面方版.jpeg", "封面方版.png",
]
"""


def ensure_config_file() -> Path:
    p = config_path()
    if not p.exists():
        p.write_text(render_default_config(), encoding="utf-8")
    return p

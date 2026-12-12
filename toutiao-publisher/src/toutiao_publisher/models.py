from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class PublishMode(str, Enum):
    DRAFT = "draft"
    PUBLISH = "publish"


# 页面「作品声明」实际文案（可多选）
WORK_CLAIM_OPTIONS = (
    "取材网络",
    "引用站内",
    "个人观点，仅供参考",
    "引用AI",
    "虚构演绎，故事纯属虚构",
    "投资观念，仅供参考",
    "健康医疗分享，仅供参考",
)


class CoverMode(str, Enum):
    SINGLE = "单图"
    THREE = "三图"
    NONE = "无图"
    AUTO = "auto"


def resolve_cover_mode(setting: str | CoverMode | None, n_covers: int) -> CoverMode:
    """按配置与文件夹内封面数量决定页面选项。

    - auto（默认）：0→无图，1～2→单图，≥3→三图
    - 显式 单图/三图/无图：尊重配置；若与图片数量明显冲突则自动降级
    """
    if isinstance(setting, CoverMode):
        raw = setting.value
    else:
        raw = (setting or "auto").strip() or "auto"

    if raw in {"auto", "自动"}:
        if n_covers <= 0:
            return CoverMode.NONE
        if n_covers >= 3:
            return CoverMode.THREE
        return CoverMode.SINGLE

    if raw == CoverMode.NONE.value:
        return CoverMode.NONE
    if raw == CoverMode.THREE.value:
        if n_covers >= 3:
            return CoverMode.THREE
        if n_covers >= 1:
            return CoverMode.SINGLE
        return CoverMode.NONE
    if raw == CoverMode.SINGLE.value:
        return CoverMode.SINGLE if n_covers >= 1 else CoverMode.NONE

    # 未知值按 auto
    return resolve_cover_mode("auto", n_covers)


class Declarations(BaseModel):
    """发文页下方选项。None = 不操作页面现状。"""

    cover_mode: Optional[CoverMode] = Field(
        default=None,
        description="展示封面：单图 / 三图 / 无图",
    )
    ad: Optional[bool] = Field(
        default=None,
        description="True=投放广告收益，False=不投放广告",
    )
    toutiao_first: Optional[bool] = Field(
        default=None,
        description="声明原创区域的「头条首发」勾选",
    )
    sync_weitoutiao: Optional[bool] = Field(
        default=None,
        description="同时发布至微头条",
    )
    work_claims: list[str] = Field(
        default_factory=list,
        description="作品声明多选，须与页面文案一致",
    )

    def any_set(self) -> bool:
        return any(
            [
                self.cover_mode is not None,
                self.ad is not None,
                self.toutiao_first is not None,
                self.sync_weitoutiao is not None,
                bool(self.work_claims),
            ]
        )


class ArticlePayload(BaseModel):
    title: str = Field(..., min_length=2, max_length=100)
    content: str = Field(..., min_length=1, description="正文：Markdown 或 HTML")
    content_format: str = Field(default="markdown", description="markdown | html | text")
    cover_images: list[Path] = Field(default_factory=list, description="封面本地图片路径")
    article_dir: Optional[Path] = Field(
        default=None,
        description="文章文件夹，用于解析正文相对路径插图",
    )
    declarations: Declarations = Field(default_factory=Declarations)
    mode: PublishMode = PublishMode.DRAFT
    tags: list[str] = Field(default_factory=list, description="标签，可选")
    keep_browser_open: bool = False

    @field_validator("cover_images", mode="before")
    @classmethod
    def _coerce_paths(cls, value):
        if not value:
            return []
        return [Path(p) for p in value]

    @field_validator("article_dir", mode="before")
    @classmethod
    def _coerce_dir(cls, value):
        if value is None or value == "":
            return None
        return Path(value)

    @field_validator("content_format")
    @classmethod
    def _format_ok(cls, value: str) -> str:
        allowed = {"markdown", "html", "text"}
        v = value.lower().strip()
        if v not in allowed:
            raise ValueError(f"content_format must be one of {allowed}")
        return v


class SessionStatus(BaseModel):
    logged_in: bool
    account_name: Optional[str] = None
    profile_dir: str
    message: str = ""

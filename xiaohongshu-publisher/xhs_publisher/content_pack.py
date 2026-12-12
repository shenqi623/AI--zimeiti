"""内容包读取与校验。"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image

IMAGE_EXTS = {".png", ".jpg", ".jpeg"}
TITLE_MAX_CHARS = 20
BODY_MAX_CHARS = 1000
IMAGE_MAX_COUNT = 18
DEFAULT_IMAGE_SIZE = (1242, 1660)
TAG_LINE_RE = re.compile(r"#([^\s#]+)")


@dataclass
class ValidationIssue:
    level: str  # error | warning
    code: str
    message: str


@dataclass
class ContentPack:
    path: Path
    content_date: str
    post_id: str
    title: str
    body: str
    body_without_tags: str
    tags: list[str]
    images: list[Path]
    exclude_filenames: list[str]
    scheduled_at: str | None
    timezone: str
    account_alias: str
    ai_declaration_enabled: bool
    ai_label: str
    original_declaration_enabled: bool
    original_label: str
    linking: dict[str, bool]
    image_size: tuple[int, int]
    publish_mode: str
    require_human_confirm: bool
    verify: dict[str, Any]
    manifest: dict[str, Any]
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(i.level == "error" for i in self.issues)

    @property
    def cover_path(self) -> Path | None:
        return self.images[0] if self.images else None


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _default_manifest(post_dir: Path, content_date: str, post_id: str) -> dict[str, Any]:
    exclude = ["contact.png"]
    images = sorted(
        p.name
        for p in post_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() in IMAGE_EXTS
        and p.name.lower() not in {e.lower() for e in exclude}
    )
    return {
        "schema_version": 1,
        "platform": "xiaohongshu",
        "account_alias": "deve",
        "content_date": content_date,
        "post_id": post_id,
        "title_file": "title.txt",
        "body_file": "body.txt",
        "tags": [],
        "tags_position": "last_line_of_body",
        "images": images,
        "image_size": {"width": DEFAULT_IMAGE_SIZE[0], "height": DEFAULT_IMAGE_SIZE[1]},
        "timezone": "Asia/Shanghai",
        "ai_declaration": {"enabled": True, "ui_label": "笔记含AI合成内容"},
        "original_declaration": {"enabled": True, "ui_label": "原创声明"},
        "linking": {
            "pick_topics_from_popup": False,
            "link_activity": False,
            "link_product": False,
            "link_location": False,
            "link_collection": False,
        },
        "exclude_filenames": exclude,
        "publish": {"mode": "schedule", "require_human_confirm": True},
        "verify": {
            "open_manager_after_publish": True,
            "expect_status": "定时发布",
            "expect_scheduled_at_match": True,
            "expect_single_entry": True,
            "screenshot": True,
        },
    }


def _parse_tags_from_last_line(body: str) -> tuple[str, list[str], str]:
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    # 去掉末尾空行后取最后一行
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return body, [], ""
    last = lines[-1].strip()
    tags = TAG_LINE_RE.findall(last)
    body_without = "\n".join(lines[:-1]).rstrip()
    return body, tags, body_without


def _char_count(text: str) -> int:
    return len(text.strip())


def load_content_pack(post_dir: Path, content_date: str | None = None) -> ContentPack:
    post_dir = Path(post_dir)
    post_id = post_dir.name
    date_name = content_date or post_dir.parent.name

    manifest_path = post_dir / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest = _default_manifest(post_dir, date_name, post_id)

    issues: list[ValidationIssue] = []

    platform = manifest.get("platform")
    if platform != "xiaohongshu":
        issues.append(
            ValidationIssue("error", "platform", f"platform 必须是 xiaohongshu，实际为 {platform!r}")
        )

    title_file = manifest.get("title_file", "title.txt")
    body_file = manifest.get("body_file", "body.txt")
    title_path = post_dir / title_file
    body_path = post_dir / body_file

    title = ""
    if not title_path.exists():
        issues.append(ValidationIssue("error", "title_missing", f"缺少标题文件: {title_file}"))
    else:
        title = _read_text(title_path).strip()
        if not title:
            issues.append(ValidationIssue("error", "title_empty", "标题为空"))
        elif _char_count(title) > TITLE_MAX_CHARS:
            issues.append(
                ValidationIssue(
                    "error",
                    "title_too_long",
                    f"标题超过 {TITLE_MAX_CHARS} 字（当前 {_char_count(title)}）",
                )
            )

    body_raw = ""
    if not body_path.exists():
        issues.append(ValidationIssue("error", "body_missing", f"缺少正文文件: {body_file}"))
    else:
        body_raw = _read_text(body_path)
        if _char_count(body_raw) > BODY_MAX_CHARS:
            issues.append(
                ValidationIssue(
                    "error",
                    "body_too_long",
                    f"正文超过 {BODY_MAX_CHARS} 字（当前 {_char_count(body_raw)}）",
                )
            )

    body, tags_from_body, body_without_tags = _parse_tags_from_last_line(body_raw)
    tags = list(manifest.get("tags") or [])
    if not tags and tags_from_body:
        tags = tags_from_body
        manifest["tags"] = tags

    if tags != tags_from_body:
        issues.append(
            ValidationIssue(
                "error",
                "tags_mismatch",
                f"manifest.tags 与正文最后一行话题不一致: manifest={tags}, body={tags_from_body}",
            )
        )

    # 正文其他位置不应出现 #
    for i, line in enumerate(body_without_tags.split("\n"), start=1):
        if "#" in line:
            issues.append(
                ValidationIssue(
                    "warning",
                    "hash_in_body",
                    f"正文第 {i} 行含有 #，可能弹出话题弹窗: {line[:40]}",
                )
            )

    exclude = list(manifest.get("exclude_filenames") or [])
    if "contact.png" not in exclude:
        exclude.append("contact.png")
    exclude_lower = {e.lower() for e in exclude}

    image_names = list(manifest.get("images") or [])
    if not image_names:
        image_names = sorted(
            p.name
            for p in post_dir.iterdir()
            if p.is_file()
            and p.suffix.lower() in IMAGE_EXTS
            and p.name.lower() not in exclude_lower
        )

    for name in image_names:
        if Path(name).name.lower() == "contact.png" or name.lower() in exclude_lower:
            issues.append(
                ValidationIssue("error", "contact_in_images", f"images 中不应包含排除文件: {name}")
            )

    images: list[Path] = []
    size_cfg = manifest.get("image_size") or {}
    expect_w = int(size_cfg.get("width", DEFAULT_IMAGE_SIZE[0]))
    expect_h = int(size_cfg.get("height", DEFAULT_IMAGE_SIZE[1]))

    if not image_names:
        issues.append(ValidationIssue("error", "no_images", "至少需要 1 张图片"))
    elif len(image_names) > IMAGE_MAX_COUNT:
        issues.append(
            ValidationIssue(
                "error",
                "too_many_images",
                f"图片超过 {IMAGE_MAX_COUNT} 张（当前 {len(image_names)}）",
            )
        )

    for name in image_names:
        img_path = post_dir / name
        if not img_path.exists():
            issues.append(ValidationIssue("error", "image_missing", f"图片不存在: {name}"))
            continue
        if img_path.suffix.lower() not in IMAGE_EXTS:
            issues.append(
                ValidationIssue("error", "image_format", f"不支持的图片格式: {name}")
            )
            continue
        images.append(img_path)
        try:
            with Image.open(img_path) as im:
                w, h = im.size
            if (w, h) != (expect_w, expect_h):
                issues.append(
                    ValidationIssue(
                        "warning",
                        "image_size",
                        f"{name} 尺寸 {w}x{h}，期望 {expect_w}x{expect_h}",
                    )
                )
        except Exception as exc:  # noqa: BLE001
            issues.append(ValidationIssue("error", "image_unreadable", f"{name} 无法读取: {exc}"))

    ai = manifest.get("ai_declaration") or {}
    ai_enabled = bool(ai.get("enabled", True))
    if not ai_enabled:
        issues.append(
            ValidationIssue("error", "ai_declaration", "ai_declaration.enabled 必须为 true")
        )

    original = manifest.get("original_declaration") or {}
    original_enabled = bool(original.get("enabled", True))
    if not original_enabled:
        issues.append(
            ValidationIssue(
                "error",
                "original_declaration",
                "original_declaration.enabled 必须为 true",
            )
        )

    linking = dict(manifest.get("linking") or {})
    for key in (
        "pick_topics_from_popup",
        "link_activity",
        "link_product",
        "link_location",
        "link_collection",
    ):
        linking.setdefault(key, False)
        if linking.get(key):
            issues.append(
                ValidationIssue("error", "linking", f"linking.{key} 必须为 false")
            )

    if manifest.get("content_date") and str(manifest["content_date"]) != date_name:
        issues.append(
            ValidationIssue(
                "warning",
                "content_date_mismatch",
                f"manifest.content_date={manifest['content_date']} 与目录 {date_name} 不一致",
            )
        )
    if manifest.get("post_id") and str(manifest["post_id"]) != post_id:
        issues.append(
            ValidationIssue(
                "warning",
                "post_id_mismatch",
                f"manifest.post_id={manifest['post_id']} 与目录 {post_id} 不一致",
            )
        )

    publish = manifest.get("publish") or {}
    verify = dict(manifest.get("verify") or {})

    return ContentPack(
        path=post_dir,
        content_date=str(manifest.get("content_date") or date_name),
        post_id=str(manifest.get("post_id") or post_id),
        title=title,
        body=body,
        body_without_tags=body_without_tags,
        tags=tags,
        images=images,
        exclude_filenames=exclude,
        scheduled_at=manifest.get("scheduled_at"),
        timezone=str(manifest.get("timezone") or "Asia/Shanghai"),
        account_alias=str(manifest.get("account_alias") or "deve"),
        ai_declaration_enabled=ai_enabled,
        ai_label=str(ai.get("ui_label") or "笔记含AI合成内容"),
        original_declaration_enabled=original_enabled,
        original_label=str(original.get("ui_label") or "原创声明"),
        linking=linking,
        image_size=(expect_w, expect_h),
        publish_mode=str(publish.get("mode") or "schedule"),
        require_human_confirm=bool(publish.get("require_human_confirm", True)),
        verify=verify,
        manifest=manifest,
        issues=issues,
    )


def load_day_packs(
    content_root: Path,
    content_date: str,
    posts: list[str] | None = None,
) -> list[ContentPack]:
    day_dir = Path(content_root) / content_date
    if not day_dir.exists():
        raise FileNotFoundError(f"内容包日期目录不存在: {day_dir}")

    wanted = posts or [f"p{i}" for i in range(1, 6)]
    packs: list[ContentPack] = []
    for post_id in wanted:
        post_dir = day_dir / post_id
        if not post_dir.exists():
            pack = ContentPack(
                path=post_dir,
                content_date=content_date,
                post_id=post_id,
                title="",
                body="",
                body_without_tags="",
                tags=[],
                images=[],
                exclude_filenames=["contact.png"],
                scheduled_at=None,
                timezone="Asia/Shanghai",
                account_alias="deve",
                ai_declaration_enabled=True,
                ai_label="笔记含AI合成内容",
                original_declaration_enabled=True,
                original_label="原创声明",
                linking={
                    "pick_topics_from_popup": False,
                    "link_activity": False,
                    "link_product": False,
                    "link_location": False,
                    "link_collection": False,
                },
                image_size=DEFAULT_IMAGE_SIZE,
                publish_mode="schedule",
                require_human_confirm=True,
                verify={},
                manifest={},
                issues=[
                    ValidationIssue("error", "missing_dir", f"内容包目录不存在: {post_dir}")
                ],
            )
            packs.append(pack)
            continue
        packs.append(load_content_pack(post_dir, content_date))
    return packs


def prepare_upload_images(images: list[Path]) -> tuple[Path, list[Path]]:
    """复制到临时英文路径，避免中文路径导致上传失败。"""
    tmp_dir = Path(tempfile.mkdtemp(prefix="xhs_upload_"))
    out: list[Path] = []
    for i, src in enumerate(images, start=1):
        dest = tmp_dir / f"img_{i:02d}{src.suffix.lower()}"
        shutil.copy2(src, dest)
        out.append(dest)
    return tmp_dir, out

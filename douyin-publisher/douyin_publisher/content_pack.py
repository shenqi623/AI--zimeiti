"""内容包读取与校验。"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image

from douyin_publisher.config import AppConfig

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
TAG_LINE_RE = re.compile(r"(?:^|\s)#([^\s#]+)")
HASHTAG_RE = re.compile(r"#")
POST_DIR_RE = re.compile(r"^p(\d+)$")


@dataclass
class CheckItem:
    name: str
    ok: bool
    level: str  # error | warning | info
    message: str


@dataclass
class ContentPack:
    path: Path
    post_id: str
    content_date: str
    title: str
    body: str
    tags: list[str]
    images: list[Path]
    exclude_filenames: list[str]
    scheduled_at: datetime | None
    account_alias: str
    ai_declaration_label: str
    publish_mode: str
    require_human_confirm: bool
    verify: dict[str, Any]
    linking: dict[str, bool]
    image_size: dict[str, int]
    manifest: dict[str, Any]
    checks: list[CheckItem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c.ok or c.level != "error" for c in self.checks)

    @property
    def errors(self) -> list[CheckItem]:
        return [c for c in self.checks if not c.ok and c.level == "error"]

    @property
    def warnings(self) -> list[CheckItem]:
        return [c for c in self.checks if not c.ok and c.level == "warning"]

    @property
    def cover_path(self) -> Path | None:
        return self.images[0] if self.images else None

    def body_for_publish(self) -> str:
        return self.body


def _parse_iso_dt(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text)


def _split_body_and_tags(body: str) -> tuple[str, list[str], str]:
    lines = body.splitlines()
    if not lines:
        return "", [], ""
    last = lines[-1].strip()
    tags = TAG_LINE_RE.findall(last)
    if tags and last.startswith("#"):
        return "\n".join(lines[:-1]).rstrip("\n"), tags, last
    return body.rstrip("\n"), [], last


def _default_images(pack_dir: Path, exclude: set[str]) -> list[str]:
    names = []
    for p in sorted(pack_dir.iterdir()):
        if not p.is_file():
            continue
        if p.name.lower() in exclude or p.name.lower() == "contact.png":
            continue
        if p.suffix.lower() in IMAGE_EXTENSIONS:
            names.append(p.name)
    return names


def _load_manifest(pack_dir: Path) -> dict[str, Any]:
    path = pack_dir / "manifest.json"
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"manifest.json 必须是对象: {path}")
    return data


def load_content_pack(pack_dir: Path, cfg: AppConfig, content_date: str | None = None) -> ContentPack:
    pack_dir = pack_dir.resolve()
    if not pack_dir.is_dir():
        raise FileNotFoundError(f"内容包目录不存在: {pack_dir}")

    post_id = pack_dir.name
    date_name = content_date or pack_dir.parent.name
    manifest = _load_manifest(pack_dir)

    title_file = pack_dir / str(manifest.get("title_file", "title.txt"))
    body_file = pack_dir / str(manifest.get("body_file", "body.txt"))
    title = title_file.read_text(encoding="utf-8").strip() if title_file.exists() else ""
    body_raw = body_file.read_text(encoding="utf-8") if body_file.exists() else ""
    body = body_raw.rstrip("\n")

    exclude = list(manifest.get("exclude_filenames") or ["contact.png"])
    if "contact.png" not in [x.lower() for x in exclude]:
        exclude.append("contact.png")
    exclude_set = {x.lower() for x in exclude}

    if "images" in manifest and manifest["images"] is not None:
        image_names = list(manifest["images"])
    else:
        image_names = _default_images(pack_dir, exclude_set)

    images = [pack_dir / name for name in image_names]

    body_main, body_tags, _tag_line = _split_body_and_tags(body)
    tags = list(manifest.get("tags") or body_tags)

    scheduled_at = None
    if manifest.get("scheduled_at"):
        scheduled_at = _parse_iso_dt(str(manifest["scheduled_at"]))

    linking = dict(manifest.get("linking") or {})
    for key in (
        "pick_topics_from_popup",
        "link_activity",
        "link_product",
        "link_location",
        "link_collection",
    ):
        linking.setdefault(key, False)

    ai = dict(manifest.get("ai_declaration") or {})
    publish = dict(manifest.get("publish") or {})
    verify = dict(manifest.get("verify") or {})
    image_size = dict(manifest.get("image_size") or {})
    image_size.setdefault("width", cfg.image_width)
    image_size.setdefault("height", cfg.image_height)

    pack = ContentPack(
        path=pack_dir,
        post_id=str(manifest.get("post_id", post_id)),
        content_date=str(manifest.get("content_date", date_name)),
        title=title,
        body=body,
        tags=[str(t).lstrip("#") for t in tags],
        images=images,
        exclude_filenames=exclude,
        scheduled_at=scheduled_at,
        account_alias=str(manifest.get("account_alias", cfg.account_alias)),
        ai_declaration_label=str(ai.get("ui_label", "内容由AI生成")),
        publish_mode=str(publish.get("mode", "schedule")),
        require_human_confirm=bool(publish.get("require_human_confirm", True)),
        verify={
            "open_manager_after_publish": bool(verify.get("open_manager_after_publish", True)),
            "expect_status": str(verify.get("expect_status", cfg.expect_status)),
            "expect_scheduled_at_match": bool(verify.get("expect_scheduled_at_match", True)),
            "expect_single_entry": bool(verify.get("expect_single_entry", True)),
            "screenshot": bool(verify.get("screenshot", True)),
        },
        linking={k: bool(v) for k, v in linking.items()},
        image_size={"width": int(image_size["width"]), "height": int(image_size["height"])},
        manifest=manifest,
    )
    validate_content_pack(pack, cfg, body_main=body_main, body_tags=body_tags)
    return pack


def validate_content_pack(
    pack: ContentPack,
    cfg: AppConfig,
    *,
    body_main: str | None = None,
    body_tags: list[str] | None = None,
) -> list[CheckItem]:
    checks: list[CheckItem] = []
    manifest = pack.manifest

    def err(name: str, message: str) -> None:
        checks.append(CheckItem(name, False, "error", message))

    def warn(name: str, message: str) -> None:
        checks.append(CheckItem(name, False, "warning", message))

    def ok(name: str, message: str = "通过") -> None:
        checks.append(CheckItem(name, True, "info", message))

    platform = manifest.get("platform", "douyin" if not manifest else None)
    if platform != "douyin":
        err("platform", f'platform 必须为 "douyin"，当前: {platform!r}')
    else:
        ok("platform")

    if pack.path.name != pack.post_id:
        warn("post_id", f"目录名 {pack.path.name} 与 post_id {pack.post_id} 不一致")
    if pack.path.parent.name != pack.content_date:
        warn("content_date", f"日期目录 {pack.path.parent.name} 与 content_date {pack.content_date} 不一致")

    if not pack.title:
        err("title", "标题为空")
    elif len(pack.title) > cfg.title_max_chars:
        err("title", f"标题超过 {cfg.title_max_chars} 字（当前 {len(pack.title)}）")
    else:
        ok("title", f"{len(pack.title)} 字")

    body_len = len(pack.body.strip())
    if body_len > cfg.body_max_chars:
        err("body_length", f"正文+话题超过 {cfg.body_max_chars} 字（当前 {body_len}）")
    else:
        ok("body_length", f"{body_len} 字")

    if body_main is None or body_tags is None:
        body_main, body_tags, _ = _split_body_and_tags(pack.body)

    if HASHTAG_RE.search(body_main or ""):
        warn("body_hashtag", "正文除最后一行外出现 #，页面可能弹出话题联想")

    expected_tags = [t.lstrip("#") for t in pack.tags]
    actual_tags = [t.lstrip("#") for t in body_tags]
    if expected_tags != actual_tags:
        err(
            "tags",
            f"manifest.tags 与正文最后一行话题不一致: manifest={expected_tags} body={actual_tags}",
        )
    else:
        ok("tags", f"{len(expected_tags)} 个")

    ai_enabled = True
    if "ai_declaration" in manifest:
        ai_enabled = bool((manifest.get("ai_declaration") or {}).get("enabled", True))
    if not ai_enabled:
        err("ai_declaration", "ai_declaration.enabled 必须为 true")
    else:
        ok("ai_declaration")

    for key, value in pack.linking.items():
        if value:
            err("linking", f"linking.{key} 必须为 false")
    if all(not v for v in pack.linking.values()):
        ok("linking")

    if "contact.png" in [p.name for p in pack.images]:
        err("contact.png", "images 中不得包含 contact.png")

    n = len(pack.images)
    if n < 1 or n > cfg.images_max_count:
        err("image_count", f"图片数量须在 1–{cfg.images_max_count}（当前 {n}）")
    else:
        ok("image_count", f"{n} 张")

    for img in pack.images:
        if not img.exists():
            err("image_exists", f"图片不存在: {img.name}")
            continue
        if img.suffix.lower() not in IMAGE_EXTENSIONS:
            err("image_format", f"不支持的图片格式: {img.name}")
        size = img.stat().st_size
        if size > cfg.image_max_bytes:
            err("image_size_bytes", f"{img.name} 超过 20MB（{size} bytes）")
        try:
            with Image.open(img) as im:
                w, h = im.size
            if w != pack.image_size["width"] or h != pack.image_size["height"]:
                warn(
                    "image_dimensions",
                    f"{img.name} 尺寸 {w}x{h}，期望 {pack.image_size['width']}x{pack.image_size['height']}",
                )
        except Exception as exc:  # noqa: BLE001
            err("image_readable", f"{img.name} 无法读取: {exc}")

    if not any(c.name == "image_exists" and not c.ok for c in checks):
        if all(img.exists() for img in pack.images):
            ok("image_exists")

    pack.checks = checks
    return checks


def prepare_upload_paths(images: list[Path]) -> tuple[list[Path], Path | None]:
    """若路径含非 ASCII，复制到临时英文目录再上传。"""
    needs_copy = any(not str(p).isascii() for p in images)
    if not needs_copy:
        return images, None

    tmp = Path(tempfile.mkdtemp(prefix="dy_imgs_"))
    copied: list[Path] = []
    for i, src in enumerate(images, start=1):
        dest = tmp / f"{i:02d}{src.suffix.lower()}"
        shutil.copy2(src, dest)
        copied.append(dest)
    return copied, tmp


def discover_day_posts(day_dir: Path) -> list[str]:
    """日期目录下实际存在的 pN 篇目，按编号排序。"""
    found: list[tuple[int, str]] = []
    for child in day_dir.iterdir():
        if not child.is_dir():
            continue
        match = POST_DIR_RE.match(child.name)
        if match:
            found.append((int(match.group(1)), child.name))
    found.sort()
    return [name for _, name in found]


def load_day_packs(
    content_root: Path,
    content_date: str,
    cfg: AppConfig,
    posts: list[str] | None = None,
) -> list[ContentPack]:
    day_dir = content_root / content_date
    if not day_dir.is_dir():
        raise FileNotFoundError(f"日期目录不存在: {day_dir}")

    wanted = posts if posts is not None else discover_day_posts(day_dir)
    packs: list[ContentPack] = []
    missing: list[str] = []
    for post_id in wanted:
        pack_dir = day_dir / post_id
        if not pack_dir.is_dir():
            missing.append(post_id)
            continue
        packs.append(load_content_pack(pack_dir, cfg, content_date=content_date))

    if missing:
        raise FileNotFoundError(f"指定篇目不存在: {', '.join(missing)}")
    if not packs:
        raise FileNotFoundError(f"{content_date} 下没有可处理的内容包")
    return packs

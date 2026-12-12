from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from wechat_mp_publisher.core.config import AppConfig

COVER_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}

ARTICLE_SUBDIR_NAMES = ("文章版", "长文", "article", "公众号", "wechat")
TIETU_SUBDIR_NAMES = ("贴图版", "贴图", "tietu", "images-post", "newspic")
TIETU_IMAGE_DIR_NAMES = ("贴图原图", "原图", "images", "img")
# 文章版图片可能平铺，也可能放在子目录
ARTICLE_ASSET_SUBDIR_NAMES = ("封面与配图", "配图", "images", "img", "covers", "封面")
SKIP_DIR_NAMES = {"__macosx", ".git", ".wechat-mp-data"}


@dataclass
class ArticleBundle:
    directory: Path
    package_root: Path
    title: str
    content_file: Path
    content_format: str
    body_text: str
    cover_image: Path
    local_images: list[Path] = field(default_factory=list)
    resolved_from: str = ""


@dataclass
class TieTuBundle:
    """贴图版 → 公众号「图片消息」newspic。"""

    directory: Path
    package_root: Path
    title: str
    content_file: Path
    body_text: str
    images: list[Path] = field(default_factory=list)
    resolved_from: str = ""


@dataclass
class MaterialPackage:
    package_root: Path
    input_path: Path
    resolved_from: str
    article: Optional[ArticleBundle] = None
    tietu: Optional[TieTuBundle] = None


def _format_from_path(path: Path, default: str) -> str:
    ext = path.suffix.lower()
    if ext in {".md", ".markdown"}:
        return "markdown"
    if ext in {".html", ".htm"}:
        return "html"
    if ext == ".txt":
        return "text"
    return default


def _title_from_markdown(text: str) -> Optional[str]:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            meta = text[3:end]
            m = re.search(r"^title\s*:\s*(.+)$", meta, re.MULTILINE)
            if m:
                return m.group(1).strip().strip("\"'")
    m = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    if m:
        return m.group(1).strip()
    return None


def _find_named_subdir(folder: Path, names: tuple[str, ...]) -> Optional[Path]:
    for name in names:
        p = folder / name
        if p.is_dir():
            return p
    lower_map = {c.name.lower(): c for c in folder.iterdir() if c.is_dir()}
    for name in names:
        hit = lower_map.get(name.lower())
        if hit:
            return hit
    return None


def _child_dirs(folder: Path) -> list[Path]:
    return [
        p
        for p in folder.iterdir()
        if p.is_dir() and p.name.lower() not in SKIP_DIR_NAMES and not p.name.startswith(".")
    ]


def resolve_package_root(folder: Path) -> tuple[Path, str]:
    """
    解析到「素材包根」（通常同时含 文章版/贴图版）。
    也支持直接指向 文章版 或 贴图版。
    """
    folder = Path(folder).resolve()
    if not folder.is_dir():
        raise NotADirectoryError(f"不是目录: {folder}")

    # 直接就是文章版 / 贴图版
    if folder.name in ARTICLE_SUBDIR_NAMES or folder.name in TIETU_SUBDIR_NAMES:
        return folder.parent, f"子目录回退到素材包: {folder.name}"

    has_article = _find_named_subdir(folder, ARTICLE_SUBDIR_NAMES) is not None
    has_tietu = _find_named_subdir(folder, TIETU_SUBDIR_NAMES) is not None
    if has_article or has_tietu:
        return folder, "素材包根目录"

    # 外层解压包：常只有一个子目录
    children = _child_dirs(folder)
    if len(children) == 1:
        child = children[0]
        if (
            _find_named_subdir(child, ARTICLE_SUBDIR_NAMES) is not None
            or _find_named_subdir(child, TIETU_SUBDIR_NAMES) is not None
        ):
            return child, f"外层解压包 → {child.name}"
        # 再往下探一层
        nested = _child_dirs(child)
        for n in nested:
            if (
                _find_named_subdir(n, ARTICLE_SUBDIR_NAMES) is not None
                or _find_named_subdir(n, TIETU_SUBDIR_NAMES) is not None
            ):
                return n, f"外层解压包 → {child.name} → {n.name}"
        return child, f"外层解压包 → {child.name}"

    return folder, "当前目录"


def _is_article_workdir(folder: Path, cfg: AppConfig) -> bool:
    try:
        _find_article_content(folder, cfg)
        _find_cover(folder, cfg)
        return True
    except FileNotFoundError:
        return False


def _find_article_content(folder: Path, cfg: AppConfig) -> Path:
    for name in cfg.content_names:
        p = folder / name
        if p.is_file():
            return p
    md_candidates = sorted(
        p
        for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in {".md", ".markdown"} and "复制" not in p.name
    )
    for p in md_candidates:
        if "稿" in p.name or p.name.lower() in {"article.md", "content.md", "index.md"}:
            return p
    if md_candidates:
        return md_candidates[0]
    raise FileNotFoundError(f"未找到文章正文: {folder}")


def _cover_rank(path: Path) -> tuple[int, str]:
    name = path.name
    # 兼容：横版封面.jpg / 封面横版.jpg
    if "横版封面" in name or "封面横版" in name or ("横版" in name and "封面" in name):
        return (0, name.lower())
    if path.name.lower().startswith("cover") or name in {"封面.jpg", "封面.png", "封面.jpeg"}:
        return (1, name.lower())
    if "方版封面" in name or "封面方版" in name or ("方版" in name and "封面" in name):
        return (2, name.lower())
    if "封面" in name:
        return (3, name.lower())
    return (9, name.lower())


def _article_search_dirs(folder: Path) -> list[Path]:
    dirs = [folder]
    for name in ARTICLE_ASSET_SUBDIR_NAMES:
        d = folder / name
        if d.is_dir():
            dirs.append(d)
    return dirs


def _find_cover(folder: Path, cfg: AppConfig) -> Path:
    search_dirs = _article_search_dirs(folder)
    for base in search_dirs:
        for name in cfg.cover_names:
            p = base / name
            if p.is_file():
                return p

    covers: list[Path] = []
    for base in search_dirs:
        for p in base.iterdir():
            if p.is_file() and p.suffix.lower() in COVER_EXTS and "封面" in p.name:
                covers.append(p)
    if covers:
        covers.sort(key=_cover_rank)
        return covers[0]
    raise FileNotFoundError(
        f"未找到封面（支持 横版封面.jpg / 封面横版.jpg，可放在「封面与配图」子目录）: {folder}"
    )


def _collect_body_images(folder: Path, cover: Path) -> list[Path]:
    images: list[Path] = []
    cover_key = cover.resolve()
    seen: set[Path] = set()
    for base in _article_search_dirs(folder):
        for p in sorted(base.iterdir()):
            if not p.is_file() or p.suffix.lower() not in COVER_EXTS:
                continue
            key = p.resolve()
            if key == cover_key or key in seen:
                continue
            if "封面" in p.name:
                continue
            seen.add(key)
            images.append(p)
    return images


def _load_article_bundle(workdir: Path, package_root: Path, cfg: AppConfig, note: str) -> ArticleBundle:
    content_file = _find_article_content(workdir, cfg)
    body = content_file.read_text(encoding="utf-8")
    fmt = _format_from_path(content_file, cfg.content_format)
    title_file = workdir / "title.txt"
    if not title_file.is_file():
        title_file = package_root / "title.txt"
    if title_file.is_file():
        title = title_file.read_text(encoding="utf-8").strip()
    elif fmt == "markdown":
        title = _title_from_markdown(body) or package_root.name
    else:
        title = package_root.name
    cover = _find_cover(workdir, cfg)
    return ArticleBundle(
        directory=workdir,
        package_root=package_root,
        title=title.strip(),
        content_file=content_file,
        content_format=fmt,
        body_text=body,
        cover_image=cover,
        local_images=_collect_body_images(workdir, cover),
        resolved_from=note,
    )


def _find_tietu_content(folder: Path) -> Path:
    preferred = ["贴图稿.md", "tietu.md", "caption.md", "文案.md", "正文.md"]
    for name in preferred:
        p = folder / name
        if p.is_file():
            return p
    md_candidates = sorted(
        p
        for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in {".md", ".markdown"} and "复制" not in p.name
    )
    if md_candidates:
        return md_candidates[0]
    raise FileNotFoundError(f"未找到贴图文案: {folder}")


def _collect_tietu_images(folder: Path) -> list[Path]:
    image_dir = _find_named_subdir(folder, TIETU_IMAGE_DIR_NAMES)
    search_dirs = [image_dir] if image_dir else []
    search_dirs.append(folder)

    found: list[Path] = []
    seen: set[Path] = set()
    for d in search_dirs:
        if d is None or not d.is_dir():
            continue
        for p in sorted(d.iterdir()):
            if not p.is_file() or p.suffix.lower() not in COVER_EXTS:
                continue
            key = p.resolve()
            if key in seen:
                continue
            # 跳过明显非贴图内容
            if "封面" in p.name:
                continue
            seen.add(key)
            found.append(p)
    # 自然序：贴图01、贴图02…
    found.sort(key=lambda p: p.name.lower())
    return found


def _is_tietu_workdir(folder: Path) -> bool:
    try:
        _find_tietu_content(folder)
        return len(_collect_tietu_images(folder)) > 0
    except FileNotFoundError:
        return False


def _load_tietu_bundle(workdir: Path, package_root: Path, note: str) -> TieTuBundle:
    content_file = _find_tietu_content(workdir)
    body = content_file.read_text(encoding="utf-8")
    title = _title_from_markdown(body) or package_root.name
    images = _collect_tietu_images(workdir)
    if not images:
        raise FileNotFoundError(f"贴图版未找到图片: {workdir}")
    if len(images) > 20:
        images = images[:20]
    return TieTuBundle(
        directory=workdir,
        package_root=package_root,
        title=title.strip(),
        content_file=content_file,
        body_text=body,
        images=images,
        resolved_from=note,
    )


def load_material_package(folder: Path, cfg: Optional[AppConfig] = None) -> MaterialPackage:
    """加载素材包：自动识别外层/内层，同时解析文章版与贴图版。"""
    cfg = cfg or AppConfig()
    input_path = Path(folder).resolve()
    package_root, root_note = resolve_package_root(input_path)

    article: Optional[ArticleBundle] = None
    tietu: Optional[TieTuBundle] = None

    # 用户直接点到文章版
    if input_path.name in ARTICLE_SUBDIR_NAMES or _is_article_workdir(input_path, cfg):
        if _is_article_workdir(input_path, cfg):
            article = _load_article_bundle(input_path, package_root, cfg, f"直接使用文章目录: {input_path.name}")

    # 用户直接点到贴图版
    if input_path.name in TIETU_SUBDIR_NAMES or (
        _is_tietu_workdir(input_path) and input_path.name not in ARTICLE_SUBDIR_NAMES
    ):
        if _is_tietu_workdir(input_path) and not _is_article_workdir(input_path, cfg):
            tietu = _load_tietu_bundle(input_path, package_root, f"直接使用贴图目录: {input_path.name}")

    article_dir = _find_named_subdir(package_root, ARTICLE_SUBDIR_NAMES)
    if article is None and article_dir and _is_article_workdir(article_dir, cfg):
        article = _load_article_bundle(
            article_dir, package_root, cfg, f"{root_note} → {article_dir.name}"
        )

    tietu_dir = _find_named_subdir(package_root, TIETU_SUBDIR_NAMES)
    if tietu is None and tietu_dir and _is_tietu_workdir(tietu_dir):
        tietu = _load_tietu_bundle(tietu_dir, package_root, f"{root_note} → {tietu_dir.name}")

    # 兜底：素材包根自己就是文章工作目录
    if article is None and _is_article_workdir(package_root, cfg):
        article = _load_article_bundle(package_root, package_root, cfg, root_note)

    if article is None and tietu is None:
        raise FileNotFoundError(
            "未找到可用的「文章版」或「贴图版」。"
            f"请确认目录结构。当前解析根: {package_root}"
        )

    return MaterialPackage(
        package_root=package_root,
        input_path=input_path,
        resolved_from=root_note,
        article=article,
        tietu=tietu,
    )


def load_article_dir(folder: Path, cfg: Optional[AppConfig] = None) -> ArticleBundle:
    """兼容旧接口：只取文章版。"""
    pkg = load_material_package(folder, cfg)
    if pkg.article is None:
        raise FileNotFoundError(f"素材包中没有文章版: {folder}")
    return pkg.article


# 兼容旧名称
def resolve_article_workdir(folder: Path, cfg: Optional[AppConfig] = None) -> tuple[Path, Path, str]:
    bundle = load_article_dir(folder, cfg)
    return bundle.directory, bundle.package_root, bundle.resolved_from

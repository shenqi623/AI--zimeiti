from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from toutiao_publisher.core.config import AppConfig

CONTENT_EXTS = {".md", ".markdown", ".html", ".htm", ".txt"}
COVER_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}

# 新版文章包：根目录下分「长文」「微头条」
LONG_DIR_NAMES = ("长文", "long", "article")
WEITOUTIAO_DIR_NAMES = ("微头条", "weitoutiao", "wtt")


@dataclass
class WeitoutiaoBundle:
    """独立微头条素材（与长文分开发布）。"""

    directory: Path
    body_file: Path
    body_text: str
    images: list[Path] = field(default_factory=list)
    notes_file: Optional[Path] = None
    notes_text: str = ""


@dataclass
class ArticleBundle:
    directory: Path  # 实际用于解析相对图片路径的目录（通常是「长文」）
    root_dir: Path  # 用户传入的文章包根目录
    title: str
    content_file: Optional[Path]  # 纯微头条包可为 None
    content_format: str
    cover_images: list[Path]
    weitoutiao: Optional[WeitoutiaoBundle] = None

    @property
    def has_long(self) -> bool:
        return self.content_file is not None and self.content_file.is_file()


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
    # 大小写不敏感兜底
    lower_map = {c.name.lower(): c for c in folder.iterdir() if c.is_dir()}
    for name in names:
        hit = lower_map.get(name.lower())
        if hit:
            return hit
    return None


def _resolve_content_root(folder: Path) -> tuple[Path, Path]:
    """
    返回 (content_root, package_root)。
    新格式：根/长文/... ；旧格式：根下直接 article.md。
    也可直接传入「微头条」目录（content_root 优先长文，否则为包根）。
    """
    # 用户直接指向「微头条」目录
    if folder.name in WEITOUTIAO_DIR_NAMES or folder.name.lower() in {
        n.lower() for n in WEITOUTIAO_DIR_NAMES
    }:
        package_root = folder.parent
        long_dir = _find_named_subdir(package_root, LONG_DIR_NAMES)
        return (long_dir or package_root), package_root

    long_dir = _find_named_subdir(folder, LONG_DIR_NAMES)
    if long_dir is not None:
        return long_dir, folder
    # 若用户直接指向「长文」目录
    if folder.name in LONG_DIR_NAMES or folder.name.lower() in {
        n.lower() for n in LONG_DIR_NAMES
    }:
        return folder, folder.parent
    return folder, folder


def _package_title_fallback(package_root: Path) -> str:
    title = package_root.name
    title = re.sub(r"-\d{8}T\d{6}Z.*$", "", title)
    title = re.sub(r"^TT-\d+[_\|｜]", "", title)
    return title.strip()


def _pick_content(folder: Path, cfg: AppConfig) -> Path:
    for name in cfg.content_names:
        p = folder / name
        if p.is_file():
            return p
    skip = {
        "title.txt",
        "titles.txt",
        "标题备选.txt",
        "标题.txt",
        "sources.md",
        "事实核验.txt",
        "preview.html",
        "手机排版预览.html",
        "readme.md",
    }
    candidates = [
        p
        for p in folder.iterdir()
        if p.is_file()
        and p.suffix.lower() in CONTENT_EXTS
        and not p.name.startswith(".")
        and p.name.lower() not in skip
    ]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise FileNotFoundError(
            f"目录中未找到正文（尝试过 {cfg.content_names}，或任意 .md/.html/.txt）: {folder}"
        )
    raise FileNotFoundError(
        "目录中有多篇正文，请保留一篇，或命名为 article.md / content.md。现有: "
        + ", ".join(p.name for p in candidates)
    )


def _pick_covers(folder: Path, cfg: AppConfig) -> list[Path]:
    for name in cfg.cover_names:
        p = folder / name
        if p.is_file():
            return [p]

    # 文件名含「封面」优先（如 TT-001-封面-3比2-1200x800.jpg）
    named = sorted(
        p
        for p in folder.iterdir()
        if p.is_file()
        and p.suffix.lower() in COVER_EXTS
        and ("封面" in p.stem or "cover" in p.stem.lower())
    )
    if named:
        return named[:3]

    # 根目录散落图片，排除 images/ 内正文插图
    images = sorted(
        p
        for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in COVER_EXTS and not p.name.startswith(".")
    )
    return images[:3] if images else []


def _pick_title_from_alts(folder: Path) -> Optional[str]:
    """从 title.txt / 标题备选.txt 解析主标题。"""
    for name in ("title.txt", "标题.txt", "标题备选.txt", "titles.txt"):
        p = folder / name
        if not p.is_file():
            continue
        lines = [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if not lines:
            continue
        first = lines[0]
        # 「首选｜标题」或「主标题（xx字符）：标题」
        if "｜" in first:
            first = first.split("｜", 1)[-1].strip()
        elif "|" in first and re.match(r"^(首选|备选|主标题)", first):
            first = first.split("|", 1)[-1].strip()
        m = re.match(r"^主标题[^：:]*[：:]\s*(.+)$", first)
        if m:
            first = m.group(1).strip()
        if first:
            return first
    return None


def _pick_weitoutiao_body(folder: Path) -> Path:
    preferred = (
        "微头条正文.txt",
        "微头条.txt",
        "正文.txt",
        "weitoutiao.txt",
        "body.txt",
        "content.txt",
    )
    for name in preferred:
        p = folder / name
        if p.is_file():
            return p
    txts = sorted(
        p
        for p in folder.iterdir()
        if p.is_file()
        and p.suffix.lower() == ".txt"
        and not p.name.startswith(".")
        and "核验" not in p.name
        and "备注" not in p.name
    )
    if len(txts) == 1:
        return txts[0]
    if not txts:
        raise FileNotFoundError(f"微头条目录中未找到正文 .txt: {folder}")
    raise FileNotFoundError(
        "微头条目录有多个 txt，请命名为「微头条正文.txt」。现有: "
        + ", ".join(p.name for p in txts)
    )


def _collect_weitoutiao_images(wdir: Path) -> list[Path]:
    """微头条配图：目录内散落图 + images/配图/ 子目录。"""
    found: list[Path] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        key = str(path.resolve()).lower()
        if key in seen:
            return
        seen.add(key)
        found.append(path)

    for p in sorted(wdir.iterdir()):
        if p.is_file() and p.suffix.lower() in COVER_EXTS and not p.name.startswith("."):
            add(p)

    for sub_name in ("images", "配图", "img", "pics", "图片"):
        sub = wdir / sub_name
        if not sub.is_dir():
            continue
        for p in sorted(sub.iterdir()):
            if p.is_file() and p.suffix.lower() in COVER_EXTS and not p.name.startswith("."):
                add(p)
    return found[:9]


def _load_weitoutiao(folder: Path) -> Optional[WeitoutiaoBundle]:
    wdir = _find_named_subdir(folder, WEITOUTIAO_DIR_NAMES)
    if wdir is None:
        # 允许传入的就是微头条目录本身
        if folder.name in WEITOUTIAO_DIR_NAMES or folder.name.lower() in {
            n.lower() for n in WEITOUTIAO_DIR_NAMES
        }:
            wdir = folder
        else:
            return None
    body_file = _pick_weitoutiao_body(wdir)
    body_text = body_file.read_text(encoding="utf-8").strip()
    images = _collect_weitoutiao_images(wdir)
    notes_file = None
    notes_text = ""
    for name in ("核验与发布备注.txt", "备注.txt", "notes.txt"):
        p = wdir / name
        if p.is_file():
            notes_file = p
            notes_text = p.read_text(encoding="utf-8").strip()
            break
    return WeitoutiaoBundle(
        directory=wdir,
        body_file=body_file,
        body_text=body_text,
        images=images,
        notes_file=notes_file,
        notes_text=notes_text,
    )


def load_article_dir(
    folder: Path,
    cfg: AppConfig,
    title_override: Optional[str] = None,
    *,
    require_long: bool = True,
) -> ArticleBundle:
    """
    加载文章包。
    require_long=False 时允许只有「微头条」目录（无长文正文）。
    """
    folder = folder.expanduser().resolve()
    if not folder.is_dir():
        raise NotADirectoryError(f"不是文件夹: {folder}")

    content_root, package_root = _resolve_content_root(folder)
    weitoutiao = _load_weitoutiao(package_root)

    content_file: Optional[Path] = None
    raw = ""
    covers: list[Path] = []
    try:
        content_file = _pick_content(content_root, cfg)
        raw = content_file.read_text(encoding="utf-8")
        covers = _pick_covers(content_root, cfg)
    except FileNotFoundError:
        if require_long or weitoutiao is None:
            raise
        # 纯微头条包：不强制长文

    title = title_override
    if not title and content_file is not None:
        title = _pick_title_from_alts(content_root)
        if not title and content_file.suffix.lower() in {".md", ".markdown"}:
            title = _title_from_markdown(raw)
    if not title:
        title = _package_title_fallback(package_root)

    if not title or len(title) < 2:
        raise ValueError("无法解析标题：请用 -t 指定，或提供 title.txt / Markdown 一级标题")

    if content_file is None and weitoutiao is None:
        raise FileNotFoundError(
            f"目录中既无长文正文也无微头条: {package_root}"
        )

    return ArticleBundle(
        directory=content_root,
        root_dir=package_root,
        title=title,
        content_file=content_file,
        content_format=(
            _format_from_path(content_file, cfg.content_format)
            if content_file is not None
            else "text"
        ),
        cover_images=covers,
        weitoutiao=weitoutiao,
    )

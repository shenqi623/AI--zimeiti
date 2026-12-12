from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional, Union

import markdown

BlockKind = Literal["html", "image"]


@dataclass
class ContentBlock:
    kind: BlockKind
    # html 文本，或本地图片绝对路径
    value: Union[str, Path]
    alt: str = ""  # 图片描述（写入编辑器「图片描述」框，最多 50 字）


MD_IMAGE_RE = re.compile(
    r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)",
)
HTML_IMG_RE = re.compile(
    r"<img\b[^>]*\bsrc\s*=\s*['\"]([^'\"]+)['\"][^>]*>",
    re.IGNORECASE,
)
# 图片后紧跟的居中说明 HTML（不应再当正文插入）
CAPTION_HTML_RE = re.compile(
    r"^\s*(<p\b[^>]*>\s*(.*?)\s*</p>)\s*",
    re.IGNORECASE | re.DOTALL,
)


def to_html(content: str, content_format: str) -> str:
    fmt = content_format.lower().strip()
    if fmt == "html":
        return content
    if fmt == "text":
        escaped = html.escape(content)
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", escaped) if p.strip()]
        if not paragraphs:
            return f"<p>{escaped}</p>"
        return "".join(f"<p>{p.replace(chr(10), '<br>')}</p>" for p in paragraphs)
    return markdown.markdown(
        content,
        extensions=["extra", "sane_lists", "nl2br"],
    )


def clean_image_caption(text: str, limit: int = 50) -> str:
    """清洗并截断图片描述（头条上限约 50 字）。"""
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", "", text.strip())
    # 去掉仅装饰用的全角空格等
    if len(text) > limit:
        text = text[:limit]
    return text


def _resolve_image(src: str, base_dir: Optional[Path]) -> Optional[Path]:
    src = src.strip()
    if not src or src.startswith(("http://", "https://", "data:")):
        return None
    if src.startswith("file://"):
        src = src[7:]
    path = Path(src)
    if not path.is_absolute():
        if base_dir is None:
            return None
        path = (base_dir / src).resolve()
    return path if path.is_file() else None


def _md_chunk_to_html(chunk: str) -> str:
    chunk = chunk.strip()
    if not chunk:
        return ""
    return markdown.markdown(chunk, extensions=["extra", "sane_lists", "nl2br"])


def _looks_like_caption(full_tag: str, inner: str) -> bool:
    """判断紧跟图片的段落是否为「图片说明」而非正文。"""
    compact = re.sub(r"\s+", "", full_tag.lower())
    text = clean_image_caption(inner, limit=200)
    if not text:
        return False
    if "情景示意" in text:
        return True
    if "align=\"center\"" in compact or "text-align:center" in compact:
        return True
    if "color:#888" in compact or "color:#999" in compact or "color:gray" in compact:
        return True
    # 短灰色说明常见：不超过 50 字且无句号段落结构时也接受
    return len(text) <= 50 and not text.startswith("#")


def _take_following_caption(content: str, pos: int) -> tuple[str, int]:
    """若图片后紧跟说明 HTML，抽成 caption，并推进 pos（不再当正文插入）。"""
    m = CAPTION_HTML_RE.match(content[pos:])
    if not m:
        return "", pos
    full, inner = m.group(1), m.group(2)
    if not _looks_like_caption(full, inner):
        return "", pos
    return clean_image_caption(inner), pos + m.end()

def split_content_blocks(
    content: str,
    content_format: str,
    base_dir: Optional[Path] = None,
) -> list[ContentBlock]:
    """把正文拆成 html / 本地图片块；图片后的说明归入 alt，不进正文。"""
    fmt = content_format.lower().strip()
    blocks: list[ContentBlock] = []

    if fmt == "markdown":
        pos = 0
        for m in MD_IMAGE_RE.finditer(content):
            before = content[pos : m.start()]
            html_part = _md_chunk_to_html(before)
            if html_part:
                blocks.append(ContentBlock("html", html_part))

            alt = clean_image_caption((m.group(1) or "").strip())
            src = m.group(2).strip()
            local = _resolve_image(src, base_dir)
            next_pos = m.end()
            caption, next_pos = _take_following_caption(content, next_pos)
            # 优先用更完整的后续说明
            if caption:
                alt = caption
            if local:
                blocks.append(ContentBlock("image", local, alt=alt))
            else:
                safe_alt = html.escape(alt)
                blocks.append(
                    ContentBlock(
                        "html",
                        f'<p><img src="{html.escape(src)}" alt="{safe_alt}"/></p>',
                    )
                )
            pos = next_pos

        rest = _md_chunk_to_html(content[pos:])
        if rest:
            blocks.append(ContentBlock("html", rest))
        return blocks or [ContentBlock("html", to_html(content, fmt))]

    if fmt == "html":
        pos = 0
        for m in HTML_IMG_RE.finditer(content):
            before = content[pos : m.start()]
            if before.strip():
                blocks.append(ContentBlock("html", before))
            local = _resolve_image(m.group(1), base_dir)
            next_pos = m.end()
            caption, next_pos = _take_following_caption(content, next_pos)
            if local:
                blocks.append(ContentBlock("image", local, alt=caption))
            else:
                blocks.append(ContentBlock("html", m.group(0)))
            pos = next_pos
        rest = content[pos:]
        if rest.strip():
            blocks.append(ContentBlock("html", rest))
        return blocks or [ContentBlock("html", content)]

    return [ContentBlock("html", to_html(content, fmt))]

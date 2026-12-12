from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import unquote, urlparse

import markdown

_MD_IMG = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
_HTML_IMG = re.compile(
    r"(<img\b[^>]*?\bsrc\s*=\s*)([\"'])([^\"']+)\2",
    re.IGNORECASE,
)


def markdown_to_html(text: str) -> str:
    return markdown.markdown(
        text,
        extensions=["extra", "sane_lists", "nl2br"],
        output_format="html5",
    )


def extract_digest_from_markdown(text: str) -> str:
    """从「**简介：** ...」提取摘要。"""
    m = re.search(r"\*\*简介[：:]\*\*\s*(.+)", text)
    if m:
        return m.group(1).strip()[:120]
    m = re.search(r"^简介[：:]\s*(.+)$", text, re.MULTILINE)
    if m:
        return m.group(1).strip()[:120]
    return ""


def prepare_markdown_body(text: str, title: str = "") -> str:
    """去掉文首标题、简介行、置顶评论建议等不应进公众号正文的内容。"""
    _ = title
    lines = text.splitlines()
    if not lines:
        return text

    start = 0
    if lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                start = i + 1
                break

    i = start
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines) and lines[i].lstrip().startswith("#"):
        i += 1
        while i < len(lines) and not lines[i].strip():
            i += 1
    # 跳过简介行（摘要已单独提取）
    if i < len(lines) and ("简介" in lines[i] and ("**" in lines[i] or lines[i].strip().startswith("简介"))):
        i += 1
        while i < len(lines) and not lines[i].strip():
            i += 1

    kept: list[str] = []
    for line in lines[i:]:
        if line.strip().startswith("置顶评论建议"):
            break
        kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    return "\n".join(kept)


def strip_leading_h1(html_or_md: str, title: str, fmt: str) -> str:
    """兼容旧调用：markdown 走 prepare_markdown_body。"""
    if fmt == "markdown":
        return prepare_markdown_body(html_or_md, title)
    return html_or_md


def markdown_to_newspic_text(text: str) -> str:
    """贴图版文案：去掉标题，保留纯文本（图片消息不支持复杂 HTML）。"""
    lines = text.splitlines()
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i < len(lines) and lines[i].lstrip().startswith("#"):
        i += 1
        while i < len(lines) and not lines[i].strip():
            i += 1
    body = "\n".join(lines[i:]).strip()
    # 轻度清理 markdown 强调符号，保留话题标签
    body = re.sub(r"\*\*(.+?)\*\*", r"\1", body)
    body = re.sub(r"\*(.+?)\*", r"\1", body)
    body = re.sub(r"!\[.*?\]\(.*?\)", "", body)
    return body.strip()



def _resolve_local_path(src: str, base_dir: Path) -> Optional[Path]:
    raw = src.strip().strip("\"'")
    if not raw or raw.startswith("data:"):
        return None
    parsed = urlparse(raw)
    if parsed.scheme in {"http", "https"}:
        return None
    path_part = unquote(parsed.path if parsed.scheme == "file" else raw)
    # 去掉 markdown 标题 "path \"title\""
    if " " in path_part and not Path(path_part).exists():
        path_part = path_part.split(" ", 1)[0].strip("\"'")
    p = Path(path_part)
    if not p.is_absolute():
        p = (base_dir / p).resolve()
    else:
        p = p.resolve()
    return p if p.is_file() else None


def rewrite_images(
    text: str,
    *,
    fmt: str,
    base_dir: Path,
    upload: Callable[[Path], str],
) -> str:
    """把正文中的本地图片上传并替换为微信 URL。"""

    cache: dict[Path, str] = {}

    def get_url(path: Path) -> str:
        key = path.resolve()
        if key not in cache:
            cache[key] = upload(key)
        return cache[key]

    def repl_md(m: re.Match[str]) -> str:
        alt, src = m.group(1), m.group(2)
        local = _resolve_local_path(src, base_dir)
        if local is None:
            return m.group(0)
        return f"![{alt}]({get_url(local)})"

    def repl_html(m: re.Match[str]) -> str:
        prefix, quote, src = m.group(1), m.group(2), m.group(3)
        local = _resolve_local_path(src, base_dir)
        if local is None:
            return m.group(0)
        return f"{prefix}{quote}{get_url(local)}{quote}"

    if fmt == "markdown":
        text = _MD_IMG.sub(repl_md, text)
        html = markdown_to_html(text)
        return _HTML_IMG.sub(repl_html, html)

    if fmt == "html":
        return _HTML_IMG.sub(repl_html, text)

    # plain text
    escaped = (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    paragraphs = [f"<p>{p.strip()}</p>" for p in escaped.split("\n\n") if p.strip()]
    return "\n".join(paragraphs) if paragraphs else f"<p>{escaped}</p>"

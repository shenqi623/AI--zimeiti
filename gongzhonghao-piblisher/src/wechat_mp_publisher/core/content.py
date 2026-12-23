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

# 公众号图注统一：图下「▲ 描述」；示意图加「（仅为情景示意）」；12px 浅灰居中，不压图
_IMG_STYLE = "max-width:100%;height:auto;display:block;margin:0 auto;"
_CAPTION_STYLE = (
    "margin:6px 0 14px;font-size:12px;line-height:1.5;color:#888888;text-align:center;"
)
_REF_HEAD_STYLE = (
    "margin:19px 0 4px;font-size:12px;color:#777;line-height:1.7;"
    "text-align:left;letter-spacing:0;"
)
_REF_STYLE = (
    "margin:0 0 6px;font-size:12px;color:#777;line-height:1.7;"
    "text-align:left;letter-spacing:0;word-break:break-word;overflow-wrap:anywhere;"
)
_SCHEMATIC_HINT = re.compile(
    r"示意|情景示意|非实景|非馆藏|非实录|并非项目|配图示意|表达示意|场景示意"
)
_REAL_PHOTO_HINT = re.compile(r"实拍|实景拍摄|现场照片|摄影作品")
_DISCLAIMER_TAIL = re.compile(
    r"(?:"
    r"[（(]\s*仅为情景示意\s*[）)]"
    r"|[·•]\s*情景示意"
    r"|[，,、]?\s*并非?项目实[录景][。.]?"
    r"|[，,、]?\s*非(?:馆藏原件|馆藏|实景|实录)[。.]?"
    r")\s*$"
)
_IMG_THEN_P = re.compile(
    r"<p>\s*(<img\b[^>]*>)\s*</p>\s*<p>\s*([^<]+?)\s*</p>",
    re.IGNORECASE,
)
_P_LINE = re.compile(r"<p>\s*([^<]+?)\s*</p>", re.IGNORECASE)
_BARE_IMG = re.compile(r"<p>\s*(<img\b[^>]*>)\s*</p>", re.IGNORECASE)
_IMG_ALT = re.compile(r"\balt\s*=\s*([\"'])(.*?)\1", re.IGNORECASE)

# 文末来源 / 参考资料（复制页用小字，不要空圆点列表）
_REF_HEADING = r"(?:参考资料|来源|资料来源|参考文献)"
_REF_LINE = re.compile(
    r"<p>(\s*参考[：:][\s\S]*?)</p>",
    re.IGNORECASE,
)
_REF_BLOCK = re.compile(
    rf"(?:<p>\s*<strong>\s*({_REF_HEADING})\s*</strong>\s*</p>"
    rf"|<h[1-6][^>]*>\s*(?:<strong>)?\s*({_REF_HEADING})\s*(?:</strong>)?\s*</h[1-6]>)"
    rf"((?:\s*(?:<p>[\s\S]*?</p>|<ul>[\s\S]*?</ul>|<ol>[\s\S]*?</ol>))*)",
    re.IGNORECASE,
)
_HASHTAG_ONLY_LINE = re.compile(
    r"^(#[^\s#]+)(?:\s+#[^\s#]+)+\s*$"
)
_REF_HEADING_MD = re.compile(
    rf"^(?:#+\s*{_REF_HEADING}\s*|\*\*{_REF_HEADING}\*\*\s*|{_REF_HEADING}\s*[：:].*)$",
    re.IGNORECASE,
)


def _img_alt(img_tag: str) -> str:
    m = _IMG_ALT.search(img_tag or "")
    return (m.group(2) if m else "").strip()


def _is_schematic_caption(text: str) -> bool:
    """示意图（需加「仅为情景示意」）vs 实拍（不加）。"""
    t = text or ""
    if _REAL_PHOTO_HINT.search(t):
        return False
    return bool(_SCHEMATIC_HINT.search(t))


def _normalize_caption(text: str) -> str:
    """统一为：▲ 场景描述[（仅为情景示意）]。"""
    t = re.sub(r"\s+", " ", (text or "").strip())
    if not t:
        return ""
    schematic = _is_schematic_caption(t)
    t = re.sub(r"^▲\s*", "", t)
    prev = None
    while prev != t:
        prev = t
        t = _DISCLAIMER_TAIL.sub("", t).strip()
    t = t.rstrip("。.;；!！").strip()
    if not t:
        return ""
    out = f"▲ {t}"
    if schematic and "仅为情景示意" not in out:
        out += "（仅为情景示意）"
    return out


def _is_caption(text: str) -> bool:
    """识别图注原文（规范化前）。"""
    t = re.sub(r"\s+", " ", (text or "").strip())
    if not t or len(t) > 100:
        return False
    if t.startswith("▲"):
        return True
    if "情景示意" in t or " · " in t or "示意" in t:
        return True
    if re.search(r"非(?:馆藏|实景|实录|项目)", t):
        return True
    if _REAL_PHOTO_HINT.search(t):
        return True
    return False


def _caption_after_img(text: str, alt: str = "") -> bool:
    t = (text or "").strip()
    if not t or len(t) > 100:
        return False
    if _is_caption(t):
        return True
    if alt and t == alt.strip():
        return True
    return False


def _caption_block(img_tag: str, caption: str) -> str:
    normalized = _normalize_caption(caption)
    img = _ensure_img_style(img_tag)
    if not normalized:
        return (
            f'<p style="margin:14px 0;text-align:center;">{img}</p>'
        )
    return (
        f'<section style="margin:14px 0;padding:0;">'
        f"{img}"
        f'<p style="{_CAPTION_STYLE}">{normalized}</p>'
        f"</section>"
    )


def _ref_html(heading: str, parts: list[str]) -> str:
    items = "".join(f'<p style="{_REF_STYLE}">{part}</p>' for part in parts)
    return f'<p style="{_REF_HEAD_STYLE}"><b>{heading}</b></p>{items}'


def markdown_to_html(text: str) -> str:
    return markdown.markdown(
        text,
        extensions=["extra", "sane_lists", "nl2br"],
        output_format="html5",
    )


def _ensure_img_style(img_tag: str) -> str:
    if re.search(r"\bstyle\s*=", img_tag, re.IGNORECASE):
        return re.sub(
            r"\bstyle\s*=\s*([\"'])(.*?)\1",
            lambda m: f'style={m.group(1)}{_IMG_STYLE}{m.group(2)}{m.group(1)}',
            img_tag,
            count=1,
            flags=re.IGNORECASE,
        )
    return img_tag.replace("<img", f'<img style="{_IMG_STYLE}"', 1)


def protect_hashtag_lines(text: str) -> str:
    """避免「#话题A #话题B」被 Markdown 吃成一级标题。"""
    out: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if re.fullmatch(r"(#[^\s#]+)(\s+#[^\s#]+)+\s*", stripped):
            escaped = (
                stripped.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
            )
            out.append(f"<p>{escaped}</p>")
            out.append("")
        else:
            out.append(line)
    return "\n".join(out)


def style_wechat_html(html: str) -> str:
    """套上公众号标准样式：图下图注（不压图）、文末参考资料小字。"""

    def repl_pair(m: re.Match[str]) -> str:
        img = m.group(1)
        caption = m.group(2).strip()
        if not _caption_after_img(caption, _img_alt(img)):
            return m.group(0)
        return _caption_block(img, caption)

    html = _IMG_THEN_P.sub(repl_pair, html)

    def repl_bare_img(m: re.Match[str]) -> str:
        img = m.group(1)
        alt = _img_alt(img)
        # 无独立图注行时，用 alt 生成图下说明
        if alt and (_is_caption(alt) or len(alt) <= 100):
            return _caption_block(img, alt)
        return (
            f'<p style="margin:14px 0;text-align:center;">'
            f"{_ensure_img_style(img)}</p>"
        )

    html = _BARE_IMG.sub(repl_bare_img, html)

    def repl_caption(m: re.Match[str]) -> str:
        caption = m.group(1).strip()
        if not _is_caption(caption):
            return m.group(0)
        normalized = _normalize_caption(caption)
        if not normalized:
            return m.group(0)
        return f'<p style="{_CAPTION_STYLE}">{normalized}</p>'

    html = _P_LINE.sub(repl_caption, html)

    def repl_ref_block(m: re.Match[str]) -> str:
        heading = (m.group(1) or m.group(2) or "来源").strip()
        chunk = m.group(3) or ""
        parts: list[str] = []
        # 列表项优先（跳过空 li，去掉 li 内多余 <p>）
        for li in re.findall(r"<li\b[^>]*>([\s\S]*?)</li>", chunk, flags=re.IGNORECASE):
            text = re.sub(r"<br\s*/?>", " ", li, flags=re.IGNORECASE)
            text = re.sub(r"</?p[^>]*>", "", text, flags=re.IGNORECASE)
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                parts.append(text)
        if not parts:
            for p in re.findall(r"<p>([\s\S]*?)</p>", chunk, flags=re.IGNORECASE):
                text = re.sub(r"\s+", " ", p).strip()
                if text:
                    parts.append(text)
        if not parts:
            return m.group(0)
        return _ref_html(heading, parts)

    html = _REF_BLOCK.sub(repl_ref_block, html)

    def repl_ref_para(m: re.Match[str]) -> str:
        """兜底：来源与条目被挤进同一 <p>（带 <br> / - 前缀）。"""
        heading = m.group(1).strip()
        raw = m.group(2)
        parts: list[str] = []
        for bit in re.split(r"<br\s*/?>|\n", raw, flags=re.IGNORECASE):
            text = re.sub(r"^[-*+]\s+", "", bit.strip())
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                parts.append(text)
        if not parts:
            return m.group(0)
        return _ref_html(heading, parts)

    html = _REF_PARA.sub(repl_ref_para, html)

    def repl_ref(m: re.Match[str]) -> str:
        inner = m.group(1).strip()
        return f'<p style="{_REF_STYLE}">{inner}</p>'

    html = _REF_LINE.sub(repl_ref, html)
    return html


def compact_ref_list_blank_lines(text: str) -> str:
    """来源区：保留标题后空行，只去掉列表条目之间的空行。"""
    lines = text.splitlines()
    out: list[str] = []
    in_ref = False
    seen_list_item = False
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if _REF_HEADING_MD.match(stripped):
            in_ref = True
            seen_list_item = False
            out.append(line)
            i += 1
            continue
        if in_ref:
            is_item = bool(re.match(r"^[-*+]\s+\S", stripped))
            if not stripped:
                j = i + 1
                while j < len(lines) and not lines[j].strip():
                    j += 1
                nxt = lines[j].strip() if j < len(lines) else ""
                nxt_item = bool(re.match(r"^[-*+]\s+\S", nxt))
                # 标题后、首条列表前：保留一个空行，否则列表会并进同一段
                if not seen_list_item and nxt_item:
                    out.append("")
                    i = j
                    continue
                # 条目与条目之间：去掉空行
                if seen_list_item and nxt_item:
                    i = j
                    continue
                in_ref = False
                seen_list_item = False
                out.append(line)
                i += 1
                continue
            if is_item:
                seen_list_item = True
            elif re.match(r"^#+\s+", stripped) and not _REF_HEADING_MD.match(stripped):
                in_ref = False
                seen_list_item = False
            out.append(line)
            i += 1
            continue
        out.append(line)
        i += 1
    return "\n".join(out)


_REF_PARA = re.compile(
    rf"<p>\s*<strong>\s*({_REF_HEADING})\s*</strong>\s*(?:<br\s*/?>|\n)\s*"
    rf"([\s\S]*?)</p>",
    re.IGNORECASE,
)


def _skip_front_matter_and_title(lines: list[str]) -> int:
    """跳过 YAML front matter 与文首一级标题，返回正文起始下标。"""
    if not lines:
        return 0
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
    return i


def _parse_intro_at(lines: list[str], i: int) -> tuple[str, int]:
    """
    解析简介：标题下第一段用作摘要，正文仍保留该段。

    支持：
    - **简介：** xxx / 简介：xxx
    - 无标签时：标题后第一段非空文字（到空行止）
    """
    if i >= len(lines):
        return "", i
    line = lines[i].strip()
    m = re.match(r"\*\*简介[：:]\*\*\s*(.*)$", line)
    if m:
        return m.group(1).strip(), i + 1
    m = re.match(r"简介[：:]\s*(.*)$", line)
    if m:
        return m.group(1).strip(), i + 1

    # 标题下第一段：直到空行；不把二级标题/图片当简介
    if (
        not line
        or line.startswith("#")
        or line.startswith("![")
        or line.startswith("```")
    ):
        return "", i
    parts: list[str] = []
    j = i
    while j < len(lines) and lines[j].strip():
        cur = lines[j].strip()
        if cur.startswith("#") or cur.startswith("!["):
            break
        parts.append(cur)
        j += 1
    intro = re.sub(r"\s+", " ", " ".join(parts)).strip()
    return intro, j


def extract_digest_from_markdown(text: str) -> str:
    """提取公众号摘要（digest）：优先显式「简介」，否则用标题下第一段。该段仍留在正文。"""
    lines = text.splitlines()
    i = _skip_front_matter_and_title(lines)
    intro, _ = _parse_intro_at(lines, i)
    return intro[:120]


def prepare_markdown_body(text: str, title: str = "") -> str:
    """去掉文首标题、显式简介标记、置顶评论建议。用作摘要的第一段仍留在正文。"""
    _ = title
    lines = text.splitlines()
    if not lines:
        return text

    i = _skip_front_matter_and_title(lines)
    if i < len(lines):
        line = lines[i].strip()
        if re.match(r"\*\*简介[：:]\*\*\s*", line) or re.match(r"简介[：:]\s*", line):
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
    raw = src.strip()
    if len(raw) >= 2 and raw[0] in "\"'" and raw[-1] == raw[0]:
        raw = raw[1:-1]
    if not raw or raw.startswith("data:"):
        return None
    parsed = urlparse(raw)
    if parsed.scheme in {"http", "https"}:
        return None
    path_part = unquote(parsed.path if parsed.scheme == "file" else raw)
    # 文件名可包含空格。先按文章目录检查完整路径，再识别可选的 Markdown 标题。
    candidates = [path_part]
    title = re.fullmatch(r"""(.+?)\s+(?:"[^"]*"|'[^']*')""", path_part)
    if title:
        candidates.append(title.group(1))
    for name in candidates:
        if name.startswith("<") and name.endswith(">"):
            name = name[1:-1]
        path = (base_dir / name).resolve()
        if path.is_file():
            return path
    return None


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
        text = protect_hashtag_lines(text)
        text = compact_ref_list_blank_lines(text)
        text = _MD_IMG.sub(repl_md, text)
        html = markdown_to_html(text)
        html = _HTML_IMG.sub(repl_html, html)
        return style_wechat_html(html)

    if fmt == "html":
        html = _HTML_IMG.sub(repl_html, text)
        return style_wechat_html(html)

    # plain text
    escaped = (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    paragraphs = [f"<p>{p.strip()}</p>" for p in escaped.split("\n\n") if p.strip()]
    return "\n".join(paragraphs) if paragraphs else f"<p>{escaped}</p>"

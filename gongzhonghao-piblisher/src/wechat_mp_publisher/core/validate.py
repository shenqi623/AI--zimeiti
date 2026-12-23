"""草稿上传前的素材/图注/API 前置校验。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from wechat_mp_publisher.core.article_dir import (
    ArticleBundle,
    MaterialPackage,
    TieTuBundle,
)
from wechat_mp_publisher.core.client import WeChatAPIError, WeChatClient
from wechat_mp_publisher.core.content import (
    _MD_IMG,
    _caption_after_img,
    _is_caption,
    _normalize_caption,
    _resolve_local_path,
    extract_digest_from_markdown,
    markdown_to_newspic_text,
    prepare_markdown_body,
    strip_leading_h1,
)

MAX_TITLE_LEN = 32
MAX_DIGEST_LEN = 120
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MIN_IMAGE_BYTES = 64
MAX_NEWSPIC_IMAGES = 20
_HASHTAG_BLOCK = re.compile(r"^(#[^\s#]+)(\s+#[^\s#]+)*$")


@dataclass
class CheckItem:
    level: str  # error | warning
    scope: str  # api | package | article | tietu
    code: str
    message: str


@dataclass
class ValidationReport:
    items: list[CheckItem] = field(default_factory=list)

    @property
    def errors(self) -> list[CheckItem]:
        return [i for i in self.items if i.level == "error"]

    @property
    def warnings(self) -> list[CheckItem]:
        return [i for i in self.items if i.level == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def errors_for(self, scope: str) -> list[CheckItem]:
        return [i for i in self.errors if i.scope == scope]

    def has_errors(self, *scopes: str) -> bool:
        if not scopes:
            return not self.ok
        return any(i.scope in scopes for i in self.errors)

    def extend(self, items: list[CheckItem]) -> None:
        self.items.extend(items)

    def summary_lines(self) -> list[str]:
        lines: list[str] = []
        for item in self.items:
            tag = "错误" if item.level == "error" else "警告"
            lines.append(f"[{tag}/{item.scope}] {item.message}")
        return lines


def _check_image_file(path: Path, *, scope: str, label: str) -> list[CheckItem]:
    out: list[CheckItem] = []
    if not path.is_file():
        out.append(
            CheckItem("error", scope, "image_missing", f"{label}不存在: {path.name}")
        )
        return out
    size = path.stat().st_size
    if size < MIN_IMAGE_BYTES:
        out.append(
            CheckItem(
                "error",
                scope,
                "image_empty",
                f"{label}过小或空文件（{size}B）: {path.name}",
            )
        )
    elif size > MAX_IMAGE_BYTES:
        out.append(
            CheckItem(
                "error",
                scope,
                "image_too_large",
                f"{label}超过 {MAX_IMAGE_BYTES // (1024 * 1024)}MB: {path.name}",
            )
        )
    return out


def _title_checks(title: str, scope: str, label: str) -> list[CheckItem]:
    out: list[CheckItem] = []
    t = (title or "").strip()
    if not t:
        out.append(CheckItem("error", scope, "title_empty", f"{label}标题为空"))
        return out
    if len(t) > MAX_TITLE_LEN:
        out.append(
            CheckItem(
                "error",
                scope,
                "title_too_long",
                f"{label}标题超过 {MAX_TITLE_LEN} 字（当前 {len(t)}）: {t}",
            )
        )
    return out


@dataclass
class _Figure:
    index: int
    alt: str
    src: str
    caption: str
    path: Optional[Path]
    line_no: int


def _extract_markdown_figures(body: str, base_dir: Path) -> list[_Figure]:
    figures: list[_Figure] = []
    lines = body.splitlines()
    i = 0
    idx = 0
    while i < len(lines):
        line = lines[i]
        m = _MD_IMG.search(line)
        if not m:
            i += 1
            continue
        alt, src = m.group(1).strip(), m.group(2).strip()
        line_no = i + 1
        j = i + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        caption = ""
        consumed = i
        if j < len(lines):
            nxt = lines[j].strip()
            if (
                not nxt.startswith("#")
                and _MD_IMG.search(nxt) is None
                and not nxt.startswith("**参考")
                and _caption_after_img(nxt, alt)
            ):
                caption = nxt
                consumed = j
        if not caption and alt:
            caption = alt
        path = _resolve_local_path(src, base_dir)
        idx += 1
        figures.append(
            _Figure(
                index=idx,
                alt=alt,
                src=src,
                caption=caption,
                path=path,
                line_no=line_no,
            )
        )
        i = consumed + 1
    return figures


def _extract_html_figures(body: str, base_dir: Path) -> list[_Figure]:
    figures: list[_Figure] = []
    img_re = re.compile(
        r"<img\b[^>]*?\bsrc\s*=\s*([\"'])([^\"']+)\1[^>]*>",
        re.IGNORECASE,
    )
    idx = 0
    for m in img_re.finditer(body):
        src = m.group(2).strip()
        tag = m.group(0)
        alt_m = re.search(r"\balt\s*=\s*([\"'])(.*?)\1", tag, re.IGNORECASE)
        alt = (alt_m.group(2) if alt_m else "").strip()
        after = body[m.end() : m.end() + 400]
        cap_m = re.search(r"<p>\s*([^<]+?)\s*</p>", after, re.IGNORECASE)
        caption = ""
        if cap_m and _caption_after_img(cap_m.group(1).strip(), alt):
            caption = cap_m.group(1).strip()
        if not caption and alt:
            caption = alt
        idx += 1
        figures.append(
            _Figure(
                index=idx,
                alt=alt,
                src=src,
                caption=caption,
                path=_resolve_local_path(src, base_dir),
                line_no=body[: m.start()].count("\n") + 1,
            )
        )
    return figures


def validate_article(bundle: ArticleBundle) -> list[CheckItem]:
    items: list[CheckItem] = []
    items.extend(_title_checks(bundle.title, "article", "文章"))
    items.extend(_check_image_file(bundle.cover_image, scope="article", label="封面"))

    body = strip_leading_h1(bundle.body_text, bundle.title, bundle.content_format)
    if not body.strip():
        items.append(CheckItem("error", "article", "body_empty", "文章正文为空"))
        return items

    if bundle.content_format == "markdown":
        digest = extract_digest_from_markdown(bundle.body_text)
        if not digest:
            items.append(
                CheckItem(
                    "warning",
                    "article",
                    "digest_missing",
                    "未找到「简介」摘要，微信将截取正文前约 54 字",
                )
            )
        elif len(digest) > MAX_DIGEST_LEN:
            items.append(
                CheckItem(
                    "warning",
                    "article",
                    "digest_long",
                    f"摘要超过 {MAX_DIGEST_LEN} 字，上传时会截断",
                )
            )
        figures = _extract_markdown_figures(
            prepare_markdown_body(bundle.body_text, bundle.title),
            bundle.directory,
        )
    elif bundle.content_format == "html":
        figures = _extract_html_figures(body, bundle.directory)
    else:
        figures = []

    referenced: set[Path] = set()
    for fig in figures:
        label = f"正文图{fig.index}（约第 {fig.line_no} 行）"
        if fig.src.startswith(("http://", "https://")):
            items.append(
                CheckItem(
                    "warning",
                    "article",
                    "remote_image",
                    f"{label}使用外链，微信可能过滤: {fig.src[:80]}",
                )
            )
        elif fig.path is None:
            items.append(
                CheckItem(
                    "error",
                    "article",
                    "image_unresolved",
                    f"{label}本地路径无法解析: {fig.src}",
                )
            )
        else:
            referenced.add(fig.path.resolve())
            items.extend(
                _check_image_file(fig.path, scope="article", label=label)
            )

        raw_cap = (fig.caption or "").strip()
        if not raw_cap:
            items.append(
                CheckItem(
                    "error",
                    "article",
                    "caption_missing",
                    f"{label}缺少图注（需图下一句，或可用的 alt）",
                )
            )
            continue
        if not (
            _is_caption(raw_cap)
            or (fig.alt and raw_cap == fig.alt.strip())
            or raw_cap.startswith("▲")
        ):
            # 仅靠 alt 回填且 alt 不像图注时仍尝试规范化
            if not fig.alt or raw_cap != fig.alt.strip():
                items.append(
                    CheckItem(
                        "error",
                        "article",
                        "caption_invalid",
                        f"{label}图注不像说明文字: {raw_cap[:60]}",
                    )
                )
                continue
        normalized = _normalize_caption(raw_cap)
        if not normalized:
            items.append(
                CheckItem(
                    "error",
                    "article",
                    "caption_normalize_failed",
                    f"{label}图注无法规范化为「▲ …」: {raw_cap[:60]}",
                )
            )
            continue
        if not normalized.startswith("▲ "):
            items.append(
                CheckItem(
                    "error",
                    "article",
                    "caption_format",
                    f"{label}规范化结果应以「▲ 」开头: {normalized}",
                )
            )

    # 磁盘配图未进正文
    for img in bundle.local_images:
        key = img.resolve()
        if key not in referenced and "封面" not in img.name:
            items.append(
                CheckItem(
                    "warning",
                    "article",
                    "unused_image",
                    f"配图未在正文引用: {img.name}",
                )
            )

    if re.search(r"(参考资料|来源|资料来源)", bundle.body_text):
        if not re.search(
            r"(?:参考资料|来源|资料来源)[\s\S]{0,120}"
            r"(https?://|\[.+\]\(.+\)|[-*+]\s+\S)",
            bundle.body_text,
        ):
            items.append(
                CheckItem(
                    "warning",
                    "article",
                    "refs_empty",
                    "有「来源/参考资料」标题，但未检测到条目",
                )
            )

    return items


def _tietu_caption_units(body_text: str) -> list[str]:
    text = markdown_to_newspic_text(body_text)
    units: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        block = block.strip()
        if not block:
            continue
        flat = re.sub(r"\s+", " ", block)
        if _HASHTAG_BLOCK.fullmatch(flat):
            continue
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        non_tag = [ln for ln in lines if not _HASHTAG_BLOCK.fullmatch(ln)]
        if len(non_tag) > 1 and all(len(ln) <= 48 for ln in non_tag):
            units.extend(non_tag)
        elif non_tag:
            units.append("\n".join(non_tag))
    return units


def validate_tietu(bundle: TieTuBundle) -> list[CheckItem]:
    items: list[CheckItem] = []
    items.extend(_title_checks(bundle.title, "tietu", "贴图"))
    n = len(bundle.images)
    if n < 1:
        items.append(CheckItem("error", "tietu", "no_images", "贴图版没有图片"))
        return items
    if n > MAX_NEWSPIC_IMAGES:
        items.append(
            CheckItem(
                "error",
                "tietu",
                "too_many_images",
                f"贴图超过 {MAX_NEWSPIC_IMAGES} 张（当前 {n}）",
            )
        )
    for i, img in enumerate(bundle.images[:MAX_NEWSPIC_IMAGES], 1):
        items.extend(_check_image_file(img, scope="tietu", label=f"贴图{i:02d}"))

    content = markdown_to_newspic_text(bundle.body_text)
    if not content.strip():
        items.append(CheckItem("error", "tietu", "body_empty", "贴图文案为空"))
    else:
        units = _tietu_caption_units(bundle.body_text)
        if len(units) > 1 and len(units) != n:
            items.append(
                CheckItem(
                    "warning",
                    "tietu",
                    "one_line_per_image",
                    f"贴图「一图一句」未对齐：文案单元 {len(units)}，图片 {n} 张",
                )
            )
        if re.search(r"#[^\s#]+", content):
            items.append(
                CheckItem(
                    "warning",
                    "tietu",
                    "hashtag_plain",
                    "文案含 #话题，API 不会自动挂话题，需后台手动添加",
                )
            )
    return items


def validate_api(client: WeChatClient) -> list[CheckItem]:
    items: list[CheckItem] = []
    try:
        client.get_access_token()
    except WeChatAPIError as exc:
        msg = str(exc)
        if exc.errcode == 40164:
            msg = f"IP 不在白名单（40164）: {exc}"
        items.append(CheckItem("error", "api", "api_auth", msg))
    except (OSError, ValueError) as exc:
        items.append(CheckItem("error", "api", "api_network", f"无法连接微信 API: {exc}"))
    return items


def validate_package(
    pkg: MaterialPackage,
    *,
    mode: str = "both",
    client: Optional[WeChatClient] = None,
    check_api: bool = False,
) -> ValidationReport:
    """校验素材；check_api=True 时顺带打 token。"""
    report = ValidationReport()
    mode = (mode or "both").strip().lower()
    if mode in {"all", "全部"}:
        mode = "both"
    if mode in {"news", "文章", "文章版", "long"}:
        mode = "article"
    if mode in {"newspic", "贴图", "贴图版", "pic"}:
        mode = "tietu"

    want_article = mode in {"both", "article"}
    want_tietu = mode in {"both", "tietu"}

    if want_article and pkg.article is None and mode == "article":
        report.extend(
            [
                CheckItem(
                    "error",
                    "package",
                    "no_article",
                    "未找到文章版（需文章稿 + 横版封面）",
                )
            ]
        )
    if want_tietu and pkg.tietu is None and mode == "tietu":
        report.extend(
            [CheckItem("error", "package", "no_tietu", "未找到贴图版")]
        )
    if want_article and want_tietu and pkg.article is None and pkg.tietu is None:
        report.extend(
            [
                CheckItem(
                    "error",
                    "package",
                    "empty_package",
                    "未找到可发布的文章版或贴图版",
                )
            ]
        )

    if want_article and pkg.article is not None:
        report.extend(validate_article(pkg.article))
    if want_tietu and pkg.tietu is not None:
        report.extend(validate_tietu(pkg.tietu))

    if check_api and client is not None:
        report.extend(validate_api(client))

    return report

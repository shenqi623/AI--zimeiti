from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from wechat_mp_publisher.core.article_dir import (
    ArticleBundle,
    MaterialPackage,
    TieTuBundle,
    load_article_dir,
    load_material_package,
)
from wechat_mp_publisher.core.client import WeChatClient
from wechat_mp_publisher.core.config import AppConfig, load_config
from wechat_mp_publisher.core.content import (
    extract_digest_from_markdown,
    markdown_to_newspic_text,
    rewrite_images,
    strip_leading_h1,
)


@dataclass
class DraftResult:
    ok: bool
    message: str
    kind: str = ""  # news | newspic
    media_id: str = ""
    title: str = ""
    thumb_media_id: str = ""
    image_media_ids: list[str] = field(default_factory=list)
    draft_count: Optional[int] = None


@dataclass
class PackageDraftResult:
    ok: bool
    message: str
    package_root: str = ""
    article: Optional[DraftResult] = None
    tietu: Optional[DraftResult] = None
    draft_count: Optional[int] = None


def create_draft_from_dir(
    client: WeChatClient,
    article_dir: Path,
    *,
    cfg: Optional[AppConfig] = None,
    author: Optional[str] = None,
    digest: Optional[str] = None,
    content_source_url: str = "",
) -> DraftResult:
    cfg = cfg or load_config()
    bundle = load_article_dir(article_dir, cfg)
    return create_article_draft(
        client,
        bundle,
        cfg=cfg,
        author=author,
        digest=digest,
        content_source_url=content_source_url,
    )


def create_article_draft(
    client: WeChatClient,
    bundle: ArticleBundle,
    *,
    cfg: Optional[AppConfig] = None,
    author: Optional[str] = None,
    digest: Optional[str] = None,
    content_source_url: str = "",
) -> DraftResult:
    cfg = cfg or AppConfig()
    title = bundle.title.strip()
    if not title:
        return DraftResult(ok=False, message="文章标题为空", kind="news")
    if len(title) > 32:
        return DraftResult(
            ok=False,
            message=f"文章标题超过 32 字（当前 {len(title)} 字）: {title}",
            kind="news",
            title=title,
        )

    body = strip_leading_h1(bundle.body_text, title, bundle.content_format)
    content_html = rewrite_images(
        body,
        fmt=bundle.content_format,
        base_dir=bundle.directory,
        upload=client.upload_content_image,
    )
    if not content_html.strip():
        return DraftResult(ok=False, message="文章正文为空", kind="news", title=title)

    final_digest = digest if digest is not None else cfg.digest
    if not final_digest and bundle.content_format == "markdown":
        final_digest = extract_digest_from_markdown(bundle.body_text)

    thumb_media_id = client.upload_permanent_image(bundle.cover_image)
    media_id = client.draft_add_news(
        title=title,
        content_html=content_html,
        thumb_media_id=thumb_media_id,
        author=(author if author is not None else cfg.author) or "",
        digest=final_digest or "",
        content_source_url=content_source_url or "",
        need_open_comment=1 if cfg.need_open_comment else 0,
        only_fans_can_comment=1 if cfg.only_fans_can_comment else 0,
    )
    count = client.draft_count()
    return DraftResult(
        ok=True,
        message="文章草稿已创建（图文 news，未声明原创）",
        kind="news",
        media_id=media_id,
        title=title,
        thumb_media_id=thumb_media_id,
        draft_count=count,
    )


# 兼容旧名
create_draft_from_bundle = create_article_draft


def create_tietu_draft(
    client: WeChatClient,
    bundle: TieTuBundle,
    *,
    cfg: Optional[AppConfig] = None,
) -> DraftResult:
    cfg = cfg or AppConfig()
    title = bundle.title.strip()
    if not title:
        return DraftResult(ok=False, message="贴图标题为空", kind="newspic")
    if len(title) > 32:
        return DraftResult(
            ok=False,
            message=f"贴图标题超过 32 字（当前 {len(title)} 字）: {title}",
            kind="newspic",
            title=title,
        )
    if not bundle.images:
        return DraftResult(ok=False, message="贴图版没有图片", kind="newspic", title=title)

    content_text = markdown_to_newspic_text(bundle.body_text)
    if not content_text:
        return DraftResult(ok=False, message="贴图文案为空", kind="newspic", title=title)

    image_media_ids: list[str] = []
    for img in bundle.images:
        image_media_ids.append(client.upload_permanent_image(img))

    media_id = client.draft_add_newspic(
        title=title,
        content_text=content_text,
        image_media_ids=image_media_ids,
        need_open_comment=1 if cfg.need_open_comment else 0,
        only_fans_can_comment=1 if cfg.only_fans_can_comment else 0,
    )
    count = client.draft_count()
    return DraftResult(
        ok=True,
        message=f"贴图草稿已创建（图片消息 newspic，{len(image_media_ids)} 张，未声明原创）",
        kind="newspic",
        media_id=media_id,
        title=title,
        thumb_media_id=image_media_ids[0],
        image_media_ids=image_media_ids,
        draft_count=count,
    )


def create_drafts_from_package(
    client: WeChatClient,
    folder: Path,
    *,
    cfg: Optional[AppConfig] = None,
    mode: str = "both",
    author: Optional[str] = None,
    digest: Optional[str] = None,
    content_source_url: str = "",
) -> PackageDraftResult:
    """
    mode:
      - both: 文章 + 贴图（缺哪个就跳过哪个）
      - article: 仅文章版
      - tietu: 仅贴图版
    """
    cfg = cfg or load_config()
    mode = (mode or "both").strip().lower()
    if mode in {"all", "全部"}:
        mode = "both"
    if mode in {"news", "文章", "文章版", "long"}:
        mode = "article"
    if mode in {"newspic", "贴图", "贴图版", "pic"}:
        mode = "tietu"
    if mode not in {"both", "article", "tietu"}:
        return PackageDraftResult(ok=False, message=f"未知 mode: {mode}（可用 both/article/tietu）")

    pkg = load_material_package(folder, cfg)
    article_result: Optional[DraftResult] = None
    tietu_result: Optional[DraftResult] = None
    errors: list[str] = []

    want_article = mode in {"both", "article"}
    want_tietu = mode in {"both", "tietu"}

    if want_article:
        if pkg.article is None:
            article_hint = ""
            article_dir = pkg.package_root / "文章版"
            if article_dir.is_dir():
                article_hint = (
                    "（已有「文章版」目录但未识别到封面/正文；"
                    "请确认有文章稿.md，以及横版封面/封面横版，可放在「封面与配图」）"
                )
            if mode == "article":
                return PackageDraftResult(
                    ok=False,
                    message=f"未找到文章版{article_hint}",
                    package_root=str(pkg.package_root),
                )
            errors.append(f"文章: 未找到可发布内容{article_hint}")
        else:
            article_result = create_article_draft(
                client,
                pkg.article,
                cfg=cfg,
                author=author,
                digest=digest,
                content_source_url=content_source_url,
            )
            if not article_result.ok:
                errors.append(f"文章: {article_result.message}")

    if want_tietu:
        if pkg.tietu is None:
            if mode == "tietu":
                return PackageDraftResult(
                    ok=False,
                    message="未找到贴图版",
                    package_root=str(pkg.package_root),
                )
        else:
            tietu_result = create_tietu_draft(client, pkg.tietu, cfg=cfg)
            if not tietu_result.ok:
                errors.append(f"贴图: {tietu_result.message}")

    if want_article and article_result is None and want_tietu and tietu_result is None:
        return PackageDraftResult(
            ok=False,
            message="未找到可发布的文章版或贴图版",
            package_root=str(pkg.package_root),
        )

    ok_any = bool(
        (article_result and article_result.ok) or (tietu_result and tietu_result.ok)
    )
    count = client.draft_count()
    if ok_any and not errors:
        msg = "草稿创建完成"
    elif ok_any:
        msg = "部分成功: " + "；".join(errors)
    else:
        msg = "全部失败: " + ("；".join(errors) if errors else "无结果")

    return PackageDraftResult(
        ok=ok_any,
        message=msg,
        package_root=str(pkg.package_root),
        article=article_result,
        tietu=tietu_result,
        draft_count=count,
    )

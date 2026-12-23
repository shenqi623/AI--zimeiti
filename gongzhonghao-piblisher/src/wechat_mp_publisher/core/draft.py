from __future__ import annotations

from .storage import database, submission
from publisher_store import digest as content_key, record
import hashlib
import json
import httpx
from wechat_mp_publisher.core.client import WeChatAPIError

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
from wechat_mp_publisher.core.validate import validate_package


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
    warnings: list[str] = field(default_factory=list)
    validation_errors: list[str] = field(default_factory=list)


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


def _count(client):
    try:
        return client.draft_count()
    except (httpx.HTTPError, OSError, WeChatAPIError, ValueError, KeyError):
        return None


def _saved_draft(client: WeChatClient, key, title, kind):
    """本地任务库命中后，必须向微信确认草稿仍在；否则作废并允许重建。"""
    with database() as db:
        row = db.execute(
            "SELECT * FROM tasks WHERE platform=? AND account=? AND item=?", key
        ).fetchone()
    if not row or row["status"] == "failed":
        return None
    if row["status"] != "submitted":
        return DraftResult(
            False, f"任务 #{row['id']} 待核对，已暂停创建", kind, title=title
        )
    details = json.loads(row["details"] or "{}")
    media_id = str(details.get("media_id") or "")
    if not media_id:
        with database() as db:
            record(db, key, title, "failed", {**details, "reason": "missing_media_id"})
        return None
    try:
        exists = client.draft_exists(media_id)
    except (httpx.HTTPError, OSError, WeChatAPIError, ValueError, KeyError):
        # 校验失败时不盲目复用，避免草稿箱已空却显示成功
        with database() as db:
            record(
                db,
                key,
                title,
                "failed",
                {**details, "reason": "remote_verify_failed"},
            )
        return None
    if not exists:
        with database() as db:
            record(
                db,
                key,
                title,
                "failed",
                {**details, "reason": "remote_missing"},
            )
        return None
    return DraftResult(
        True,
        "已创建，复用原草稿（微信侧仍存在）",
        kind,
        title=title,
        media_id=media_id,
        thumb_media_id=details.get("thumb_media_id", ""),
        image_media_ids=details.get("image_media_ids", []),
    )


def _add_once(key, add, **kwargs):
    with submission(key, kwargs["title"]) as finish:
        try:
            media_id = add(**kwargs)
        except WeChatAPIError as exc:
            if exc.errcode > 0:
                finish("failed", errcode=exc.errcode)
            raise
        images = kwargs.get("image_media_ids", [])
        finish("submitted", media_id=media_id, image_media_ids=images,
               thumb_media_id=kwargs.get("thumb_media_id") or images[0])
        return media_id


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
    def fingerprint(path):
        return "https://local.invalid/" + hashlib.sha256(path.read_bytes()).hexdigest()

    preview = rewrite_images(body, fmt=bundle.content_format, base_dir=bundle.directory, upload=fingerprint)
    key = ("wechat_article", client.credentials.app_id,
           content_key(title, preview, fingerprint(bundle.cover_image),
                  cfg.author if author is None else author, cfg.digest if digest is None else digest,
                  content_source_url, cfg.need_open_comment, cfg.only_fans_can_comment))
    cached = _saved_draft(client, key, title, "news")
    if cached:
        return cached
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
    media_id = _add_once(key, client.draft_add_news,
        title=title,
        content_html=content_html,
        thumb_media_id=thumb_media_id,
        author=(author if author is not None else cfg.author) or "",
        digest=final_digest or "",
        content_source_url=content_source_url or "",
        need_open_comment=1 if cfg.need_open_comment else 0,
        only_fans_can_comment=1 if cfg.only_fans_can_comment else 0,
    )
    return DraftResult(
        ok=True,
        message="文章草稿已创建（图文 news，未声明原创）",
        kind="news",
        media_id=media_id,
        title=title,
        thumb_media_id=thumb_media_id,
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

    key = ("wechat_tietu", client.credentials.app_id,
           content_key(title, content_text, [hashlib.sha256(p.read_bytes()).hexdigest() for p in bundle.images],
                       cfg.need_open_comment, cfg.only_fans_can_comment))
    cached = _saved_draft(client, key, title, "newspic")
    if cached:
        return cached
    image_media_ids: list[str] = []
    for img in bundle.images:
        image_media_ids.append(client.upload_permanent_image(img))

    media_id = _add_once(key, client.draft_add_newspic,
        title=title,
        content_text=content_text,
        image_media_ids=image_media_ids,
        need_open_comment=1 if cfg.need_open_comment else 0,
        only_fans_can_comment=1 if cfg.only_fans_can_comment else 0,
    )
    return DraftResult(
        ok=True,
        message=f"贴图草稿已创建（图片消息 newspic，{len(image_media_ids)} 张，未声明原创）",
        kind="newspic",
        media_id=media_id,
        title=title,
        thumb_media_id=image_media_ids[0],
        image_media_ids=image_media_ids,
    )


def _attempt(kind, create, *args, **kwargs):
    try:
        return create(*args, **kwargs)
    except (httpx.HTTPError, OSError, RuntimeError, ValueError, KeyError) as exc:
        # HTTP errors may include an access token in the URL.
        message = type(exc).__name__ if isinstance(exc, httpx.HTTPError) else str(exc)
        return DraftResult(False, message, kind)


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

    report = validate_package(pkg, mode=mode, client=None, check_api=False)
    warn_msgs = [i.message for i in report.warnings]
    validation_error_msgs = [f"[{i.scope}] {i.message}" for i in report.errors]

    article_blocked = bool(
        want_article and pkg.article is not None and report.errors_for("article")
    )
    if article_blocked:
        article_result = DraftResult(
            False,
            "前置校验未通过: "
            + "；".join(i.message for i in report.errors_for("article")),
            "news",
            title=pkg.article.title,
        )
        errors.append(f"文章: {article_result.message}")

    tietu_blocked = bool(
        want_tietu and pkg.tietu is not None and report.errors_for("tietu")
    )
    if tietu_blocked:
        tietu_result = DraftResult(
            False,
            "前置校验未通过: "
            + "；".join(i.message for i in report.errors_for("tietu")),
            "newspic",
            title=pkg.tietu.title,
        )
        errors.append(f"贴图: {tietu_result.message}")

    need_upload = (
        (want_article and pkg.article is not None and not article_blocked)
        or (want_tietu and pkg.tietu is not None and not tietu_blocked)
    )
    if need_upload:
        from wechat_mp_publisher.core.validate import validate_api

        api_items = validate_api(client)
        if api_items:
            api_msg = "；".join(i.message for i in api_items)
            validation_error_msgs.extend(f"[api] {i.message}" for i in api_items)
            if want_article and pkg.article is not None and not article_blocked:
                article_blocked = True
                article_result = DraftResult(
                    False,
                    f"前置校验未通过: {api_msg}",
                    "news",
                    title=pkg.article.title,
                )
                errors.append(f"文章: {article_result.message}")
            if want_tietu and pkg.tietu is not None and not tietu_blocked:
                tietu_blocked = True
                tietu_result = DraftResult(
                    False,
                    f"前置校验未通过: {api_msg}",
                    "newspic",
                    title=pkg.tietu.title,
                )
                errors.append(f"贴图: {tietu_result.message}")
            need_upload = False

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
                    warnings=warn_msgs,
                    validation_errors=validation_error_msgs,
                )
            if article_dir.is_dir():
                errors.append(f"文章: 未找到可发布内容{article_hint}")
        elif not article_blocked:
            article_result = _attempt(
                "news",
                create_article_draft,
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
                    warnings=warn_msgs,
                    validation_errors=validation_error_msgs,
                )
        elif not tietu_blocked:
            tietu_result = _attempt(
                "newspic", create_tietu_draft, client, pkg.tietu, cfg=cfg
            )
            if not tietu_result.ok:
                errors.append(f"贴图: {tietu_result.message}")

    if want_article and article_result is None and want_tietu and tietu_result is None:
        return PackageDraftResult(
            ok=False,
            message="未找到可发布的文章版或贴图版",
            package_root=str(pkg.package_root),
            warnings=warn_msgs,
            validation_errors=validation_error_msgs,
        )

    ok_any = bool(
        (article_result and article_result.ok) or (tietu_result and tietu_result.ok)
    )
    count = _count(client)
    if ok_any and not errors:
        msg = "草稿创建完成"
    elif ok_any:
        msg = "部分成功: " + "；".join(errors)
    else:
        msg = "全部失败: " + ("；".join(errors) if errors else "无结果")

    if count is None:
        msg += "（草稿总数暂不可用）"
    return PackageDraftResult(
        ok=ok_any and not errors,
        message=msg,
        package_root=str(pkg.package_root),
        article=article_result,
        tietu=tietu_result,
        draft_count=count,
        warnings=warn_msgs,
        validation_errors=validation_error_msgs,
    )

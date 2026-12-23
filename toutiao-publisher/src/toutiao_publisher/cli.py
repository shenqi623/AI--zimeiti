from __future__ import annotations

from toutiao_publisher.core.article_status import parse_iso, now_cn

import json
from pathlib import Path
from typing import Optional

import typer
from rich import print as rprint

from toutiao_publisher.core.article_dir import ArticleBundle, load_article_dir
from toutiao_publisher.core.article_status import (
    STATUS_FILENAME,
    check_first_publish_wait,
    load_status,
    mark_toutiao_published,
)
from toutiao_publisher.core.baijiahao import publish_article_dir as bjh_publish
from toutiao_publisher.core.batch import (
    BatchFatalError,
    BatchMode,
    BatchSkipError,
    classify_exception,
    parse_jobs,
    run_batch,
)
from toutiao_publisher.core.comment import (
    CommentPublisher,
    is_public_content_url,
    load_urls_from_file,
    normalize_comment_urls,
)
from toutiao_publisher.core.comment_after import run_comment_after_publish
from toutiao_publisher.core.paths import default_data_dir
from toutiao_publisher.core.config import (
    AppConfig,
    BaijiahaoConfig,
    config_path,
    load_config,
    resolve_comment_text,
    save_config,
)
from toutiao_publisher.core.long_publish import (
    LONG_PUBLISH_JSON,
    extract_article_id,
    is_public_article_url,
    load_long_publish,
    save_long_publish,
)
from toutiao_publisher.core.publisher import ToutiaoPublisher
from toutiao_publisher.core.weitoutiao import WeitoutiaoPublisher
from toutiao_publisher.core.wtt_publish import WTT_PUBLISH_JSON, save_wtt_publish
from toutiao_publisher.models import ArticlePayload, PublishMode

app = typer.Typer(
    name="toutiao",
    help="头条长文 + 微头条 + 百家号。文章包含「长文」「微头条」目录。",
    add_completion=False,
    no_args_is_help=True,
)
config_app = typer.Typer(help="项目配置 toutiao.config.toml")
long_app = typer.Typer(help="长文（图文）单独草稿/发布")
wtt_app = typer.Typer(help="微头条单独草稿/发布（可读长文链接绑定）")
both_app = typer.Typer(help="先发长文再发微头条并绑定链接")
batch_app = typer.Typer(help="多包按日期时间排队发布")
comment_app = typer.Typer(help="在已发布作品前台发评论并可置顶")
bjh_app = typer.Typer(help="百家号发布（官方 API，默认校验头条已满 72 小时）")
app.add_typer(config_app, name="config")
app.add_typer(long_app, name="long")
app.add_typer(wtt_app, name="wtt")
app.add_typer(both_app, name="both")
app.add_typer(batch_app, name="batch")
app.add_typer(comment_app, name="comment")
app.add_typer(bjh_app, name="bjh")


def _parse_bool_opt(value: Optional[str]) -> Optional[bool]:
    if value is None:
        return None
    v = value.strip().lower()
    if v in {"1", "true", "yes", "y", "on"}:
        return True
    if v in {"0", "false", "no", "n", "off"}:
        return False
    raise typer.BadParameter("请使用 true/false")


def _strip_leading_title(body: str, title: str, fmt: str) -> str:
    if fmt != "markdown":
        return body
    lines = body.splitlines()
    if not lines:
        return body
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
        heading = lines[i].lstrip("#").strip()
        if heading == title:
            rest = lines[:start] + lines[i + 1 :]
            return "\n".join(rest).lstrip("\n")
    return body


def _build_long_payload(
    article_dir: Path,
    title: Optional[str],
    keep_open: Optional[bool],
    mode: PublishMode,
) -> tuple[ArticlePayload, ArticleBundle]:
    cfg = load_config()
    bundle = load_article_dir(article_dir, cfg, title_override=title)
    if not bundle.has_long or bundle.content_file is None:
        raise typer.BadParameter(
            f"未找到长文目录/正文。纯微头条包请用: toutiao wtt publish -y \"{article_dir}\""
        )
    body = bundle.content_file.read_text(encoding="utf-8")
    body = _strip_leading_title(body, bundle.title, bundle.content_format)
    n_covers = len(bundle.cover_images)
    decls = cfg.to_declarations(n_covers=n_covers)
    # 「头条首发」跟随配置 toutiao_first（可用 config set --toutiao-first false 关闭）
    # 长文绝不自动同步微头条
    decls.sync_weitoutiao = False
    payload = ArticlePayload(
        title=bundle.title,
        content=body,
        content_format=bundle.content_format,
        cover_images=bundle.cover_images,
        article_dir=bundle.directory,
        declarations=decls,
        mode=mode,
        keep_browser_open=cfg.keep_open if keep_open is None else keep_open,
    )
    return payload, bundle


def _print_long_info(payload: ArticlePayload, bundle) -> None:
    info = {
        "title": payload.title,
        "package_root": str(bundle.root_dir),
        "long_dir": str(bundle.directory),
        "content_file": str(bundle.content_file),
        "covers": [str(p) for p in payload.cover_images],
        "declarations": payload.declarations.model_dump(mode="json"),
        "mode": payload.mode.value,
        "sync_weitoutiao": False,
    }
    if bundle.weitoutiao:
        w = bundle.weitoutiao
        info["weitoutiao_ready"] = {
            "body_file": str(w.body_file),
            "images": len(w.images),
            "chars": len(w.body_text),
        }
    rprint(info)


def _save_long_markers(bundle, payload: ArticlePayload, result: dict) -> dict:
    """正式发布后：根目录 publish_status + 长文目录 long_publish（只记标题，不抓链）。"""
    record = save_long_publish(
        bundle.directory,
        title=payload.title,
        url="",
        mode="submitted",
        article_id=None,
    )
    marker = mark_toutiao_published(
        bundle.root_dir,
        title=payload.title,
        mode="submitted",
    )
    result["long_publish"] = str(bundle.directory / LONG_PUBLISH_JSON)
    result["publish_status"] = str(marker)
    result["article_url"] = None
    result["title"] = payload.title
    rprint(f"已写入长文发布记录: {result['long_publish']}（标题，无链接）")
    rprint(
        "[dim]发布不抓前台链；延时评论按标题定位。"
        f"若需绑定微头条再执行：toutiao long mark \"{bundle.root_dir}\" --url <链接>[/dim]"
    )
    rprint(f"已记录提交，确认公开后请执行 toutiao mark: {marker}")
    return result


def _run_long(
    mode: PublishMode,
    article_dir: Path,
    title: Optional[str],
    profile: Optional[Path],
    keep_open: Optional[bool],
    *,
    comment_after: Optional[bool] = None,
    comment_after_minutes: Optional[int] = None,
    force: bool = False,
) -> dict:
    payload, bundle = _build_long_payload(article_dir, title, keep_open, mode)
    _print_long_info(payload, bundle)
    prior = load_status(bundle.root_dir).toutiao
    if mode == PublishMode.PUBLISH and (prior.submitted_at or prior.published_at):
        when = prior.published_at or prior.submitted_at
        if not force:
            raise RuntimeError(
                f"此目录已有头条提交记录（{when}），已阻止重复发布。"
                "若确认要再发一次，请加 --force"
            )
        rprint(
            f"[yellow][force] 已有提交记录（{when}），仍继续发布[/yellow]"
        )
    pub = ToutiaoPublisher(profile_dir=profile)
    result = pub.submit(payload)
    if mode == PublishMode.PUBLISH and result.get("ok"):
        result = _save_long_markers(bundle, payload, result)
        comment = run_comment_after_publish(
            result=result,
            article_dir=bundle.root_dir,
            profile=profile,
            enabled=comment_after,
            minutes=comment_after_minutes,
            prefer_wtt_refresh=False,
        )
        result["comment_after"] = comment
    rprint(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def _run_wtt(
    mode: PublishMode,
    article_dir: Path,
    profile: Optional[Path],
    keep_open: Optional[bool],
    bind_url: Optional[str],
    no_bind: bool,
    *,
    comment_after: Optional[bool] = None,
    comment_after_minutes: Optional[int] = None,
) -> dict:
    cfg = load_config()
    # 允许只有「微头条」目录的文章包
    bundle = load_article_dir(article_dir, cfg, require_long=False)
    if not bundle.weitoutiao:
        raise typer.BadParameter(
            "未找到「微头条」目录或正文。"
            f"期望: {bundle.root_dir / '微头条' / '正文.txt'}"
            f"（也可用 微头条正文.txt）"
        )
    w = bundle.weitoutiao
    record = load_long_publish(bundle.directory) if bundle.has_long else None
    url = (bind_url or "").strip()
    if not url and record and record.has_url():
        url = record.url
    title_for_bind = (record.title if record else "") or bundle.title

    if mode == PublishMode.PUBLISH and not no_bind and not url:
        if not bundle.has_long:
            rprint("[yellow]纯微头条包，无长文可绑定；将仅发布微头条[/yellow]")
            no_bind = True
        else:
            rprint(
                "[yellow]未找到长文链接[/yellow]："
                f"请先 toutiao long publish，或 toutiao long mark --url；"
                f"也可加 --no-bind 仅发微头条。缺少文件: {bundle.directory / LONG_PUBLISH_JSON}"
            )

    info = {
        "mode": mode.value,
        "package_root": str(bundle.root_dir),
        "wtt_body": str(w.body_file),
        "wtt_images": [str(p) for p in w.images],
        "chars": len(w.body_text),
        "bind_url": url or None,
        "long_record": (
            str(bundle.directory / LONG_PUBLISH_JSON) if bundle.has_long else None
        ),
    }
    rprint(info)

    keep = cfg.keep_open if keep_open is None else keep_open
    pub = WeitoutiaoPublisher(profile_dir=profile)
    result = pub.submit(
        body=w.body_text,
        images=w.images,
        mode=mode,
        bind_url="" if no_bind else url,
        bind_title=title_for_bind,
        bind_in_comment=not no_bind and bool(url),
        keep_browser_open=keep,
        # 「头条首发」跟随配置
        toutiao_first=bool(cfg.toutiao_first),
    )
    if mode == PublishMode.PUBLISH and result.get("ok"):
        # 微头条无标题：写入正文指纹，供延时评论定位（不抓前台链）
        try:
            wtt_rec = save_wtt_publish(
                w.directory, body=w.body_text, mode="publish"
            )
            result["wtt_publish"] = str(w.directory / WTT_PUBLISH_JSON)
            result["wtt_fingerprint"] = {
                "head": wtt_rec.head,
                "mid": wtt_rec.mid,
                "tail": wtt_rec.tail,
                "chars": wtt_rec.chars,
            }
            rprint(f"已写入微头条正文指纹: {result['wtt_publish']}")
        except Exception as e:
            rprint(f"[yellow]写入微头条指纹失败（延时评论可能无法定位）: {e}[/yellow]")
        comment = run_comment_after_publish(
            result=result,
            article_dir=bundle.root_dir,
            profile=profile,
            enabled=comment_after,
            minutes=comment_after_minutes,
            prefer_wtt_refresh=True,
            cfg=cfg,
        )
        result["comment_after"] = comment
    rprint(json.dumps(result, ensure_ascii=False, indent=2))
    return result


# ---------- config ----------


@config_app.command("show")
def config_show() -> None:
    cfg = load_config()
    rprint(f"配置文件: {config_path()}")
    dumped = cfg.model_dump()
    if dumped.get("baijiahao", {}).get("app_token"):
        dumped["baijiahao"]["app_token"] = "***"
    rprint(dumped)


@config_app.command("init")
def config_init(
    force: bool = typer.Option(False, "--force", help="已存在时覆盖"),
) -> None:
    path = config_path()
    if path.exists() and not force:
        rprint(f"已存在: {path}")
        raise typer.Exit(0)
    old = load_config() if path.exists() else AppConfig()
    cfg = AppConfig()
    if force and old.baijiahao.app_id:
        cfg.baijiahao = old.baijiahao
    path = save_config(cfg)
    rprint(f"已写入: {path}")


@config_app.command("set")
def config_set(
    cover_mode: Optional[str] = typer.Option(None, "--cover-mode"),
    ad: Optional[str] = typer.Option(None, "--ad"),
    toutiao_first: Optional[str] = typer.Option(None, "--toutiao-first"),
    sync_weitoutiao: Optional[str] = typer.Option(None, "--sync-weitoutiao"),
    work_claims: Optional[str] = typer.Option(None, "--work-claims"),
    keep_open: Optional[str] = typer.Option(None, "--keep-open"),
    browser_proxy: Optional[str] = typer.Option(
        None,
        "--browser-proxy",
        help='浏览器代理：direct=强制直连；system=跟系统；或 http://host:port',
    ),
    comment_text: Optional[str] = typer.Option(
        None, "--comment-text", help="默认评论正文（写入配置）"
    ),
    comment_text_file: Optional[str] = typer.Option(
        None,
        "--comment-text-file",
        help="默认评论文件路径（相对项目根；每次 post 重新读取）",
    ),
    comment_after_publish: Optional[str] = typer.Option(
        None,
        "--comment-after-publish",
        help="正式发布后是否延时自动评论：true/false",
    ),
    comment_after_publish_minutes: Optional[int] = typer.Option(
        None,
        "--comment-after-publish-minutes",
        help="发布后等待多少分钟再评论（1～120）",
    ),
    bjh_app_id: Optional[str] = typer.Option(None, "--bjh-app-id"),
    bjh_app_token: Optional[str] = typer.Option(None, "--bjh-app-token"),
    bjh_wait_hours: Optional[int] = typer.Option(None, "--bjh-wait-hours"),
    bjh_origin_template: Optional[str] = typer.Option(None, "--bjh-origin-template"),
) -> None:
    cfg = load_config()
    data = cfg.model_dump()
    if cover_mode is not None:
        data["cover_mode"] = cover_mode
    if ad is not None:
        data["ad"] = _parse_bool_opt(ad)
    if toutiao_first is not None:
        data["toutiao_first"] = _parse_bool_opt(toutiao_first)
    if sync_weitoutiao is not None:
        data["sync_weitoutiao"] = _parse_bool_opt(sync_weitoutiao)
    if work_claims is not None:
        data["work_claims"] = [x.strip() for x in work_claims.split(",") if x.strip()]
    if keep_open is not None:
        data["keep_open"] = bool(_parse_bool_opt(keep_open))
    if browser_proxy is not None:
        data["browser_proxy"] = browser_proxy.strip()
    if comment_text is not None:
        data["comment_text"] = comment_text
    if comment_text_file is not None:
        data["comment_text_file"] = comment_text_file
    if comment_after_publish is not None:
        data["comment_after_publish"] = _parse_bool_opt(comment_after_publish)
    if comment_after_publish_minutes is not None:
        data["comment_after_publish_minutes"] = max(
            1, min(120, int(comment_after_publish_minutes))
        )
    bjh = data.setdefault("baijiahao", BaijiahaoConfig().model_dump())
    if bjh_app_id is not None:
        bjh["app_id"] = bjh_app_id
    if bjh_app_token is not None:
        bjh["app_token"] = bjh_app_token
    if bjh_wait_hours is not None:
        bjh["first_publish_wait_hours"] = bjh_wait_hours
    if bjh_origin_template is not None:
        bjh["origin_url_template"] = bjh_origin_template
    path = save_config(AppConfig.model_validate(data))
    rprint(f"已更新: {path}")


# ---------- login / status ----------


@app.command("login")
def login_cmd(
    timeout: int = typer.Option(300),
    profile: Optional[Path] = typer.Option(None),
) -> None:
    pub = ToutiaoPublisher(profile_dir=profile)
    status = pub.login(timeout_sec=timeout)
    rprint(status.model_dump())
    raise typer.Exit(code=0 if status.logged_in else 1)


@app.command("status")
def status_cmd(profile: Optional[Path] = typer.Option(None)) -> None:
    pub = ToutiaoPublisher(profile_dir=profile)
    status = pub.status()
    rprint(status.model_dump())
    raise typer.Exit(code=0 if status.logged_in else 1)


# ---------- long ----------


@long_app.command("draft")
def long_draft_cmd(
    article_dir: Path = typer.Argument(..., help="文章包根目录或「长文」目录"),
    title: Optional[str] = typer.Option(None, "--title", "-t"),
    profile: Optional[Path] = typer.Option(None),
    keep_open: Optional[bool] = typer.Option(None, "--keep-open/--no-keep-open"),
) -> None:
    """只填长文草稿，不写发布记录。"""
    _run_long(PublishMode.DRAFT, article_dir, title, profile, keep_open)


@long_app.command("publish")
def long_publish_cmd(
    article_dir: Path = typer.Argument(..., help="文章包根目录或「长文」目录"),
    title: Optional[str] = typer.Option(None, "--title", "-t"),
    profile: Optional[Path] = typer.Option(None),
    keep_open: Optional[bool] = typer.Option(None, "--keep-open/--no-keep-open"),
    yes: bool = typer.Option(False, "--yes", "-y", help="确认正式发布"),
    force: bool = typer.Option(
        False, "--force", help="已有提交记录时仍允许再发（默认拦截防重复）"
    ),
    comment_after: Optional[bool] = typer.Option(
        None,
        "--comment-after/--no-comment-after",
        help="发布成功后延时自动评论；默认跟配置",
    ),
    comment_after_minutes: Optional[int] = typer.Option(
        None, "--comment-after-minutes", help="延时分钟数"
    ),
) -> None:
    """发布长文；成功后在「长文」目录写入 long_publish.json（标题+日期，不抓链）。"""
    if not yes:
        raise typer.BadParameter("正式发布必须加 --yes 确认")
    _run_long(
        PublishMode.PUBLISH,
        article_dir,
        title,
        profile,
        keep_open,
        comment_after=comment_after,
        comment_after_minutes=comment_after_minutes,
        force=force,
    )


@long_app.command("mark")
def long_mark_cmd(
    article_dir: Path = typer.Argument(..., help="文章包根目录或「长文」目录"),
    url: str = typer.Option(..., "--url", help="已发布长文的可访问链接"),
    title: Optional[str] = typer.Option(None, "--title", "-t"),
) -> None:
    """长文已手动发布时：补写 long_publish.json，供微头条绑定。"""
    cfg = load_config()
    bundle = load_article_dir(article_dir, cfg, title_override=title)
    if not url.startswith("http"):
        raise typer.BadParameter("url 必须以 http 开头")
    record = save_long_publish(
        bundle.directory,
        title=bundle.title,
        url=url,
        mode="manual",
        article_id=extract_article_id(url),
    )
    mark_toutiao_published(bundle.root_dir, title=bundle.title, mode="manual")
    rprint(f"已写入: {bundle.directory / LONG_PUBLISH_JSON}")
    rprint(record.model_dump())


@long_app.command("show")
def long_show_cmd(
    article_dir: Path = typer.Argument(..., help="文章包根目录或「长文」目录"),
) -> None:
    """查看长文发布记录。"""
    cfg = load_config()
    bundle = load_article_dir(article_dir, cfg)
    record = load_long_publish(bundle.directory)
    path = bundle.directory / LONG_PUBLISH_JSON
    if not record:
        rprint({"ok": False, "path": str(path), "message": "尚无长文发布记录"})
        raise typer.Exit(1)
    rprint({"ok": True, "path": str(path), "record": record.model_dump()})


# ---------- wtt ----------


@wtt_app.command("draft")
def wtt_draft_cmd(
    article_dir: Path = typer.Argument(..., help="文章包根目录"),
    profile: Optional[Path] = typer.Option(None),
    keep_open: Optional[bool] = typer.Option(None, "--keep-open/--no-keep-open"),
    bind_url: Optional[str] = typer.Option(None, "--bind-url", help="覆盖长文链接"),
    no_bind: bool = typer.Option(False, "--no-bind", help="不绑定长文"),
) -> None:
    """填写微头条草稿（不发布）。"""
    _run_wtt(PublishMode.DRAFT, article_dir, profile, keep_open, bind_url, no_bind)


@wtt_app.command("publish")
def wtt_publish_cmd(
    article_dir: Path = typer.Argument(..., help="文章包根目录"),
    profile: Optional[Path] = typer.Option(None),
    keep_open: Optional[bool] = typer.Option(None, "--keep-open/--no-keep-open"),
    bind_url: Optional[str] = typer.Option(None, "--bind-url", help="覆盖长文链接"),
    no_bind: bool = typer.Option(False, "--no-bind", help="不绑定长文链接"),
    yes: bool = typer.Option(False, "--yes", "-y", help="确认正式发布"),
    comment_after: Optional[bool] = typer.Option(
        None,
        "--comment-after/--no-comment-after",
        help="发布成功后延时自动评论；默认跟配置",
    ),
    comment_after_minutes: Optional[int] = typer.Option(
        None, "--comment-after-minutes", help="延时分钟数"
    ),
) -> None:
    """发布微头条。支持只有「微头条」目录的包；有长文记录时默认评论区绑定链接。"""
    if not yes:
        raise typer.BadParameter("正式发布必须加 --yes 确认")
    _run_wtt(
        PublishMode.PUBLISH,
        article_dir,
        profile,
        keep_open,
        bind_url,
        no_bind,
        comment_after=comment_after,
        comment_after_minutes=comment_after_minutes,
    )


@wtt_app.command("bind")
def wtt_bind_cmd(
    article_dir: Path = typer.Argument(..., help="文章包根目录"),
    profile: Optional[Path] = typer.Option(None),
    keep_open: Optional[bool] = typer.Option(None, "--keep-open/--no-keep-open"),
    bind_url: Optional[str] = typer.Option(None, "--bind-url", help="覆盖长文链接"),
    wtt_url: Optional[str] = typer.Option(
        None,
        "--wtt-url",
        help="已发布微头条的前台链接（www.toutiao.com/...）；强烈建议传入，避免误进发布页",
    ),
) -> None:
    """在已有微头条的前台评论区补长文链接（不会重新发微头条）。"""
    cfg = load_config()
    bundle = load_article_dir(article_dir, cfg, require_long=False)
    record = load_long_publish(bundle.directory) if bundle.has_long else None
    url = (bind_url or "").strip()
    if not url and record and record.has_url():
        url = record.url
    if not url:
        raise typer.BadParameter(
            f"没有长文链接。请先 long mark/publish，或传 --bind-url。缺少: {bundle.directory / LONG_PUBLISH_JSON}"
        )
    if not is_public_article_url(url):
        raise typer.BadParameter(f"长文链接必须是前台地址，不能是 mp 预览页: {url}")
    title_for_bind = (record.title if record else "") or bundle.title
    keep = cfg.keep_open if keep_open is None else keep_open
    pub = WeitoutiaoPublisher(profile_dir=profile)
    result = pub.bind_long_article_comment(
        bind_url=url,
        bind_title=title_for_bind,
        keep_browser_open=keep,
        weitoutiao_url=(wtt_url or "").strip(),
    )
    rprint(result)
    raise typer.Exit(code=0 if result.get("ok") else 1)

# ---------- both ----------


def _run_both(
    article_dir: Path,
    title: Optional[str],
    profile: Optional[Path],
    keep_open: Optional[bool],
    *,
    comment_after: Optional[bool] = None,
    comment_after_minutes: Optional[int] = None,
    force: bool = False,
) -> dict:
    """先长文后微头条；供 both 命令与 batch 复用。

    适配：仅微头条 → 只发微头条；仅长文 → 只发长文；两者都有 → 先长后微。
    延时评论在整包发布结束后统一做（避免 long/wtt 各等一轮）。
    """
    cfg = load_config()
    bundle = load_article_dir(
        article_dir, cfg, title_override=title, require_long=False
    )

    if not bundle.has_long and bundle.weitoutiao:
        rprint("[yellow]本包无长文，仅发布微头条[/yellow]")
        wtt_result = _run_wtt(
            PublishMode.PUBLISH,
            article_dir,
            profile,
            keep_open,
            bind_url=None,
            no_bind=True,
            comment_after=False,
        )
        ok = bool(wtt_result.get("ok"))
        out = {
            "ok": ok,
            "batch_status": "ok" if ok else "partial",
            "long_ok": None,
            "wtt_ok": ok,
            "message": "仅微头条发布完成" if ok else "仅微头条发布未成功",
            "adapted": "wtt_only",
            "wtt": wtt_result,
        }
        if ok:
            out["comment_after"] = run_comment_after_publish(
                result=out,
                article_dir=bundle.root_dir,
                profile=profile,
                enabled=comment_after,
                minutes=comment_after_minutes,
                prefer_wtt_refresh=True,
                cfg=cfg,
            )
        return out

    if bundle.has_long and not bundle.weitoutiao:
        rprint("[yellow]本包无微头条，仅发布长文[/yellow]")
        long_result = _run_long(
            PublishMode.PUBLISH,
            article_dir,
            title,
            profile,
            keep_open,
            comment_after=False,
            force=force,
        )
        ok = bool(long_result.get("ok"))
        if not ok:
            raise RuntimeError(long_result.get("message") or "长文发布未成功")
        out = {
            "ok": True,
            "batch_status": "ok",
            "long_ok": True,
            "wtt_ok": None,
            "message": "仅长文发布完成",
            "adapted": "long_only",
            "long": long_result,
        }
        out["comment_after"] = run_comment_after_publish(
            result=out,
            article_dir=bundle.root_dir,
            profile=profile,
            enabled=comment_after,
            minutes=comment_after_minutes,
            prefer_wtt_refresh=False,
            cfg=cfg,
        )
        return out

    if not bundle.has_long and not bundle.weitoutiao:
        raise BatchSkipError(f"既无长文也无微头条: {article_dir}")

    rprint("[bold]① 发布长文[/bold]")
    long_result = _run_long(
        PublishMode.PUBLISH,
        article_dir,
        title,
        profile,
        False,
        comment_after=False,
        force=force,
    )
    if not long_result.get("ok"):
        raise RuntimeError(long_result.get("message") or "长文发布未成功")

    bundle = load_article_dir(
        article_dir, cfg, title_override=title, require_long=False
    )
    record = load_long_publish(bundle.directory)
    bind = record.url if record and record.has_url() else ""
    if not bind:
        rprint(
            "[yellow]尚未拿到前台长文链接（多半仍在审核）。[/yellow] "
            "将继续发微头条但不做评论绑定；审核通过后请："
            f"\n  toutiao long mark \"{bundle.root_dir}\" --url <前台链接>"
            f"\n  toutiao wtt bind \"{bundle.root_dir}\""
        )

    rprint("[bold]② 发布微头条" + ("并绑定长文" if bind else "（暂不绑定）") + "[/bold]")
    try:
        wtt_result = _run_wtt(
            PublishMode.PUBLISH,
            article_dir,
            profile,
            keep_open,
            bind_url=bind or None,
            no_bind=not bool(bind),
            comment_after=False,
        )
    except Exception as e:
        kind = classify_exception(e)
        if kind == "fatal":
            raise BatchFatalError(str(e)) from e
        # 长文已成功，微头条内容问题 → 部分成功（batch 可继续）
        partial = {
            "ok": False,
            "batch_status": "partial",
            "long_ok": True,
            "wtt_ok": False,
            "message": f"长文已发布；微头条跳过（内容问题）: {e}",
            "long": long_result,
            "wtt_error": str(e),
        }
        partial["comment_after"] = run_comment_after_publish(
            result=partial,
            article_dir=bundle.root_dir,
            profile=profile,
            enabled=comment_after,
            minutes=comment_after_minutes,
            prefer_wtt_refresh=False,
            cfg=cfg,
        )
        return partial

    out = {
        "ok": bool(wtt_result.get("ok")),
        "batch_status": "ok" if wtt_result.get("ok") else "partial",
        "long_ok": True,
        "wtt_ok": bool(wtt_result.get("ok")),
        "message": "长文+微头条完成" if wtt_result.get("ok") else "长文成功，微头条未完全成功",
        "long": long_result,
        "wtt": wtt_result,
    }
    out["comment_after"] = run_comment_after_publish(
        result=out,
        article_dir=bundle.root_dir,
        profile=profile,
        enabled=comment_after,
        minutes=comment_after_minutes,
        prefer_wtt_refresh=True,
        cfg=cfg,
    )
    return out


@both_app.command("publish")
def both_publish_cmd(
    article_dir: Path = typer.Argument(..., help="文章包根目录"),
    title: Optional[str] = typer.Option(None, "--title", "-t"),
    profile: Optional[Path] = typer.Option(None),
    keep_open: Optional[bool] = typer.Option(None, "--keep-open/--no-keep-open"),
    yes: bool = typer.Option(False, "--yes", "-y", help="确认正式发布"),
    force: bool = typer.Option(
        False, "--force", help="已有提交记录时仍允许再发（默认拦截防重复）"
    ),
    comment_after: Optional[bool] = typer.Option(
        None,
        "--comment-after/--no-comment-after",
        help="整包发完后延时自动评论；默认跟配置",
    ),
    comment_after_minutes: Optional[int] = typer.Option(
        None, "--comment-after-minutes", help="延时分钟数"
    ),
) -> None:
    """先发长文，再发微头条；发布不抓链，延时评论按标题定位。"""
    if not yes:
        raise typer.BadParameter("正式发布必须加 --yes 确认")
    result = _run_both(
        article_dir,
        title,
        profile,
        keep_open,
        comment_after=comment_after,
        comment_after_minutes=comment_after_minutes,
        force=force,
    )
    rprint(json.dumps(result, ensure_ascii=False, indent=2))
    if not result.get("ok") and result.get("batch_status") != "partial":
        raise typer.Exit(1)


# ---------- batch ----------


@batch_app.command("publish")
def batch_publish_cmd(
    items: list[str] = typer.Argument(
        ...,
        help='交替传入：文章包路径 日期时间。例: "D:\\包A" "2026-12-09 14:30" "D:\\包B" "2026-12-09 15:00"',
    ),
    mode: str = typer.Option(
        "both",
        "--mode",
        "-m",
        help="发布模式: both（默认）| long | wtt",
    ),
    profile: Optional[Path] = typer.Option(None),
    yes: bool = typer.Option(False, "--yes", "-y", help="确认正式发布"),
    force: bool = typer.Option(
        False, "--force", help="已有提交记录的包仍允许再发（默认拦截防重复）"
    ),
    comment_after: Optional[bool] = typer.Option(
        None,
        "--comment-after/--no-comment-after",
        help="发布成功后延时自动评论；默认跟配置 comment_after_publish",
    ),
    comment_after_minutes: Optional[int] = typer.Option(
        None,
        "--comment-after-minutes",
        help="延时分钟数（默认跟配置，建议 6～8）",
    ),
) -> None:
    """多包按各自日期时间排队发布。系统错误整批停止；内容错误跳过该包。"""
    if not yes:
        raise typer.BadParameter("正式发布必须加 --yes 确认")

    mode_norm = (mode or "both").strip().lower()
    if mode_norm not in {"both", "long", "wtt"}:
        raise typer.BadParameter("--mode 只能是 both / long / wtt")
    batch_mode: BatchMode = mode_norm  # type: ignore[assignment]
    cfg = load_config()
    do_comment = (
        cfg.comment_after_publish if comment_after is None else comment_after
    )
    delay_min = (
        cfg.comment_after_publish_minutes
        if comment_after_minutes is None
        else comment_after_minutes
    )

    try:
        jobs = parse_jobs(list(items))
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e

    rprint("[bold]批量定时发布队列[/bold]")
    rprint(
        {
            "mode": batch_mode,
            "count": len(jobs),
            "force": force,
            "comment_after": do_comment,
            "comment_after_minutes": delay_min,
        }
    )
    for i, job in enumerate(jobs, 1):
        rprint(
            f"  {i}. {job.path} @ {job.scheduled_at.strftime('%Y-%m-%d %H:%M')}"
        )

    def _wrap_long(path: Path) -> dict:
        try:
            return _run_long(
                PublishMode.PUBLISH,
                path,
                None,
                profile,
                False,
                comment_after=do_comment,
                comment_after_minutes=delay_min,
                force=force,
            )
        except Exception as e:
            kind = classify_exception(e)
            if kind == "skip":
                raise BatchSkipError(str(e)) from e
            raise BatchFatalError(str(e)) from e

    def _wrap_wtt(path: Path) -> dict:
        try:
            return _run_wtt(
                PublishMode.PUBLISH,
                path,
                profile,
                False,
                None,
                False,
                comment_after=do_comment,
                comment_after_minutes=delay_min,
            )
        except Exception as e:
            kind = classify_exception(e)
            if kind == "skip":
                raise BatchSkipError(str(e)) from e
            raise BatchFatalError(str(e)) from e

    def _wrap_both(path: Path) -> dict:
        try:
            return _run_both(
                path,
                None,
                profile,
                False,
                comment_after=do_comment,
                comment_after_minutes=delay_min,
                force=force,
            )
        except BatchFatalError:
            raise
        except BatchSkipError:
            raise
        except Exception as e:
            kind = classify_exception(e)
            if kind == "skip":
                raise BatchSkipError(str(e)) from e
            raise BatchFatalError(str(e)) from e

    _, code = run_batch(
        mode=batch_mode,
        jobs=jobs,
        profile=profile,
        publish_long=_wrap_long,
        publish_wtt=_wrap_wtt,
        publish_both=_wrap_both,
    )
    raise typer.Exit(code)


# ---------- comment ----------


@comment_app.command("post")
def comment_post_cmd(
    article_dir: Optional[Path] = typer.Argument(
        None,
        help="可选：文章包根目录（从 长文/long_publish.json 读前台链接）",
    ),
    url: Optional[str] = typer.Option(
        None,
        "--url",
        help="已发布作品的前台链接（www.toutiao.com/...）；优先于文章包记录",
    ),
    text: Optional[str] = typer.Option(
        None,
        "--text",
        "-t",
        help="评论正文（省略则读配置 comment_text_file / comment_text）",
    ),
    text_file: Optional[Path] = typer.Option(
        None,
        "--text-file",
        "-f",
        help="从文件读取评论正文（UTF-8）；优先于配置默认",
    ),
    pin: bool = typer.Option(
        True,
        "--pin/--no-pin",
        help="评论发出后尝试置顶（需作者身份；默认开启）",
    ),
    profile: Optional[Path] = typer.Option(None),
    keep_open: Optional[bool] = typer.Option(None, "--keep-open/--no-keep-open"),
) -> None:
    """在已发布作品（长文/微头条等）前台详情页发评论，并可置顶。"""
    cfg = load_config()
    try:
        body = resolve_comment_text(cfg, text=text, text_file=text_file)
    except FileNotFoundError as e:
        raise typer.BadParameter(str(e)) from e
    if not body:
        raise typer.BadParameter(
            "评论内容为空。请用 --text / --text-file，"
            "或在 toutiao.config.toml 设置 comment_text / comment_text_file"
        )

    content_url = (url or "").strip()
    if not content_url and article_dir is not None:
        bundle = load_article_dir(article_dir, cfg, require_long=False)
        record = load_long_publish(bundle.directory) if bundle.has_long else None
        if record and record.has_url():
            content_url = record.url
        if not content_url:
            raise typer.BadParameter(
                "文章包无 long_publish.json 链接。请先 long publish/mark，或传 --url"
            )
    if not content_url:
        raise typer.BadParameter("请提供 --url，或传入含 long_publish.json 的文章包路径")
    if not is_public_content_url(content_url):
        raise typer.BadParameter(
            f"必须是前台作品链接（www.toutiao.com/...），不能是后台发布页: {content_url}"
        )

    keep = cfg.keep_open if keep_open is None else keep_open
    source = (
        "--text"
        if text and str(text).strip()
        else (
            f"--text-file={text_file}"
            if text_file is not None
            else (
                f"config:{cfg.comment_text_file}"
                if (cfg.comment_text_file or "").strip()
                else "config:comment_text"
            )
        )
    )
    rprint(
        {
            "url": content_url,
            "chars": len(body),
            "pin": pin,
            "source": source,
            "preview": body[:80] + ("…" if len(body) > 80 else ""),
        }
    )
    pub = CommentPublisher(profile_dir=profile)
    result = pub.post(
        content_url=content_url,
        text=body,
        pin=pin,
        keep_browser_open=keep,
    )
    rprint(json.dumps(result, ensure_ascii=False, indent=2))
    raise typer.Exit(code=0 if result.get("ok") else 1)


@comment_app.command("batch")
def comment_batch_cmd(
    urls_arg: Optional[list[str]] = typer.Argument(
        None,
        help="多个前台作品链接（可与 --url / --url-file 混用）",
    ),
    url: Optional[list[str]] = typer.Option(
        None,
        "--url",
        help="前台作品链接，可重复多次",
    ),
    url_file: Optional[Path] = typer.Option(
        None,
        "--url-file",
        "-U",
        help="链接列表文件（每行一个 URL；# 开头为注释）",
    ),
    text: Optional[str] = typer.Option(
        None,
        "--text",
        "-t",
        help="评论正文（省略则读配置默认）",
    ),
    text_file: Optional[Path] = typer.Option(
        None,
        "--text-file",
        "-f",
        help="从文件读取评论正文",
    ),
    pin: bool = typer.Option(
        True,
        "--pin/--no-pin",
        help="每条评论发出后尝试置顶（默认开启）",
    ),
    sort_urls: bool = typer.Option(
        True,
        "--sort/--no-sort",
        help="按链接字符串排序后依次执行（默认开启）",
    ),
    profile: Optional[Path] = typer.Option(None),
    keep_open: Optional[bool] = typer.Option(
        None,
        "--keep-open/--no-keep-open",
        help="全部跑完后是否保持浏览器；默认 false 以免卡住队列",
    ),
) -> None:
    """对多个已发布作品依次发同一条评论（默认按链接排序）。"""
    cfg = load_config()
    try:
        body = resolve_comment_text(cfg, text=text, text_file=text_file)
    except FileNotFoundError as e:
        raise typer.BadParameter(str(e)) from e
    if not body:
        raise typer.BadParameter(
            "评论内容为空。请用 --text / --text-file，"
            "或在 toutiao.config.toml 设置 comment_text / comment_text_file"
        )

    raw_urls: list[str] = []
    if urls_arg:
        raw_urls.extend(urls_arg)
    if url:
        raw_urls.extend(url)
    if url_file is not None:
        if not url_file.is_file():
            raise typer.BadParameter(f"链接文件不存在: {url_file}")
        raw_urls.extend(load_urls_from_file(url_file))
    if not raw_urls:
        raise typer.BadParameter(
            "请提供至少一个链接：位置参数、--url 或 --url-file"
        )

    try:
        ordered = normalize_comment_urls(raw_urls, sort_urls=sort_urls)
    except ValueError as e:
        raise typer.BadParameter(str(e)) from e

    # 批量默认不 keep-open，避免卡在中途
    keep = False if keep_open is None else keep_open
    rprint(
        {
            "count": len(ordered),
            "sorted": sort_urls,
            "pin": pin,
            "chars": len(body),
            "preview": body[:80] + ("…" if len(body) > 80 else ""),
            "urls": ordered,
        }
    )
    pub = CommentPublisher(profile_dir=profile)
    result = pub.post_many(
        urls=ordered,
        text=body,
        pin=pin,
        keep_browser_open=keep,
        sort_urls=False,  # 已在 CLI 排好序
    )
    report_path = default_data_dir() / "comment_batch_last_report.json"
    report_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    rprint(json.dumps(result, ensure_ascii=False, indent=2))
    rprint(f"报告已写入: {report_path}")
    if result.get("fatal"):
        raise typer.Exit(code=2)
    raise typer.Exit(code=0 if result.get("ok") else 1)


# ---------- 兼容旧命令 ----------


@app.command("draft")
def draft_cmd(
    article_dir: Path = typer.Argument(..., help="文章文件夹"),
    title: Optional[str] = typer.Option(None, "--title", "-t"),
    profile: Optional[Path] = typer.Option(None),
    keep_open: Optional[bool] = typer.Option(None, "--keep-open/--no-keep-open"),
) -> None:
    """[兼容] 等同 toutiao long draft。"""
    long_draft_cmd(article_dir, title, profile, keep_open)


@app.command("publish")
def publish_cmd(
    article_dir: Path = typer.Argument(..., help="文章文件夹"),
    title: Optional[str] = typer.Option(None, "--title", "-t"),
    profile: Optional[Path] = typer.Option(None),
    keep_open: Optional[bool] = typer.Option(None, "--keep-open/--no-keep-open"),
    yes: bool = typer.Option(False, "--yes", "-y", help="确认正式发布"),
) -> None:
    """[兼容] 等同 toutiao long publish。"""
    long_publish_cmd(article_dir, title, profile, keep_open, yes)


@app.command("mark")
def mark_cmd(
    article_dir: Path = typer.Argument(..., help="文章文件夹"),
    title: Optional[str] = typer.Option(None, "--title", "-t", help="可选标题记录"),
    url: Optional[str] = typer.Option(None, "--url", help="长文链接（推荐）"),
    published_at: Optional[str] = typer.Option(None, "--published-at", help="确认的公开时间 ISO8601，默认北京时间当前时刻"),
) -> None:
    """确认文章已公开，缺省从确认时刻开始等待。"""
    when = parse_iso(published_at) if published_at else now_cn()
    if when > now_cn():
        raise typer.BadParameter("公开时间不能在未来")
    cfg = load_config()
    try:
        bundle = load_article_dir(article_dir, cfg, title_override=title)
        t = bundle.title
        long_dir = bundle.directory
        root = bundle.root_dir
    except Exception:
        t = title or article_dir.name
        long_dir = article_dir
        root = article_dir
    if url:
        save_long_publish(
            long_dir, title=t, url=url, mode="manual", published_at=when, article_id=extract_article_id(url)
        )
        rprint(f"已写入长文记录: {long_dir / LONG_PUBLISH_JSON}")
    path = mark_toutiao_published(root, title=t, mode="manual", when=when)
    rprint(f"已写入: {path}")
    rprint(load_status(root).model_dump())


@app.command("wait-status")
def wait_status_cmd(
    article_dir: Path = typer.Argument(..., help="文章文件夹"),
) -> None:
    """查看距头条发布是否已满配置的等待小时数（默认 72）。"""
    cfg = load_config()
    hours = cfg.baijiahao.first_publish_wait_hours
    try:
        bundle = load_article_dir(article_dir, cfg)
        root = bundle.root_dir
    except Exception:
        root = article_dir
    ok, msg = check_first_publish_wait(root, hours)
    rprint({"ok": ok, "message": msg, "status_file": str(root / STATUS_FILENAME)})
    rprint(load_status(root).model_dump())
    raise typer.Exit(code=0 if ok else 1)


# ---------- bjh ----------


@bjh_app.command("publish")
def bjh_publish_cmd(
    article_dir: Path = typer.Argument(..., help="文章文件夹"),
    title: Optional[str] = typer.Option(None, "--title", "-t"),
    force: bool = typer.Option(
        False,
        "--force",
        help="跳过 72 小时校验（会破坏头条首发规则，慎用）",
    ),
) -> None:
    """百家号：读同一文件夹发图文；默认要求头条发布标记已满 72 小时。"""
    try:
        result = bjh_publish(article_dir, title=title, force=force)
    except Exception as e:
        rprint(f"[red]失败[/red]: {e}")
        raise typer.Exit(code=1)
    rprint(json.dumps(result, ensure_ascii=False, indent=2))


@bjh_app.command("check")
def bjh_check_cmd(article_dir: Path = typer.Argument(...)) -> None:
    """仅检查是否已满 72 小时，不发布。"""
    wait_status_cmd(article_dir)


if __name__ == "__main__":
    app()

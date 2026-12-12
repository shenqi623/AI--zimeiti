from __future__ import annotations

import json
from typing import Optional

import typer
from rich import print as rprint

from wechat_mp_publisher.core.client import WeChatAPIError, WeChatClient
from wechat_mp_publisher.core.cli_path import resolve_material_path
from wechat_mp_publisher.core.config import (
    ensure_config_file,
    load_config,
    load_credentials,
)

app = typer.Typer(
    name="wechat-mp",
    help="微信公众号草稿工具（官方 API，强制直连不走代理）",
    add_completion=False,
    no_args_is_help=True,
)


def _client() -> WeChatClient:
    return WeChatClient(load_credentials())


@app.command("doctor")
def doctor() -> None:
    """检查凭据、出口 IP、token、草稿权限。"""
    ensure_config_file()
    try:
        creds = load_credentials()
    except RuntimeError as exc:
        rprint(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    with WeChatClient(creds) as client:
        egress = client.probe_egress_ip()
        rprint(f"出口: {egress}")
        rprint(f"AppID: {creds.app_id}")
        try:
            token = client.get_access_token()
            rprint(f"[green]access_token OK[/green] (len={len(token)})")
            count = client.draft_count()
            rprint(f"[green]draft/count OK[/green] total_count={count}")
            mat = client.material_count()
            rprint(f"[green]material OK[/green] {mat}")
        except WeChatAPIError as exc:
            rprint(f"[red]{exc}[/red]")
            if exc.errcode == 40164:
                rprint("[yellow]IP 不在白名单。请把上方出口公网 IP 加入公众平台 IP 白名单。[/yellow]")
            raise typer.Exit(1) from exc


@app.command("inspect")
def inspect(
    path_parts: list[str] = typer.Argument(
        ...,
        help="素材目录。含空格时可去掉引号直接粘贴，会自动拼接。",
    ),
) -> None:
    """解析素材包：文章版 + 贴图版（不上传）。"""
    from wechat_mp_publisher.core.article_dir import load_material_package

    article_dir = resolve_material_path(path_parts)
    cfg = load_config()
    try:
        pkg = load_material_package(article_dir, cfg)
    except (OSError, ValueError) as exc:
        rprint(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    rprint(f"[green]解析成功[/green] {pkg.resolved_from}")
    rprint(f"素材包根: {pkg.package_root}")

    if pkg.article:
        a = pkg.article
        rprint("[bold]文章版[/bold] → 图文 news")
        rprint(f"  目录: {a.directory}")
        rprint(f"  标题: {a.title}")
        rprint(f"  正文: {a.content_file.name}")
        rprint(f"  封面: {a.cover_image.name}")
        rprint(f"  配图: {len(a.local_images)} 张")
        for img in a.local_images:
            rprint(f"    - {img.name}")
    else:
        rprint("[yellow]文章版: 未找到[/yellow]")

    if pkg.tietu:
        t = pkg.tietu
        rprint("[bold]贴图版[/bold] → 图片消息 newspic")
        rprint(f"  目录: {t.directory}")
        rprint(f"  标题: {t.title}")
        rprint(f"  文案: {t.content_file.name}")
        rprint(f"  图片: {len(t.images)} 张")
        for img in t.images:
            rprint(f"    - {img.name}")
    else:
        rprint("[yellow]贴图版: 未找到[/yellow]")


@app.command("draft")
def draft(
    path_parts: list[str] = typer.Argument(
        ...,
        help="素材目录。含空格时可去掉引号直接粘贴，会自动拼接。",
    ),
    mode: str = typer.Option(
        "both",
        "--mode",
        "-m",
        help="both=文章+贴图；article=仅文章；tietu=仅贴图",
    ),
    author: Optional[str] = typer.Option(None, "--author", help="覆盖配置中的作者（仅文章）"),
    digest: Optional[str] = typer.Option(None, "--digest", help="覆盖摘要（仅文章）"),
    source_url: str = typer.Option("", "--source-url", help="原文链接（仅文章）"),
    json_out: bool = typer.Option(False, "--json", help="输出 JSON"),
) -> None:
    """上传并写入草稿箱。默认文章版+贴图版各建一条。不会声明原创。"""
    from wechat_mp_publisher.core.draft import create_drafts_from_package

    article_dir = resolve_material_path(path_parts)
    cfg = load_config()
    ensure_config_file()

    with _client() as client:
        try:
            result = create_drafts_from_package(
                client,
                article_dir,
                cfg=cfg,
                mode=mode,
                author=author,
                digest=digest,
                content_source_url=source_url,
            )
        except (OSError, WeChatAPIError, ValueError) as exc:
            if json_out:
                rprint(json.dumps({"ok": False, "message": str(exc)}, ensure_ascii=False))
            else:
                rprint(f"[red]失败: {exc}[/red]")
            raise typer.Exit(1) from exc

    payload = {
        "ok": result.ok,
        "message": result.message,
        "package_root": result.package_root,
        "draft_count": result.draft_count,
        "article": None
        if result.article is None
        else {
            "ok": result.article.ok,
            "message": result.article.message,
            "media_id": result.article.media_id,
            "title": result.article.title,
            "thumb_media_id": result.article.thumb_media_id,
        },
        "tietu": None
        if result.tietu is None
        else {
            "ok": result.tietu.ok,
            "message": result.tietu.message,
            "media_id": result.tietu.media_id,
            "title": result.tietu.title,
            "image_count": len(result.tietu.image_media_ids),
            "image_media_ids": result.tietu.image_media_ids,
        },
    }

    if json_out:
        rprint(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        color = "green" if result.ok else "red"
        rprint(f"[{color}]{result.message}[/{color}]")
        rprint(f"素材包: {result.package_root}")
        if result.article:
            a = result.article
            tag = "green" if a.ok else "red"
            rprint(f"[{tag}]文章[/] {a.message}")
            if a.ok:
                rprint(f"  标题: {a.title}")
                rprint(f"  media_id: {a.media_id}")
        elif mode in {"both", "article", "all", "全部", "news", "文章", "文章版", "long"}:
            rprint("[yellow]文章未创建（素材未识别或不完整）[/yellow]")
        if result.tietu:
            t = result.tietu
            tag = "green" if t.ok else "red"
            rprint(f"[{tag}]贴图[/] {t.message}")
            if t.ok:
                rprint(f"  标题: {t.title}")
                rprint(f"  media_id: {t.media_id}")
                rprint(f"  图片数: {len(t.image_media_ids)}")
        rprint(f"当前草稿数: {result.draft_count}")
        rprint("[dim]请到公众平台草稿箱检查；原创需在后台手动开启。[/dim]")

    if not result.ok:
        raise typer.Exit(1)


@app.command("config-init")
def config_init() -> None:
    """生成 wechat.config.toml（若不存在）。"""
    path = ensure_config_file()
    rprint(f"配置文件: {path}")


if __name__ == "__main__":
    app()

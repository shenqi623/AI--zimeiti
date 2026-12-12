from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from mcp.server.mcpserver import MCPServer

from toutiao_publisher.core.article_dir import load_article_dir
from toutiao_publisher.core.config import load_config, merge_declarations
from toutiao_publisher.core.publisher import ToutiaoPublisher
from toutiao_publisher.models import ArticlePayload, CoverMode, PublishMode

mcp = MCPServer(
    "toutiao-publisher",
    instructions=(
        "今日头条图文发布 MCP。页面：创作→图文。"
        "默认读项目 toutiao.config.toml；可用文章文件夹草稿/发布。"
    ),
)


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


def _submit_from_dir(
    article_dir: str,
    mode: PublishMode,
    title: Optional[str] = None,
    cover_mode: Optional[str] = None,
    ad: Optional[bool] = None,
    toutiao_first: Optional[bool] = None,
    sync_weitoutiao: Optional[bool] = None,
    work_claims: Optional[list[str]] = None,
) -> dict:
    cfg = load_config()
    bundle = load_article_dir(Path(article_dir), cfg, title_override=title)
    if not bundle.has_long or bundle.content_file is None:
        raise FileNotFoundError(
            f"未找到长文正文（纯微头条包请用 CLI: toutiao wtt …）: {article_dir}"
        )
    body = bundle.content_file.read_text(encoding="utf-8")
    body = _strip_leading_title(body, bundle.title, bundle.content_format)

    overrides: dict = {
        "ad": ad,
        "toutiao_first": toutiao_first,
        "sync_weitoutiao": sync_weitoutiao,
        "work_claims": work_claims,
    }
    if cover_mode:
        for item in CoverMode:
            if item.value == cover_mode:
                overrides["cover_mode"] = item
                break
    n_covers = len(bundle.cover_images)
    base_decls = cfg.to_declarations(n_covers=n_covers)
    if cover_mode in (None, "", "auto", "自动"):
        overrides.pop("cover_mode", None)
    decls = merge_declarations(base_decls, **overrides)
    # 「头条首发」：显式参数优先，否则用配置
    payload = ArticlePayload(
        title=bundle.title,
        content=body,
        content_format=bundle.content_format,
        cover_images=bundle.cover_images,
        article_dir=bundle.directory,
        declarations=decls,
        mode=mode,
        keep_browser_open=cfg.keep_open,
    )
    return ToutiaoPublisher().submit(payload)


@mcp.tool()
def toutiao_status() -> str:
    """检查是否已登录。"""
    return json.dumps(ToutiaoPublisher().status().model_dump(), ensure_ascii=False)


@mcp.tool()
def toutiao_login(timeout_sec: int = 300) -> str:
    """打开 Chrome 等待手动登录。"""
    return json.dumps(
        ToutiaoPublisher().login(timeout_sec=timeout_sec).model_dump(),
        ensure_ascii=False,
    )


@mcp.tool()
def toutiao_save_draft_from_dir(
    article_dir: str,
    title: Optional[str] = None,
    cover_mode: Optional[str] = None,
    ad: Optional[bool] = None,
    toutiao_first: Optional[bool] = None,
    sync_weitoutiao: Optional[bool] = None,
    work_claims: Optional[list[str]] = None,
) -> str:
    """从文章文件夹存草稿。声明默认用项目配置。"""
    result = _submit_from_dir(
        article_dir,
        PublishMode.DRAFT,
        title,
        cover_mode,
        ad,
        toutiao_first,
        sync_weitoutiao,
        work_claims,
    )
    return json.dumps(result, ensure_ascii=False)


@mcp.tool()
def toutiao_publish_from_dir(
    article_dir: str,
    confirm: bool = False,
    title: Optional[str] = None,
    cover_mode: Optional[str] = None,
    ad: Optional[bool] = None,
    toutiao_first: Optional[bool] = None,
    sync_weitoutiao: Optional[bool] = None,
    work_claims: Optional[list[str]] = None,
) -> str:
    """从文章文件夹正式发布。必须 confirm=true。"""
    if not confirm:
        return json.dumps(
            {"ok": False, "message": "未发布：请将 confirm 设为 true"},
            ensure_ascii=False,
        )
    result = _submit_from_dir(
        article_dir,
        PublishMode.PUBLISH,
        title,
        cover_mode,
        ad,
        toutiao_first,
        sync_weitoutiao,
        work_claims,
    )
    return json.dumps(result, ensure_ascii=False)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

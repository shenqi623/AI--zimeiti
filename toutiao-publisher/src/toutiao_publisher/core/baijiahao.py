from __future__ import annotations

from publisher_store import digest, submission

import json
import re
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import httpx

from toutiao_publisher.core.article_dir import load_article_dir
from toutiao_publisher.core.article_status import (
    check_first_publish_wait,
    load_status,
    mark_baijiahao_submitted,
)
from toutiao_publisher.core.config import AppConfig, load_config
from toutiao_publisher.core.content import to_html

PUBLISH_URL = "https://baijiahao.baidu.com/builderinner/open/resource/article/publish"
COVER_URL_NAMES = ("cover_urls.txt", "封面链接.txt")


def _char_len(text: str) -> int:
    """按中英文字符计长度（近似：每个 Unicode 字符计 1）。"""
    return len(text)


def clamp_bjh_title(title: str) -> str:
    title = re.sub(r"\s+", " ", title.strip())
    if _char_len(title) < 8:
        raise ValueError(f"百家号标题至少 8 个字符，当前 {_char_len(title)}：{title}")
    if _char_len(title) > 40:
        title = title[:40]
    return title


def load_cover_urls(article_dir: Path, local_covers: list[Path]) -> list[str]:
    """优先读 cover_urls.txt（公网 URL）；本地图无法直接给百家号 API。"""
    for name in COVER_URL_NAMES:
        path = article_dir / name
        if path.is_file():
            urls = [
                line.strip()
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.strip().startswith("#")
            ]
            return urls[:3]
    # 若本地封面本身就是 http(s) 路径名（少见），忽略
    http_locals = [
        str(p)
        for p in local_covers
        if str(p).startswith("http://") or str(p).startswith("https://")
    ]
    return http_locals[:3]


def build_origin_url(template: str, slug: str, title: str) -> str:
    safe_slug = quote(slug, safe="-_.")
    return (
        template.replace("{slug}", safe_slug)
        .replace("{title}", quote(title, safe=""))
    )


def publish_article_dir(
    article_dir: Path,
    *,
    title: Optional[str] = None,
    force: bool = False,
    cfg: Optional[AppConfig] = None,
) -> dict:
    cfg = cfg or load_config()
    bjh = cfg.baijiahao
    if not bjh.app_id or not bjh.app_token:
        raise RuntimeError(
            "未配置百家号凭证。请在 toutiao.config.toml 的 [baijiahao] 填写 app_id / app_token。"
        )

    bundle = load_article_dir(article_dir, cfg, title_override=title)
    article_dir = bundle.root_dir
    prior = load_status(article_dir).baijiahao
    if prior.submitted_at or prior.published_at or prior.article_id:
        raise RuntimeError("本目录已有百家号记录，已阻止重复提交")
    if not force:
        ok, msg = check_first_publish_wait(article_dir, bjh.first_publish_wait_hours)
        if not ok:
            raise RuntimeError(msg)
    else:
        ok, msg = check_first_publish_wait(article_dir, bjh.first_publish_wait_hours)
        # force 时仍提示，但不拦截
        print(f"[force] {msg}")

    if not bundle.has_long or bundle.content_file is None:
        raise FileNotFoundError(
            f"百家号发布需要长文正文，当前包无长文: {article_dir}"
        )
    body_raw = bundle.content_file.read_text(encoding="utf-8")
    html = to_html(body_raw, bundle.content_format)
    bjh_title = clamp_bjh_title(bundle.title)
    cover_urls = load_cover_urls(Path(article_dir), bundle.cover_images)
    origin_url = build_origin_url(
        bjh.origin_url_template, Path(article_dir).name, bjh_title
    )

    cover_images = json.dumps(
        [{"src": u} for u in cover_urls],
        ensure_ascii=False,
    )

    payload = {
        "app_id": bjh.app_id,
        "app_token": bjh.app_token,
        "title": bjh_title,
        "content": html,
        "origin_url": origin_url,
        "is_original": 1 if bjh.is_original else 0,
        "cover_images": cover_images,
    }

    key = ("baijiahao", str(bjh.app_id), digest(bjh_title, html))
    with submission(key, bjh_title) as finish:
        with httpx.Client(timeout=60.0) as client:
            resp = client.post(
                PUBLISH_URL,
                content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json; charset=utf-8"},
            )
            resp.raise_for_status()
            data = resp.json()

        errno = data["errno"]
        if errno != 0:
            finish("failed", errno=errno)
            raise RuntimeError(f"百家号发布失败: errno={errno}, errmsg={data.get('errmsg')}")

        article_id = ""
        if isinstance(data.get("data"), dict):
            article_id = str(data["data"].get("article_id", ""))

        mark_baijiahao_submitted(
            article_dir,
            title=bjh_title,
            article_id=article_id,
        )

        finish("submitted", article_id=article_id)

    result = {
        "ok": True,
        "platform": "baijiahao",
        "title": bjh_title,
        "article_id": article_id,
        "origin_url": origin_url,
        "cover_count": len(cover_urls),
        "cover_warning": (
            None
            if cover_urls
            else "未提供公网封面 URL（cover_urls.txt）。无封面时百家号可能将内容放入草稿。"
        ),
        "raw": data,
        "message": "百家号已受理发布（审核异步，请稍后在后台确认）",
    }
    return result

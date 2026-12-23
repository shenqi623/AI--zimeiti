from __future__ import annotations

from publisher_store import atomic_write

import json
import time
from pathlib import Path
from typing import Any, Optional

import httpx

from wechat_mp_publisher.core.config import Credentials
from wechat_mp_publisher.core.http import create_client
from wechat_mp_publisher.core.paths import token_cache_path

API = "https://api.weixin.qq.com"


class WeChatAPIError(RuntimeError):
    def __init__(self, errcode: int, errmsg: str, raw: Optional[dict] = None):
        super().__init__(f"微信 API 错误 {errcode}: {errmsg}")
        self.errcode = errcode
        self.errmsg = errmsg
        self.raw = raw or {}


def _raise_if_error(data: dict[str, Any]) -> None:
    errcode = data.get("errcode", 0)
    if errcode not in (0, None):
        raise WeChatAPIError(int(errcode), str(data.get("errmsg", "")), data)


class WeChatClient:
    """公众号服务端 API。所有请求强制直连，不走系统/环境代理。"""

    def __init__(self, credentials: Credentials, *, client: Optional[httpx.Client] = None):
        self.credentials = credentials
        self._client = client or create_client()
        self._owns_client = client is None
        self._token: Optional[str] = None
        self._token_expires_at: float = 0.0

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "WeChatClient":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _load_cached_token(self) -> Optional[str]:
        path = token_cache_path()
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if data.get("app_id") != self.credentials.app_id:
            return None
        expires_at = float(data.get("expires_at", 0))
        token = data.get("access_token")
        if token and expires_at - 120 > time.time():
            self._token = token
            self._token_expires_at = expires_at
            return token
        return None

    def _save_cached_token(self, token: str, expires_in: int) -> None:
        expires_at = time.time() + max(60, int(expires_in))
        self._token = token
        self._token_expires_at = expires_at
        path = token_cache_path()
        atomic_write(path,
            json.dumps(
                {
                    "app_id": self.credentials.app_id,
                    "access_token": token,
                    "expires_at": expires_at,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )

    def get_access_token(self, *, force_refresh: bool = False) -> str:
        if not force_refresh:
            cached = self._token if self._token and self._token_expires_at - 120 > time.time() else None
            if cached:
                return cached
            cached = self._load_cached_token()
            if cached:
                return cached

        resp = self._client.post(
            f"{API}/cgi-bin/stable_token",
            json={
                "grant_type": "client_credential",
                "appid": self.credentials.app_id,
                "secret": self.credentials.app_secret,
                "force_refresh": force_refresh,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        _raise_if_error(data)
        token = data["access_token"]
        self._save_cached_token(token, int(data.get("expires_in", 7200)))
        return token

    def _get(self, path: str, **params: Any) -> dict[str, Any]:
        token = self.get_access_token()
        resp = self._client.get(f"{API}{path}", params={"access_token": token, **params})
        resp.raise_for_status()
        data = resp.json()
        if data.get("errcode") == 40001:  # invalid credential, access_token is invalid or not latest
            token = self.get_access_token(force_refresh=True)
            resp = self._client.get(f"{API}{path}", params={"access_token": token, **params})
            resp.raise_for_status()
            data = resp.json()
        _raise_if_error(data)
        return data

    def _post_json(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        token = self.get_access_token()
        resp = self._client.post(
            f"{API}{path}",
            params={"access_token": token},
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("errcode") == 40001:
            token = self.get_access_token(force_refresh=True)
            resp = self._client.post(
                f"{API}{path}",
                params={"access_token": token},
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()
        _raise_if_error(data)
        return data

    def draft_count(self) -> int:
        data = self._get("/cgi-bin/draft/count")
        return int(data.get("total_count", 0))

    def draft_get(self, media_id: str) -> dict[str, Any]:
        """获取草稿详情；不存在时微信通常返回 40007。"""
        return self._post_json("/cgi-bin/draft/get", {"media_id": media_id})

    def draft_exists(self, media_id: str) -> bool:
        if not media_id:
            return False
        try:
            data = self.draft_get(media_id)
        except WeChatAPIError as exc:
            # 40007 invalid media_id：草稿已删或不存在
            if exc.errcode in {40007, 40014, 88001}:
                return False
            raise
        return bool(data.get("news_item"))

    def material_count(self) -> dict[str, Any]:
        return self._get("/cgi-bin/material/get_materialcount")

    def upload_content_image(self, image_path: Path) -> str:
        """上传图文正文图片，返回微信域名 URL（只能用于正文）。"""
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(f"正文图片不存在: {path}")
        token = self.get_access_token()
        with path.open("rb") as f:
            files = {"media": (path.name, f, _guess_mime(path))}
            resp = self._client.post(
                f"{API}/cgi-bin/media/uploadimg",
                params={"access_token": token},
                files=files,
            )
        resp.raise_for_status()
        data = resp.json()
        if data.get("errcode") == 40001:
            token = self.get_access_token(force_refresh=True)
            with path.open("rb") as f:
                files = {"media": (path.name, f, _guess_mime(path))}
                resp = self._client.post(
                    f"{API}/cgi-bin/media/uploadimg",
                    params={"access_token": token},
                    files=files,
                )
            resp.raise_for_status()
            data = resp.json()
        _raise_if_error(data)
        url = data.get("url")
        if not url:
            raise WeChatAPIError(-1, "uploadimg 未返回 url", data)
        return str(url)

    def upload_permanent_image(self, image_path: Path) -> str:
        """上传永久图片素材，返回 media_id（封面用）。"""
        path = Path(image_path)
        if not path.is_file():
            raise FileNotFoundError(f"封面不存在: {path}")
        token = self.get_access_token()
        with path.open("rb") as f:
            files = {"media": (path.name, f, _guess_mime(path))}
            resp = self._client.post(
                f"{API}/cgi-bin/material/add_material",
                params={"access_token": token, "type": "image"},
                files=files,
            )
        resp.raise_for_status()
        data = resp.json()
        if data.get("errcode") == 40001:
            token = self.get_access_token(force_refresh=True)
            with path.open("rb") as f:
                files = {"media": (path.name, f, _guess_mime(path))}
                resp = self._client.post(
                    f"{API}/cgi-bin/material/add_material",
                    params={"access_token": token, "type": "image"},
                    files=files,
                )
            resp.raise_for_status()
            data = resp.json()
        _raise_if_error(data)
        media_id = data.get("media_id")
        if not media_id:
            raise WeChatAPIError(-1, "add_material 未返回 media_id", data)
        return str(media_id)

    def draft_add_news(
        self,
        *,
        title: str,
        content_html: str,
        thumb_media_id: str,
        author: str = "",
        digest: str = "",
        content_source_url: str = "",
        need_open_comment: int = 1,
        only_fans_can_comment: int = 0,
    ) -> str:
        """新增图文草稿（文章版）。"""
        article: dict[str, Any] = {
            "article_type": "news",
            "title": title,
            "author": author,
            "digest": digest,
            "content": content_html,
            "content_source_url": content_source_url,
            "thumb_media_id": thumb_media_id,
            "need_open_comment": need_open_comment,
            "only_fans_can_comment": only_fans_can_comment,
        }
        data = self._post_json("/cgi-bin/draft/add", {"articles": [article]})
        media_id = data.get("media_id")
        if not media_id:
            raise WeChatAPIError(-1, "draft/add(news) 未返回 media_id", data)
        return str(media_id)

    def draft_add_newspic(
        self,
        *,
        title: str,
        content_text: str,
        image_media_ids: list[str],
        need_open_comment: int = 1,
        only_fans_can_comment: int = 0,
    ) -> str:
        """新增图片消息草稿（贴图版）。首张图为封面，最多 20 张。"""
        if not image_media_ids:
            raise WeChatAPIError(-1, "newspic 至少需要 1 张图片")
        if len(image_media_ids) > 20:
            image_media_ids = image_media_ids[:20]
        article: dict[str, Any] = {
            "article_type": "newspic",
            "title": title,
            "content": content_text,
            "need_open_comment": need_open_comment,
            "only_fans_can_comment": only_fans_can_comment,
            "image_info": {
                "image_list": [{"image_media_id": mid} for mid in image_media_ids]
            },
        }
        data = self._post_json("/cgi-bin/draft/add", {"articles": [article]})
        media_id = data.get("media_id")
        if not media_id:
            raise WeChatAPIError(-1, "draft/add(newspic) 未返回 media_id", data)
        return str(media_id)

    # 兼容旧名
    def draft_add(self, **kwargs: Any) -> str:
        return self.draft_add_news(**kwargs)

    def freepublish_batchget(
        self,
        *,
        offset: int = 0,
        count: int = 10,
        no_content: int = 1,
    ) -> dict[str, Any]:
        """获取已成功发布的消息列表（需认证；返回 article_id，不含 msgid）。"""
        count = max(1, min(20, int(count)))
        return self._post_json(
            "/cgi-bin/freepublish/batchget",
            {
                "offset": int(offset),
                "count": count,
                "no_content": 1 if no_content else 0,
            },
        )

    def datacube_getarticleread(self, begin_date: str, end_date: str) -> dict[str, Any]:
        """某日各篇阅读（仅支持查 1 天；数据自 2025-11-01）。"""
        return self._post_json(
            "/datacube/getarticleread",
            {"begin_date": begin_date, "end_date": end_date},
        )

    def datacube_getarticleshare(self, begin_date: str, end_date: str) -> dict[str, Any]:
        """某日各篇分享（仅支持查 1 天；数据自 2025-11-01）。"""
        return self._post_json(
            "/datacube/getarticleshare",
            {"begin_date": begin_date, "end_date": end_date},
        )

    def datacube_getbizsummary(self, begin_date: str, end_date: str) -> dict[str, Any]:
        """账号发表内容概况（最长 30 天；数据自 2025-11-01）。"""
        return self._post_json(
            "/datacube/getbizsummary",
            {"begin_date": begin_date, "end_date": end_date},
        )

    def datacube_getarticletotaldetail(
        self, begin_date: str, end_date: str
    ) -> dict[str, Any]:
        """按发表日取单篇详细累计（入参仅 1 天；发表后最多 30 天）。"""
        return self._post_json(
            "/datacube/getarticletotaldetail",
            {"begin_date": begin_date, "end_date": end_date},
        )

    def probe_egress_ip(self) -> str:
        """探测当前客户端出口（同样强制直连）。"""
        try:
            resp = self._client.get("https://myip.ipip.net", timeout=15.0)
            resp.raise_for_status()
            return resp.text.strip()
        except Exception as exc:  # noqa: BLE001
            return f"(探测失败: {exc})"


def _guess_mime(path: Path) -> str:
    ext = path.suffix.lower()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
        ".webp": "image/webp",
    }.get(ext, "application/octet-stream")

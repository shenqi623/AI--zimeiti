from __future__ import annotations

import httpx

# 强制直连：不读 HTTP(S)_PROXY / 系统代理（避免 Clash 改出口 IP）
_NO_TRUST_ENV = False


def create_client(timeout: float = 60.0) -> httpx.Client:
    return httpx.Client(
        timeout=timeout,
        trust_env=_NO_TRUST_ENV,
        follow_redirects=True,
        headers={"User-Agent": "wechat-mp-publisher/0.1"},
    )

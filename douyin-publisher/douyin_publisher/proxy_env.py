"""运行时禁用系统 / 环境代理。"""

from __future__ import annotations

import os

# 常见代理相关环境变量（大小写均清）
_PROXY_ENV_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "FTP_PROXY",
    "SOCKS_PROXY",
    "SOCKS5_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "ftp_proxy",
    "socks_proxy",
    "socks5_proxy",
    # Windows / 部分工具
    "HTTP_PROXY_USER",
    "HTTP_PROXY_PASS",
)


def disable_system_proxy_env() -> list[str]:
    """清除当前进程的代理环境变量，并设置 NO_PROXY=*。

    返回被清除的变量名列表。
    """
    cleared: list[str] = []
    for key in _PROXY_ENV_KEYS:
        if key in os.environ:
            os.environ.pop(key, None)
            cleared.append(key)
    # 兜底：凡名称含 PROXY 的也清掉（避免遗漏自定义变量）
    for key in list(os.environ):
        upper = key.upper()
        if "PROXY" in upper and key not in cleared and key.upper() not in {"NO_PROXY"}:
            os.environ.pop(key, None)
            cleared.append(key)

    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"
    return cleared

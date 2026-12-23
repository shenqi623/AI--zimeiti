"""Apply the current Windows system proxy for Google APIs. Never hardcode a port."""
from __future__ import annotations

import os
from urllib.parse import urlparse


PROXY_KEYS = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "all_proxy", "no_proxy",
)


def clear_proxy_env() -> None:
    for key in PROXY_KEYS:
        os.environ.pop(key, None)


def read_system_proxy() -> dict:
    info = {"enabled": False, "server": "", "proxy": ""}
    if os.name != "nt":
        return info
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
        server, _ = winreg.QueryValueEx(key, "ProxyServer")
        winreg.CloseKey(key)
    except OSError:
        return info
    info["enabled"] = bool(enabled)
    info["server"] = str(server or "")
    raw = info["server"].strip()
    if not info["enabled"] or not raw:
        return info
    chosen = raw
    if "=" in raw:
        parts = dict(item.split("=", 1) for item in raw.split(";") if "=" in item)
        chosen = parts.get("https") or parts.get("http") or next(iter(parts.values()), "")
    if chosen and "://" not in chosen:
        chosen = "http://" + chosen
    parsed = urlparse(chosen)
    if parsed.hostname and parsed.port:
        info["proxy"] = f"{parsed.scheme}://{parsed.hostname}:{parsed.port}"
    return info


def apply_system_proxy_for_google() -> dict:
    """Google needs the current system proxy. Direct WeChat collection must clear it separately."""
    clear_proxy_env()
    info = read_system_proxy()
    proxy = info.get("proxy") or ""
    if proxy:
        os.environ["HTTP_PROXY"] = proxy
        os.environ["HTTPS_PROXY"] = proxy
        os.environ["http_proxy"] = proxy
        os.environ["https_proxy"] = proxy
    info["applied"] = proxy
    info["no_proxy_cleared"] = True
    return info

from __future__ import annotations

from pathlib import Path


def project_root() -> Path:
    """仓库根目录：含 pyproject.toml 的目录。"""
    here = Path(__file__).resolve()
    for p in [here.parent, *here.parents]:
        if ".wechat-mp-data" in p.parts:
            continue
        if (p / "pyproject.toml").is_file():
            return p
    return Path.cwd()


def default_data_dir() -> Path:
    d = project_root() / ".wechat-mp-data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def token_cache_path() -> Path:
    return default_data_dir() / "access_token.json"


def browser_profile_dir(account_alias: str = "default") -> Path:
    """公众平台 Playwright 持久化用户目录。"""
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in account_alias) or "default"
    d = default_data_dir() / "browser" / safe
    d.mkdir(parents=True, exist_ok=True)
    return d


def downloads_dir() -> Path:
    override = __import__("os").getenv("WECHAT_DOWNLOADS_DIR", "").strip()
    d = Path(override) if override else default_data_dir() / "downloads"
    d.mkdir(parents=True, exist_ok=True)
    return d

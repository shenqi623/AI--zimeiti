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


def runtime_dir() -> Path:
    """Mutable job state. Isolated runs set WECHAT_RUNTIME_DIR; production keeps the project data dir."""
    import os

    override = os.getenv("WECHAT_RUNTIME_DIR", "").strip()
    d = Path(override) if override else default_data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def shadow_home() -> Path:
    import os

    override = os.getenv("WECHAT_SHADOW_HOME", "").strip()
    d = Path(override) if override else runtime_dir() / "shadow5"
    d.mkdir(parents=True, exist_ok=True)
    return d


def waiting_home() -> Path:
    import os

    override = os.getenv("WECHAT_WAITING_DIR", "").strip()
    d = Path(override) if override else runtime_dir() / "waiting"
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
    import os

    override = os.getenv("WECHAT_DOWNLOADS_DIR", "").strip()
    if override:
        d = Path(override)
    elif os.getenv("WECHAT_RUNTIME_DIR", "").strip():
        d = runtime_dir() / "downloads"
    else:
        d = default_data_dir() / "downloads"
    d.mkdir(parents=True, exist_ok=True)
    return d

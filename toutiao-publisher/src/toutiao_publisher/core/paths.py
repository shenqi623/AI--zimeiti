from __future__ import annotations

from pathlib import Path


def project_root() -> Path:
    """toutiao-publisher 项目根目录（含 pyproject.toml）。"""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").exists():
            return parent
    return Path.cwd()


def default_data_dir() -> Path:
    """项目内数据目录（登录态、调试截图）。已在 .gitignore 中忽略。"""
    path = project_root() / ".toutiao-data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_profile_dir() -> Path:
    path = default_data_dir() / "chrome-profile"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_debug_dir() -> Path:
    path = default_data_dir() / "debug"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_config_path() -> Path:
    return project_root() / "toutiao.config.toml"

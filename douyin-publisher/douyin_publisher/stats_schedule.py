"""Windows 每日 stats 采集计划任务。"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

from publisher_store import account_suffix

from douyin_publisher.commenter import _resolve_python_exe


def stats_task_name(account: str = "deve") -> str:
    return f"douyin-stats-daily{account_suffix(account)}"


def _parse_hhmm(value: str) -> str:
    text = (value or "").strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if not m:
        raise ValueError(f"无效时间（需 HH:MM）: {value!r}")
    h, mi = int(m.group(1)), int(m.group(2))
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise ValueError(f"无效时间: {value!r}")
    return f"{h:02d}:{mi:02d}"


def register_windows_stats_task(
    *,
    project_root: Path,
    account: str = "deve",
    time_hhmm: str = "12:10",
    python_exe: str | None = None,
) -> tuple[bool, str]:
    """注册每日重复计划任务，到点执行 `stats --date today`。"""
    if sys.platform != "win32":
        return False, "非 Windows，跳过系统计划任务"

    st = _parse_hhmm(time_hhmm)
    py = _resolve_python_exe(project_root, python_exe)
    task_name = stats_task_name(account)
    scripts_dir = project_root / "scripts"
    logs_dir = project_root / "logs"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)

    cmd_path = scripts_dir / f"stats-daily{account_suffix(account)}.cmd"
    log_path = logs_dir / f"stats-daily{account_suffix(account)}.log"
    # 计划任务继承系统环境，启动前清代理，与 config no_proxy / Chrome --no-proxy-server 一致
    cmd_body = (
        f'@echo off\r\n'
        f'chcp 65001 >nul\r\n'
        f'cd /d "{project_root}"\r\n'
        f'set "HTTP_PROXY="\r\n'
        f'set "HTTPS_PROXY="\r\n'
        f'set "ALL_PROXY="\r\n'
        f'set "http_proxy="\r\n'
        f'set "https_proxy="\r\n'
        f'set "all_proxy="\r\n'
        f'set "NO_PROXY=*"\r\n'
        f'set "no_proxy=*"\r\n'
        f'echo ===== %date% %time% stats start =====>> "{log_path}"\r\n'
        f'"{py}" -m douyin_publisher stats --date today --account "{account}" >> "{log_path}" 2>&1\r\n'
        f'echo exit=%ERRORLEVEL%>> "{log_path}"\r\n'
        f'echo ===== %date% %time% stats end =====>> "{log_path}"\r\n'
    )
    cmd_path.write_text(cmd_body, encoding="gbk", errors="replace")

    tr = f'cmd /c ""{cmd_path}""'
    create = [
        "schtasks",
        "/Create",
        "/TN",
        task_name,
        "/TR",
        tr,
        "/SC",
        "DAILY",
        "/ST",
        st,
        "/IT",
        "/F",
    ]
    try:
        proc = subprocess.run(
            create,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            return False, ((proc.stdout or "") + (proc.stderr or "")).strip() or str(proc.returncode)
        return True, (
            f"已注册每日计划任务 {task_name} @ {st} "
            f"（需保持 Windows 已登录；日志 {log_path.name}）"
        )
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def unregister_windows_stats_task(
    *,
    project_root: Path,
    account: str = "deve",
) -> tuple[bool, str]:
    """删除每日 stats 计划任务与对应 .cmd。"""
    name = stats_task_name(account)
    notes: list[str] = []
    ok = True

    if sys.platform == "win32":
        try:
            proc = subprocess.run(
                ["schtasks", "/Delete", "/TN", name, "/F"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode == 0:
                notes.append(f"已删除计划任务 {name}")
            else:
                msg = ((proc.stdout or "") + (proc.stderr or "")).strip()
                if "不存在" in msg or "cannot find" in msg.lower() or "ERROR: The system cannot find" in msg:
                    notes.append(f"计划任务不存在，跳过: {name}")
                else:
                    ok = False
                    notes.append(f"删除计划任务失败: {msg or proc.returncode}")
        except Exception as exc:  # noqa: BLE001
            ok = False
            notes.append(f"删除计划任务异常: {exc}")
    else:
        notes.append("非 Windows，跳过删除计划任务")

    cmd_path = project_root / "scripts" / f"stats-daily{account_suffix(account)}.cmd"
    try:
        if cmd_path.exists():
            cmd_path.unlink()
            notes.append(f"已删除脚本 {cmd_path.name}")
    except Exception as exc:  # noqa: BLE001
        ok = False
        notes.append(f"删除脚本失败: {exc}")

    return ok, "；".join(notes) if notes else "无操作"


def query_windows_stats_task(account: str = "deve") -> tuple[bool, str]:
    """查询每日 stats 计划任务是否存在。"""
    if sys.platform != "win32":
        return False, "非 Windows"
    name = stats_task_name(account)
    try:
        proc = subprocess.run(
            ["schtasks", "/Query", "/TN", name, "/FO", "LIST", "/V"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        out = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if proc.returncode != 0:
            return False, out or f"未找到任务 {name}"
        return True, out
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)

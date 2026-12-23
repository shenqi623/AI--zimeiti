"""将「笔记公开后自动评论」注册为本机定时任务（Windows 任务计划程序）。"""

from __future__ import annotations

from publisher_store import atomic_write, account_suffix

import json
import platform
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from xhs_publisher.schedule import BJ, fmt_iso, parse_beijing_datetime


@dataclass
class CommentJob:
    content_date: str
    post_id: str
    title: str
    scheduled_at: str  # 笔记定时发布时间
    run_at: str  # 计划执行评论的时间
    task_name: str
    status: str = "scheduled"  # scheduled | registered | failed | done | cancelled
    message: str = ""


def task_name_for(content_date: str, post_id: str) -> str:
    return f"xhs-comment-{content_date}-{post_id}"


def jobs_path(state_dir: Path, content_date: str) -> Path:
    return Path(state_dir) / f"{content_date}-comment-jobs.json"


def load_jobs(state_dir: Path, content_date: str) -> list[CommentJob]:
    path = jobs_path(state_dir, content_date)
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return [CommentJob(**item) for item in data.get("jobs", [])]


def save_jobs(state_dir: Path, content_date: str, jobs: list[CommentJob]) -> Path:
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = jobs_path(state_dir, content_date)
    payload = {
        "content_date": content_date,
        "updated_at": fmt_iso(datetime.now(BJ)),
        "jobs": [asdict(j) for j in jobs],
    }
    atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=2))
    return path


def compute_run_at(
    scheduled_at: datetime,
    *,
    delay_minutes: int = 5,
    now: datetime | None = None,
) -> datetime:
    """笔记定时公开时间 + 余量；若已过期则改为 1 分钟后。"""
    current = now or datetime.now(BJ)
    if scheduled_at.tzinfo is None:
        scheduled_at = scheduled_at.replace(tzinfo=BJ)
    run_at = scheduled_at.astimezone(BJ) + timedelta(minutes=delay_minutes)
    if run_at <= current:
        run_at = (current + timedelta(minutes=1)).replace(second=0, microsecond=0)
    return run_at.replace(second=0, microsecond=0)


def _write_runner_script(
    project_root: Path,
    content_date: str,
    post_id: str,
    python_exe: str,
    config_path: Path,
    account: str = "deve",
) -> Path:
    scripts = project_root / "state" / "comment_runners"
    scripts.mkdir(parents=True, exist_ok=True)
    script = scripts / f"{content_date}-{post_id}{account_suffix(account)}.cmd"
    # 用 cmd 启动，保证有工作目录；日志追加到 logs
    log_file = project_root / "logs" / f"{content_date}-{post_id}-comment-task.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    # --config 必须在子命令之前，否则 argparse 会报 unrecognized arguments
    lines = [
        "@echo off",
        "chcp 65001 >nul",
        f'cd /d "{project_root}"',
        f'echo [%date% %time%] start comment {content_date} {post_id}>> "{log_file}"',
        (
            f'"{python_exe}" -m xhs_publisher '
            f'--config "{config_path}" comment --date {content_date} --posts {post_id} --account "{account}" '
            f'>> "{log_file}" 2>&1'
        ),
        "set ERR=%ERRORLEVEL%",
        f'echo [%date% %time%] exit %ERR%>> "{log_file}"',
        "exit /b %ERR%",
    ]
    script.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return script


def _register_windows_task(
    *,
    task_name: str,
    script_path: Path,
    run_at: datetime,
) -> tuple[bool, str]:
    """注册一次性交互式任务（需用户已登录桌面，才能弹出有头浏览器）。"""
    # PowerShell Register-ScheduledTask；-At 用本地时间
    local = run_at.astimezone().replace(tzinfo=None)
    at_str = local.strftime("%Y-%m-%d %H:%M:%S")
    # 转义单引号
    script = str(script_path).replace("'", "''")
    name = task_name.replace("'", "''")
    ps = f"""
$ErrorActionPreference = 'Stop'
$scriptPath = '{script}'
$arg = '/c "' + $scriptPath + '"'
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument $arg
$trigger = New-ScheduledTaskTrigger -Once -At ([datetime]'{at_str}')
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Unregister-ScheduledTask -TaskName '{name}' -Confirm:$false -ErrorAction SilentlyContinue
Register-ScheduledTask -TaskName '{name}' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Write-Output 'OK'
"""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"注册任务失败: {exc}"

    if proc.returncode != 0 or "OK" not in (proc.stdout or ""):
        err = (proc.stderr or proc.stdout or "").strip()
        return False, f"注册任务失败: {err or f'exit={proc.returncode}'}"
    return True, f"已注册 Windows 任务 {task_name} @ {at_str}"


def unregister_windows_task(task_name: str) -> tuple[bool, str]:
    ps = f"""
Unregister-ScheduledTask -TaskName '{task_name.replace(chr(39), chr(39)+chr(39))}' -Confirm:$false -ErrorAction SilentlyContinue
Write-Output 'OK'
"""
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout or "").strip()
    return True, f"已删除任务 {task_name}"


def schedule_comment_jobs(
    *,
    project_root: Path,
    state_dir: Path,
    content_date: str,
    items: list[tuple[str, str, datetime]],  # post_id, title, scheduled_at
    delay_minutes: int = 5,
    python_exe: str | None = None,
    config_path: Path | None = None,
    register_os_task: bool = True,
    account: str = "deve",
) -> list[CommentJob]:
    """为多篇笔记创建评论定时任务。"""
    python_exe = python_exe or sys.executable
    config_path = config_path or (project_root / "config.yaml")
    existing = {j.post_id: j for j in load_jobs(state_dir, content_date)}
    jobs: list[CommentJob] = []
    is_windows = platform.system() == "Windows"

    for post_id, title, scheduled_at in items:
        run_at = compute_run_at(scheduled_at, delay_minutes=delay_minutes)
        name = task_name_for(content_date, post_id) + account_suffix(account)
        job = CommentJob(
            content_date=content_date,
            post_id=post_id,
            title=title,
            scheduled_at=fmt_iso(scheduled_at),
            run_at=fmt_iso(run_at),
            task_name=name,
        )

        script = _write_runner_script(
            project_root, content_date, post_id, python_exe, config_path, account
        )

        if register_os_task and is_windows:
            ok, msg = _register_windows_task(
                task_name=name, script_path=script, run_at=run_at
            )
            job.status = "registered" if ok else "failed"
            job.message = msg + f"；runner={script}"
        elif register_os_task and not is_windows:
            job.status = "scheduled"
            job.message = (
                f"非 Windows，未注册系统任务。请用 cron/launchd 在 {fmt_iso(run_at)} 执行: "
                f'"{python_exe}" -m xhs_publisher comment --date {content_date} --posts {post_id}'
            )
        else:
            job.status = "scheduled"
            job.message = f"已写入计划，未注册系统任务；runner={script}"

        existing[post_id] = job
        jobs.append(job)

    # 合并保存（保留未在本次更新的旧 job）
    merged = list(existing.values())
    save_jobs(state_dir, content_date, merged)
    return jobs


def unschedule_comment_jobs(
    state_dir: Path,
    content_date: str,
    posts: list[str] | None = None,
) -> list[tuple[str, bool, str]]:
    jobs = load_jobs(state_dir, content_date)
    results = []
    kept: list[CommentJob] = []
    for job in jobs:
        if posts and job.post_id not in posts:
            kept.append(job)
            continue
        if platform.system() == "Windows":
            ok, msg = unregister_windows_task(job.task_name)
        else:
            ok, msg = True, "非 Windows，仅从计划文件移除"
        if not ok:
            kept.append(job)
        else:
            job.status = "cancelled"
        job.message = msg
        results.append((job.post_id, ok, msg))
    save_jobs(state_dir, content_date, kept)
    return results


def cleanup_comment_job(
    *,
    project_root: Path,
    state_dir: Path,
    content_date: str,
    post_id: str,
    account: str = "deve",
    final_status: str = "done",
    final_message: str = "",
) -> tuple[bool, str]:
    """评论执行完毕后清理：删 Windows 任务、更新 jobs 记录、去掉 runner 脚本。"""
    jobs = load_jobs(state_dir, content_date)
    target = next((j for j in jobs if j.post_id == post_id), None)
    task_name = target.task_name if target else task_name_for(content_date, post_id) + account_suffix(account)

    ok, msg = True, "无系统任务记录"
    if platform.system() == "Windows":
        ok, msg = unregister_windows_task(task_name)

    runner = Path(project_root) / "state" / "comment_runners" / f"{content_date}-{post_id}{account_suffix(account)}.cmd"
    try:
        if runner.exists():
            runner.unlink()
    except Exception as exc:  # noqa: BLE001
        msg = f"{msg}；runner 删除失败: {exc}"

    updated: list[CommentJob] = []
    found = False
    for job in jobs:
        if job.post_id != post_id:
            updated.append(job)
            continue
        found = True
        job.status = final_status
        job.message = final_message or msg
        updated.append(job)
    if not found:
        updated.append(
            CommentJob(
                content_date=content_date,
                post_id=post_id,
                title="",
                scheduled_at="",
                run_at="",
                task_name=task_name,
                status=final_status,
                message=final_message or msg,
            )
        )
    save_jobs(state_dir, content_date, updated)
    return ok, msg


def parse_job_scheduled_at(value: str) -> datetime:
    return parse_beijing_datetime(value)

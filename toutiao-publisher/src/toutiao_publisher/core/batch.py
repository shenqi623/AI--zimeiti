"""批量定时发布：路径+日期时间队列、错误分类、调度与报告。"""

from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Literal, Optional

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from toutiao_publisher.core.article_dir import load_article_dir
from toutiao_publisher.core.config import load_config
from toutiao_publisher.core.paths import default_data_dir

BatchMode = Literal["both", "long", "wtt"]
ItemStatus = Literal["ok", "skipped", "partial", "fatal", "pending"]


class BatchFatalError(RuntimeError):
    """系统/环境错误：应停止整批。"""


class BatchSkipError(RuntimeError):
    """单包内容问题：跳过该包，不发布问题内容。"""


@dataclass
class BatchJob:
    path: Path
    scheduled_at: datetime


@dataclass
class BatchItemResult:
    path: str
    scheduled_at: str
    status: ItemStatus
    reason: str = ""
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    overdue: bool = False
    long_ok: Optional[bool] = None
    wtt_ok: Optional[bool] = None
    details: dict = field(default_factory=dict)


_DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%dT%H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
)

_FATAL_HINTS = (
    "未登录",
    "登录失败",
    "登录超时",
    "登录墙",
    "无法继续发布",
    "打开发布页时仍未登录",
    "browser",
    "chrome",
    "chromium",
    "profile",
    "target closed",
    "targetclosed",
    "executable doesn't exist",
    "浏览器",
    "打开超时",
    "navigation",
    "net::",
    "err_connection",
    "econnrefused",
)

_SKIP_HINTS = (
    "已中止发布",
    "防止错发",
    "核对失败",
    "与本地素材核对失败",
    "配图数量",
    "正文插图",
    "封面数量",
    "标题不一致",
    "标题与本地",
    "未找到长文",
    "未找到微头条",
    "未找到「微头条」",
    "无法解析标题",
    "微头条正文为空",
    "正文为空",
    "不是文件夹",
    "目录中未找到正文",
    "目录中既无长文",
    "封面文件不存在",
    "封面上传失败",
    "正文插图打开上传弹窗失败",
    "正文插图选择文件失败",
    "已有头条提交记录",
    "已阻止重复发布",
)


def parse_datetime(raw: str) -> datetime:
    """解析带日期的本地时间；不接受单独 HH:MM。"""
    s = (raw or "").strip()
    if not s:
        raise ValueError("日期时间为空")
    if re.fullmatch(r"\d{1,2}:\d{2}", s):
        raise ValueError(
            f"必须带日期，不能只用时刻「{s}」。请用例如 2026-12-09 14:30"
        )
    for fmt in _DATETIME_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    raise ValueError(
        f"无法解析日期时间「{raw}」。支持: YYYY-MM-DD HH:MM / YYYY-MM-DDTHH:MM / YYYY/MM/DD HH:MM"
    )


def parse_jobs(tokens: list[str]) -> list[BatchJob]:
    """交替解析：路径、日期时间、路径、日期时间…"""
    if not tokens:
        raise ValueError("请至少提供一对：文章包路径 + 日期时间")
    if len(tokens) % 2 != 0:
        raise ValueError(
            "参数必须成对：文章包路径 日期时间。"
            f"当前共 {len(tokens)} 个参数（应为偶数）"
        )
    jobs: list[BatchJob] = []
    for i in range(0, len(tokens), 2):
        path = Path(tokens[i]).expanduser()
        when = parse_datetime(tokens[i + 1])
        jobs.append(BatchJob(path=path, scheduled_at=when))
    return jobs


def classify_exception(exc: BaseException) -> Literal["fatal", "skip"]:
    """内容问题 → skip；登录/超时/浏览器等 → fatal。"""
    if isinstance(exc, BatchFatalError):
        return "fatal"
    if isinstance(exc, BatchSkipError):
        return "skip"
    if isinstance(exc, (FileNotFoundError, NotADirectoryError, ValueError)):
        return "skip"
    # typer.BadParameter 常表示参数/素材问题
    name = type(exc).__name__
    if name in {"BadParameter", "UsageError"}:
        msg = str(exc)
        if any(h in msg for h in ("登录", "超时", "浏览器", "chrome")):
            return "fatal"
        return "skip"
    if isinstance(exc, PlaywrightTimeoutError):
        return "fatal"
    if isinstance(exc, TimeoutError):
        return "fatal"

    msg = str(exc) or ""
    lower = msg.lower()
    if any(h in msg for h in _SKIP_HINTS):
        return "skip"
    if any(h.lower() in lower for h in _FATAL_HINTS):
        return "fatal"
    if "超时" in msg or "timeout" in lower:
        return "fatal"
    if "登录" in msg:
        return "fatal"
    # 未知错误：整批停止，避免在不确定环境下继续发
    return "fatal"


def precheck_job(job: BatchJob, mode: BatchMode) -> None:
    """只读预检；失败抛 BatchSkipError。

    mode=both：长文或微头条有其一即可（仅微头条 / 仅长文都允许，到点按实际内容发）。
    mode=long / wtt：仍要求对应素材齐全。
    """
    path = job.path
    if not path.exists():
        raise BatchSkipError(f"路径不存在: {path}")
    if not path.is_dir():
        raise BatchSkipError(f"不是文件夹: {path}")

    cfg = load_config()
    # both 也按「可无长文」加载，避免纯微头条包装成缺正文
    require_long = mode == "long"
    try:
        bundle = load_article_dir(path, cfg, require_long=require_long)
    except FileNotFoundError as e:
        raise BatchSkipError(str(e)) from e
    except ValueError as e:
        raise BatchSkipError(str(e)) from e
    except NotADirectoryError as e:
        raise BatchSkipError(str(e)) from e

    if mode == "long" and not bundle.has_long:
        raise BatchSkipError(f"缺少长文正文，无法按 mode=long 发布: {path}")
    if mode == "wtt" and not bundle.weitoutiao:
        raise BatchSkipError(f"缺少微头条目录/正文，无法按 mode=wtt 发布: {path}")
    if mode == "both" and not bundle.has_long and not bundle.weitoutiao:
        raise BatchSkipError(f"既无长文也无微头条，无法发布: {path}")
    if mode == "both" and not bundle.has_long and bundle.weitoutiao:
        print(f"  · 仅微头条包，到点将只发微头条: {path.name}")
    if mode == "both" and bundle.has_long and not bundle.weitoutiao:
        print(f"  · 仅长文包，到点将只发长文: {path.name}")


def wait_until(scheduled_at: datetime, *, tick_sec: float = 5.0) -> bool:
    """等到计划时间。返回是否曾因已过期而立即开始（overdue）。"""
    now = datetime.now()
    if scheduled_at <= now:
        return True
    while True:
        now = datetime.now()
        remain = (scheduled_at - now).total_seconds()
        if remain <= 0:
            return False
        sleep_for = min(tick_sec, remain)
        time.sleep(sleep_for)


def check_login(profile: Optional[Path] = None) -> None:
    from toutiao_publisher.core.publisher import ToutiaoPublisher

    pub = ToutiaoPublisher(profile_dir=profile)
    status = pub.status()
    if not status.logged_in:
        raise BatchFatalError(
            "未登录或登录态失效，整批已停止。"
            "请先运行：toutiao login"
        )


PublishFn = Callable[[Path], dict]


def run_batch(
    *,
    mode: BatchMode,
    jobs: list[BatchJob],
    profile: Optional[Path],
    publish_long: PublishFn,
    publish_wtt: PublishFn,
    publish_both: Callable[[Path], dict],
    check_login_fn: Optional[Callable[[], None]] = None,
) -> tuple[list[BatchItemResult], int]:
    """
    按顺序执行批量任务。
    返回 (结果列表, 退出码)：0 全成功；1 有 skip/partial；2 有 fatal。
    """
    results: list[BatchItemResult] = [
        BatchItemResult(
            path=str(j.path),
            scheduled_at=j.scheduled_at.strftime("%Y-%m-%d %H:%M"),
            status="pending",
        )
        for j in jobs
    ]

    # —— 命令输入后立即预检：任一项失败则不进入定时阶段 ——
    print("\n======== 立即预检（全部通过后才进入定时）========")
    precheck_failed = False
    precheck_fatal = False
    for i, job in enumerate(jobs):
        try:
            precheck_job(job, mode)
            print(f"[预检通过] {job.path} @ {job.scheduled_at.strftime('%Y-%m-%d %H:%M')}")
        except BatchSkipError as e:
            precheck_failed = True
            results[i].status = "skipped"
            results[i].reason = f"预检失败: {e}"
            print(f"[预检失败] {job.path} — {e}")
        except Exception as e:
            if classify_exception(e) == "skip":
                precheck_failed = True
                results[i].status = "skipped"
                results[i].reason = f"预检失败: {e}"
                print(f"[预检失败] {job.path} — {e}")
            else:
                precheck_failed = True
                precheck_fatal = True
                results[i].status = "fatal"
                results[i].reason = f"预检系统错误: {e}"
                print(f"[预检系统错误] {job.path} — {e}")

    if precheck_failed:
        for r in results:
            if r.status == "pending":
                r.status = "skipped"
                r.reason = "因其它包预检失败，未进入定时阶段"
        print(
            "\n预检未全部通过：已中止，不进入定时发布。"
            "请修好失败的文章包后重新执行本命令。"
        )
        report_path = _write_report(mode, results)
        print(f"批量报告已写入: {report_path}")
        _print_summary(results, 2 if precheck_fatal else 1)
        return results, (2 if precheck_fatal else 1)

    print("全部预检通过，进入登录检查与定时阶段…\n")

    # 登录检查（仍在定时等待之前）
    try:
        (check_login_fn or (lambda: check_login(profile)))()
    except Exception as e:
        kind = classify_exception(e)
        msg = str(e) if str(e) else repr(e)
        if kind != "skip":
            for r in results:
                if r.status == "pending":
                    r.status = "fatal"
                    r.reason = f"登录/环境失败，未进入定时: {msg}"
            print(f"[整批停止] {msg}")
            _write_report(mode, results)
            return results, 2
        raise

    fatal = False
    for i, job in enumerate(jobs):
        print(
            f"\n======== 队列 {i + 1}/{len(jobs)} ========\n"
            f"包: {job.path}\n"
            f"计划: {job.scheduled_at.strftime('%Y-%m-%d %H:%M')}\n"
            f"模式: {mode}"
        )
        overdue = wait_until(job.scheduled_at)
        if overdue:
            print(
                f"警告：计划时间已过（{job.scheduled_at.strftime('%Y-%m-%d %H:%M')}），立即发布"
            )
            results[i].overdue = True

        results[i].started_at = datetime.now().isoformat(timespec="seconds")
        try:
            if mode == "long":
                out = publish_long(job.path)
                results[i].status = "ok"
                results[i].long_ok = True
                results[i].reason = "长文发布成功"
                results[i].details = {"long": _safe_result(out)}
            elif mode == "wtt":
                out = publish_wtt(job.path)
                results[i].status = "ok"
                results[i].wtt_ok = True
                results[i].reason = "微头条发布成功"
                results[i].details = {"wtt": _safe_result(out)}
            else:
                out = publish_both(job.path)
                results[i].status = out.get("batch_status", "ok")
                results[i].long_ok = out.get("long_ok")
                results[i].wtt_ok = out.get("wtt_ok")
                results[i].reason = out.get("message", "both 完成")
                results[i].details = _safe_result(out)
        except BatchSkipError as e:
            results[i].status = "skipped"
            results[i].reason = str(e)
            print(f"[跳过] {job.path} — {e}")
        except BatchFatalError as e:
            results[i].status = "fatal"
            results[i].reason = str(e)
            fatal = True
            print(f"[整批停止] {e}")
            for j in range(i + 1, len(jobs)):
                if results[j].status == "pending":
                    results[j].status = "fatal"
                    results[j].reason = "因前置系统错误未执行"
            break
        except Exception as e:
            kind = classify_exception(e)
            if kind == "skip":
                results[i].status = "skipped"
                results[i].reason = str(e)
                print(f"[跳过] {job.path} — {e}")
            else:
                results[i].status = "fatal"
                results[i].reason = str(e)
                fatal = True
                print(f"[整批停止] {e}")
                for j in range(i + 1, len(jobs)):
                    if results[j].status == "pending":
                        results[j].status = "fatal"
                        results[j].reason = "因前置系统错误未执行"
                break
        finally:
            results[i].finished_at = datetime.now().isoformat(timespec="seconds")

    exit_code = _exit_code(results, fatal=fatal)
    report_path = _write_report(mode, results)
    print(f"\n批量报告已写入: {report_path}")
    _print_summary(results, exit_code)
    return results, exit_code


def _safe_result(obj: object) -> dict:
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            try:
                json.dumps(v)
                out[k] = v
            except TypeError:
                out[k] = str(v)
        return out
    return {"value": str(obj)}


def _exit_code(results: list[BatchItemResult], *, fatal: bool) -> int:
    if fatal or any(r.status == "fatal" for r in results):
        return 2
    if any(r.status in {"skipped", "partial"} for r in results):
        return 1
    return 0


def _write_report(mode: BatchMode, results: list[BatchItemResult]) -> Path:
    path = default_data_dir() / "batch_last_report.json"
    payload = {
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "mode": mode,
        "items": [asdict(r) for r in results],
        "exit_code_hint": _exit_code(results, fatal=any(r.status == "fatal" for r in results)),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _print_summary(results: list[BatchItemResult], exit_code: int) -> None:
    print("\n======== 批量汇总 ========")
    for r in results:
        print(
            f"[{r.status}] {r.path} @ {r.scheduled_at}"
            + (f" — {r.reason}" if r.reason else "")
        )
    print(f"退出码: {exit_code}（0=全成功，1=有跳过/部分成功，2=系统错误停止）")

"""命令行入口：login / check / preview / publish / verify。"""

from __future__ import annotations

from publisher_store import exclusive, pack_hash, job_dir, duplicate_post

import argparse
import random
import sys
import time
from datetime import datetime
from pathlib import Path

from xhs_publisher.browser import BrowserSession, warmup_browse
from xhs_publisher.commenter import post_own_comment
from xhs_publisher.config import Config, load_config
from xhs_publisher.content_pack import load_day_packs
from xhs_publisher.job_scheduler import (
    cleanup_comment_job,
    schedule_comment_jobs,
    unschedule_comment_jobs,
)
from xhs_publisher.publisher import publish_one
from xhs_publisher.report import (
    RunLogger,
    render_preview_table,
    save_preview_report,
    write_result_report,
)
from xhs_publisher.schedule import (
    BJ,
    build_confirm_token,
    compute_schedules,
    fmt,
    fmt_iso,
    parse_beijing_datetime,
    verify_confirm_token,
)
from xhs_publisher.session import check_login, login_interactive
from xhs_publisher.state import BatchState, PostState, load_state, save_state
from xhs_publisher.verifier import count_by_title, verify_note

# 退出码
EXIT_OK = 0
EXIT_VALIDATION = 1
EXIT_LOGIN = 2
EXIT_PUBLISH = 3
EXIT_CANCEL = 4


def _parse_posts(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [p.strip() for p in value.split(",") if p.strip()]


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="xhs-publisher",
        description="小红书图文笔记自动发布工具（本机 Playwright）",
    )
    p.add_argument("--config", default="config.yaml", help="配置文件路径")
    sub = p.add_subparsers(dest="command", required=True)

    login = sub.add_parser("login", help="扫码/手动登录并保存登录态")
    login.add_argument("--account", default=None, help="账号别名")
    login.add_argument("--timeout", type=int, default=300, help="登录超时秒数")

    check = sub.add_parser("check", help="检查登录状态")
    check.add_argument("--account", default=None)

    preview = sub.add_parser("preview", help="校验内容包并输出排期预览")
    preview.add_argument("--date", required=True, help="内容日期 YYYY-MM-DD")
    preview.add_argument("--content-root", default=None)
    preview.add_argument("--ready-at", default=None, help='YYYY-MM-DD HH:MM')
    preview.add_argument("--use-default-slots", action="store_true")
    preview.add_argument("--posts", default=None, help="如 p1,p2")
    preview.add_argument("--account", default=None)

    publish = sub.add_parser("publish", help="预览确认后批量定时发布")
    publish.add_argument("--date", required=True)
    publish.add_argument("--content-root", default=None)
    publish.add_argument("--ready-at", default=None)
    publish.add_argument("--use-default-slots", action="store_true")
    publish.add_argument("--posts", default=None)
    publish.add_argument("--account", default=None)
    publish.add_argument("--confirm-token", default=None)
    publish.add_argument("--dry-run", action="store_true")
    publish.add_argument("--continue-on-error", action="store_true")
    publish.add_argument("--yes", action="store_true", help="等价于交互输入「确认」（慎用）")

    verify = sub.add_parser("verify", help="仅核对笔记管理页")
    verify.add_argument("--date", required=True)
    verify.add_argument("--content-root", default=None)
    verify.add_argument("--posts", default=None)
    verify.add_argument("--account", default=None)

    comment = sub.add_parser("comment", help="对自己已发布笔记发表引导评论")
    comment.add_argument("--date", required=True)
    comment.add_argument("--content-root", default=None)
    comment.add_argument("--posts", default=None)
    comment.add_argument("--account", default=None)
    comment.add_argument(
        "--text",
        default=None,
        help="评论文案；默认用 config.yaml 的 auto_comment.text",
    )
    comment.add_argument(
        "--force",
        action="store_true",
        help="强制再评论（忽略已成功/失败记录；也可在未「已发布」时尝试）",
    )

    sched_c = sub.add_parser(
        "schedule-comments",
        help="按笔记定时公开时间，注册本机评论定时任务",
    )
    sched_c.add_argument("--date", required=True)
    sched_c.add_argument("--content-root", default=None)
    sched_c.add_argument("--posts", default=None)
    sched_c.add_argument("--account", default=None)
    sched_c.add_argument(
        "--delay-minutes",
        type=int,
        default=None,
        help="公开后延迟多少分钟再评论（默认读配置）",
    )

    unsched = sub.add_parser("unschedule-comments", help="取消已注册的评论定时任务")
    unsched.add_argument("--date", required=True)
    unsched.add_argument("--posts", default=None)
    unsched.add_argument("--account", default=None)
    return p


def _register_comment_os_jobs(
    cfg: Config,
    content_date: str,
    items: list[tuple[str, str, datetime]],
    delay_minutes: int | None = None,
) -> list:
    if not items:
        return []
    delay = (
        delay_minutes
        if delay_minutes is not None
        else cfg.auto_comment_delay_minutes_after_go_live
    )
    jobs = schedule_comment_jobs(
        project_root=cfg.project_root,
        state_dir=job_dir(cfg.state_dir, cfg.account_alias),
        account=cfg.account_alias,
        content_date=content_date,
        items=items,
        delay_minutes=delay,
        python_exe=sys.executable,
        config_path=cfg.project_root / "config.yaml",
        register_os_task=cfg.auto_comment_schedule_os_task,
    )
    for job in jobs:
        print(f"[{job.post_id}] 评论定时任务: {job.status} — {job.message}")
        print(f"         计划执行: {job.run_at}")
    return jobs


def _record_job(ps, job):
    ps.comment_due_at = job.run_at
    ps.comment_task_name = job.task_name
    ps.comment_status = "registration_failed" if job.status == "failed" else "pending"
    ps.comment_error = job.message if job.status != "registered" else None


def _apply_comment_result(ps: PostState, result) -> None:
    """成败都落盘记录；pending（未公开）也记为 failed，保证只执行一次。"""
    status = result.status
    message = result.message
    # 定时任务/命令已跑过但笔记未公开：记失败，不再自动重试
    if status == "pending":
        status = "failed"
        message = f"已尝试一次但仍未公开：{result.message}"
    ps.comment_status = status
    ps.comment_at = fmt_iso(datetime.now(BJ))
    if result.note_url:
        ps.comment_url = result.note_url
    if result.ok or status == "already_exists":
        ps.comment_error = None
    else:
        ps.comment_error = message


def _cleanup_after_comment(cfg: Config, content_date: str, post_id: str, result_status: str) -> None:
    ok, msg = cleanup_comment_job(
        project_root=cfg.project_root,
        state_dir=job_dir(cfg.state_dir, cfg.account_alias),
        account=cfg.account_alias,
        content_date=content_date,
        post_id=post_id,
        final_status="done",
        final_message=f"评论已执行({result_status})，已清理定时任务",
    )
    print(f"[{post_id}] 评论任务清理: {'OK' if ok else 'WARN'} — {msg}")


def _maybe_auto_comment(
    *,
    page,
    cfg: Config,
    pack,
    ps: PostState,
    content_date: str,
    page_status: str | None,
    logger: RunLogger | None = None,
    force: bool = False,
) -> dict:
    """按配置尝试自评；返回写入结果报告的字段。成败只跑一次并清理定时任务。"""
    info = {"comment_result": "", "comment_note": ""}
    if not cfg.auto_comment_enabled and not force:
        info["comment_result"] = "disabled"
        return info
    if ps.should_skip_comment() and not force:
        info["comment_result"] = ps.comment_status or "skipped"
        info["comment_note"] = "已执行过评论（成功或失败），跳过"
        return info

    result = post_own_comment(
        page,
        title=pack.title,
        text=cfg.auto_comment_text,
        config=cfg,
        content_date=content_date,
        post_id=pack.post_id,
        page_status=page_status or ps.verify_status,
        only_when_published=cfg.auto_comment_only_when_published and not force,
    )
    _apply_comment_result(ps, result)
    recorded = ps.comment_status or result.status
    info["comment_result"] = recorded
    info["comment_note"] = ps.comment_error or result.message
    if logger:
        logger.log(
            post_id=pack.post_id,
            step="comment",
            result=recorded,
            error=None if result.ok else (ps.comment_error or result.message),
            screenshot=str(result.screenshot) if result.screenshot else None,
            extra={"url": result.note_url},
        )
    print(f"[{pack.post_id}] 评论: {recorded} — {info['comment_note']}")
    # 无论成败，执行过后清理本机定时任务，避免再次触发
    try:
        _cleanup_after_comment(cfg, content_date, pack.post_id, recorded)
    except Exception as exc:  # noqa: BLE001
        print(f"[{pack.post_id}] 评论任务清理异常: {exc}")
    return info


def cmd_login(cfg: Config, args: argparse.Namespace) -> int:
    account = args.account or cfg.account_alias
    cfg.ensure_dirs()
    with BrowserSession(cfg, account) as session:
        status = login_interactive(session, timeout_seconds=args.timeout)
    print(status.message)
    return EXIT_OK if status.logged_in else EXIT_LOGIN


def cmd_check(cfg: Config, args: argparse.Namespace) -> int:
    account = args.account or cfg.account_alias
    with BrowserSession(cfg, account) as session:
        assert session.page is not None
        status = check_login(session.page, cfg.step_timeout_ms)
    print(f"账号: {account}")
    print(f"状态: {'已登录' if status.logged_in else '未登录'}")
    print(f"说明: {status.message}")
    print(f"URL: {status.url}")
    return EXIT_OK if status.logged_in else EXIT_LOGIN


def _prepare_batch(cfg: Config, args: argparse.Namespace):
    content_root = Path(args.content_root) if getattr(args, "content_root", None) else cfg.content_root
    posts = _parse_posts(getattr(args, "posts", None))
    packs = load_day_packs(content_root, args.date, posts)
    ready_at = None
    if getattr(args, "ready_at", None):
        ready_at = parse_beijing_datetime(args.ready_at)
    schedules = compute_schedules(
        packs,
        ready_at=ready_at,
        use_default_slots=bool(getattr(args, "use_default_slots", False)),
        margin_minutes=cfg.schedule_margin_minutes,
        interval_minutes=cfg.schedule_interval_minutes,
    )
    token = build_confirm_token(args.date, packs, schedules)
    return packs, schedules, token, content_root


def _batch_has_errors(packs, schedules) -> bool:
    if any(not p.ok for p in packs):
        return True
    for s in schedules:
        if any("早于" in w or "晚于" in w for w in s.warnings):
            return True
    return False


def cmd_preview(cfg: Config, args: argparse.Namespace) -> int:
    cfg.ensure_dirs()
    packs, schedules, token, _ = _prepare_batch(cfg, args)
    table = render_preview_table(args.date, packs, schedules, token)
    print(table)
    path = save_preview_report(cfg.reports_dir, args.date, packs, schedules, token)
    print(f"\n预览已保存: {path}")
    return EXIT_VALIDATION if _batch_has_errors(packs, schedules) else EXIT_OK


def cmd_publish(cfg: Config, args: argparse.Namespace) -> int:
    cfg.ensure_dirs()
    packs, schedules, token, _ = _prepare_batch(cfg, args)

    max_posts = max(1, int(getattr(cfg, "max_posts_per_run", 3) or 3))
    if len(packs) > max_posts:
        print(
            f"降风险：本批 {len(packs)} 篇，单次最多处理 {max_posts} 篇"
            f"（config.max_posts_per_run）。其余请改天或分次发布。"
        )
        packs = list(packs[:max_posts])
        schedules = list(schedules[:max_posts])
        token = build_confirm_token(args.date, packs, schedules)

    if not cfg.auto_comment_enabled:
        print("自动自评已关闭（auto_comment.enabled=false）；需要时请偶尔手写、换说法。")
    if not cfg.allow_cdp_publish_click:
        print("CDP 强制点击已关闭；shadow 点不到时请人手点「定时发布」。")
    print(
        f"篇间停顿 {cfg.inter_post_delay_min}–{cfg.inter_post_delay_max}s，"
        f"排期间隔 {cfg.schedule_interval_minutes} 分钟，"
        f"发布后冷却 {cfg.post_publish_cooldown_seconds}s。"
    )

    table = render_preview_table(args.date, packs, schedules, token)
    print(table)
    save_preview_report(cfg.reports_dir, args.date, packs, schedules, token)

    if _batch_has_errors(packs, schedules):
        print("\n校验失败，整批不提交。请修复后重试。")
        return EXIT_VALIDATION

    # 确认
    if args.confirm_token:
        if not verify_confirm_token(args.confirm_token, args.date, packs, schedules):
            print("confirm-token 无效（内容或排期已变化），已取消。")
            return EXIT_CANCEL
        print("confirm-token 校验通过。")
    elif args.yes:
        print("已通过 --yes 确认。")
    else:
        try:
            answer = input('\n输入「确认」以开始批量提交（其他输入取消）: ').strip()
        except EOFError:
            answer = ""
        if answer != "确认":
            print("已取消，未提交任何内容。")
            return EXIT_CANCEL

    account = args.account or packs[0].account_alias or cfg.account_alias
    cfg.account_alias = account

    batch = load_state(cfg.state_dir, args.date, account)
    def persist():
        if not args.dry_run:
            save_state(cfg.state_dir, batch)

    batch.account_alias = account
    batch.confirm_token = token
    for pack, sched in zip(packs, schedules):
        ps = batch.get(pack.post_id)
        if ps.should_skip_publish():
            continue
        ps.title = pack.title
        ps.content_hash = pack_hash(pack)
        ps.scheduled_at = fmt_iso(sched.scheduled_at)
        ps.confirm_token = token
    persist()

    logger = RunLogger(cfg.logs_dir, args.date)
    results: list[dict] = []
    had_publish_error = False
    comment_job_items: list[tuple[str, str, datetime]] = []

    with BrowserSession(cfg, account) as session:
        assert session.page is not None
        login_status = check_login(session.page, cfg.step_timeout_ms)
        if not login_status.logged_in:
            print(f"登录失效: {login_status.message}")
            logger.log(step="login_check", result="failed", error=login_status.message)
            return EXIT_LOGIN

        # 登录检查后先闲逛，避免打开就直奔发布页
        if not args.dry_run:
            try:
                warmup_browse(session.page, cfg)
                logger.log(step="warmup_browse", result="ok")
            except Exception as exc:  # noqa: BLE001
                print(f"[闲逛] 异常（忽略并继续）: {exc}")
                logger.log(step="warmup_browse", result="failed", error=str(exc))

        for idx, (pack, sched) in enumerate(zip(packs, schedules)):
            ps = batch.get(pack.post_id)
            result_row = {
                "post_id": pack.post_id,
                "title": pack.title,
                "scheduled_at": fmt(sched.scheduled_at),
                "submit_result": "",
                "verify_result": "",
                "note": "",
                "screenshot": None,
                "needs_manual": False,
                "duplicate": False,
            }

            trial = args.dry_run or pack.publish_mode == "dry_run"
            if ps.should_skip_publish():
                if ps.status == "needs_manual_check" or (ps.content_hash and ps.content_hash != pack_hash(pack)):
                    had_publish_error = True
                    result_row["needs_manual"] = True
                    result_row["note"] = "请先核对原作品及素材"
                print(f"[{pack.post_id}] 状态={ps.status}，跳过")
                result_row["submit_result"] = "skipped"
                result_row["verify_result"] = ps.status
                result_row["note"] = result_row["note"] or "已提交/已核对，跳过"
                results.append(result_row)
                logger.log(post_id=pack.post_id, step="skip", result="skipped")
                continue

            duplicate = duplicate_post(batch.posts, ps)
            if duplicate:
                ps.status = "needs_manual_check"
                ps.error = f"素材与本批次 {duplicate} 相同，已阻止重复提交"
                result_row.update(submit_result=ps.status, note=ps.error, needs_manual=True)
                results.append(result_row)
                had_publish_error = True
                persist()
                continue

            # 幂等：提交前先看笔记管理是否已有
            try:
                existing = count_by_title(session.page, pack.title)
            except Exception as exc:  # noqa: BLE001
                had_publish_error = True
                ps.status = "failed"
                ps.error = f"查重失败，未提交: {exc}"
                persist()
                result_row.update(submit_result="precheck_failed", note=ps.error)
                results.append(result_row)
                logger.log(post_id=pack.post_id, step="precheck", result="failed", error=str(exc))
                if not args.continue_on_error:
                    break
                continue
            if existing >= 1:
                print(f"[{pack.post_id}] 笔记管理页已存在该标题，跳过提交，改为核对")
                v = verify_note(
                    session.page,
                    title=pack.title,
                    scheduled_at=sched.scheduled_at,
                    config=cfg,
                    content_date=args.date,
                    post_id=pack.post_id,
                    expect_status=str(pack.verify.get("expect_status", "定时发布")),
                    expect_scheduled_at_match=bool(
                        pack.verify.get("expect_scheduled_at_match", True)
                    ),
                    expect_single_entry=bool(pack.verify.get("expect_single_entry", True)),
                    take_screenshot=bool(pack.verify.get("screenshot", True)),
                )
                ps.status = v.status if v.status in {
                    "verified", "needs_manual_check", "failed", "duplicate"
                } else "submitted"
                if v.status == "duplicate":
                    ps.status = "needs_manual_check"
                ps.verify_status = v.page_status
                ps.verify_count = v.count
                ps.screenshot_path = str(v.screenshot) if v.screenshot else None
                result_row["submit_result"] = "already_exists"
                result_row["verify_result"] = v.status
                result_row["note"] = v.message
                result_row["screenshot"] = ps.screenshot_path
                result_row["needs_manual"] = v.status == "needs_manual_check" or v.duplicate
                result_row["duplicate"] = v.duplicate
                if v.duplicate or not v.ok or v.status == "needs_manual_check":
                    ps.status = "needs_manual_check"
                    had_publish_error = True
                if trial or ps.status != "verified":
                    results.append(result_row)
                    if not trial:
                        persist()
                    continue
                if (
                    cfg.auto_comment_enabled
                    and cfg.auto_comment_schedule_os_task
                    and not ps.should_skip_comment()
                    and v.count >= 1
                    and v.page_status != "已发布"
                ):
                    ps.comment_status = "pending"
                    ps.comment_error = "已安排公开后自动评论"
                    comment_job_items.append(
                        (pack.post_id, pack.title, sched.scheduled_at)
                    )
                    result_row["comment_result"] = "scheduled"
                    result_row["comment_note"] = (
                        f"将在公开时间 +{cfg.auto_comment_delay_minutes_after_go_live} 分钟自动评论"
                    )
                elif (
                    cfg.auto_comment_enabled
                    and v.page_status == "已发布"
                    and not ps.should_skip_comment()
                ):
                    cinfo = _maybe_auto_comment(
                        page=session.page,
                        cfg=cfg,
                        pack=pack,
                        ps=ps,
                        content_date=args.date,
                        page_status=v.page_status,
                        logger=logger,
                    )
                    result_row.update(cinfo)
                results.append(result_row)
                persist()
                continue

            print(f"[{pack.post_id}] 开始发布 → {fmt(sched.scheduled_at)}")
            logger.log(post_id=pack.post_id, step="publish_start", result="ok")

            def before_submit():
                ps.status = "needs_manual_check"
                persist()

            attempt_result = publish_one(
                session.page, pack, sched.scheduled_at, cfg,
                dry_run=trial, content_date=args.date, before_submit=before_submit,
            )
            if not attempt_result.ok:
                # 结果不明：先核对再决定
                print(f"[{pack.post_id}] 提交异常，先核对笔记管理页…")
                try:
                    v = verify_note(
                        session.page,
                        title=pack.title,
                        scheduled_at=sched.scheduled_at,
                        config=cfg,
                        content_date=args.date,
                        post_id=pack.post_id,
                    )
                    if v.count >= 1 and (
                        v.status in {"verified", "needs_manual_check"} or v.duplicate
                    ):
                        # 提交过程报错但管理页已有条目 → 以核对结果为准
                        if v.duplicate:
                            ps.status = "needs_manual_check"
                        else:
                            ps.status = v.status
                        result_row["submit_result"] = "uncertain_but_found"
                        result_row["verify_result"] = v.status
                        result_row["note"] = f"提交报错但管理页已找到: {v.message}"
                        result_row["screenshot"] = str(v.screenshot) if v.screenshot else None
                        result_row["needs_manual"] = (
                            v.status == "needs_manual_check" or v.duplicate
                        )
                        result_row["duplicate"] = v.duplicate
                        results.append(result_row)
                        persist()
                        if not v.ok or v.duplicate or ps.status == "needs_manual_check":
                            had_publish_error = True
                            if not args.continue_on_error:
                                break
                        continue
                except Exception as exc:  # noqa: BLE001
                    logger.log(post_id=pack.post_id, step="verify_after_fail", result="failed", error=str(exc))

                if ps.status != "needs_manual_check":
                    ps.status = "failed"
                ps.error = attempt_result.message
                ps.screenshot_path = str(attempt_result.screenshot) if attempt_result.screenshot else None
                result_row["submit_result"] = ps.status
                result_row["needs_manual"] = ps.status == "needs_manual_check"
                result_row["note"] = attempt_result.message
                result_row["screenshot"] = ps.screenshot_path
                results.append(result_row)
                persist()
                had_publish_error = True
                logger.log(
                    post_id=pack.post_id,
                    step="publish",
                    result="failed",
                    error=attempt_result.message,
                    screenshot=ps.screenshot_path,
                )
                if not args.continue_on_error:
                    print(f"[{pack.post_id}] 失败，停止后续篇目。可用 --continue-on-error 继续。")
                    break
                continue

            ps.status = "filled" if trial else "submitted"
            ps.submitted_at = None if trial else fmt_iso(datetime.now(BJ))
            ps.error = None
            ps.screenshot_path = str(attempt_result.screenshot) if attempt_result.screenshot else None
            result_row["submit_result"] = "dry_run" if trial else "submitted"
            result_row["screenshot"] = ps.screenshot_path
            persist()
            logger.log(
                post_id=pack.post_id,
                step="publish",
                result="ok",
                screenshot=ps.screenshot_path,
            )

            if trial:
                result_row["verify_result"] = "skipped_dry_run"
                results.append(result_row)
            else:
                v = verify_note(
                    session.page,
                    title=pack.title,
                    scheduled_at=sched.scheduled_at,
                    config=cfg,
                    content_date=args.date,
                    post_id=pack.post_id,
                    expect_status=str(pack.verify.get("expect_status", "定时发布")),
                    expect_scheduled_at_match=bool(
                        pack.verify.get("expect_scheduled_at_match", True)
                    ),
                    expect_single_entry=bool(pack.verify.get("expect_single_entry", True)),
                    take_screenshot=bool(pack.verify.get("screenshot", True)),
                )
                if v.duplicate:
                    ps.status = "needs_manual_check"
                    result_row["duplicate"] = True
                    result_row["needs_manual"] = True
                    had_publish_error = True
                elif v.status == "needs_manual_check":
                    had_publish_error = True
                    ps.status = "needs_manual_check"
                    result_row["needs_manual"] = True
                elif v.ok:
                    ps.status = "verified"
                else:
                    ps.status = "needs_manual_check"
                    had_publish_error = True
                ps.verify_status = v.page_status
                ps.verify_count = v.count
                ps.verified_at = fmt_iso(datetime.now(BJ))
                if v.screenshot:
                    ps.screenshot_path = str(v.screenshot)
                result_row["verify_result"] = v.status
                result_row["note"] = v.message
                result_row["screenshot"] = ps.screenshot_path
                logger.log(
                    post_id=pack.post_id,
                    step="verify",
                    result=v.status,
                    error=None if v.ok else v.message,
                    screenshot=ps.screenshot_path,
                )

                # 核对后：已公开则立刻评论；否则登记到点评论任务
                persist()
                if cfg.auto_comment_enabled and ps.status == "verified":
                    if v.page_status == "已发布":
                        cinfo = _maybe_auto_comment(
                            page=session.page,
                            cfg=cfg,
                            pack=pack,
                            ps=ps,
                            content_date=args.date,
                            page_status=v.page_status,
                            logger=logger,
                        )
                        result_row.update(cinfo)
                    elif cfg.auto_comment_schedule_os_task and not ps.should_skip_comment():
                        ps.comment_status = "pending"
                        ps.comment_error = "已安排公开后自动评论"
                        comment_job_items.append(
                            (pack.post_id, pack.title, sched.scheduled_at)
                        )
                        result_row["comment_result"] = "scheduled"
                        result_row["comment_note"] = (
                            f"将在公开时间 +{cfg.auto_comment_delay_minutes_after_go_live} 分钟自动评论"
                        )
                        logger.log(
                            post_id=pack.post_id,
                            step="comment_schedule",
                            result="pending",
                            extra={"scheduled_at": fmt_iso(sched.scheduled_at)},
                        )
                        print(
                            f"[{pack.post_id}] 评论: 已排队，待公开后由定时任务执行"
                        )
                    else:
                        cinfo = _maybe_auto_comment(
                            page=session.page,
                            cfg=cfg,
                            pack=pack,
                            ps=ps,
                            content_date=args.date,
                            page_status=v.page_status,
                            logger=logger,
                        )
                        result_row.update(cinfo)
                        if cinfo["comment_result"] == "pending":
                            result_row["note"] = (
                                (result_row.get("note") or "")
                                + "；评论待笔记公开后执行 comment"
                            ).strip("；")

                results.append(result_row)
                persist()

                # 提交并核对后多停一会儿，再去做下一篇
                cooldown = max(0, int(getattr(cfg, "post_publish_cooldown_seconds", 0) or 0))
                if cooldown and not trial:
                    print(f"[{pack.post_id}] 发布后冷却 {cooldown}s…")
                    time.sleep(cooldown)

                if not v.ok and not args.continue_on_error and v.status != "needs_manual_check":
                    print(f"[{pack.post_id}] 核对失败，停止后续篇目。")
                    break

            # 篇间停顿（小时级，降低批量特征）
            if idx < len(packs) - 1 and not args.dry_run:
                delay = random.randint(cfg.inter_post_delay_min, cfg.inter_post_delay_max)
                mins = delay / 60
                print(f"等待 {delay}s（约 {mins:.0f} 分钟）后处理下一篇…")
                time.sleep(delay)

    if comment_job_items and not args.dry_run:
        print("\n正在注册「公开后自动评论」本机定时任务…")
        jobs = _register_comment_os_jobs(cfg, args.date, comment_job_items)
        for job in jobs:
            _record_job(batch.get(job.post_id), job)
            if job.status == "failed":
                had_publish_error = True
                for row in results:
                    if row["post_id"] == job.post_id:
                        row.update(comment_result="registration_failed", comment_note=job.message)
        persist()

    md, js = write_result_report(cfg.reports_dir, args.date, results)
    print(f"\n结果报告: {md}")
    print(f"JSON: {js}")
    print(f"日志: {logger.path}")

    if had_publish_error:
        return EXIT_PUBLISH
    return EXIT_OK


def cmd_verify(cfg: Config, args: argparse.Namespace) -> int:
    cfg.ensure_dirs()
    packs, schedules, _, _ = _prepare_batch(cfg, args)
    account = args.account or packs[0].account_alias or cfg.account_alias
    cfg.account_alias = account
    batch = load_state(cfg.state_dir, args.date, account)
    results = []
    had_error = False

    with BrowserSession(cfg, account) as session:
        assert session.page is not None
        login_status = check_login(session.page, cfg.step_timeout_ms)
        if not login_status.logged_in:
            print(login_status.message)
            return EXIT_LOGIN

        for pack, sched in zip(packs, schedules):
            v = verify_note(
                session.page,
                title=pack.title,
                scheduled_at=sched.scheduled_at,
                config=cfg,
                content_date=args.date,
                post_id=pack.post_id,
            )
            print(f"[{pack.post_id}] {v.status}: {v.message} (count={v.count})")
            ps = batch.get(pack.post_id)
            if ps.content_hash and ps.content_hash != pack_hash(pack):
                print(f"{pack.post_id} 素材已变化，保留原状态")
                had_error = True
                continue
            ps.title = pack.title
            ps.scheduled_at = ps.scheduled_at or fmt_iso(sched.scheduled_at)
            ps.verify_status = v.page_status
            ps.verify_count = v.count
            if v.screenshot:
                ps.screenshot_path = str(v.screenshot)
            if v.status == "verified":
                ps.status = "verified"
            elif v.status == "needs_manual_check":
                ps.status = "needs_manual_check"
            elif v.duplicate:
                ps.status = "needs_manual_check"
                had_error = True
            else:
                had_error = True
            results.append(
                {
                    "post_id": pack.post_id,
                    "title": pack.title,
                    "scheduled_at": fmt(sched.scheduled_at),
                    "submit_result": "(verify-only)",
                    "verify_result": v.status,
                    "note": v.message,
                    "screenshot": str(v.screenshot) if v.screenshot else None,
                    "needs_manual": v.status == "needs_manual_check",
                    "duplicate": v.duplicate,
                }
            )
        save_state(cfg.state_dir, batch)

    write_result_report(cfg.reports_dir, args.date, results)
    return EXIT_PUBLISH if had_error else EXIT_OK


def cmd_comment(cfg: Config, args: argparse.Namespace) -> int:
    """对当天已提交/已核对的笔记发表引导评论。"""
    cfg.ensure_dirs()
    if args.text:
        cfg.auto_comment_text = args.text.strip()
    cfg.auto_comment_enabled = True

    packs, schedules, _, _ = _prepare_batch(cfg, args)
    account = args.account or packs[0].account_alias or cfg.account_alias
    cfg.account_alias = account
    batch = load_state(cfg.state_dir, args.date, account)
    logger = RunLogger(cfg.logs_dir, args.date)
    results: list[dict] = []
    had_error = False

    print(f"评论文案: {cfg.auto_comment_text}")

    with BrowserSession(cfg, account) as session:
        assert session.page is not None
        login_status = check_login(session.page, cfg.step_timeout_ms)
        if not login_status.logged_in:
            print(login_status.message)
            return EXIT_LOGIN

        for pack, sched in zip(packs, schedules):
            ps = batch.get(pack.post_id)
            if ps.content_hash and ps.content_hash != pack_hash(pack):
                print(f"{pack.post_id} 素材已变化，停止评论")
                had_error = True
                continue
            ps.title = pack.title or ps.title
            if pack.title:
                ps.title = pack.title
            ps.scheduled_at = ps.scheduled_at or fmt_iso(sched.scheduled_at)

            row = {
                "post_id": pack.post_id,
                "title": pack.title,
                "scheduled_at": fmt(sched.scheduled_at),
                "submit_result": "(comment-only)",
                "verify_result": ps.verify_status or "",
                "note": "",
                "screenshot": None,
                "needs_manual": False,
                "duplicate": False,
            }

            if not pack.title:
                row["comment_result"] = "failed"
                row["comment_note"] = "无标题，无法定位笔记"
                had_error = True
                results.append(row)
                continue

            cinfo = _maybe_auto_comment(
                page=session.page,
                cfg=cfg,
                pack=pack,
                ps=ps,
                content_date=args.date,
                page_status=ps.verify_status,
                logger=logger,
                force=bool(args.force),
            )
            row.update(cinfo)
            if cinfo["comment_result"] in {"failed"}:
                # 已记录，不重试；仅标到报告里便于人工查看
                had_error = True
                row["needs_manual"] = True
            results.append(row)
            save_state(cfg.state_dir, batch)

            delay = random.randint(
                max(5, cfg.inter_post_delay_min // 2),
                max(10, cfg.inter_post_delay_max // 2),
            )
            time.sleep(delay)

    md, js = write_result_report(cfg.reports_dir, args.date, results)
    print(f"\n结果报告: {md}")
    print(f"JSON: {js}")
    return EXIT_PUBLISH if had_error else EXIT_OK


def cmd_schedule_comments(cfg: Config, args: argparse.Namespace) -> int:
    cfg.ensure_dirs()
    packs, schedules, _, _ = _prepare_batch(cfg, args)
    account = args.account or packs[0].account_alias or cfg.account_alias
    cfg.account_alias = account
    batch = load_state(cfg.state_dir, args.date, account)
    items: list[tuple[str, str, datetime]] = []
    for pack, sched in zip(packs, schedules):
        ps = batch.get(pack.post_id)
        if ps.should_skip_comment():
            print(f"[{pack.post_id}] 已评论过，跳过注册")
            continue
        if not pack.title:
            continue
        items.append((pack.post_id, pack.title, sched.scheduled_at))
        ps.comment_status = ps.comment_status or "pending"
        ps.comment_error = "已安排公开后自动评论"
    save_state(cfg.state_dir, batch)
    if not items:
        print("没有需要注册的评论任务")
        return EXIT_OK
    jobs = _register_comment_os_jobs(
        cfg, args.date, items, delay_minutes=args.delay_minutes
    )
    failed = [j for j in jobs if j.status == "failed"]
    for job in jobs:
        _record_job(batch.get(job.post_id), job)
    save_state(cfg.state_dir, batch)
    return EXIT_PUBLISH if failed else EXIT_OK


def cmd_unschedule_comments(cfg: Config, args: argparse.Namespace) -> int:
    posts = _parse_posts(args.posts)
    results = unschedule_comment_jobs(job_dir(cfg.state_dir, cfg.account_alias), args.date, posts)
    if not results:
        print("没有可取消的评论任务记录")
        return EXIT_OK
    batch = load_state(cfg.state_dir, args.date, cfg.account_alias)
    for post_id, ok, msg in results:
        ps = batch.get(post_id)
        if ok and not ps.should_skip_comment():
            ps.comment_status = "cancelled"
            ps.comment_task_name = None
            ps.comment_error = None
        print(f"[{post_id}] {'OK' if ok else 'FAIL'} — {msg}")
    save_state(cfg.state_dir, batch)
    return EXIT_OK if all(ok for _, ok, _ in results) else EXIT_PUBLISH


def main(argv: list[str] | None = None) -> int:
    print("Xiaohongshu is disabled. Historical records are read-only.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

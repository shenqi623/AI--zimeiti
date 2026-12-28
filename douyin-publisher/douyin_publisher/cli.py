"""命令行入口：login / check / preview / publish / verify / stats。"""

from __future__ import annotations

from publisher_store import exclusive, pack_hash, account_suffix, duplicate_post

import argparse
import asyncio
import sys
from datetime import datetime
from pathlib import Path

from douyin_publisher.browser import launch_browser
from douyin_publisher.commenter import (
    NOTE_URL_TMPL,
    cleanup_windows_comment_task,
    comment_already_attempted,
    post_comment,
    register_windows_comment_task,
    resolve_aweme_id_from_manage,
    schedule_comment_fields,
    wait_until,
)
from douyin_publisher.config import PROJECT_ROOT, AppConfig, load_config
from douyin_publisher.content_pack import load_day_packs
from douyin_publisher.proxy_env import disable_system_proxy_env
from douyin_publisher.publisher import pause_between_posts, publish_one
from douyin_publisher.report import (
    PostResult,
    build_preview_table,
    create_run_logger,
    save_preview_report,
    save_result_report,
)
from douyin_publisher.schedule import (
    TZ_SHANGHAI,
    apply_schedules,
    compute_schedules,
    ensure_tz,
    format_scheduled_at,
    make_confirm_token,
    now_shanghai,
    to_iso_shanghai,
    validate_schedule_window,
    verify_confirm_token,
)
from douyin_publisher.session import LoginRequiredError, check_login, ensure_logged_in, login_interactive
from douyin_publisher.state import BatchState, PostState, load_state, save_state
from douyin_publisher.stats_collector import collect_stats
from douyin_publisher.stats_schedule import (
    query_windows_stats_task,
    register_windows_stats_task,
    unregister_windows_stats_task,
)
from douyin_publisher.verifier import title_already_scheduled, verify_one

EXIT_OK = 0
EXIT_VALIDATION = 1
EXIT_LOGIN = 2
EXIT_PUBLISH = 3
EXIT_CANCEL = 4


def _parse_posts(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [p.strip() for p in value.split(",") if p.strip()]


def _parse_ready_at(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(text, fmt)
            return dt.replace(tzinfo=TZ_SHANGHAI)
        except ValueError:
            continue
    return datetime.fromisoformat(text).astimezone(TZ_SHANGHAI)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="douyin_publisher", description="抖音图文自动发布工具")
    parser.add_argument("--config", type=str, default=None, help="配置文件路径")
    sub = parser.add_subparsers(dest="command", required=True)

    p_login = sub.add_parser("login", help="打开浏览器扫码登录")
    p_login.add_argument("--account", default=None)

    p_check = sub.add_parser("check", help="检查登录状态")
    p_check.add_argument("--account", default=None)

    for name in ("preview", "publish", "verify"):
        p = sub.add_parser(name, help={
            "preview": "校验并输出排期预览",
            "publish": "确认后批量定时发布",
            "verify": "核对作品管理页",
        }[name])
        p.add_argument("--date", required=True, help="内容日期 YYYY-MM-DD")
        p.add_argument("--account", default=None)
        p.add_argument("--content-root", default=None)
        p.add_argument("--posts", default=None, help="仅处理指定篇目，如 p1,p3")
        if name in {"preview", "publish"}:
            p.add_argument("--ready-at", default=None, help='内容就绪时间 "YYYY-MM-DD HH:MM"')
            p.add_argument("--use-default-slots", action="store_true")
        if name == "publish":
            p.add_argument("--confirm-token", default=None)
            p.add_argument("--dry-run", action="store_true")
            p.add_argument("--continue-on-error", action="store_true")
            p.add_argument("--yes", action="store_true", help="等同于交互输入「确认」（慎用）")

    p_comment = sub.add_parser("comment", help="到点后为已发布作品自动发评论")
    p_comment.add_argument("--date", required=True, help="内容日期 YYYY-MM-DD")
    p_comment.add_argument("--account", default=None)
    p_comment.add_argument("--posts", default=None, help="仅处理指定篇目，如 p1,p3")
    p_comment.add_argument(
        "--force",
        action="store_true",
        help="忽略 comment_at 立即尝试（不会重试已成功/失败的篇目）",
    )
    p_comment.add_argument(
        "--wait",
        action="store_true",
        help="若未到点则等待到 comment_at 再发",
    )

    p_stats = sub.add_parser("stats", help="采集创作者中心数据到本地 JSON（发给 Grok 复盘）")
    p_stats.add_argument(
        "--date",
        default="today",
        help='快照日期 YYYY-MM-DD，或 "today"（默认 today）',
    )
    p_stats.add_argument("--account", default=None)

    p_ss = sub.add_parser(
        "stats-schedule",
        help="注册/删除/查询每日 stats 采集的 Windows 计划任务",
    )
    p_ss.add_argument(
        "action",
        choices=("install", "remove", "status"),
        help="install=注册每日任务, remove=删除, status=查询",
    )
    p_ss.add_argument("--account", default=None)
    p_ss.add_argument(
        "--time",
        default=None,
        help='每日执行时间 HH:MM（默认读 config stats_schedule.time，当前 12:10）',
    )

    return parser


def _resolve_stats_date(value: str) -> str:
    text = (value or "today").strip().lower()
    if text in {"today", "今日", "今天"}:
        return now_shanghai().strftime("%Y-%m-%d")
    datetime.strptime(text, "%Y-%m-%d")  # validate
    return text


async def _plan_auto_comment(session, st: PostState, pack, cfg: AppConfig) -> None:
    """提交成功后：写入评论计划、解析作品 ID、注册 Windows 计划任务。

    作品 ID 必须在发布阶段尽量拿到并写入 state；没有 ID 则不注册计划任务，
    避免到点空跑后再人工补发。
    """
    if pack.scheduled_at is None:
        return
    schedule_comment_fields(st, pack.scheduled_at, cfg)
    if not cfg.auto_comment_enabled:
        print(f"{pack.post_id}: 自动评论已关闭")
        return

    if not st.content_id:
        last_err = ""
        for attempt in range(1, 4):
            try:
                print(f"{pack.post_id}: 解析作品 ID（第 {attempt}/3 次）…")
                aweme_id = await resolve_aweme_id_from_manage(session, pack.title)
                if aweme_id:
                    st.content_id = aweme_id
                    st.note_url = NOTE_URL_TMPL.format(aweme_id=aweme_id)
                    print(f"{pack.post_id}: 已解析作品 ID {aweme_id}")
                    break
                last_err = "未匹配到 ID"
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
                print(f"{pack.post_id}: 解析作品 ID 失败: {exc}")
            await asyncio.sleep(2)

        if not st.content_id:
            print(
                f"{pack.post_id}: 警告 — 未能解析作品 ID（{last_err}），"
                "本次不注册自动评论任务，避免空跑；请发布后在作品管理确认后再处理。"
            )
            st.comment_status = "failed"
            st.comment_error = f"发布后未能解析作品 ID: {last_err}"
            st.commented_at = datetime.now().isoformat(timespec="seconds")
            return

    if st.comment_at:
        print(f"{pack.post_id}: 计划评论时间 {st.comment_at}")

    if cfg.auto_comment_register_os_task and st.comment_at and st.content_id:
        ok, msg = register_windows_comment_task(
            content_date=pack.content_date,
            post_id=pack.post_id,
            comment_at=ensure_tz(datetime.fromisoformat(st.comment_at)),
            project_root=PROJECT_ROOT,
            account=cfg.account_alias,
        )
        print(f"{pack.post_id}: {msg}")
        if ok:
            st.comment_task_name = f"douyin-comment-{pack.content_date}-{pack.post_id}{account_suffix(cfg.account_alias)}"
        else:
            st.comment_status = "registration_failed"
            st.comment_error = msg
    elif not st.content_id:
        print(f"{pack.post_id}: 无作品 ID，跳过注册计划任务")


def _prepare_batch(args: argparse.Namespace, cfg: AppConfig):
    if args.content_root:
        cfg.content_root = Path(args.content_root).resolve()
    account = args.account or cfg.account_alias
    posts = _parse_posts(getattr(args, "posts", None))
    packs = load_day_packs(cfg.content_root, args.date, cfg, posts=posts)
    ready_at = _parse_ready_at(getattr(args, "ready_at", None))
    use_default = bool(getattr(args, "use_default_slots", False))
    schedules = compute_schedules(
        packs, cfg, ready_at=ready_at, use_default_slots=use_default
    )
    apply_schedules(packs, schedules)
    return account, packs, schedules


def cmd_preview(args: argparse.Namespace, cfg: AppConfig) -> int:
    account, packs, schedules = _prepare_batch(args, cfg)
    table = build_preview_table(args.date, packs, schedules)
    print(table)
    path = save_preview_report(cfg.reports_dir, args.date, packs, schedules)
    print(f"\n预览已保存: {path}")

    has_error = any(not p.ok for p in packs)
    has_sched_error = any(
        any("早于" in w or "晚于" in w for w in s.warnings) for s in schedules
    )
    # 将排期窗口失败也记入校验失败
    for pack, sched in zip(packs, schedules, strict=True):
        ok, msg = validate_schedule_window(sched.scheduled_at, cfg)
        if not ok:
            print(f"[排期错误] {pack.post_id}: {msg}")
            has_sched_error = True

    token = make_confirm_token(packs, schedules)
    print(f"\n非交互发布可用: python -m douyin_publisher publish --date {args.date} --confirm-token {token}")
    return EXIT_VALIDATION if (has_error or has_sched_error) else EXIT_OK


async def _async_login(cfg: AppConfig, account: str) -> int:
    async with launch_browser(cfg, account) as session:
        ok = await login_interactive(session)
        return EXIT_OK if ok else EXIT_LOGIN


async def _async_check(cfg: AppConfig, account: str) -> int:
    async with launch_browser(cfg, account) as session:
        ok = await check_login(session)
        if ok:
            print(f"账号 {account}: 已登录")
            return EXIT_OK
        print(f"账号 {account}: 未登录或已失效")
        return EXIT_LOGIN


async def _async_publish(args: argparse.Namespace, cfg: AppConfig) -> int:
    account, packs, schedules = _prepare_batch(args, cfg)
    table = build_preview_table(args.date, packs, schedules)
    print(table)
    save_preview_report(cfg.reports_dir, args.date, packs, schedules)

    # 校验失败整批不提交
    if any(not p.ok for p in packs):
        print("存在校验失败的篇目，整批不提交。请先修复后重试。")
        return EXIT_VALIDATION

    sched_fail = False
    for pack, sched in zip(packs, schedules, strict=True):
        ok, msg = validate_schedule_window(sched.scheduled_at, cfg)
        if not ok:
            print(f"[排期错误] {pack.post_id}: {msg}")
            sched_fail = True
    if sched_fail:
        print("排期不满足平台时间窗口，不自动改时间，已停止。")
        return EXIT_VALIDATION

    token = make_confirm_token(packs, schedules)
    dry_run = bool(args.dry_run)

    if not dry_run:
        if args.confirm_token:
            if not verify_confirm_token(args.confirm_token, packs, schedules):
                print("confirm-token 无效（内容或排期已变化）。请重新 preview。")
                return EXIT_CANCEL
        elif args.yes:
            print("已通过 --yes 确认。")
        else:
            print(f"\nconfirm-token: {token}")
            answer = input('请输入「确认」以继续提交（其他输入取消）: ').strip()
            if answer != "确认":
                print("已取消。")
                return EXIT_CANCEL

        # 确认可能等了较久：原排期若已不足「当前+2小时」，平台会拒收并显示默认时间
        sched_fail = False
        for pack, sched in zip(packs, schedules, strict=True):
            ok, msg = validate_schedule_window(
                sched.scheduled_at, cfg, include_safety=False
            )
            if not ok:
                print(f"[排期错误] {pack.post_id}: {msg}")
                sched_fail = True
        if sched_fail:
            print("确认后时间已推移，原排期不再满足平台窗口。请重新运行 publish（会按当前时间重算）。")
            return EXIT_VALIDATION

    batch = load_state(cfg.state_dir, args.date, account)
    def persist():
        if not args.dry_run:
            save_state(cfg.state_dir, batch)

    batch.account_alias = account
    batch.confirm_token = token
    for pack, sched in zip(packs, schedules, strict=True):
        st = batch.get(pack.post_id) or PostState(post_id=pack.post_id)
        if batch.should_skip(pack.post_id):
            continue
        st.title = pack.title
        st.content_hash = pack_hash(pack)
        st.scheduled_at = to_iso_shanghai(sched.scheduled_at)
        batch.upsert(st)
    persist()

    logger = create_run_logger(cfg.logs_dir, args.date)
    results: list[PostResult] = []
    exit_code = EXIT_OK

    try:
        async with launch_browser(cfg, account) as session:
            await ensure_logged_in(session, cfg)

            for idx, (pack, sched) in enumerate(zip(packs, schedules, strict=True)):
                st = batch.get(pack.post_id) or PostState(post_id=pack.post_id, title=pack.title)
                result = PostResult(
                    post_id=pack.post_id,
                    title=pack.title,
                    scheduled_at=format_scheduled_at(sched.scheduled_at),
                    validation="通过",
                    warnings=[c.message for c in pack.warnings] + sched.warnings,
                )

                if st.status == "needs_manual_check" or (st.content_hash and st.content_hash != pack_hash(pack)):
                    result.needs_manual = True
                    result.submit_result = "暂停提交，请先 verify 核对原作品及素材"
                    print(pack.post_id, result.submit_result)
                    results.append(result)
                    exit_code = EXIT_PUBLISH
                    continue
                if batch.should_skip(pack.post_id):
                    print(f"跳过已提交篇目: {pack.post_id}")
                    result.submit_result = f"跳过({st.status})"
                    result.verify_result = st.status
                    results.append(result)
                    continue

                duplicate = duplicate_post(batch.posts, st)
                if duplicate:
                    st.status = "needs_manual_check"
                    st.error = f"素材与本批次 {duplicate} 相同，已阻止重复提交"
                    result.submit_result = st.error
                    result.needs_manual = True
                    exit_code = EXIT_PUBLISH
                    persist()
                    results.append(result)
                    continue

                print(f"\n=== 处理 {pack.post_id}: {pack.title} ===")
                # 重试前检查是否已存在
                if st.retries > 0:
                    already = await title_already_scheduled(
                        session, pack.title, pack.verify.get("expect_status") or cfg.expect_status
                    )
                    if already:
                        print(f"{pack.post_id} 作品管理页已有定时记录，跳过提交。")
                        st.status = "submitted"
                        batch.upsert(st)
                        persist()
                        result.submit_result = "已存在，跳过"
                        v = await verify_one(session, pack, cfg, cfg.screenshots_dir)
                        result.verify_result = v.message
                        result.entry_count = v.entry_count
                        result.status_text = v.status_text
                        result.screenshot = str(v.screenshot) if v.screenshot else None
                        results.append(result)
                        continue

                def before_submit():
                    st.status = "needs_manual_check"
                    batch.upsert(st)
                    persist()

                outcome = await publish_one(
                    session,
                    pack,
                    cfg,
                    logger,
                    dry_run=dry_run or pack.publish_mode == "dry_run",
                    before_submit=before_submit,
                    screenshots_dir=cfg.screenshots_dir,
                )
                result.submit_result = outcome.message or outcome.status
                if outcome.screenshot:
                    result.screenshot = str(outcome.screenshot)
                    st.screenshot_path = str(outcome.screenshot)

                if outcome.status == "filled":
                    st.status = "filled"
                    result.submit_result = "dry-run 已填写"
                elif outcome.ok and outcome.status == "submitted":
                    st.status = "submitted"
                    st.submitted_at = datetime.now().isoformat(timespec="seconds")
                    batch.upsert(st)
                    persist()
                    # 核对
                    if pack.verify.get("open_manager_after_publish", True) and not dry_run:
                        v = await verify_one(session, pack, cfg, cfg.screenshots_dir)
                        result.verify_result = v.message
                        result.entry_count = v.entry_count
                        result.status_text = v.status_text
                        result.matched_time = v.time_matched
                        if v.screenshot:
                            result.screenshot = str(v.screenshot)
                            st.screenshot_path = str(v.screenshot)
                        if v.duplicate:
                            st.status = "needs_manual_check"
                            result.needs_manual = True
                            result.errors.append(v.message)
                            exit_code = EXIT_PUBLISH
                        elif v.status == "verified":
                            st.status = "verified"
                            st.verified_at = datetime.now().isoformat(timespec="seconds")
                        elif v.status == "needs_manual_check":
                            st.status = "needs_manual_check"
                            result.needs_manual = True
                            exit_code = EXIT_PUBLISH
                        else:
                            st.status = "needs_manual_check"
                            result.errors.append(v.message)
                            exit_code = EXIT_PUBLISH
                    if st.status == "verified":
                        await _plan_auto_comment(session, st, pack, cfg)
                else:
                    if st.status != "needs_manual_check":
                        st.status = outcome.status
                    st.error = outcome.message
                    st.retries += 1
                    result.errors.append(outcome.message)
                    if st.status == "needs_manual_check":
                        result.needs_manual = True
                        exit_code = EXIT_PUBLISH
                        # 短信验证未完成等：先看管理页是否其实已提交
                        if not dry_run:
                            already = await title_already_scheduled(
                                session, pack.title, cfg.expect_status
                            )
                            if already:
                                st.status = "submitted"
                                st.error = None
                                result.submit_result = "管理页已确认存在，视为已提交"
                                result.needs_manual = False
                                await _plan_auto_comment(session, st, pack, cfg)
                            elif not args.continue_on_error:
                                batch.upsert(st)
                                persist()
                                results.append(result)
                                print(
                                    f"{pack.post_id} 需人工处理（{outcome.message}），已停止后续篇目。"
                                    "请运行 verify 核对后再决定是否补发。"
                                )
                                for rest in packs[idx + 1 :]:
                                    results.append(
                                        PostResult(
                                            post_id=rest.post_id,
                                            title=rest.title,
                                            scheduled_at=format_scheduled_at(rest.scheduled_at)
                                            if rest.scheduled_at
                                            else None,
                                            validation="通过",
                                            submit_result="未处理",
                                        )
                                    )
                                break
                    else:
                        exit_code = EXIT_PUBLISH
                        if st.retries <= 1 and not dry_run:
                            already = await title_already_scheduled(
                                session, pack.title, cfg.expect_status
                            )
                            if already:
                                st.status = "submitted"
                                result.submit_result = "失败后核对发现已提交"
                                await _plan_auto_comment(session, st, pack, cfg)
                            elif not args.continue_on_error:
                                batch.upsert(st)
                                persist()
                                results.append(result)
                                print(f"{pack.post_id} 失败，停止后续篇目。可用 --continue-on-error 继续。")
                                for rest in packs[idx + 1 :]:
                                    results.append(
                                        PostResult(
                                            post_id=rest.post_id,
                                            title=rest.title,
                                            scheduled_at=format_scheduled_at(rest.scheduled_at)
                                            if rest.scheduled_at
                                            else None,
                                            validation="通过",
                                            submit_result="未处理",
                                        )
                                    )
                                break

                if st.comment_status in {"failed", "registration_failed"}:
                    exit_code = EXIT_PUBLISH
                    result.errors.append(st.comment_error or "评论安排失败")
                batch.upsert(st)
                persist()
                results.append(result)

                if (
                    idx < len(packs) - 1
                    and not dry_run
                    and st.status not in {"failed", "needs_manual_check"}
                ):
                    print(
                        f"篇目间隔停顿 {cfg.post_pause_min}–{cfg.post_pause_max} 秒……"
                    )
                    await pause_between_posts(cfg)

    except LoginRequiredError as exc:
        print(str(exc))
        return EXIT_LOGIN

    md, js = save_result_report(cfg.reports_dir, args.date, results)
    print(f"\n结果报告: {md}")
    print(f"JSON 报告: {js}")
    print(f"日志: {logger.path}")
    return exit_code


async def _async_verify(args: argparse.Namespace, cfg: AppConfig) -> int:
    account, packs, schedules = _prepare_batch(args, cfg)
    apply_schedules(packs, schedules)
    batch = load_state(cfg.state_dir, args.date, account)
    results: list[PostResult] = []
    exit_code = EXIT_OK

    try:
        async with launch_browser(cfg, account) as session:
            await ensure_logged_in(session, cfg)
            for pack, sched in zip(packs, schedules, strict=True):
                print(f"核对 {pack.post_id}: {pack.title}")
                st = batch.get(pack.post_id) or PostState(post_id=pack.post_id, title=pack.title)
                # 核对必须用发布时写入的定时，不能按当前时间重算
                if st.scheduled_at:
                    pack.scheduled_at = ensure_tz(datetime.fromisoformat(st.scheduled_at))
                v = await verify_one(session, pack, cfg, cfg.screenshots_dir)
                if st.content_hash and st.content_hash != pack_hash(pack):
                    print(f"{pack.post_id} 素材已变化，保留原状态")
                    exit_code = EXIT_PUBLISH
                    continue
                st.scheduled_at = st.scheduled_at or to_iso_shanghai(sched.scheduled_at)
                if v.status == "verified":
                    st.status = "verified"
                    st.verified_at = datetime.now().isoformat(timespec="seconds")
                elif v.status == "needs_manual_check":
                    st.status = "needs_manual_check"
                else:
                    st.status = "needs_manual_check"
                    exit_code = EXIT_PUBLISH
                if v.screenshot:
                    st.screenshot_path = str(v.screenshot)
                st.verify_detail = {
                    "entry_count": v.entry_count,
                    "status_text": v.status_text,
                    "time_matched": v.time_matched,
                    "message": v.message,
                }
                batch.upsert(st)
                save_state(cfg.state_dir, batch)
                results.append(
                    PostResult(
                        post_id=pack.post_id,
                        title=pack.title,
                        scheduled_at=format_scheduled_at(pack.scheduled_at or sched.scheduled_at),
                        validation="通过" if pack.ok else "失败",
                        submit_result=st.status,
                        verify_result=v.message,
                        entry_count=v.entry_count,
                        status_text=v.status_text,
                        matched_time=v.time_matched,
                        screenshot=str(v.screenshot) if v.screenshot else None,
                        needs_manual=v.status == "needs_manual_check",
                        errors=[] if v.ok else [v.message],
                    )
                )
                if v.duplicate:
                    exit_code = EXIT_PUBLISH
    except LoginRequiredError as exc:
        print(str(exc))
        return EXIT_LOGIN

    md, js = save_result_report(cfg.reports_dir, args.date, results)
    print(f"结果报告: {md}\n{js}")
    return exit_code


async def _async_comment(args: argparse.Namespace, cfg: AppConfig) -> int:
    account = args.account or cfg.account_alias
    batch = load_state(cfg.state_dir, args.date, account)
    batch.account_alias = account
    wanted = _parse_posts(args.posts)
    post_ids = wanted or sorted(batch.posts.keys())
    if not post_ids:
        # 无状态文件时，从内容包建空计划
        try:
            _, packs, schedules = _prepare_batch(args, cfg)
        except FileNotFoundError as exc:
            print(str(exc))
            return EXIT_VALIDATION
        for pack, sched in zip(packs, schedules, strict=True):
            st = PostState(post_id=pack.post_id, title=pack.title)
            st.scheduled_at = to_iso_shanghai(sched.scheduled_at)
            schedule_comment_fields(st, sched.scheduled_at, cfg)
            batch.upsert(st)
        save_state(cfg.state_dir, batch)
        post_ids = [p.post_id for p in packs]

    if not cfg.auto_comment_enabled and not args.force:
        print("auto_comment.enabled=false，已跳过。")
        return EXIT_OK

    logger = create_run_logger(cfg.logs_dir, args.date)
    exit_code = EXIT_OK

    try:
        async with launch_browser(cfg, account) as session:
            await ensure_logged_in(session, cfg)
            for post_id in post_ids:
                st = batch.get(post_id)
                if not st:
                    print(f"状态中无 {post_id}，跳过")
                    continue
                # 成功或失败都只执行一次，只保留结果
                if comment_already_attempted(st):
                    print(
                        f"{post_id}: 已执行过评论（{st.comment_status}），跳过"
                        + (f" — {st.comment_error}" if st.comment_error else "")
                    )
                    continue

                text = st.comment_text or cfg.auto_comment_text
                if st.comment_at and not args.force:
                    due = ensure_tz(datetime.fromisoformat(st.comment_at))
                    if now_shanghai() < due:
                        if args.wait:
                            print(f"{post_id}: 等待至 {st.comment_at} …")
                            await wait_until(due)
                        else:
                            print(f"{post_id}: 未到评论时间 {st.comment_at}（可用 --wait / --force）")
                            continue

                def _finish_attempt(status: str, error: str | None = None) -> None:
                    st.comment_status = status  # type: ignore[assignment]
                    st.commented_at = datetime.now().isoformat(timespec="seconds")
                    st.comment_error = error
                    _, clean_msg = cleanup_windows_comment_task(
                        content_date=args.date,
                        post_id=post_id,
                        project_root=PROJECT_ROOT,
                        task_name=st.comment_task_name,
                        account=account,
                    )
                    st.comment_task_name = None
                    print(f"{post_id}: {clean_msg}")
                    batch.upsert(st)
                    save_state(cfg.state_dir, batch)

                if not st.content_id:
                    print(f"{post_id}: 解析作品 ID…")
                    aweme_id = await resolve_aweme_id_from_manage(session, st.title)
                    if not aweme_id:
                        print(f"{post_id}: 无法解析作品 ID（记为失败，不再重试）")
                        _finish_attempt("failed", "无法解析作品 ID")
                        exit_code = EXIT_PUBLISH
                        continue
                    st.content_id = aweme_id
                    st.note_url = NOTE_URL_TMPL.format(aweme_id=aweme_id)

                print(f"{post_id}: 发送评论 → {st.content_id}")
                outcome = await post_comment(
                    session,
                    aweme_id=st.content_id,
                    text=text,
                    logger=logger,
                    post_id=post_id,
                )
                if outcome.ok:
                    print(f"{post_id}: {outcome.message}")
                    _finish_attempt("posted")
                else:
                    print(f"{post_id}: 评论失败 — {outcome.message}（记为失败，不再重试）")
                    _finish_attempt("failed", outcome.message)
                    exit_code = EXIT_PUBLISH
    except LoginRequiredError as exc:
        print(str(exc))
        return EXIT_LOGIN

    print(f"日志: {logger.path}")
    return exit_code


async def _async_stats(args: argparse.Namespace, cfg: AppConfig) -> int:
    date = _resolve_stats_date(args.date)
    account = args.account or cfg.account_alias
    cfg.account_alias = account
    cfg.ensure_dirs()
    print(f"采集账号 {account} 的数据快照 → {cfg.stats_dir / f'douyin-stats-{date}.json'}")
    print("请勿与 publish 同时运行（共用同一登录态浏览器目录）。")
    if cfg.no_proxy:
        disable_system_proxy_env()
        print("已禁用代理（与发布相同：清环境变量 + Chrome --no-proxy-server）。")
    try:
        async with launch_browser(cfg, account) as session:
            await ensure_logged_in(session, cfg)
            snap, out = await collect_stats(session, cfg, date=date)
    except LoginRequiredError as exc:
        print(str(exc))
        return EXIT_LOGIN
    except Exception as exc:  # noqa: BLE001
        print(f"采集失败: {exc}")
        return EXIT_PUBLISH

    print(f"已写入: {out}")
    print(
        f"账号粉丝={snap.account.fans} | "
        f"近7日播放={snap.account.last_7d.plays} | "
        f"作品={len(snap.posts)} | 评论={len(snap.comments)}"
    )
    extras = snap.quality.get("comment_count_extra") or {}
    if extras:
        print(f"后台评论计数少于实采 {len(extras)} 篇（空内容评论等），已写入 quality.comment_count_extra")
    if (not snap.quality["list_complete"] or snap.quality["comment_gaps"]
            or snap.quality["missing_overview"] or snap.quality["errors"]
            or any(p.missing_fields for p in snap.posts)):
        print("采集不完整，详见 JSON 中的 quality 和 missing_fields")
        return EXIT_PUBLISH
    return EXIT_OK


def cmd_stats_schedule(args: argparse.Namespace, cfg: AppConfig) -> int:
    account = args.account or cfg.account_alias
    time_hhmm = args.time or cfg.stats_schedule_time
    if args.action == "install":
        if not cfg.stats_schedule_enabled and not args.time:
            print("config 中 stats_schedule.enabled=false；仍继续注册（显式 install）。")
        ok, msg = register_windows_stats_task(
            project_root=PROJECT_ROOT,
            account=account,
            time_hhmm=time_hhmm,
        )
        print(msg)
        return EXIT_OK if ok else EXIT_PUBLISH
    if args.action == "remove":
        ok, msg = unregister_windows_stats_task(project_root=PROJECT_ROOT, account=account)
        print(msg)
        return EXIT_OK if ok else EXIT_PUBLISH
    ok, msg = query_windows_stats_task(account)
    print(msg)
    return EXIT_OK if ok else EXIT_VALIDATION


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    if cfg.no_proxy:
        disable_system_proxy_env()
    account = getattr(args, "account", None) or cfg.account_alias

    try:
        if args.command == "login":
            return asyncio.run(_async_login(cfg, account))
        if args.command == "check":
            return asyncio.run(_async_check(cfg, account))
        if args.command == "preview":
            return cmd_preview(args, cfg)
        if args.command == "stats":
            cfg.account_alias = account
            # stats 的 date 可能是 today；锁用解析后的日历日
            lock_date = _resolve_stats_date(args.date)
            with exclusive("douyin", lock_date):
                return asyncio.run(_async_stats(args, cfg))
        if args.command == "stats-schedule":
            return cmd_stats_schedule(args, cfg)

        handlers = {"publish": _async_publish, "verify": _async_verify, "comment": _async_comment}
        if args.command in handlers:
            cfg.account_alias = account
            with exclusive("douyin", args.date):
                return asyncio.run(handlers[args.command](args, cfg))
    except FileNotFoundError as exc:
        print(str(exc))
        return EXIT_VALIDATION
    except Exception as exc:  # noqa: BLE001
        text = str(exc)
        if "ERR_NAME_NOT_RESOLVED" in text or "net::ERR_" in text:
            print("无法打开抖音创作者中心：浏览器没能解析或连上 creator.douyin.com。")
            print("这不是内容包问题，今天的篇目也还没有提交。")
            if cfg.no_proxy:
                print("当前配置强制浏览器直连、不走代理。若本机 Chrome 直连解析失败，需要先恢复网络或代理后再试。")
            return EXIT_PUBLISH
        raise

    parser.print_help()
    return EXIT_VALIDATION

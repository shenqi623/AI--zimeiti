from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from rich import print as rprint

from wechat_mp_publisher.core.client import WeChatAPIError, WeChatClient
from wechat_mp_publisher.core.cli_path import resolve_material_path
from wechat_mp_publisher.core.config import (
    ensure_config_file,
    load_config,
    load_credentials,
)

app = typer.Typer(
    name="wechat-mp",
    help="微信公众号草稿工具（官方 API，强制直连不走代理）",
    add_completion=False,
    no_args_is_help=True,
)


def _client() -> WeChatClient:
    return WeChatClient(load_credentials())


def _account_id() -> str:
    """
    数据分析统一账户键。
    优先 WECHAT_MP_ACCOUNT；否则用 AppID。禁止脚本再写死 account=default，
    否则会与 CLI 双账户并存，导致 work_id/标题漂移。
    """
    import os

    override = (os.getenv("WECHAT_MP_ACCOUNT") or "").strip()
    if override:
        return override
    try:
        return load_credentials().app_id
    except RuntimeError:
        return "default"


@app.callback()
def check_store(ctx: typer.Context):
    from .core.storage import startup, exclusive
    if ctx.invoked_subcommand in ("stats-scrape","stats-preflight","stats-base-inputs","stats-run-v2","sync","verify","stats-daily","stats-import","import"):
        ctx.with_resource(exclusive("wechat-release"))
    startup(_account_id())


@app.command("login")
def login(
    account: str = typer.Option("default", "--account", "-a", help="本地浏览器配置别名"),
    timeout: int = typer.Option(300, "--timeout", help="扫码等待秒数"),
) -> None:
    """打开公众平台并扫码登录（个人号抓数用，登录态写入 .wechat-mp-data/browser）。"""
    from wechat_mp_publisher.core.mp_browser import MpBrowserSession
    from wechat_mp_publisher.core.mp_session import login_interactive

    with MpBrowserSession(account_alias=account, headless=False) as session:
        status = login_interactive(session, timeout_seconds=timeout)
    color = "green" if status.logged_in else "red"
    rprint(f"[{color}]{status.message}[/{color}]")
    if status.url:
        rprint(f"URL: {status.url}")
    if not status.logged_in:
        raise typer.Exit(1)


@app.command("stats-daily")
def stats_daily(
    mode: Optional[str] = typer.Option(None, "--mode", help="full / incremental / shadow"),
    config: Optional[str] = typer.Option(None, "--config"),
    trend: Optional[str] = typer.Option(None, "--trend", help="本地趋势报表"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    headless: bool = typer.Option(False, "--headless"),
    force: list[str] = typer.Option([], "--force"),
    sync_only: bool = typer.Option(False, "--sync-only"),
    history: Optional[str] = typer.Option(None, "--history", help="仅隔离预演使用的已核验历史文件"),
):
    """按正式账户生成每日计划或执行采集。"""
    from .core.analytics.daily import run

    report = run(_account_id(), mode, config, trend, dry_run, headless, force, sync_only, history)
    typer.echo("微信公众号每日采集报告")
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
    if not dry_run and (report.get("告警") or report.get("表格", {}).get("ok") is False):
        raise typer.Exit(1)


@app.command("stats-preflight")
def stats_preflight(
    dest: Optional[str] = typer.Option(None, "--dest", help="隔离输出目录"),
    days: int = typer.Option(1, "--days", help="趋势区间天数，默认昨日1天"),
    headless: bool = typer.Option(False, "--headless"),
) -> None:
    """冻结前下载发表清单和趋势总表，不下载单篇明细，不写正式库。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from pathlib import Path
    from wechat_mp_publisher.core.analytics.preflight import run_preflight

    target = Path(dest) if dest else (
        Path(__file__).resolve().parents[2] / ".wechat-mp-data" / "runs"
        / datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d_%H%M%S")
    )
    report = run_preflight(target, headless=headless, days=days)
    rprint(json.dumps(report, ensure_ascii=False, indent=2))
    if not report.get("ok"):
        raise typer.Exit(1)


@app.command("stats-base-inputs")
def stats_base_inputs(
    dest: Optional[str] = typer.Option(None, "--dest", help="独立 run_id 目录"),
    run_id: str = typer.Option("", "--run-id"),
    reuse: bool = typer.Option(True, "--reuse/--no-reuse"),
    headless: bool = typer.Option(False, "--headless"),
) -> None:
    """一次登录后保存发表清单、昨日1天趋势和30天账号日报回填总表。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from pathlib import Path
    from wechat_mp_publisher.core.analytics.base_inputs import collect_base_inputs, runs_root
    from wechat_mp_publisher.core.storage import ACCOUNT

    stamp = run_id or datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d_%H%M%S")
    target = Path(dest) if dest else (runs_root() / stamp)
    report = collect_base_inputs(target, account=ACCOUNT, headless=headless, reuse=reuse)
    rprint(json.dumps({k: report.get(k) for k in (
        "ok", "run_id", "run_dir", "day", "reused", "login_checks", "validated", "windows"
    )}, ensure_ascii=False, indent=2))
    if not report.get("ok"):
        raise typer.Exit(1)


@app.command("stats-run-v2")
def stats_run_v2(
    run_id: str = typer.Option("", "--run-id"),
    reuse: bool = typer.Option(True, "--reuse/--no-reuse"),
    headless: bool = typer.Option(False, "--headless"),
    freeze: bool = typer.Option(True, "--freeze/--no-freeze"),
    article_days: int = typer.Option(7, "--article-days"),
) -> None:
    """候选每日流程：一次登录、共享基础输入、冻结计划、原7天单篇采集。不写生产任务计划。"""
    from pathlib import Path
    from wechat_mp_publisher.core.analytics.daily_flow import run_unified_collect
    from wechat_mp_publisher.core.paths import default_data_dir

    from wechat_mp_publisher.core.analytics.phase6_schema import is_production, production_write_allowed
    from wechat_mp_publisher.core.storage import db_path

    from wechat_mp_publisher.core.paths import runtime_dir
    shadow = runtime_dir() / "shadow_v2" / __import__("datetime").datetime.now().date().isoformat()
    report = run_unified_collect(
        run_id=run_id or None,
        headless=headless,
        reuse=reuse,
        article_days=article_days,
        freeze_folder=shadow if freeze else None,
    )
    scrape = report.get("scrape") or {}
    from wechat_mp_publisher.core.analytics.pipeline import import_paths
    paths = [
        *(scrape.get("account_files") or []),
        *(scrape.get("article_files") or []),
        *(scrape.get("fans_files") or []),
    ]
    if paths:
        if is_production(db_path()) and not production_write_allowed():
            report["import"] = {
                "ok": False,
                "message": "候选流程默认禁止写入生产库，请设置隔离 PUBLISHER_DB",
                "errors": ["production_write_blocked"],
            }
            report["ok"] = False
        else:
            imp = import_paths(paths, account=_account_id(), collection=scrape.get("assessment"))
            report["import"] = {"ok": imp.ok, "message": imp.message, "errors": imp.errors}
            if not imp.ok:
                report["ok"] = False
    rprint(json.dumps(report, ensure_ascii=False, indent=2))
    if not report.get("ok"):
        raise typer.Exit(1)


@app.command("stats-scrape")
def stats_scrape(
    days: int = typer.Option(30, "--days", "-d", help="文章发表日回溯天数"),
    mode: str = typer.Option(
        "all",
        "--mode",
        "-m",
        help="all=账号+文章+粉丝；account/articles/fans 可单选",
    ),
    account: str = typer.Option("default", "--account", "-a", help="浏览器配置别名"),
    max_articles: int = typer.Option(
        200,
        "--max-articles",
        help="最多下载几篇已发表详情（发表记录会自动翻页，默认 200）",
    ),
    no_import: bool = typer.Option(False, "--no-import", help="只下载不入库"),
    headless: bool = typer.Option(False, "--headless", help="无头模式（首次登录勿用）"),
    base_inputs: Optional[str] = typer.Option(None, "--base-inputs", help="已核验基础输入目录；缺省保持原生产下载行为"),
    fans_days: Optional[int] = typer.Option(None, "--fans-days", help="粉丝报表天数；缺省与 --days 相同"),
) -> None:
    """扫码会话下载内容分析/用户分析导出，适合个人主体。"""
    from wechat_mp_publisher.core.analytics.pipeline import import_paths
    from wechat_mp_publisher.core.mp_stats_scrape import run_stats_scrape

    mode_norm = (mode or "all").strip().lower()
    if mode_norm in {"账号", "traffic"}:
        mode_norm = "account"
    if mode_norm in {"文章", "article"}:
        mode_norm = "articles"
    if mode_norm in {"粉丝", "users", "user"}:
        mode_norm = "fans"
    if mode_norm not in {"all", "account", "articles", "fans"}:
        rprint("[red]mode 仅支持 all / account / articles / fans[/red]")
        raise typer.Exit(1)

    result = run_stats_scrape(
        days=days,
        mode=mode_norm,  # type: ignore[arg-type]
        account_alias=account,
        headless=headless,
        max_articles=max_articles,
        base_inputs=base_inputs,
        fans_days=fans_days,
        skip_account_download=bool(base_inputs),
    )
    color = "green" if result.ok else "red"
    rprint(f"[{color}]{result.message}[/{color}]")
    for p in result.account_files:
        rprint(f"  账号: {p}")
    for p in result.article_files:
        rprint(f"  文章: {p}")
    for p in result.fans_files:
        rprint(f"  粉丝: {p}")
    for err in result.errors:
        rprint(f"  [yellow]警告[/yellow] {err}")

    if not no_import:
        paths = [
            *result.account_files,
            *result.article_files,
            *result.fans_files,
        ]
        context = result.assessment or {"mode": mode_norm, "errors": ["登录失效或采集失败"]}
        imp = import_paths(paths, account=_account_id(), collection=context)
        if not imp.ok:
            result.ok = False
        icolor = "green" if imp.ok else "yellow"
        rprint(f"[{icolor}]{imp.message}[/{icolor}]")
        for err in imp.errors:
            rprint(f"  [yellow]导入[/yellow] {err}")
        for w in imp.warnings[:20]:
            rprint(f"  [dim]{w}[/dim]")

    if not result.ok:
        raise typer.Exit(1)


@app.command("stats-import")
def stats_import(
    files: list[str] = typer.Argument(..., help="导出文件：单篇/tendency/用户增长 xls/csv"),
) -> None:
    """导入后台导出到规范化表（mp_*）。兼容旧 CSV 时请用原文件名。"""
    from wechat_mp_publisher.core.analytics.pipeline import import_paths

    imp = import_paths(files, account=_account_id())
    color = "green" if imp.ok else "red"
    rprint(f"[{color}]{imp.message}[/{color}]")
    for err in imp.errors:
        rprint(f"  [yellow]{err}[/yellow]")
    for w in imp.warnings[:30]:
        rprint(f"  [dim]{w}[/dim]")
    if not imp.ok:
        raise typer.Exit(1)


@app.command("import")
def import_cmd(
    files: list[str] = typer.Argument(..., help="本地导出文件路径"),
) -> None:
    """等价于 stats-import：解析单篇/账号趋势/粉丝增长并入库。"""
    stats_import(files)


@app.command("sync")
def sync_cmd(
    dry_run: bool = typer.Option(False, "--dry-run", help="只输出变化摘要，不写正式表"),
    mock: bool = typer.Option(False, "--mock-sheets", help="使用内存模拟表（测试用）"),
) -> None:
    """将本地 mp_* 规范化数据同步到 Google Sheets（完成后自动校验）。"""
    from wechat_mp_publisher.core.analytics.pipeline import sync_sheets
    from wechat_mp_publisher.core.config import load_dotenv_files

    load_dotenv_files()
    result = sync_sheets(account=_account_id(), dry_run=dry_run, mock=mock)
    color = "green" if result.ok else "red"
    rprint(f"[{color}]{result.message}[/{color}]")
    if result.api_calls is not None:
        rprint(f"Sheets requests={result.api_calls} quota_hits={result.quota_hits}")
    if result.written and result.verified is False:
        rprint("[yellow]Write completed. Retry verification only with wechat-mp verify.[/yellow]")
    for st in result.sheets:
        rprint(
            f"  {st.sheet}: 新增 {st.added} 更新 {st.updated} "
            f"无变化 {st.unchanged} 冲突 {st.conflicts} 失败 {st.failed}"
        )
        for m in st.messages:
            rprint(f"    [yellow]{m}[/yellow]")
    for e in result.errors:
        rprint(f"  [yellow]{e}[/yellow]")
    if not result.ok:
        raise typer.Exit(1)


@app.command("sheets-repair-types")
def sheets_repair_types(
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    """把 Sheets 里误写成字符串的数值列纠正为真正 number（RAW）。"""
    from wechat_mp_publisher.core.analytics.pipeline import repair_sheets_numeric
    from wechat_mp_publisher.core.config import load_dotenv_files

    load_dotenv_files()
    report = repair_sheets_numeric(dry_run=dry_run)
    rprint(json.dumps(report, ensure_ascii=False, indent=2))
    if not report.get("ok", True):
        raise typer.Exit(1)


@app.command("sheets-repair-formulas")
def sheets_repair_formulas(
    dry_run: bool = typer.Option(False, "--dry-run"),
    rows: int = typer.Option(300, "--rows", help="重写分析页公式行数（从第2行起）"),
) -> None:
    """重写 07/12 分析页为 INDEX+ROW，修复 #REF! 并降低删源表行的破坏。"""
    from wechat_mp_publisher.core.analytics.pipeline import repair_sheets_formulas
    from wechat_mp_publisher.core.config import load_dotenv_files

    load_dotenv_files()
    report = repair_sheets_formulas(dry_run=dry_run, rows=rows)
    rprint(json.dumps(report, ensure_ascii=False, indent=2))
    if not report.get("ok", True):
        raise typer.Exit(1)


@app.command("publish-meta")
def publish_meta_cmd(
    days: int = typer.Option(30, "--days"),
    deep_images: bool = typer.Option(
        False,
        "--deep-images/--no-deep-images",
        help="仅在需要时打开公开发文页补齐贴图张数；日常采集不使用",
    ),
) -> None:
    """采集发表记录 send_time 与平台身份；默认不深挖贴图张数。"""
    from wechat_mp_publisher.core.mp_browser import MpBrowserSession
    from wechat_mp_publisher.core.mp_session import check_login
    from wechat_mp_publisher.core.mp_stats_scrape import collect_publish_meta
    from wechat_mp_publisher.core.analytics.pipeline import enrich_works_from_publish_meta

    with MpBrowserSession(headless=False) as session:
        assert session.page is not None
        st = check_login(session.page)
        if not st.logged_in:
            rprint(f"[red]{st.message}[/red]")
            raise typer.Exit(1)
        rows = collect_publish_meta(
            session.page, days=days, deep_images=deep_images
        )
    rprint(f"meta {len(rows)} 篇")
    enriched = enrich_works_from_publish_meta(account=_account_id())
    rprint(f"enrich {enriched}")


@app.command("backfill")
def backfill_cmd(
    files: list[str] = typer.Argument(..., help="历史导出文件"),
    sync_after: bool = typer.Option(True, "--sync/--no-sync", help="导入后是否同步 Sheets"),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    """导入指定导出文件并可选同步（按文件覆盖日期范围，非 API 日区间）。"""
    from wechat_mp_publisher.core.analytics.pipeline import import_paths, sync_sheets
    from wechat_mp_publisher.core.config import load_dotenv_files

    load_dotenv_files()
    imp = import_paths(files, account=_account_id())
    rprint(imp.message)
    if not imp.ok:
        raise typer.Exit(1)
    if sync_after:
        result = sync_sheets(account=_account_id(), dry_run=dry_run)
        rprint(result.message)
        if not result.ok:
            raise typer.Exit(1)


@app.command("retry")
def retry_cmd(
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    """重放同步（当前实现为再次 sync；失败队列在 mp_pending_sync）。"""
    sync_cmd(dry_run=dry_run, mock=False)


@app.command("verify")
def verify_cmd(
    mock: bool = typer.Option(False, "--mock-sheets"),
) -> None:
    """同步后校验：未关联作品、数值类型、重复键、近14个有效统计日的粉丝和阅读数等。"""
    from wechat_mp_publisher.core.analytics.pipeline import verify_sheets
    from wechat_mp_publisher.core.config import load_dotenv_files

    load_dotenv_files()
    report = verify_sheets(account=_account_id(), mock=mock)
    color = "green" if report.get("ok") else "red"
    rprint(f"[{color}]verify ok={report.get('ok')}[/{color}]")
    acc = report.get("acceptance") or {}
    rprint(
        f"  unmatched={acc.get('unmatched_count')} "
        f"fans_ok={acc.get('fans_ok')} reads_ok={acc.get('reads_ok')} "
        f"numeric_str={report.get('numeric_string_cells')}"
    )
    rprint(json.dumps(report, ensure_ascii=False, indent=2))
    if not report.get("ok"):
        raise typer.Exit(1)


@app.command("work-set")
def work_set(
    work_id: str = typer.Option(..., "--work-id", help="如 wx_20261210_01"),
    format_: str = typer.Option(
        ...,
        "--format",
        help="一图一句 / 多图贴图 / 长文",
    ),
    title: Optional[str] = typer.Option(None, "--title"),
    publish_date: Optional[str] = typer.Option(None, "--publish-date"),
) -> None:
    """人工确认并补录作品 format（一图一句/多图贴图/长文）。"""
    from .core.storage import database
    from publisher_store import upsert_mp_work
    from wechat_mp_publisher.core.analytics.util import captured_at_str
    from wechat_mp_publisher.core.analytics.work_id import (
        FORMAT_CONF_HIGH,
        FORMAT_SOURCE_MANUAL,
    )

    valid = {"一图一句", "多图贴图", "长文"}
    if format_ not in valid:
        rprint(f"[red]format 必须是 {sorted(valid)}[/red]")
        raise typer.Exit(1)
    account = _account_id()
    with database() as db:
        row = db.execute(
            "SELECT * FROM mp_works WHERE account=? AND work_id=?",
            (account, work_id),
        ).fetchone()
        if not row and not (title and publish_date):
            rprint("[red]作品不存在，请同时提供 --title 与 --publish-date[/red]")
            raise typer.Exit(1)
        upsert_mp_work(
            db,
            account,
            work_id=work_id,
            publish_date=publish_date or (row["publish_date"] if row else ""),
            title=title or (row["title"] if row else ""),
            format=format_,
            format_source=FORMAT_SOURCE_MANUAL,
            format_confidence=FORMAT_CONF_HIGH,
            format_verified_at=captured_at_str(),
            image_count=1 if format_ == "一图一句" else (None if format_ == "长文" else None),
        )
    rprint(f"[green]已更新[/green] {work_id} format={format_}")


@app.command("capability")
def capability_cmd() -> None:
    """输出数据采集能力清单（JSON）。"""
    from wechat_mp_publisher.core.analytics.pipeline import dump_capability_json

    rprint(dump_capability_json())


@app.command("doctor")
def doctor(
    sheets: bool = typer.Option(True, "--sheets/--no-sheets", help="检查 Google Sheets 授权与表头"),
) -> None:
    """检查凭据、出口 IP、token、草稿权限、发布/统计权限、Sheets 表头。"""
    import os

    from wechat_mp_publisher.core.config import load_dotenv_files
    from wechat_mp_publisher.core.stats import probe_stats_apis

    ensure_config_file()
    load_dotenv_files()
    try:
        creds = load_credentials()
    except RuntimeError as exc:
        rprint(f"[yellow]微信 API 凭据缺失（个人号抓数可仅用浏览器）: {exc}[/yellow]")
        creds = None

    if creds is not None:
        with WeChatClient(creds) as client:
            egress = client.probe_egress_ip()
            rprint(f"出口: {egress}")
            rprint(f"AppID: {creds.app_id}")
            try:
                token = client.get_access_token()
                rprint(f"[green]access_token OK[/green] (len={len(token)})")
                count = client.draft_count()
                rprint(f"[green]draft/count OK[/green] total_count={count}")
                mat = client.material_count()
                rprint(f"[green]material OK[/green] {mat}")
                for name, ok, detail in probe_stats_apis(client):
                    if ok:
                        rprint(f"[green]{name} OK[/green] {detail}")
                    else:
                        rprint(f"[yellow]{name} 不可用[/yellow] {detail}")
                        if "48001" in detail:
                            rprint(
                                "[yellow]提示: 发布列表/图文统计需认证公众号；"
                                "未认证会 48001，请用 login/stats-scrape。[/yellow]"
                            )
            except WeChatAPIError as exc:
                rprint(f"[red]{exc}[/red]")
                if exc.errcode == 40164:
                    rprint("[yellow]IP 不在白名单。请把上方出口公网 IP 加入公众平台 IP 白名单。[/yellow]")

    if sheets:
        sid = (os.getenv("SPREADSHEET_ID") or "").strip()
        jpath = (os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON") or "").strip()
        rprint(f"SPREADSHEET_ID: {sid or '(未设置)'}")
        rprint(f"GOOGLE_SERVICE_ACCOUNT_JSON: {jpath or '(未设置)'}")
        if sid and jpath:
            try:
                from wechat_mp_publisher.core.analytics.schema import HEADERS
                from wechat_mp_publisher.core.analytics.sheets import (
                    open_backend,
                    validate_headers,
                )

                backend = open_backend(spreadsheet_id=sid, credentials_path=jpath)
                for name in HEADERS:
                    validate_headers(backend, name)
                    rprint(f"[green]Sheets 表头 OK[/green] {name}")
            except Exception as exc:  # noqa: BLE001
                rprint(f"[red]Sheets 检查失败[/red] {exc}")
                raise typer.Exit(1) from exc
        else:
            rprint("[yellow]Sheets 未配置，跳过表头检查[/yellow]")


@app.command("published")
def published(
    limit: int = typer.Option(20, "--limit", "-n", help="最多返回条数（1-100）"),
    json_out: bool = typer.Option(False, "--json", help="输出 JSON"),
) -> None:
    """拉取已发表作品列表（article_id；需认证）。"""
    from wechat_mp_publisher.core.stats import fetch_published_list

    ensure_config_file()
    limit = max(1, min(100, limit))
    with _client() as client:
        result = fetch_published_list(client, limit=limit, with_content=True)

    if json_out:
        rprint(
            json.dumps(
                {
                    "ok": result.ok,
                    "message": result.message,
                    "total_count": result.total_count,
                    "items": result.items,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        color = "green" if result.ok else "red"
        rprint(f"[{color}]{result.message}[/{color}]")
        for i, it in enumerate(result.items, 1):
            title = it.get("title") or "(无标题)"
            rprint(f"  {i}. {title}")
            rprint(f"     article_id: {it.get('article_id')}")
            if it.get("url"):
                rprint(f"     url: {it['url']}")
    if not result.ok:
        raise typer.Exit(1)


@app.command("stats-pull")
def stats_pull(
    day: str = typer.Option(
        "yesterday",
        "--date",
        "-d",
        help="统计日：yesterday 或 YYYY-MM-DD（最大为昨天）",
    ),
    scan_days: int = typer.Option(
        30,
        "--scan-days",
        help="回扫近 N 个发表日的详细累计（getarticletotaldetail）",
    ),
    json_out: bool = typer.Option(False, "--json", help="输出 JSON"),
) -> None:
    """拉取指定日的作品详细数据并写入本地 publisher.db（建议每天 8 点后跑 T-1）。"""
    from wechat_mp_publisher.core.stats import pull_daily_stats

    ensure_config_file()
    with _client() as client:
        try:
            result = pull_daily_stats(
                client, stat_date=day, scan_days=scan_days
            )
        except ValueError as exc:
            rprint(f"[red]{exc}[/red]")
            raise typer.Exit(1) from exc

    payload = {
        "ok": result.ok,
        "message": result.message,
        "stat_date": result.stat_date,
        "biz_summary": result.biz_summary,
        "read_count": result.read_count,
        "share_count": result.share_count,
        "detail_articles": result.detail_articles,
        "publish_dates_scanned": result.publish_dates_scanned,
        "catalog_upserts": result.catalog_upserts,
        "errors": result.errors,
    }
    if json_out:
        rprint(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        color = "green" if result.ok else "red"
        rprint(f"[{color}]{result.message}[/{color}]")
        rprint(f"统计日: {result.stat_date}")
        if result.biz_summary:
            b = result.biz_summary
            rprint(
                "账号汇总: "
                f"阅读 {b.get('read_user', '-')} / "
                f"分享 {b.get('share_user', '-')} / "
                f"留言 {b.get('comment_count', '-')} / "
                f"收藏 {b.get('collection_user', '-')} / "
                f"发布篇数 {b.get('send_page_count', '-')}"
            )
        rprint(
            f"按篇: 阅读接口 {result.read_count}，分享接口 {result.share_count}，"
            f"详细快照 {result.detail_articles}，目录写入 {result.catalog_upserts}"
        )
        for err in result.errors:
            rprint(f"  [yellow]警告[/yellow] {err}")
        rprint("[dim]数据已写入本地 publisher.db（wechat_* 表）。[/dim]")
    if not result.ok:
        raise typer.Exit(1)


def _print_validation(report) -> None:
    if not report.items:
        rprint("[green]前置校验通过[/green]（无警告）")
        return
    if report.ok:
        rprint("[green]前置校验通过[/green]（含警告）")
    else:
        rprint("[red]前置校验未通过[/red]")
    for item in report.items:
        color = "red" if item.level == "error" else "yellow"
        tag = "错误" if item.level == "error" else "警告"
        rprint(f"  [{color}]{tag}[/{color}] [{item.scope}] {item.message}")


@app.command("inspect")
def inspect(
    path_parts: list[str] = typer.Argument(
        ...,
        help="素材目录。含空格时可去掉引号直接粘贴，会自动拼接。",
    ),
) -> None:
    """解析素材包：文章版 + 贴图版（不上传），并跑前置校验。"""
    from wechat_mp_publisher.core.article_dir import load_material_package
    from wechat_mp_publisher.core.validate import validate_package

    article_dir = resolve_material_path(path_parts)
    cfg = load_config()
    try:
        pkg = load_material_package(article_dir, cfg)
    except (OSError, ValueError) as exc:
        rprint(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    rprint(f"[green]解析成功[/green] {pkg.resolved_from}")
    rprint(f"素材包根: {pkg.package_root}")

    if pkg.article:
        a = pkg.article
        rprint("[bold]文章版[/bold] → 图文 news")
        rprint(f"  目录: {a.directory}")
        rprint(f"  标题: {a.title}")
        rprint(f"  正文: {a.content_file.name}")
        rprint(f"  封面: {a.cover_image.name}")
        rprint(f"  配图: {len(a.local_images)} 张")
        for img in a.local_images:
            rprint(f"    - {img.name}")
    else:
        rprint("[yellow]文章版: 未找到[/yellow]")

    if pkg.tietu:
        t = pkg.tietu
        rprint("[bold]贴图版[/bold] → 图片消息 newspic")
        rprint(f"  目录: {t.directory}")
        rprint(f"  标题: {t.title}")
        rprint(f"  文案: {t.content_file.name}")
        rprint(f"  图片: {len(t.images)} 张")
        for img in t.images:
            rprint(f"    - {img.name}")
    else:
        rprint("[yellow]贴图版: 未找到[/yellow]")

    report = validate_package(pkg, mode="both", check_api=False)
    rprint("")
    _print_validation(report)
    if not report.ok:
        raise typer.Exit(1)


@app.command("validate")
def validate_cmd(
    path_parts: list[str] = typer.Argument(
        ...,
        help="素材目录。含空格时可去掉引号直接粘贴，会自动拼接。",
    ),
    mode: str = typer.Option(
        "both",
        "--mode",
        "-m",
        help="both=文章+贴图；article=仅文章；tietu=仅贴图",
    ),
    check_api: bool = typer.Option(
        False,
        "--api",
        help="同时检查 access_token / IP 白名单",
    ),
) -> None:
    """仅前置校验（默认不调上传；加 --api 时探测微信凭证）。"""
    from wechat_mp_publisher.core.article_dir import load_material_package
    from wechat_mp_publisher.core.validate import validate_package

    article_dir = resolve_material_path(path_parts)
    cfg = load_config()
    try:
        pkg = load_material_package(article_dir, cfg)
    except (OSError, ValueError) as exc:
        rprint(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    client = None
    if check_api:
        ensure_config_file()
        client = _client()
    try:
        if client is not None:
            with client:
                report = validate_package(
                    pkg, mode=mode, client=client, check_api=True
                )
        else:
            report = validate_package(pkg, mode=mode, check_api=False)
    except WeChatAPIError as exc:
        rprint(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc

    rprint(f"素材包: {pkg.package_root}")
    _print_validation(report)
    if not report.ok:
        raise typer.Exit(1)


@app.command("draft")
def draft(
    path_parts: list[str] = typer.Argument(
        ...,
        help="素材目录。含空格时可去掉引号直接粘贴，会自动拼接。",
    ),
    mode: str = typer.Option(
        "both",
        "--mode",
        "-m",
        help="both=文章+贴图；article=仅文章；tietu=仅贴图",
    ),
    author: Optional[str] = typer.Option(None, "--author", help="覆盖配置中的作者（仅文章）"),
    digest: Optional[str] = typer.Option(None, "--digest", help="覆盖摘要（仅文章）"),
    source_url: str = typer.Option("", "--source-url", help="原文链接（仅文章）"),
    json_out: bool = typer.Option(False, "--json", help="输出 JSON"),
) -> None:
    """上传并写入草稿箱。默认文章版+贴图版各建一条。不会声明原创。"""
    from wechat_mp_publisher.core.draft import create_drafts_from_package

    article_dir = resolve_material_path(path_parts)
    cfg = load_config()
    ensure_config_file()

    with _client() as client:
        try:
            result = create_drafts_from_package(
                client,
                article_dir,
                cfg=cfg,
                mode=mode,
                author=author,
                digest=digest,
                content_source_url=source_url,
            )
        except (OSError, WeChatAPIError, ValueError) as exc:
            if json_out:
                rprint(json.dumps({"ok": False, "message": str(exc)}, ensure_ascii=False))
            else:
                rprint(f"[red]失败: {exc}[/red]")
            raise typer.Exit(1) from exc

    payload = {
        "ok": result.ok,
        "message": result.message,
        "package_root": result.package_root,
        "draft_count": result.draft_count,
        "article": None
        if result.article is None
        else {
            "ok": result.article.ok,
            "message": result.article.message,
            "media_id": result.article.media_id,
            "title": result.article.title,
            "thumb_media_id": result.article.thumb_media_id,
        },
        "tietu": None
        if result.tietu is None
        else {
            "ok": result.tietu.ok,
            "message": result.tietu.message,
            "media_id": result.tietu.media_id,
            "title": result.tietu.title,
            "image_count": len(result.tietu.image_media_ids),
            "image_media_ids": result.tietu.image_media_ids,
        },
    }

    payload["warnings"] = result.warnings
    payload["validation_errors"] = result.validation_errors

    if json_out:
        rprint(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        if result.validation_errors:
            rprint("[red]前置校验错误:[/red]")
            for line in result.validation_errors:
                rprint(f"  [red]- {line}[/red]")
        if result.warnings:
            rprint("[yellow]前置校验警告:[/yellow]")
            for line in result.warnings:
                rprint(f"  [yellow]- {line}[/yellow]")
        color = "green" if result.ok else "red"
        rprint(f"[{color}]{result.message}[/{color}]")
        rprint(f"素材包: {result.package_root}")
        if result.article:
            a = result.article
            tag = "green" if a.ok else "red"
            rprint(f"[{tag}]文章[/] {a.message}")
            if a.ok:
                rprint(f"  标题: {a.title}")
                rprint(f"  media_id: {a.media_id}")
        elif mode in {"both", "article", "all", "全部", "news", "文章", "文章版", "long"}:
            rprint("[yellow]文章未创建（素材未识别或不完整）[/yellow]")
        if result.tietu:
            t = result.tietu
            tag = "green" if t.ok else "red"
            rprint(f"[{tag}]贴图[/] {t.message}")
            if t.ok:
                rprint(f"  标题: {t.title}")
                rprint(f"  media_id: {t.media_id}")
                rprint(f"  图片数: {len(t.image_media_ids)}")
        rprint(f"当前草稿数: {result.draft_count}")
        rprint("[dim]请到公众平台草稿箱检查；原创需在后台手动开启。[/dim]")

    if not result.ok:
        raise typer.Exit(1)


def _phase6_db(apply: bool):
    import os
    from pathlib import Path
    from wechat_mp_publisher.core.storage import PRODUCTION, db_path
    from wechat_mp_publisher.core.analytics.phase6_schema import guard_write

    path = db_path()
    if apply:
        from wechat_mp_publisher.core.analytics.phase6_schema import production_write_allowed
        guard_write(path, allow_production=production_write_allowed() and path == PRODUCTION)
    elif path == PRODUCTION:
        return PRODUCTION
    return path


@app.command("revenue-discover")
def revenue_discover(
    browser: bool = typer.Option(True, "--browser/--no-browser", help="只读打开已登录后台核对页面"),
    headless: bool = typer.Option(False, "--headless/--headed", help="流量主页面需有界面浏览器才能渲染"),
) -> None:
    """探测流量主官方接口与后台页面能力，不改广告或财务配置。"""
    from wechat_mp_publisher.core.analytics import revenue

    api = revenue.probe_api()
    page = revenue.discover_browser(headless=headless) if browser else {}
    matrix = revenue.capability_matrix(api, page)
    out = revenue.ROOT / "capability.json"
    revenue.save_json(out, {"api": api, "browser": page, "matrix": matrix})
    rprint(matrix)
    rprint(f"已写入 {out}")


@app.command("revenue-daily")
def revenue_daily(
    days: int = typer.Option(1, "--days", help="回溯天数，含昨天"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只拉取不写库"),
    apply: bool = typer.Option(False, "--apply", help="写入当前库；默认拒绝生产库"),
) -> None:
    """采集流量主按日广告位收入。失败不影响作品采集。"""
    from datetime import timedelta
    from wechat_mp_publisher.core.analytics import revenue
    from wechat_mp_publisher.core.analytics.phase6_schema import connect_isolated, migrate
    from wechat_mp_publisher.core.storage import ACCOUNT

    end = revenue.yesterday()
    start = end - timedelta(days=max(1, days) - 1)
    collected = revenue.collect_range(ACCOUNT, start, end, dry_run=dry_run)
    revenue.save_json(revenue.ROOT / f"revenue-{end}.json", collected)
    if dry_run or not apply:
        rprint({"dry_run": True, "pending_days": collected["pending_days"], "rows": len(collected["rows"])})
        return
    path = _phase6_db(True)
    db = connect_isolated(path)
    try:
        migrate(db)
        stats = revenue.persist_collected(db, ACCOUNT, collected)
        db.commit()
    finally:
        db.close()
    rprint(stats)


@app.command("revenue-backfill")
def revenue_backfill(
    start: str = typer.Option("2026-12-03", "--start"),
    apply: bool = typer.Option(False, "--apply"),
) -> None:
    """按官方接口回补历史广告位收入。"""
    from datetime import date
    from wechat_mp_publisher.core.analytics import revenue
    from wechat_mp_publisher.core.analytics.phase6_schema import connect_isolated, migrate
    from wechat_mp_publisher.core.storage import ACCOUNT

    collected = revenue.collect_range(ACCOUNT, date.fromisoformat(start), revenue.yesterday())
    revenue.save_json(revenue.ROOT / "revenue-backfill.json", collected)
    if not apply:
        rprint({"rows": len(collected["rows"]), "pending_days": collected["pending_days"]})
        return
    db = connect_isolated(_phase6_db(True))
    try:
        migrate(db)
        stats = revenue.persist_collected(db, ACCOUNT, collected)
        db.commit()
    finally:
        db.close()
    rprint(stats)


@app.command("revenue-sync")
def revenue_sync(
    test: bool = typer.Option(True, "--test/--production", help="默认只写隔离测试表"),
    create: bool = typer.Option(False, "--create", help="允许在测试表创建 15-20"),
) -> None:
    """把隔离库收入同步到测试表。生产表结构默认拒绝。"""
    from wechat_mp_publisher.core.analytics import phase6_sheets as p6
    from wechat_mp_publisher.core.analytics.phase6_schema import connect_isolated
    from wechat_mp_publisher.core.config import load_dotenv_files
    from wechat_mp_publisher.core.storage import ACCOUNT

    load_dotenv_files()
    from wechat_mp_publisher.core.analytics.google_proxy import apply_system_proxy_for_google
    apply_system_proxy_for_google()
    from wechat_mp_publisher.core.analytics.phase6_schema import is_production, production_write_allowed
    from wechat_mp_publisher.core.storage import PRODUCTION, db_path
    if not test and not production_write_allowed():
        raise typer.BadParameter("未经确认禁止修改生产表格结构")
    path = db_path() if not test else _phase6_db(False)
    if test and is_production(path):
        raise typer.BadParameter("请先设置 PUBLISHER_DB 为隔离库，禁止从生产库同步新表")
    if not test and path.resolve() != PRODUCTION:
        raise typer.BadParameter("生产同步必须使用正式数据库")
    db = connect_isolated(path)
    try:
        rows = [dict(r) for r in db.execute("SELECT * FROM mp_revenue_daily WHERE account=?", (ACCOUNT,))]
    except Exception:
        rows = []
    finally:
        db.close()
    backend = p6.open_target(test=test)
    created = p6.ensure_sheets(backend, allow_create=create)
    mapped = [{
        "stat_date": r["stat_date"], "account_id": r["account"], "ad_slot_id": r["ad_slot_id"],
        "ad_slot_name": r["ad_slot_name"], "ad_requests": r["ad_requests"],
        "ad_impressions": r["ad_impressions"], "ad_clicks": r["ad_clicks"], "ad_ctr": r["ad_ctr"],
        "ad_fill_rate": r["ad_fill_rate"], "ecpm_fen": r["ecpm_fen"],
        "estimated_income_fen": r["estimated_income_fen"], "income_status": r["income_status"],
        "captured_at": r["captured_at"], "source": r["source"], "note": r["note"],
    } for r in rows]
    result = p6.sync_records(backend, p6.SHEET_15, mapped) if mapped else {"added": 0}
    extra = {}
    db = connect_isolated(path)
    try:
        longtail_rows = p6.longtail_sheet_rows(db, ACCOUNT)
        audit_rows = {r["work_id"]: dict(r) for r in db.execute("SELECT * FROM mp_classification_audit WHERE account=?", (ACCOUNT,))}
        saved_cls = {r["work_id"]: dict(r) for r in db.execute("SELECT * FROM mp_classifications WHERE account=?", (ACCOUNT,))}
        works = {r["work_id"]: dict(r) for r in db.execute("SELECT * FROM mp_works WHERE account=?", (ACCOUNT,))}
        sheet20 = {}
        try:
            if p6.SHEET_20 in backend.worksheet_titles():
                grid20 = backend.read_all(p6.SHEET_20)
                if grid20:
                    keys = [str(c).split()[0] for c in grid20[0]]
                    for row in grid20[1:]:
                        item = dict(zip(keys, row))
                        wid = str(item.get("work_id") or "").strip()
                        if wid:
                            sheet20[wid] = item
        except Exception:
            sheet20 = {}
        from wechat_mp_publisher.core.analytics.classification import is_isolated, missing_fields as cls_missing
        from wechat_mp_publisher.core.analytics.classification_sync import FILL_FIELDS, IDENTITY_PENDING, sheet20_record
        class_rows = []
        for wid, work in works.items():
            if is_isolated(wid, work):
                continue
            saved = saved_cls.get(wid) or {}
            online = sheet20.get(wid) or {}
            pending_identity = not str(work.get("msgid") or online.get("platform_work_id") or "").strip()
            mapped = sheet20_record(work, saved, online or {
                "work_id": wid, "title": work.get("title"), "publish_date": work.get("publish_date"),
                "publish_time": work.get("publish_time"), "platform_work_id": work.get("msgid") or "",
            }, pending_identity=pending_identity)
            for field in FILL_FIELDS:
                if online.get(field) not in (None, ""):
                    mapped[field] = online.get(field)
            gaps = cls_missing(mapped)
            mapped["missing_fields"] = "、".join(gaps)
            if mapped.get("handle_status") == "完整" and pending_identity:
                mapped["pending_reason"] = IDENTITY_PENDING
            class_rows.append(mapped)
        settle_rows = [dict(r) for r in db.execute("SELECT * FROM mp_settlements WHERE account=?", (ACCOUNT,))]
        revision_rows = [dict(r) for r in db.execute(
            "SELECT record_key, captured_at FROM mp_revenue_revisions WHERE account=? ORDER BY captured_at", (ACCOUNT,))]
    except Exception:
        longtail_rows, class_rows, settle_rows, revision_rows = [], [], [], []
    finally:
        db.close()
    extra["16"] = p6.sync_records(backend, p6.SHEET_16, [{
        "attribution_status": "不可用",
        "note": "后台文章收入页当前区间暂无数据，官方单篇接口不支持，禁止按阅读比例分摊",
    }])
    extra["19"] = p6.sync_records(backend, p6.SHEET_19, longtail_rows) if longtail_rows else {"added": 0}
    extra["20"] = p6.sync_records(backend, p6.SHEET_20, class_rows) if class_rows else {"added": 0}
    mapped_settle = []
    for item in settle_rows:
        mapped_settle.append(p6.map_settlement_row({
            "record_type": "settlement",
            "record_id": item.get("settlement_id") or "NONE",
            "settlement_id": item.get("settlement_id"),
            "account_id": ACCOUNT,
            "period_start": item.get("period_start"),
            "period_end": item.get("period_end"),
            "estimated_income_fen": item.get("estimated_income_fen"),
            "confirmed_income_fen": item.get("confirmed_income_fen"),
            "deduction_fen": item.get("deduction_fen"),
            "actual_received_fen": item.get("actual_received_fen"),
            "settlement_status": item.get("settlement_status"),
            "captured_at": item.get("captured_at"),
            "source": "publisher_settlement",
            "note": item.get("note") or "余额为时点数据；后台未提供的字段保持空",
        }, ACCOUNT))
    extra["18"] = p6.sync_records(backend, p6.SHEET_18, mapped_settle) if mapped_settle else p6.sync_records(backend, p6.SHEET_18, [
        p6.map_settlement_row({
            "record_type": "settlement", "record_id": "NONE", "settlement_id": "NONE",
            "account_id": ACCOUNT, "settlement_status": "尚无结算单",
            "note": "预估收入不等于实际到账；提现金额和可提现余额以后台只读结果为准，禁止推算",
        }, ACCOUNT)
    ])
    from wechat_mp_publisher.core.analytics.revenue_board import dashboard, sheet_metrics
    from wechat_mp_publisher.core.analytics.revenue_charts import write_trend
    import sqlite3
    from wechat_mp_publisher.core.storage import PRODUCTION
    prod = sqlite3.connect(PRODUCTION.as_uri() + "?mode=ro", uri=True)
    prod.row_factory = sqlite3.Row
    reads = {r["stat_date"]: dict(r) for r in prod.execute("SELECT * FROM mp_account_daily")}
    fans = {r["stat_date"]: dict(r) for r in prod.execute("SELECT * FROM mp_fans_daily")}
    prod.close()
    as_of = max((r.get("stat_date") or "" for r in rows), default="")
    funds = {}
    if settle_rows:
        latest_settle = settle_rows[-1]
        funds = {
            "settled_income_fen": latest_settle.get("confirmed_income_fen"),
            "received_fen": latest_settle.get("actual_received_fen"),
            "available_balance_fen": None,
            "withdrawn_fen": None,
            "verify_status": "状态冲突，待核验",
            "revenue_all": latest_settle.get("estimated_income_fen"),
            "settled_revenue_all": latest_settle.get("confirmed_income_fen"),
            "revisions": [r.get("record_key") for r in revision_rows[-5:]],
        }
    board = dashboard(rows, as_of=as_of, account_reads=reads, fans=fans, funds=funds)
    extra["17"] = p6.replace_dashboard(backend, sheet_metrics(board))
    extra["17_trend"] = write_trend(backend, p6.SHEET_17, board["trend"], slots=board.get("slots") or {})
    extra["08_09"] = p6.update_access_docs(backend)
    extra["formats"] = p6.format_revenue_sheets(backend)
    rprint({"created": created, "sync": result, "extra": extra, "sid": "TEST" if test else "PRODUCTION"})


@app.command("revenue-verify")
def revenue_verify() -> None:
    """核验收入空值、真实零值和重复执行。"""
    from wechat_mp_publisher.core.analytics.phase6_schema import connect_isolated
    from wechat_mp_publisher.core.storage import ACCOUNT

    db = connect_isolated(_phase6_db(False))
    try:
        rows = [dict(r) for r in db.execute("SELECT * FROM mp_revenue_daily WHERE account=?", (ACCOUNT,))]
    finally:
        db.close()
    zeros = [r for r in rows if r["income_status"] == "真实零值" and r["estimated_income_fen"] == 0]
    pending = [r for r in rows if r["income_status"] == "尚未出数"]
    dup = len(rows) - len({(r["stat_date"], r["ad_slot_id"]) for r in rows})
    rprint({"rows": len(rows), "真实零值": len(zeros), "尚未出数": len(pending), "重复键": dup})
    if dup:
        raise typer.Exit(1)


@app.command("classification-audit")
def classification_audit(
    apply: bool = typer.Option(False, "--apply", help="写入当前库分类表；默认拒绝生产库"),
    import_csv: str = typer.Option("", "--import-csv", help="人工确认分类映射 CSV"),
) -> None:
    """检查作品分类完整性，生成缺失清单。不改权重和 SOP。"""
    from datetime import datetime
    from pathlib import Path
    from wechat_mp_publisher.core.analytics import classification as cls
    from wechat_mp_publisher.core.analytics.governance import TZ, get_works
    from wechat_mp_publisher.core.analytics.phase6_schema import connect_isolated, migrate
    from wechat_mp_publisher.core.config import load_dotenv_files
    from wechat_mp_publisher.core.storage import ACCOUNT

    load_dotenv_files()
    path = _phase6_db(apply)
    db = connect_isolated(path) if apply else __import__("sqlite3").connect(Path(path).as_uri() + "?mode=ro", uri=True)
    db.row_factory = __import__("sqlite3").Row
    try:
        works = get_works(db)
        sheet_map = {}
        try:
            from wechat_mp_publisher.core.analytics.sheets import open_backend
            from wechat_mp_publisher.core.analytics.governance import SID
            grid = open_backend(spreadsheet_id=SID).read_all("01 作品")
            sheet_map = cls.load_sheet_map([dict(zip(grid[0], row)) for row in grid[1:] if row and row[0]])
        except Exception as exc:
            rprint(f"表格分类读取跳过: {type(exc).__name__}")
        if apply:
            migrate(db)
            cls.sync_works(db, ACCOUNT, works, sheet_map)
            if import_csv:
                cls.import_manual(db, ACCOUNT, cls.load_import(Path(import_csv)))
            missing = cls.audit(db, ACCOUNT, works, datetime.now(TZ).date().isoformat())
            db.commit()
        else:
            missing = []
            for wid, work in works.items():
                sheet = sheet_map.get(wid) or {}
                category = work.get("category") or sheet.get("content_category")
                row = {
                    "work_id": wid,
                    "title": work.get("title"),
                    "content_category": category,
                    "content_subcategory": work.get("angle") or sheet.get("content_subcategory"),
                    "topic_angle": None,
                }
                gaps = cls.missing_fields(row)
                if gaps or not category:
                    missing.append({
                        "work_id": wid, "title": work.get("title"),
                        "missing_fields": "、".join((["content_category"] if not category else []) + [g for g in gaps if g != "content_category"]),
                        "classification_source": "sheets_01" if sheet.get("manual") else "db",
                        "pending_reason": "缺少可靠分类来源" if not category else "核心分类待确认",
                        "handle_status": "待确认",
                        "content_category": category or "",
                    })
        out = Path("docs") / "内容分类缺失清单.csv"
        cls.write_missing_csv(out, missing)
        rprint({"works": len(works), "missing": len(missing), "csv": str(out)})
    finally:
        db.close()


@app.command("longtail-analysis")
def longtail_analysis(
    as_of: str = typer.Option("", "--as-of", help="观察日，默认今天"),
    apply: bool = typer.Option(False, "--apply"),
    work_id: str = typer.Option("", "--work-id"),
) -> None:
    """计算历史作品长尾与放量观察，不调整选题权重。"""
    from datetime import datetime
    from pathlib import Path
    import json
    from wechat_mp_publisher.core.analytics import longtail
    from wechat_mp_publisher.core.analytics.governance import TZ, get_works
    from wechat_mp_publisher.core.analytics.phase6_schema import connect_isolated, migrate
    from wechat_mp_publisher.core.storage import ACCOUNT

    day = as_of or datetime.now(TZ).date().isoformat()
    path = _phase6_db(apply)
    db = connect_isolated(path) if apply else __import__("sqlite3").connect(Path(path).as_uri() + "?mode=ro", uri=True)
    db.row_factory = __import__("sqlite3").Row
    try:
        works = get_works(db)
        chosen = [works[work_id]] if work_id else list(works.values())
        results = [longtail.analyze_work(db, ACCOUNT, w, day) for w in chosen]
        if apply:
            migrate(db)
            for item in results:
                longtail.persist(db, item)
            db.commit()
        out = Path(".wechat-mp-data/phase6/longtail.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(results if not work_id else results[0], ensure_ascii=False, indent=2), encoding="utf8")
        snow = next((r for r in results if r["work_id"] == "wx_20261219_01"), None)
        rprint({"works": len(results), "snow": snow, "out": str(out)})
    finally:
        db.close()


@app.command("shadow-audit")
def shadow_audit() -> None:
    """只读重算 Shadow 三日验收，不改历史合格结果。"""
    from wechat_mp_publisher.core.analytics.shadow_audit import audit_days

    payload = audit_days(["2026-12-21", "2026-12-22", "2026-12-23"])
    rprint({"历史验收是否改判": payload["历史验收是否改判"], "days": [
        {k: d[k] for k in ("验证日期", "原合格", "重算合格", "阅读增量遗漏率", "变化作品遗漏率", "差异")}
        for d in payload["days"]
    ]})


@app.command("phase6-migrate")
def phase6_migrate(
    apply: bool = typer.Option(False, "--apply"),
    rollback: bool = typer.Option(False, "--rollback"),
) -> None:
    """隔离库 Schema Migration。默认拒绝生产库。"""
    from wechat_mp_publisher.core.analytics.phase6_schema import connect_isolated, migrate, rollback as rb

    if not apply and not rollback:
        rprint("dry-run：将创建 phase6 表，生产库不会改动")
        return
    db = connect_isolated(_phase6_db(True))
    try:
        if rollback:
            rb(db)
        else:
            migrate(db)
            migrate(db)
        db.commit()
        rprint("rollback" if rollback else "migrated")
    finally:
        db.close()


@app.command("classification-export")
def classification_export(
    output: str = typer.Option("docs/历史作品分类待填写模板.csv", "--output"),
) -> None:
    """导出供 ChatGPT 填写的分类模板。隔离和重复作品单独列出。"""
    from pathlib import Path
    import sqlite3
    from wechat_mp_publisher.core.analytics import classification as cls
    from wechat_mp_publisher.core.analytics.classification_sync import export_template
    from wechat_mp_publisher.core.analytics.governance import SID, get_works
    from wechat_mp_publisher.core.config import load_dotenv_files
    from wechat_mp_publisher.core.storage import ACCOUNT, PRODUCTION

    load_dotenv_files()
    from wechat_mp_publisher.core.analytics.google_proxy import apply_system_proxy_for_google
    apply_system_proxy_for_google()
    db = sqlite3.connect(PRODUCTION.as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        works = get_works(db)
        aliases = {}
        try:
            for wid, kind, value in db.execute("SELECT work_id, alias_kind, alias_value FROM mp_work_aliases"):
                if kind in ("msgid", "appmsgid", "platform") and value:
                    aliases[wid] = value
        except Exception:
            aliases = {}
        for wid, work in works.items():
            work["msgid"] = work.get("msgid") or aliases.get(wid) or ""
        isolated = [dict(r) for r in db.execute(
            "SELECT work_id, title, publish_date, publish_time, note, msgid FROM mp_works WHERE note LIKE 'ISOLATED%' OR note LIKE 'REVIEW_DUP%' OR note LIKE 'ISOLATED_DUP%'"
        )]
        db_ids = set(works)
        saved = {}
        try:
            saved = cls.existing(db, ACCOUNT)
        except Exception:
            saved = {}
    finally:
        db.close()
    sheet_map = {}
    try:
        from wechat_mp_publisher.core.analytics.sheets import open_backend
        grid = open_backend(spreadsheet_id=SID).read_all("01 作品")
        sheet_rows = [dict(zip(grid[0], row)) for row in grid[1:] if row and row[0]]
        sheet_map = cls.load_sheet_map(sheet_rows)
        for row in sheet_rows:
            wid = str(row.get("work_id") or "").strip()
            platform = (
                row.get("msgid") or row.get("platform_work_id") or row.get("appmsgid")
                or row.get("平台作品ID") or ""
            )
            if wid and platform and wid in works and not works[wid].get("msgid"):
                works[wid]["msgid"] = str(platform).strip()
            if wid and wid not in db_ids:
                isolated.append({
                    "work_id": wid,
                    "title": row.get("title"),
                    "publish_date": row.get("publish_date"),
                    "publish_time": row.get("publish_time"),
                    "note": row.get("note") or "仅存在于表格，未进入本地库，不参与分类调权",
                })
    except Exception as exc:
        rprint(f"表格分类读取跳过: {type(exc).__name__}")
    result = export_template(works, saved, sheet_map, Path(output), isolated)
    rprint(result)


@app.command("classification-import")
def classification_import(
    path: str = typer.Argument(..., help="按 work_id 填写的分类 CSV"),
    apply: bool = typer.Option(False, "--apply"),
) -> None:
    """按 work_id 批量导入分类。已确认字段禁止被空值覆盖。"""
    from pathlib import Path
    from wechat_mp_publisher.core.analytics.classification import load_import
    from wechat_mp_publisher.core.analytics.classification_sync import import_rows
    from wechat_mp_publisher.core.analytics.phase6_schema import connect_isolated
    from wechat_mp_publisher.core.analytics.phase7_schema import migrate
    from wechat_mp_publisher.core.storage import ACCOUNT

    rows = load_import(Path(path))
    if not apply:
        rprint({"dry_run": True, "rows": len(rows)})
        return
    db = connect_isolated(_phase6_db(True))
    try:
        migrate(db)
        stats = import_rows(db, ACCOUNT, rows)
        db.commit()
    finally:
        db.close()
    rprint(stats)


@app.command("classification-sync")
def classification_sync_cmd(
    apply: bool = typer.Option(False, "--apply"),
) -> None:
    """从 20 表读取最新人工分类并同步到当前库。禁止用空值覆盖 20 表已填写结果。"""
    from pathlib import Path
    from wechat_mp_publisher.core.analytics.classification_sync import production_sync
    from wechat_mp_publisher.core.analytics.google_proxy import apply_system_proxy_for_google
    from wechat_mp_publisher.core.analytics.governance import SID
    from wechat_mp_publisher.core.analytics.phase6_schema import connect_isolated, production_write_allowed
    from wechat_mp_publisher.core.analytics.sheets import open_backend
    from wechat_mp_publisher.core.config import load_dotenv_files
    from wechat_mp_publisher.core.storage import ACCOUNT, PRODUCTION

    load_dotenv_files()
    apply_system_proxy_for_google()
    path = _phase6_db(apply)
    if apply and path == PRODUCTION and not production_write_allowed():
        raise typer.BadParameter("未经明确生产授权，禁止修改生产分类")
    db = connect_isolated(path) if apply else __import__("sqlite3").connect(Path(path).as_uri() + "?mode=ro", uri=True)
    db.row_factory = __import__("sqlite3").Row
    try:
        backend = open_backend(spreadsheet_id=SID)
        stats = production_sync(db, ACCOUNT, backend, apply=apply)
        if apply:
            db.commit()
    finally:
        db.close()
    rprint(stats)


@app.command("classification-verify")
def classification_verify() -> None:
    """核验分类完整性、冲突和空值保护。"""
    import sqlite3
    from wechat_mp_publisher.core.analytics.classification_sync import verify
    from wechat_mp_publisher.core.analytics.governance import get_works
    from wechat_mp_publisher.core.storage import ACCOUNT, PRODUCTION

    from wechat_mp_publisher.core.storage import db_path
    path = db_path()
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        works = get_works(db)
        names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "mp_classifications" not in names:
            result = {"works": len(works), "note": "当前库尚无分类表，待迁移后核验", "path": str(path)}
        else:
            result = verify(db, ACCOUNT, works)
            result["path"] = str(path)
    finally:
        db.close()
    rprint(result)


@app.command("finance-probe")
def finance_probe(
    browser: bool = typer.Option(True, "--browser/--no-browser"),
    headless: bool = typer.Option(False, "--headless/--headed"),
) -> None:
    """只读探测结算、余额和提现页面。禁止提现或改财务资料。"""
    from wechat_mp_publisher.core.analytics import finance

    api = finance.probe_settlement_api()
    page = finance.probe_browser(headless=headless) if browser else {}
    matrix = finance.capability_matrix(api, page)
    path = finance.save_probe({"api": api, "browser": page, "matrix": matrix})
    rprint(matrix)
    rprint(f"已写入 {path}")


@app.command("stats-waiting-retry")
def stats_waiting_retry(
    check_only: bool = typer.Option(True, "--check-only/--apply", help="默认只列出上午等待队列，不访问后台"),
    meta: Optional[str] = typer.Option(None, "--meta", help="上午 publish_meta.json"),
    final: bool = typer.Option(False, "--final", help="晚间最终补采，仍未成功记为最终漏采"),
    headless: bool = typer.Option(False, "--headless"),
    reuse_dir: Optional[str] = typer.Option(None, "--reuse-dir", help="复用已核验的当日单篇文件目录"),
    dry_run: bool = typer.Option(False, "--dry-run", help="只核验复用文件并给出隔离写入差异，不写生产库"),
    sync: bool = typer.Option(True, "--sync/--no-sync", help="Apply 成功后同步当前库对应的 Sheets"),
) -> None:
    """只重试上午等待出数的作品。不重下账号/粉丝报表，不改冻结计划。"""
    from wechat_mp_publisher.core.analytics.waiting_retry import check_only as waiting_check
    from wechat_mp_publisher.core.analytics.waiting_retry import plan_reuse, run_retry

    path = Path(meta) if meta else None
    if dry_run:
        report = plan_reuse(Path(reuse_dir) if reuse_dir else None, meta_path=path)
        rprint(report)
        if not report.get("ok"):
            raise typer.Exit(1)
        return
    if check_only:
        report = waiting_check(path)
        rprint(report)
        if not report.get("ok"):
            raise typer.Exit(1)
        return
    report = run_retry(
        path,
        final=final,
        headless=headless,
        reuse_dir=Path(reuse_dir) if reuse_dir else None,
        sync=sync,
        account=_account_id(),
    )
    rprint(report)
    if not report.get("ok"):
        raise typer.Exit(1)


@app.command("revenue-job")
def revenue_job_cmd(
    apply: bool = typer.Option(False, "--apply"),
    kind: str = typer.Option("", "--kind"),
) -> None:
    """独立收入任务。失败不影响 09:00 作品采集。"""
    from wechat_mp_publisher.core.analytics.revenue_job import run_job

    result = run_job(_phase6_db(apply), apply=apply, kind=kind or None)
    rprint(result)
    if result.get("status") == "失败":
        raise typer.Exit(1)


@app.command("phase7-migrate")
def phase7_migrate(
    apply: bool = typer.Option(False, "--apply"),
    rollback: bool = typer.Option(False, "--rollback"),
    resume: bool = typer.Option(False, "--resume"),
    verify: bool = typer.Option(False, "--verify"),
    production: bool = typer.Option(False, "--production", help="仅在明确授权后使用"),
) -> None:
    """收入与分类相关库迁移。默认只操作隔离副本。"""
    from wechat_mp_publisher.core.analytics import phase7_migrate as mig

    from wechat_mp_publisher.core.analytics.phase6_schema import production_write_allowed
    from wechat_mp_publisher.core.storage import PRODUCTION

    if production and not production_write_allowed():
        raise typer.BadParameter("未经明确生产授权，禁止修改生产数据库")
    if not any((apply, rollback, resume, verify)):
        plan = mig.production_plan()
        rprint({"mode": "dry-run", "production_tables": plan["production"]["diff"], "isolated": plan["isolated_path"]})
        return
    path = PRODUCTION if production else mig.ISOLATED
    if not production and not path.exists():
        mig.copy_production_readonly(path)
    if rollback:
        rprint(mig.rollback(path, allow_production=production))
        return
    if resume:
        rprint(mig.resume(path, allow_production=production))
        return
    if verify:
        rprint(mig.verify(path))
        return
    rprint(mig.apply(path, allow_production=production))


@app.command("shadow-miss")
def shadow_miss_cmd(day: str = typer.Option("2026-12-22", "--day")) -> None:
    """逐篇分析 Shadow 遗漏并隔离回放。不改原始冻结计划。"""
    from wechat_mp_publisher.core.analytics.shadow_miss import write_outputs

    rprint(write_outputs(day))


@app.command("google-probe")
def google_probe() -> None:
    """检查系统代理和 Google 连通性，不写表格。"""
    from wechat_mp_publisher.core.analytics.google_proxy import apply_system_proxy_for_google
    import urllib.request

    info = apply_system_proxy_for_google()
    result = {"proxy": info}
    for url in ("https://oauth2.googleapis.com/", "https://sheets.googleapis.com/"):
        try:
            urllib.request.urlopen(url, timeout=15)
            result[url] = "reachable"
        except Exception as exc:
            result[url] = type(exc).__name__ + ":" + str(getattr(exc, "code", exc))[:80]
    rprint(result)


@app.command("phase8-replay")
def phase8_replay(day: str = typer.Option("2026-12-22", "--day")) -> None:
    """使用冻结前趋势文件隔离回放，不改原始计划。"""
    from wechat_mp_publisher.core.analytics.shadow_replay import write_phase8_replay

    rprint(write_phase8_replay(day))


@app.command("phase8-offline")
def phase8_offline(day: str = typer.Option("2026-12-25", "--day")) -> None:
    """第八阶段离线回放。只写开发目录，不改生产计划和验收账本。"""
    from wechat_mp_publisher.core.analytics.phase8_offline import capability_30d, replay_day

    from wechat_mp_publisher.core.analytics.phase8_offline import isolated_referral_case, isolated_url_audit, write_capability

    from wechat_mp_publisher.core.analytics.url_migrate import rehearse_isolated

    rprint({
        "replay": replay_day(day),
        "capability_30d": write_capability(day),
        "url_migration": rehearse_isolated(day),
        "referral_case": isolated_referral_case(day),
    })


@app.command("phase8-url-migrate-preview")
def phase8_url_migrate_preview(day: str = typer.Option("2026-12-25", "--day")) -> None:
    """URL 独立迁移只读预演。不写生产库，不写生产表。"""
    from wechat_mp_publisher.core.analytics.url_migrate import dry_run

    rprint(dry_run(day))


@app.command("phase8-url-migrate")
def phase8_url_migrate(
    action: str = typer.Argument(..., help="dry-run / apply / resume / verify / rollback / precheck"),
    day: str = typer.Option("2026-12-25", "--day"),
    batch_id: str = typer.Option("urlfill_20261225_batch1", "--batch-id"),
    fail_after: int = typer.Option(0, "--fail-after", help="仅隔离演练使用"),
    production: bool = typer.Option(False, "--production", help="显式进入生产迁移入口，默认关闭"),
    authorize: str = typer.Option("", "--authorize", help="生产授权批次号，必须与 --batch-id 一致"),
) -> None:
    """URL 独立迁移。默认只允许隔离副本。生产写入必须同时提供 --production 和 --authorize。"""
    from wechat_mp_publisher.core.analytics import url_migrate as mig

    if action == "dry-run":
        rprint(mig.dry_run(day, batch_id))
        return
    if action == "precheck":
        rprint(mig.production_precheck(day, batch_id))
        return
    if production:
        mig.require_production_authorize(batch_id, authorize)
        if action == "apply":
            rprint(mig.apply_production(day, batch_id, authorize=authorize))
            return
        if action == "resume":
            rprint(mig.apply_production(day, batch_id, authorize=authorize, resume=True))
            return
        if action == "verify":
            rprint(mig.verify_production(day, batch_id))
            return
        if action == "rollback":
            rprint(mig.rollback_production(day, batch_id, authorize=authorize))
            return
        raise typer.BadParameter("生产入口仅支持 apply、resume、verify、rollback")
    if action == "apply":
        rprint(mig.apply_batch(day, batch_id, fail_after=fail_after))
        return
    if action == "resume":
        rprint(mig.resume_batch(day, batch_id))
        return
    if action == "verify":
        rprint(mig.verify_batch(day, batch_id))
        return
    if action == "rollback":
        rprint(mig.rollback_batch(day, batch_id))
        return
    raise typer.BadParameter("action 必须是 dry-run、precheck、apply、resume、verify 或 rollback")


@app.command("config-init")
def config_init() -> None:
    """生成 wechat.config.toml（若不存在）。"""
    path = ensure_config_file()
    rprint(f"配置文件: {path}")


if __name__ == "__main__":
    app()

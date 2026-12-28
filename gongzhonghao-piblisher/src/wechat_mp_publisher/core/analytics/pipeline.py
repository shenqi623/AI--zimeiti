"""导入 → 规范化入库 → Sheets 同步。"""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from ..storage import database as base_database, exclusive, startup
from publisher_store import (
    add_mp_review,

    set_mp_sync_state,
    upsert_mp_account_daily,
    upsert_mp_audience,
    upsert_mp_daily_channel,
    upsert_mp_fans_daily,
    upsert_mp_snapshot,
    upsert_mp_work,
)

from wechat_mp_publisher.core.analytics.capability import (
    capability_as_dicts,
    default_capability_report,
)
from wechat_mp_publisher.core.analytics.fans import validate_fans_rows
from wechat_mp_publisher.core.analytics.parsers import (
    classify_export,
    parse_article_detail_xls,
    parse_tendency_xls,
    parse_user_analysis_export,
)
from wechat_mp_publisher.core.analytics.schema import (
    HEADERS,
    NUMERIC_FIELDS,
    SHEET_01,
    SHEET_02,
    SHEET_03,
    SHEET_04,
    SHEET_05,
    SHEET_10,
    SHEET_11,
    UNIQUE_KEYS,
    record_key,
)
from wechat_mp_publisher.core.analytics.sheets import (
    SheetWriteStats,
    coerce_sheet_number,
    open_backend,
    repair_analysis_formulas,
    repair_numeric_types,
    upsert_records,
    validate_headers,
)
from wechat_mp_publisher.core.analytics.util import captured_at_str, metrics_hash
from wechat_mp_publisher.core.analytics.work_id import (
    canonical_platform_id,
    coerce_image_count,
    normalize_title,
    publish_time_from_send_time,
    resolve_work_id,
)
from wechat_mp_publisher.core.paths import downloads_dir


@contextmanager
def database(account=None):
    # Older installed publisher_store modules lack the format provenance migration.
    with base_database(account) as db:
        columns = {r[1] for r in db.execute("PRAGMA table_info(mp_works)")}
        for name in ("image_count", "format_source", "format_confidence", "format_verified_at"):
            if name not in columns:
                kind = "INTEGER" if name == "image_count" else "TEXT"
                db.execute(f"ALTER TABLE mp_works ADD COLUMN {name} {kind}")
        db.execute("""CREATE TABLE IF NOT EXISTS mp_collection_runs(
            account TEXT, run_id TEXT, report TEXT, PRIMARY KEY(account,run_id))""")
        yield db


@dataclass
class ImportResult:
    ok: bool
    message: str
    run_id: str = ""
    files: int = 0
    works: int = 0
    snapshots: int = 0
    channels: int = 0
    audience: int = 0
    account_days: int = 0
    fans_days: int = 0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    observed: dict = field(default_factory=dict)
    capability: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class SyncResult:
    ok: bool
    message: str
    run_id: str = ""
    sheets: list[SheetWriteStats] = field(default_factory=list)
    written: bool = False
    verified: bool | None = None
    api_calls: int | None = None
    quota_hits: int | None = None
    dry_run: bool = False
    errors: list[str] = field(default_factory=list)


def _clean_export_title(title: str) -> str:
    text = re.sub(r"\s+", " ", str(title or "")).strip()
    return re.sub(r"\s*(原创|已修改)$", "", text).strip()


def _resolved_publish_date(meta: dict[str, Any] | None) -> Optional[str]:
    """清单发表日缺失时，用精确 publish_time / send_time 回填，避免空日期误判冲突。"""
    meta = meta or {}
    pub = str(meta.get("publish_date") or "").strip()
    pub_time = meta.get("publish_time") or publish_time_from_send_time(meta.get("send_time"))
    if pub_time and len(str(pub_time)) >= 10:
        return str(pub_time)[:10]
    return pub or None


def _manifest_publish_date(path: Path) -> Optional[str]:
    """读取 articles_manifest / publish_index 中的发表日。"""
    candidates = [path.parent / "articles_manifest.json"]
    root = path.parent.parent if path.parent.name[:8].isdigit() else path.parent
    if root.is_dir():
        candidates.extend(sorted(root.glob("*/articles_manifest.json")))
        candidates.extend(sorted(root.glob("*/publish_index.json")))
        for name in ("articles_manifest.json", "publish_index.json"):
            if (root / name).is_file():
                candidates.append(root / name)
    file_name = path.name
    seen: set[Path] = set()
    for man in candidates:
        if man in seen or not man.is_file():
            continue
        seen.add(man)
        try:
            data = json.loads(man.read_text(encoding="utf-8"))
        except Exception:
            continue
        for row in data or []:
            if row.get("file") == file_name or str(row.get("file") or "") in file_name:
                return _resolved_publish_date(row)
            title = str(row.get("title") or "").strip()
            if title and title in file_name:
                return _resolved_publish_date(row)
            # 文件名截断时：标题前缀命中
            compact = re.sub(r"\s+", "", title)
            compact_name = re.sub(r"\s+", "", file_name)
            if len(compact) >= 8 and compact[:16] in compact_name:
                return _resolved_publish_date(row)
    return None


def _load_publish_meta() -> list[dict[str, Any]]:
    """合并 downloads 下 publish_index / publish_meta / articles_manifest。"""
    root = downloads_dir()
    rows: list[dict[str, Any]] = []
    if not root.exists():
        return rows
    for name in ("publish_meta.json", "publish_index.json"):
        p = root / name
        if p.is_file():
            try:
                rows.extend(json.loads(p.read_text(encoding="utf-8")) or [])
            except Exception:
                pass
    for p in root.glob("*/articles_manifest.json"):
        try:
            rows.extend(json.loads(p.read_text(encoding="utf-8")) or [])
        except Exception:
            pass
    for p in root.glob("*/publish_meta.json"):
        try:
            rows.extend(json.loads(p.read_text(encoding="utf-8")) or [])
        except Exception:
            pass
    return rows


def _meta_richness(row: dict[str, Any]) -> int:
    """同标题多条元数据时，优先带形态/张数/时间/msgid 的记录。"""
    score = 0
    kind = str(row.get("content_kind") or row.get("contentKind") or "").strip()
    if kind:
        score += 100
    img = coerce_image_count(
        row["image_count"] if "image_count" in row else row.get("imageCount")
    )
    src = str(row.get("image_count_source") or "").strip()
    evidence = str(row.get("image_count_evidence") or "").strip()
    if src == "article_page" and img:
        score += 50
    elif img and evidence not in {"list_cover_only", ""}:
        score += 20
    if row.get("send_time") or row.get("publish_time"):
        score += 10
    if row.get("url") or row.get("articleUrl"):
        score += 3
    if row.get("msgid") or row.get("appmsgId") or row.get("appmsgid"):
        score += 5
    if row.get("publish_date"):
        score += 1
    return score


def _meta_for_title(title: str, *, fuzzy: bool = False) -> dict[str, Any]:
    """默认仅精确标题匹配，避免 send_time / 体裁串到别的作品。"""
    want = normalize_title(title)
    if not want:
        return {}
    exact: dict[str, Any] = {}
    exact_score = -1
    fuzzy_hit: dict[str, Any] = {}
    fuzzy_score = -1
    for row in _load_publish_meta():
        t = normalize_title(str(row.get("title") or ""))
        if not t:
            continue
        score = _meta_richness(row)
        if t == want:
            if score > exact_score:
                exact = row
                exact_score = score
            continue
        if fuzzy and (
            t.startswith(want[:16]) or want.startswith(t[:16])
        ):
            if score > fuzzy_score:
                fuzzy_hit = row
                fuzzy_score = score
    return exact if exact else (fuzzy_hit if fuzzy else {})


def _import_article(db, account: str, path: Path, captured: str, result: ImportResult, *, verified=None) -> None:
    parsed = verified[2] if verified else parse_article_detail_xls(path)
    result.warnings.extend(parsed.warnings)
    if verified:
        wid, meta, _ = verified
        pub = meta["publish_date"]
    else:
        # 发表日：渠道最早日期；新稿无趋势时用抓取清单中的发表日
        pub = min((c["stat_date"] for c in parsed.channels), default=None)
        if not pub:
            pub = _manifest_publish_date(path)
        manifest = path.parent / "articles_manifest.json"
        entries = json.loads(manifest.read_text(encoding="utf8")) if manifest.is_file() else []
        bound = [e for e in entries if e.get("file") == path.name and e.get("msgid")]
        if bound:
            if (len(bound)!=1 or bound[0].get("account") != account or
                    normalize_title(bound[0]["title"]) != normalize_title(parsed.title)):
                raise ValueError("文件清单账户或标题冲突")
            meta = bound[0]
            pub = _resolved_publish_date(meta)
            hit = db.execute("SELECT work_id,title,publish_date FROM mp_works WHERE account=? AND msgid=?",
                             (account,meta["msgid"])).fetchall()
            if hit:
                db_date = str(hit[0]["publish_date"] or "").strip()
                if (len(hit)!=1 or normalize_title(hit[0]["title"])!=normalize_title(parsed.title)
                        or (pub and db_date and db_date != pub)):
                    raise ValueError("已绑定作品与明细冲突")
                if not pub:
                    pub = db_date or None
            if not hit and db.execute("SELECT 1 FROM mp_works WHERE account=? AND title=? AND msgid<>? AND msgid<>''",
                                      (account,parsed.title,meta["msgid"])).fetchone():
                raise ValueError("同名作品未经核验")
        else:
            if db.execute("SELECT COUNT(*) FROM mp_works WHERE account=? AND title=?", (account,parsed.title)).fetchone()[0]>1:
                raise ValueError("同名作品缺少平台ID清单")
            meta = _meta_for_title(parsed.title, fuzzy=False)
        if not pub:
            pub = _resolved_publish_date(meta)
        pub_time = meta.get("publish_time") or publish_time_from_send_time(meta.get("send_time"))
        # publish_date 与 publish_time 日期必须一致；不一致时以精确 send_time 日期为准
        if pub_time and len(str(pub_time)) >= 10:
            pt_day = str(pub_time)[:10]
            if pub and pub != pt_day:
                result.warnings.append(
                    f"{parsed.title}: publish_date={pub} 与 publish_time={pub_time} 不一致，采用 send_time 日期"
                )
                pub = pt_day
            elif not pub:
                pub = pt_day
        platform_id = canonical_platform_id(
            msgid=meta.get("msgid"),
            appmsg_id=meta.get("appmsgId") or meta.get("appmsgid"),
        )
        wid, _ = resolve_work_id(
            db,
            account,
            title=parsed.title,
            publish_date=pub,
            msgid=platform_id,
            appmsg_id=meta.get("appmsgId") or meta.get("appmsgid"),
        )
        upsert_mp_work(
            db,
            account,
            work_id=wid,
            publish_date=pub or "",
            title=parsed.title,
            publish_time=pub_time,
            url=meta.get("url"),
            msgid=platform_id,
        )
        result.works += 1

    # 快照截至日 = 渠道最大日期
    stat_date = max((c["stat_date"] for c in parsed.channels), default=pub)
    if not stat_date:
        result.errors.append(f"{path.name}: 无法确定 stat_date")
        return
    snap = {
        "work_id": wid,
        "stat_date": stat_date,
        "window": "calendar",
        "captured_at": captured,
        "cutoff_at": None,
        **parsed.overview,
        **parsed.conversion,
        "note": None,
    }
    # 不可用字段明确不填
    for missing in (
        "exposure_uv", "finish_rate", "active_sec", "word_count", "read_pv", "cutoff_at",
    ):
        snap.setdefault(missing, None)
    snap["metrics_hash"] = metrics_hash(snap)
    upsert_mp_snapshot(db, account, snap)
    result.observed.setdefault(SHEET_02, {})[record_key(SHEET_02, snap)] = dict(snap)
    result.snapshots += 1

    for ch in parsed.channels:
        row = {
            "work_id": wid,
            "stat_date": ch["stat_date"],
            "channel": ch["channel"],
            "read_uv": ch.get("read_uv"),
            "share_uv": ch.get("share_uv"),
        }
        row["metrics_hash"] = metrics_hash(row)
        upsert_mp_daily_channel(db, account, row)
        result.observed.setdefault(SHEET_03, {})[record_key(SHEET_03, row)] = dict(row)
        result.channels += 1

    for aud in parsed.audience:
        if aud.get("ratio") is None:
            result.warnings.append("画像比例缺失，保留原记录")
            continue
        if not aud.get("stat_date"):
            aud["stat_date"] = stat_date
        row = {
            "work_id": wid,
            **aud,
        }
        row["metrics_hash"] = metrics_hash(row)
        upsert_mp_audience(db, account, row)
        result.observed.setdefault(SHEET_04, {})[record_key(SHEET_04, row)] = dict(row)
        result.audience += 1


def _import_tendency(db, account: str, path: Path, result: ImportResult) -> None:
    parsed = parse_tendency_xls(path)
    result.warnings.extend(parsed.warnings)
    for rec in parsed.account_daily:
        row = dict(rec)
        row["metrics_hash"] = metrics_hash(row)
        upsert_mp_account_daily(db, account, row)
        result.observed.setdefault(SHEET_05, {})[record_key(SHEET_05, row)] = dict(row)
        result.account_days += 1

    # 右侧目录：全部渠道行建档
    seen_titles: set[str] = set()
    for item in parsed.source_catalog:
        if item.get("channel") != "全部":
            continue
        title = item.get("title") or ""
        if not title or title in seen_titles:
            continue
        seen_titles.add(title)
        pub = item.get("publish_date")
        if db.execute("SELECT COUNT(*) FROM mp_works WHERE account=? AND title=?", (account,title)).fetchone()[0]>1:
            continue
        resolve_work_id(
            db, account, title=title, publish_date=pub,
        )
        result.works += 1


def _import_fans(db, account: str, path: Path, result: ImportResult) -> None:
    parsed = parse_user_analysis_export(path)
    result.warnings.extend(parsed.warnings)
    alerts = validate_fans_rows(parsed.rows)
    result.warnings.extend(alerts)
    for row in parsed.rows:
        r = dict(row)
        r["metrics_hash"] = metrics_hash(r)
        upsert_mp_fans_daily(db, account, r)
        result.observed.setdefault(SHEET_10, {})[record_key(SHEET_10, r)] = dict(r)
        result.fans_days += 1


def import_paths(
    paths: list[str | Path],
    *,
    account: str,
    collection=None,
) -> ImportResult:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    run_id = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d_%H%M%S_%f")
    captured = captured_at_str()
    result = ImportResult(
        ok=True,
        message="",
        run_id=run_id,
        capability=capability_as_dicts(default_capability_report()),
    )
    files = [Path(p) for p in paths]
    with exclusive("mp", "import", account), database(account) as db:
        before = _load_sheet_records(db, account)
        for path in files:
            if not path.is_file():
                result.errors.append(f"文件不存在: {path}")
                continue
            result.files += 1
            from copy import deepcopy
            prior = deepcopy(result)
            db.execute("SAVEPOINT one_export")
            try:
                kind = classify_export(path)
                if kind == "article":
                    _import_article(db, account, path, captured, result)
                elif kind == "tendency":
                    _import_tendency(db, account, path, result)
                elif kind == "fans":
                    _import_fans(db, account, path, result)
                else:
                    result.errors.append(f"无法识别导出类型: {path.name}")
                if len(result.errors) > len(prior.errors):
                    raise ValueError(result.errors[-1])
                db.execute("RELEASE one_export")
            except Exception as exc:
                db.execute("ROLLBACK TO one_export")
                db.execute("RELEASE one_export")
                result = prior
                result.errors.append(f"{path.name}: {exc}")

        from .quality import assess
        report = assess(before, result.observed, collection or {}, result.errors, captured)
        db.execute("INSERT OR REPLACE INTO mp_collection_runs VALUES(?,?,?)",
                   (account, run_id, json.dumps(report, ensure_ascii=False)))
    result.ok = not result.errors and not report["errors"]
    result.warnings.extend(report["errors"])
    result.message = (
        f"run={run_id} files={result.files} works={result.works} "
        f"snap={result.snapshots} ch={result.channels} aud={result.audience} "
        f"acct={result.account_days} fans={result.fans_days} "
        f"warn={len(result.warnings)} err={len(result.errors)}"
    )
    if result.errors and result.snapshots + result.account_days + result.fans_days == 0:
        result.ok = False
    result.message += " " + report["summary"]
    return result


def _load_sheet_records(db, account: str) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {
        SHEET_01: [],
        SHEET_02: [],
        SHEET_03: [],
        SHEET_04: [],
        SHEET_05: [],
        SHEET_10: [],
    }
    for r in db.execute(
        "SELECT * FROM mp_works WHERE account=? ORDER BY publish_date, work_id",
        (account,),
    ):
        out[SHEET_01].append(
            {
                "work_id": r["work_id"],
                "publish_date": r["publish_date"],
                "publish_time": r["publish_time"],
                "title": r["title"],
                "format": r["format"],
                "url": r["url"],
                "is_push": r["is_push"],
                "project_id": r["project_id"],
                "category": r["category"],
                "angle": r["angle"],
                "title_group": r["title_group"],
                "note": r["note"],
            }
        )
    for r in db.execute(
        "SELECT * FROM mp_snapshots WHERE account=? ORDER BY work_id, stat_date, window",
        (account,),
    ):
        out[SHEET_02].append({k: r[k] for k in (
            "work_id", "stat_date", "window", "captured_at", "cutoff_at", "read_uv",
            "stay_sec", "listen_uv", "follow_uv", "share_uv", "wow_uv", "like_uv",
            "save_uv", "reward_fen", "comments", "delivery_uv", "message_uv",
            "first_share_uv", "total_share_uv", "share_read_uv", "exposure_uv",
            "finish_rate", "active_sec", "word_count", "read_pv", "note",
        )})
    for r in db.execute(
        "SELECT * FROM mp_daily_channels WHERE account=? ORDER BY work_id, stat_date, channel",
        (account,),
    ):
        out[SHEET_03].append(
            {
                "work_id": r["work_id"],
                "stat_date": r["stat_date"],
                "channel": r["channel"],
                "read_uv": r["read_uv"],
                "share_uv": r["share_uv"],
            }
        )
    for r in db.execute(
        "SELECT * FROM mp_audience WHERE account=? ORDER BY work_id, stat_date, dimension, segment",
        (account,),
    ):
        out[SHEET_04].append(
            {
                "work_id": r["work_id"],
                "stat_date": r["stat_date"],
                "dimension": r["dimension"],
                "segment": r["segment"],
                "ratio": r["ratio"],
            }
        )
    for r in db.execute(
        "SELECT * FROM mp_account_daily WHERE account=? ORDER BY stat_date",
        (account,),
    ):
        out[SHEET_05].append({k: r[k] for k in (
            "stat_date", "read_uv", "recommend_uv", "search_uv", "message_uv",
            "chat_uv", "moments_uv", "home_uv", "other_uv", "share_uv",
            "original_uv", "save_uv", "publish_count",
        )})
    for r in db.execute(
        "SELECT * FROM mp_fans_daily WHERE account=? ORDER BY stat_date",
        (account,),
    ):
        out[SHEET_10].append(
            {
                "stat_date": r["stat_date"],
                "total_followers": r["total_followers"],
                "new_followers": r["new_followers"],
                "unfollows": r["unfollows"],
                "net_followers": r["net_followers"],
                "captured_at": r["captured_at"],
                "note": r["note"],
            }
        )
    return out


def sync_sheets(
    *,
    account: str,
    dry_run: bool = False,
    mock: bool = False,
    spreadsheet_id: Optional[str] = None,
    credentials_path: Optional[str] = None,
    diff_only: bool = False,
) -> SyncResult:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    run_id = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d_%H%M%S")
    errors: list[str] = []
    sheet_stats: list[SheetWriteStats] = []

    # 回填函数内部会先补齐作品。
    try:
        if not dry_run and not mock and not diff_only:
            enrich_works_from_publish_meta(account=account)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"sync 前作品补齐失败: {exc}")

    try:
        backend = open_backend(
            spreadsheet_id=spreadsheet_id,
            credentials_path=credentials_path,
            mock=mock,
        )
    except Exception as exc:  # noqa: BLE001
        return SyncResult(False, str(exc), run_id=run_id, dry_run=dry_run, errors=[str(exc)])

    if hasattr(backend, "prefetch"):
        backend.prefetch(HEADERS)
    with exclusive("mp", "sync", account), database(account) as db:
        records = _load_sheet_records(db, account)
        if diff_only:
            # Never propagate identity conflicts to downstream snapshot/channel sheets.
            validate_headers(backend, SHEET_01)
            grid = backend.read_all(SHEET_01)
            online, blocked = {}, set()
            for values in grid[1:]:
                row = dict(zip(grid[0], values))
                wid = row.get("work_id")
                if not wid:
                    continue
                if wid in online or (row.get("note") or "").startswith(("ISOLATED:", "ISOLATED_DUP:", "REVIEW_DUP:")):
                    blocked.add(wid)
                online[wid] = row
            for row in records[SHEET_01]:
                wid = row["work_id"]
                remote = online.get(wid, {})
                if any(remote.get(k) and remote[k] != row.get(k) for k in ("publish_date", "title")):
                    blocked.add(wid)
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='mp_inc_state'").fetchone():
                blocked.update(w for w,s in db.execute(
                    "SELECT work_id,state FROM mp_inc_state WHERE account=? AND lane='production'", (account,)
                ) if json.loads(s).get("hold"))
            if blocked:
                errors.append("暂停同步身份待核验作品 " + ", ".join(sorted(blocked)))
                records = {k:[r for r in v if r.get("work_id") not in blocked] for k,v in records.items()}
        for sheet_name, rows in records.items():
            if not rows:
                continue
            # 01：凡有作品基础信息的行都同步，保证快照可关联
            if sheet_name == SHEET_01:
                ready = []
                for r in rows:
                    if not (r.get("work_id") and r.get("title") and r.get("publish_date")):
                        continue
                    ready.append(dict(r))
                rows = ready
            try:
                st = upsert_records(backend, sheet_name, rows, dry_run=dry_run, diff_only=diff_only)
            except Exception as exc:
                st = SheetWriteStats(sheet=sheet_name, failed=len(rows))
                st.messages.append(f"{sheet_name} 同步失败: {type(exc).__name__}")
                try:
                    from .sheets import classify_sheets_error, save_pending_sync
                    save_pending_sync(sheet_name, rows, classify_sheets_error(exc), str(exc)[:200])
                except Exception:
                    pass
            sheet_stats.append(st)
            if not dry_run and not mock:
                for r in rows:
                    if diff_only and db.execute(
                        "SELECT 1 FROM mp_sync_state WHERE account=? AND sheet_name=? AND record_key=? "
                        "AND metrics_hash=? AND sync_status='ok'",
                        (account, sheet_name, record_key(sheet_name, r), metrics_hash(r))
                    ).fetchone() and not st.failed and not st.conflicts:
                        continue
                    set_mp_sync_state(
                        db, account,
                        sheet_name=sheet_name,
                        record_key=record_key(sheet_name, r),
                        metrics_hash=metrics_hash(r),
                        sync_status="ok" if not st.failed and not st.conflicts else "partial",
                        captured_at=r.get("captured_at"),
                    )
            errors.extend(st.messages)
            if not dry_run and not mock:
                import time

                time.sleep(1.2)

        if not dry_run and not mock:
            from .quality import sync_notes
            try:
                if hasattr(backend, "prefetch"):
                    backend.prefetch(HEADERS)
                sync_notes(backend, db, account)
            except Exception as exc:
                errors.append(f"采集备注同步失败: {exc}")

    ok = all(not st.failed and not st.conflicts for st in sheet_stats) and not any(
        "失败:" in e for e in errors)
    summary = " | ".join(
        f"{s.sheet}: +{s.added}/~{s.updated}/= {s.unchanged}/!{s.conflicts}/x{s.failed}"
        for s in sheet_stats
    ) or "无本地规范化数据可同步"

    written = ok and not dry_run and not mock
    verified = None
    verify: dict[str, Any] = {}
    if written:
        try:
            verify = verify_sheets(
                account=account,
                mock=False,
                spreadsheet_id=spreadsheet_id,
                credentials_path=credentials_path,
                _backend=backend,
            )
            verified = verify.get("ok", False)
            if not verified:
                ok = False
                errors.append("sync 后自动校验未通过，详见 verify")
        except Exception as exc:  # noqa: BLE001
            verified = False
            ok = False
            errors.append(f"自动校验异常: {exc}")

    return SyncResult(
        ok=ok,
        message=f"run={run_id} dry_run={dry_run} mock={mock} {summary}",
        run_id=run_id,
        sheets=sheet_stats,
        written=written, verified=verified,
        api_calls=getattr(backend, "api_calls", None),
        quota_hits=getattr(backend, "quota_hits", None),
        dry_run=dry_run,
        errors=errors,
    )


def ensure_works_from_publish_meta(*, account: str) -> dict[str, int]:
    """
    用发表记录清单发现/补齐作品基础信息（不依赖单篇明细是否已下载）。
    解决「第二日才可查看」导致新稿不进 01 作品表的问题。
    """
    stats = {"created": 0, "updated": 0, "skipped": 0}
    chosen: dict[tuple, dict[str, Any]] = {}
    for meta in _load_publish_meta():
        title = _clean_export_title(meta.get("title") or "")
        if not title:
            continue
        platform_id = canonical_platform_id(
            msgid=meta.get("msgid"),
            appmsg_id=meta.get("appmsgId") or meta.get("appmsgid"),
        )
        pub = _resolved_publish_date(meta) or ""
        key = ("msgid", platform_id) if platform_id else ("title", normalize_title(title), pub)
        prev = chosen.get(key)
        if prev is None or _meta_richness(meta) >= _meta_richness(prev):
            chosen[key] = dict(meta, title=title)
    covered = {
        (normalize_title(meta["title"]), _resolved_publish_date(meta) or "")
        for key, meta in chosen.items()
        if key[0] == "msgid"
    }
    chosen = {
        key: meta
        for key, meta in chosen.items()
        if key[0] == "msgid"
        or (normalize_title(meta["title"]), _resolved_publish_date(meta) or "") not in covered
    }
    with database(account) as db:
        for meta in chosen.values():
            title = meta["title"]
            pub_time = meta.get("publish_time") or publish_time_from_send_time(
                meta.get("send_time")
            )
            pub = _resolved_publish_date(meta) or ""
            if not pub:
                stats["skipped"] += 1
                continue
            platform_id = canonical_platform_id(
                msgid=meta.get("msgid"),
                appmsg_id=meta.get("appmsgId") or meta.get("appmsgid"),
            )
            try:
                wid, created = resolve_work_id(
                    db,
                    account,
                    title=title,
                    publish_date=pub,
                    msgid=platform_id,
                    appmsg_id=meta.get("appmsgId") or meta.get("appmsgid"),
                )
            except ValueError as exc:
                if "同名同日" in str(exc) and not platform_id:
                    stats["skipped"] += 1
                    continue
                raise
            # 空串会被 COALESCE 当成有效值，覆盖已经核验写入的身份字段。
            upsert_mp_work(
                db,
                account,
                work_id=wid,
                publish_date=pub,
                title=title,
                publish_time=pub_time or None,
                msgid=platform_id or None,
                url=meta.get("url") or meta.get("articleUrl") or None,
            )
            if created:
                stats["created"] += 1
            else:
                stats["updated"] += 1
    return stats


def enrich_works_from_publish_meta(*, account: str) -> dict[str, int]:
    """用发表记录元数据回填 publish_time / msgid（不臆造）。"""
    updated = {
        "publish_time": 0,
        "msgid": 0,
        "date_fixed": 0,
        "ensured": 0,
    }
    ensured = ensure_works_from_publish_meta(account=account)
    updated["ensured"] = int(ensured.get("created") or 0) + int(ensured.get("updated") or 0)
    with database(account) as db:
        works = db.execute(
            "SELECT work_id, title, publish_date, publish_time, format, msgid, url, "
            "image_count, format_source, format_confidence "
            "FROM mp_works WHERE account=?",
            (account,),
        ).fetchall()
        for w in works:
            if db.execute("SELECT COUNT(*) FROM mp_works WHERE account=? AND title=?", (account,w["title"])).fetchone()[0]>1:
                continue
            meta = _meta_for_title(w["title"] or "", fuzzy=False)
            if not meta:
                pt = w["publish_time"] or ""
                pd = w["publish_date"] or ""
                if pt and pd and not str(pt).startswith(str(pd)):
                    add_mp_review(
                        db,
                        account,
                        kind="publish_date_time_mismatch",
                        payload={
                            "work_id": w["work_id"],
                            "title": w["title"],
                            "publish_date": pd,
                            "publish_time": pt,
                        },
                    )
                    upsert_mp_work(
                        db,
                        account,
                        work_id=w["work_id"],
                        publish_date=pd,
                        title=w["title"] or "",
                        publish_time="",
                    )
                    updated["date_fixed"] += 1
                continue
            pub_time = meta.get("publish_time") or publish_time_from_send_time(
                meta.get("send_time")
            )
            platform_id = canonical_platform_id(
                msgid=meta.get("msgid"),
                appmsg_id=meta.get("appmsgId") or meta.get("appmsgid"),
            )
            fields: dict[str, Any] = {}
            pd = w["publish_date"] or ""
            if pub_time and len(str(pub_time)) >= 10:
                pt_day = str(pub_time)[:10]
                if pd and pd != pt_day:
                    fields["publish_date"] = pt_day
                    fields["publish_time"] = pub_time
                    updated["date_fixed"] += 1
                elif not (w["publish_time"] or ""):
                    fields["publish_time"] = pub_time
                    updated["publish_time"] += 1
                elif str(w["publish_time"]) != str(pub_time):
                    fields["publish_time"] = pub_time
                    updated["publish_time"] += 1

            if platform_id and platform_id != (w["msgid"] or ""):
                fields["msgid"] = platform_id
                updated["msgid"] += 1
            url = meta.get("url") or meta.get("articleUrl")
            if url and not str(w["url"] or "").strip():
                fields["url"] = url
            if fields:
                upsert_mp_work(
                    db,
                    account,
                    work_id=w["work_id"],
                    publish_date=fields.get("publish_date") or pd,
                    title=w["title"] or "",
                    **{k: v for k, v in fields.items() if k != "publish_date"},
                )
                if platform_id:
                    resolve_work_id(
                        db,
                        account,
                        title=w["title"] or "",
                        publish_date=fields.get("publish_date") or pd,
                        msgid=platform_id,
                        appmsg_id=meta.get("appmsgId") or meta.get("appmsgid"),
                    )
        updated["url"] = _sync_empty_urls_from_inventory(db, account)
    return updated


def _sync_empty_urls_from_inventory(db, account: str) -> int:
    """Fill empty URLs from inventory rows already bound by msgid. Never overwrite."""
    from ..paths import default_data_dir, downloads_dir
    from ..storage import db_path
    from .phase6_schema import is_production, production_write_allowed

    if is_production(db_path()) and not production_write_allowed():
        return 0

    candidates = []
    runs = default_data_dir() / "runs"
    if runs.exists():
        candidates.extend(runs.glob("*/inventory.json"))
    downloads = downloads_dir()
    if downloads.exists():
        candidates.extend(downloads.glob("*/inventory.json"))
        direct = downloads / "inventory.json"
        if direct.is_file():
            candidates.append(direct)
    if not candidates:
        return 0
    latest = max(candidates, key=lambda path: path.stat().st_mtime)
    try:
        rows = json.loads(latest.read_text(encoding="utf-8"))
    except Exception:
        return 0
    filled = 0
    for row in rows if isinstance(rows, list) else []:
        mid = str(row.get("msgid") or "").strip()
        url = str(row.get("url") or row.get("articleUrl") or "").strip()
        if not mid or not url:
            continue
        hits = db.execute(
            "SELECT work_id, publish_date, title, url FROM mp_works WHERE account=? AND msgid=?",
            (account, mid),
        ).fetchall()
        if len(hits) != 1 or str(hits[0]["url"] or "").strip():
            continue
        upsert_mp_work(
            db, account, work_id=hits[0]["work_id"], publish_date=hits[0]["publish_date"],
            title=hits[0]["title"], url=url, msgid=mid,
        )
        filled += 1
    return filled


def verify_sheets(
    *,
    account: str,
    mock: bool = False,
    spreadsheet_id: Optional[str] = None,
    credentials_path: Optional[str] = None,
    _backend=None,
) -> dict[str, Any]:
    from datetime import date, timedelta

    startup(account)
    backend = _backend or open_backend(
        spreadsheet_id=spreadsheet_id,
        credentials_path=credentials_path,
        mock=mock,
    )
    if hasattr(backend, "prefetch"):
        backend.prefetch(HEADERS)
    report: dict[str, Any] = {
        "ok": True,
        "sheets": {},
        "unmatched_works": [],
        "numeric_string_cells": 0,
        "duplicates": [],
        "missing_fields": [],
        "consistency": {
            "platform_id_conflicts": [],
            "mapping_alerts": [],
            "publish_date_time_mismatches": [],
            "snapshot_channel_mismatches": [],
            "publish_count_gaps": [],
            "dual_accounts": [],
            "fans_status": {},
        },
        "acceptance": {},
        "sheet11": {
            "available": False,
            "reason": "个人主体后台仅有区间关注来源饼图，无按日明细；禁止均摊写入 11 关注来源",
        },
    }
    with database(account) as db:
        local = _load_sheet_records(db, account)
        local_fans = {
            r["stat_date"]: r["total_followers"]
            for r in db.execute(
                "SELECT stat_date, total_followers FROM mp_fans_daily WHERE account=?",
                (account,),
            )
        }
        local_reads = {
            r["stat_date"]: r["read_uv"]
            for r in db.execute(
                "SELECT stat_date, read_uv FROM mp_account_daily WHERE account=?",
                (account,),
            )
        }
        # 双账户告警（忽略 archived_*）
        accs = [
            r["account"]
            for r in db.execute("SELECT DISTINCT account FROM mp_works").fetchall()
            if not str(r["account"] or "").startswith("archived_")
        ]
        if len(accs) > 1:
            report["consistency"]["dual_accounts"] = accs
            report["ok"] = False
            report["consistency"]["mapping_alerts"].append(
                f"检测到多个 analytics account: {accs}；请统一使用 CLI 账户，避免 work_id 漂移"
            )
        # 同一平台 msgid → 多个 work_id
        for r in db.execute(
            """SELECT alias_value, count(DISTINCT work_id) c,
                      group_concat(DISTINCT work_id) ids
               FROM mp_work_aliases
               WHERE account=? AND alias_kind='msgid'
               GROUP BY alias_value HAVING c>1""",
            (account,),
        ):
            report["consistency"]["platform_id_conflicts"].append(dict(r))
            report["ok"] = False
        # publish_date / publish_time 一致性
        for r in db.execute(
            "SELECT work_id, title, publish_date, publish_time FROM mp_works WHERE account=?",
            (account,),
        ):
            pt = r["publish_time"] or ""
            pd = r["publish_date"] or ""
            if pt and pd and not str(pt).startswith(str(pd)):
                report["consistency"]["publish_date_time_mismatches"].append(
                    {
                        "work_id": r["work_id"],
                        "title": r["title"],
                        "publish_date": pd,
                        "publish_time": pt,
                    }
                )
                report["ok"] = False
        # 快照累计阅读 vs 渠道「全部」：按快照 stat_date 截止日求和
        # 跨日 UV 会有重复用户，日合计可能略高于累计，允许口径差
        for r in db.execute(
            """SELECT s.work_id, s.stat_date, s.read_uv AS snap_uv,
                      (SELECT SUM(c.read_uv) FROM mp_daily_channels c
                       WHERE c.account=s.account AND c.work_id=s.work_id
                         AND c.channel='全部'
                         AND c.stat_date<=s.stat_date) AS ch_sum
               FROM mp_snapshots s
               WHERE s.account=? AND s.window='calendar'""",
            (account,),
        ):
            snap_uv = r["snap_uv"]
            ch_sum = r["ch_sum"]
            if snap_uv is None or ch_sum is None:
                continue
            try:
                su, cu = int(snap_uv), int(ch_sum)
                diff = abs(su - cu)
                if diff == 0:
                    continue
                # 日合计 ≥ 累计：多半是跨日重复用户；允许不超过 max(30, 25%)
                # 日合计 < 累计：缺少渠道日，更严一些 max(10, 10%)
                if cu >= su:
                    tol = max(30, int(su * 0.25))
                    kind = "cross_day_uv_overlap"
                else:
                    tol = max(10, int(su * 0.10))
                    kind = "channel_short"
                item = {
                    "work_id": r["work_id"],
                    "stat_date": r["stat_date"],
                    "snap_uv": su,
                    "channel_sum_through_stat_date": cu,
                    "diff": diff,
                    "kind": kind,
                }
                # 仅作核验线索；禁止据此自动覆盖快照。渠道短缺才判失败。
                report["consistency"]["snapshot_channel_mismatches"].append(item)
                if kind == "channel_short" and diff > tol:
                    report["ok"] = False
            except (TypeError, ValueError):
                pass
        # 账号日报 publish_count vs 当日作品数（近 14 日差异告警）
        from datetime import date as _date, timedelta as _td

        recent_cut = (_date.today() - _td(days=14)).isoformat()
        for r in db.execute(
            """SELECT a.stat_date, a.publish_count,
                      (SELECT count(*) FROM mp_works w
                       WHERE w.account=a.account AND w.publish_date=a.stat_date) AS works_n
               FROM mp_account_daily a WHERE a.account=?""",
            (account,),
        ):
            pc = r["publish_count"]
            wn = r["works_n"]
            if pc is None:
                continue
            try:
                if int(pc) != int(wn):
                    item = {
                        "stat_date": r["stat_date"],
                        "publish_count": int(pc),
                        "works_count": int(wn),
                    }
                    report["consistency"]["publish_count_gaps"].append(item)
                    if str(r["stat_date"]) >= recent_cut:
                        report["ok"] = False
            except (TypeError, ValueError):
                pass
        fans_max = max((d for d, value in local_fans.items() if value is not None), default=None)
        latest = next((r for r in (
            json.loads(x[0]) for x in db.execute(
                "SELECT report FROM mp_collection_runs WHERE account=? ORDER BY run_id DESC", (account,)
            )) if SHEET_10 in r["sections"]), None)
        report["consistency"]["fans_status"] = {
            "local_max_date": fans_max,
            "reason": "没有本轮采集评定" if not latest else latest["sections"][SHEET_10],
            "last_checked": latest["at"] if latest else None,
        }

    # 01 / 02 关联
    works_remote: set[str] = set()
    snaps_remote: list[dict[str, Any]] = []
    try:
        validate_headers(backend, SHEET_01)
        rows01 = backend.read_all(SHEET_01)
        h01 = HEADERS[SHEET_01]
        for raw in rows01[1:]:
            d = {h01[i]: (raw[i] if i < len(raw) else "") for i in range(len(h01))}
            if d.get("work_id"):
                works_remote.add(str(d["work_id"]))
        report["sheets"][SHEET_01] = {"remote_data_rows": max(0, len(rows01) - 1)}
    except Exception as exc:  # noqa: BLE001
        report["ok"] = False
        report["sheets"][SHEET_01] = {"error": str(exc)}

    try:
        validate_headers(backend, SHEET_02)
        rows02 = backend.read_all(SHEET_02)
        h02 = HEADERS[SHEET_02]
        for raw in rows02[1:]:
            d = {h02[i]: (raw[i] if i < len(raw) else "") for i in range(len(h02))}
            if not d.get("work_id"):
                continue
            snaps_remote.append(d)
            wid = str(d["work_id"])
            if wid not in works_remote:
                report["unmatched_works"].append(wid)
            # 有阅读却缺人数
            ru = d.get("read_uv")
            if ru not in (None, "") and str(ru).strip() != "":
                try:
                    if float(str(ru)) > 0 and (d.get("read_uv") is None or d.get("read_uv") == ""):
                        report["missing_fields"].append(f"{wid}:read_uv")
                except ValueError:
                    report["missing_fields"].append(f"{wid}:read_uv_type")
        report["sheets"][SHEET_02] = {"remote_data_rows": max(0, len(rows02) - 1)}
    except Exception as exc:  # noqa: BLE001
        report["ok"] = False
        report["sheets"][SHEET_02] = {"error": str(exc)}

    if report["unmatched_works"]:
        report["ok"] = False

    # 数值类型 / 重复键
    for sheet_name in (SHEET_01, SHEET_02, SHEET_03, SHEET_04, SHEET_05, SHEET_10):
        try:
            validate_headers(backend, sheet_name)
            remote = backend.read_all(sheet_name)
            headers = HEADERS[sheet_name]
            numeric = NUMERIC_FIELDS.get(sheet_name, set())
            keys = UNIQUE_KEYS[sheet_name]
            seen: dict[str, int] = {}
            string_nums = 0
            for raw in remote[1:]:
                d = {headers[i]: (raw[i] if i < len(raw) else "") for i in range(len(headers))}
                k = record_key(sheet_name, d)
                if k and k != "|" * max(0, len(keys) - 1):
                    seen[k] = seen.get(k, 0) + 1
                for h in numeric:
                    v = d.get(h)
                    if isinstance(v, str) and v.strip() != "":
                        # 可解析成数字的字符串 = 类型错误
                        coerced = coerce_sheet_number(sheet_name, h, v)
                        if coerced != "" and coerced is not None:
                            string_nums += 1
            dups = [k for k, c in seen.items() if c > 1]
            if dups:
                report["duplicates"].extend(f"{sheet_name}:{k}" for k in dups[:20])
                report["ok"] = False
            report["numeric_string_cells"] += string_nums
            report["sheets"][sheet_name] = {
                **report["sheets"].get(sheet_name, {}),
                "local": len(local.get(sheet_name, [])),
                "remote_data_rows": max(0, len(remote) - 1),
                "numeric_string_cells": string_nums,
                "duplicate_keys": len(dups),
                "header_ok": True,
            }
        except Exception as exc:  # noqa: BLE001
            report["ok"] = False
            report["sheets"][sheet_name] = {"error": str(exc)}

    if report["numeric_string_cells"] > 0:
        report["ok"] = False

    # 11 不写入
    report["sheets"][SHEET_11] = report["sheet11"]

    # 对照实际统计日逐日核对，缺少数据不能冒充数值零。
    acceptance = report["acceptance"] = {
        "unmatched_count": len(set(report["unmatched_works"])),
        "unmatched_ok": not report["unmatched_works"],
    }
    for label, sheet, field, values in (
        ("fans", SHEET_10, "total_followers", local_fans),
        ("reads", SHEET_05, "read_uv", local_reads),
    ):
        expected = sorted(d for d, v in values.items() if v is not None)[-14:]
        try:
            remote = {str(row[0])[:10]: coerce_sheet_number(sheet, field, row[1])
                      for row in backend.read_all(sheet)[1:] if len(row) >= 2}
            mismatch = [d for d in expected if remote.get(d) != values[d]]
            acceptance[label + "_latest"] = expected[-1] if expected else None
            acceptance[label + "_mismatch"] = mismatch
            acceptance[label + "_ok"] = not mismatch if expected else None
            if mismatch:
                report["ok"] = False
        except Exception as exc:
            acceptance[label + "_ok"] = False
            acceptance[label + "_error"] = str(exc)
            report["ok"] = False
    if not report["acceptance"].get("unmatched_ok"):
        report["ok"] = False
    return report


def repair_sheets_numeric(
    *,
    dry_run: bool = False,
    spreadsheet_id: Optional[str] = None,
    credentials_path: Optional[str] = None,
) -> dict[str, Any]:
    backend = open_backend(
        spreadsheet_id=spreadsheet_id,
        credentials_path=credentials_path,
        mock=False,
    )
    return repair_numeric_types(backend, dry_run=dry_run)


def repair_sheets_formulas(
    *,
    dry_run: bool = False,
    rows: int = 300,
    spreadsheet_id: Optional[str] = None,
    credentials_path: Optional[str] = None,
) -> dict[str, Any]:
    backend = open_backend(
        spreadsheet_id=spreadsheet_id,
        credentials_path=credentials_path,
        mock=False,
    )
    return repair_analysis_formulas(backend, rows=rows, dry_run=dry_run)


def dump_capability_json() -> str:
    return json.dumps(capability_as_dicts(), ensure_ascii=False, indent=2)

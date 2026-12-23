"""Shared local task ledger. No browser or network dependencies."""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path


def db_path():
    root = Path(__file__).resolve().parents[1]
    default = root / "data" if (root / "douyin-publisher").is_dir() else Path.home() / ".publisher"
    return Path(os.environ.get("PUBLISHER_DB", default / "publisher.db")).resolve()


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, default=str).encode()).hexdigest()


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(text.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(tmp, path)
        finally:
            f.close()
            tmp.unlink(missing_ok=True)


@contextmanager
def exclusive(*scope, lock_dir=None):
    """The OS releases the lock even when the worker crashes."""
    folder = lock_dir or db_path().parent / "locks"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / digest(*scope)).open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("任务正在执行，已阻止并发操作") from exc
        yield


@contextmanager
def database(*, path=None, must_exist=False):
    path = path or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path.as_uri()+"?mode=rw", uri=True, timeout=15) if must_exist else sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY, platform TEXT, account TEXT, item TEXT,
                title TEXT, status TEXT, details TEXT, updated_at TEXT,
                UNIQUE(platform,account,item))""")
            db.execute("""CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY, task_id INTEGER, status TEXT,
                details TEXT, changed_at TEXT)""")
            for event in ("INSERT", "UPDATE"):
                db.execute(f"""CREATE TRIGGER IF NOT EXISTS task_{event} AFTER {event} ON tasks
                    BEGIN INSERT INTO events(task_id,status,details,changed_at)
                    VALUES (NEW.id,NEW.status,NEW.details,NEW.updated_at); END""")
            # 微信已发表作品与日统计（msgid 为统计主键）
            db.execute("""CREATE TABLE IF NOT EXISTS wechat_published_articles (
                account TEXT NOT NULL,
                msgid TEXT NOT NULL,
                article_id TEXT,
                title TEXT,
                url TEXT,
                publish_date TEXT,
                media_id TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, msgid))""")
            db.execute("""CREATE TABLE IF NOT EXISTS wechat_article_daily_stats (
                account TEXT NOT NULL,
                msgid TEXT NOT NULL,
                stat_date TEXT NOT NULL,
                read_user INTEGER,
                share_user INTEGER,
                sources_json TEXT,
                raw_json TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, msgid, stat_date))""")
            db.execute("""CREATE TABLE IF NOT EXISTS wechat_article_detail_snapshots (
                account TEXT NOT NULL,
                msgid TEXT NOT NULL,
                stat_date TEXT NOT NULL,
                metrics_json TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, msgid, stat_date))""")
            db.execute("""CREATE TABLE IF NOT EXISTS wechat_biz_daily_summary (
                account TEXT NOT NULL,
                stat_date TEXT NOT NULL,
                metrics_json TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, stat_date))""")
            # 任务书规范化表（Google Sheets 01–06 / 10–11）
            db.execute("""CREATE TABLE IF NOT EXISTS mp_works (
                account TEXT NOT NULL,
                work_id TEXT NOT NULL,
                publish_date TEXT NOT NULL,
                publish_time TEXT,
                title TEXT NOT NULL,
                format TEXT,
                url TEXT,
                is_push INTEGER,
                project_id TEXT,
                category TEXT,
                angle TEXT,
                title_group TEXT,
                note TEXT,
                msgid TEXT,
                article_id TEXT,
                image_count INTEGER,
                format_source TEXT,
                format_confidence TEXT,
                format_verified_at TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, work_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_work_aliases (
                account TEXT NOT NULL,
                alias_kind TEXT NOT NULL,
                alias_value TEXT NOT NULL,
                work_id TEXT NOT NULL,
                updated_at TEXT,
                PRIMARY KEY(account, alias_kind, alias_value))""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_snapshots (
                account TEXT NOT NULL,
                work_id TEXT NOT NULL,
                stat_date TEXT NOT NULL,
                window TEXT NOT NULL,
                captured_at TEXT,
                cutoff_at TEXT,
                read_uv INTEGER,
                stay_sec REAL,
                listen_uv INTEGER,
                follow_uv INTEGER,
                share_uv INTEGER,
                wow_uv INTEGER,
                like_uv INTEGER,
                save_uv INTEGER,
                reward_fen INTEGER,
                comments INTEGER,
                delivery_uv INTEGER,
                message_uv INTEGER,
                first_share_uv INTEGER,
                total_share_uv INTEGER,
                share_read_uv INTEGER,
                exposure_uv INTEGER,
                finish_rate REAL,
                active_sec REAL,
                word_count INTEGER,
                read_pv INTEGER,
                note TEXT,
                metrics_hash TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, work_id, stat_date, window))""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_daily_channels (
                account TEXT NOT NULL,
                work_id TEXT NOT NULL,
                stat_date TEXT NOT NULL,
                channel TEXT NOT NULL,
                read_uv INTEGER,
                share_uv INTEGER,
                metrics_hash TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, work_id, stat_date, channel))""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_audience (
                account TEXT NOT NULL,
                work_id TEXT NOT NULL,
                stat_date TEXT NOT NULL,
                dimension TEXT NOT NULL,
                segment TEXT NOT NULL,
                ratio REAL,
                metrics_hash TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, work_id, stat_date, dimension, segment))""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_account_daily (
                account TEXT NOT NULL,
                stat_date TEXT NOT NULL,
                read_uv INTEGER,
                recommend_uv INTEGER,
                search_uv INTEGER,
                message_uv INTEGER,
                chat_uv INTEGER,
                moments_uv INTEGER,
                home_uv INTEGER,
                other_uv INTEGER,
                share_uv INTEGER,
                original_uv INTEGER,
                save_uv INTEGER,
                publish_count INTEGER,
                metrics_hash TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, stat_date))""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_referral (
                account TEXT NOT NULL,
                from_id TEXT NOT NULL,
                to_id TEXT NOT NULL,
                stat_date TEXT NOT NULL,
                window TEXT NOT NULL,
                source_pv INTEGER,
                click_pv INTEGER,
                entry TEXT NOT NULL,
                note TEXT,
                metrics_hash TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, from_id, to_id, stat_date, window, entry))""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_fans_daily (
                account TEXT NOT NULL,
                stat_date TEXT NOT NULL,
                total_followers INTEGER,
                new_followers INTEGER,
                unfollows INTEGER,
                net_followers INTEGER,
                captured_at TEXT NOT NULL,
                note TEXT,
                metrics_hash TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, stat_date))""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_follow_sources (
                account TEXT NOT NULL,
                stat_date TEXT NOT NULL,
                source TEXT NOT NULL,
                new_followers INTEGER,
                source_ratio REAL,
                captured_at TEXT NOT NULL,
                note TEXT,
                metrics_hash TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, stat_date, source))""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_follow_sources_period (
                account TEXT NOT NULL,
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                source TEXT NOT NULL,
                new_followers INTEGER,
                source_ratio REAL,
                captured_at TEXT NOT NULL,
                note TEXT,
                raw_json TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, period_start, period_end, source))""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_sync_state (
                account TEXT NOT NULL,
                sheet_name TEXT NOT NULL,
                record_key TEXT NOT NULL,
                metrics_hash TEXT,
                captured_at TEXT,
                cutoff_at TEXT,
                sync_status TEXT,
                sheet_row INTEGER,
                last_error TEXT,
                updated_at TEXT,
                PRIMARY KEY(account, sheet_name, record_key))""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_jobs (
                id INTEGER PRIMARY KEY,
                account TEXT NOT NULL,
                job_type TEXT NOT NULL,
                payload_json TEXT,
                status TEXT NOT NULL,
                run_id TEXT,
                attempts INTEGER DEFAULT 0,
                last_error TEXT,
                created_at TEXT,
                updated_at TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_pending_sync (
                id INTEGER PRIMARY KEY,
                account TEXT NOT NULL,
                sheet_name TEXT NOT NULL,
                record_key TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL,
                attempts INTEGER DEFAULT 0,
                last_error TEXT,
                created_at TEXT,
                updated_at TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS mp_review_queue (
                id INTEGER PRIMARY KEY,
                account TEXT NOT NULL,
                kind TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT,
                updated_at TEXT)""")
            _ensure_mp_works_format_columns(db)
            yield db
    finally:
        db.close()


def _ensure_mp_works_format_columns(db) -> None:
    """体裁溯源字段：image_count / format_source / format_confidence / format_verified_at。"""
    existing = {
        str(r[1]) for r in db.execute("PRAGMA table_info(mp_works)").fetchall()
    }
    alters = [
        ("image_count", "INTEGER"),
        ("format_source", "TEXT"),
        ("format_confidence", "TEXT"),
        ("format_verified_at", "TEXT"),
    ]
    for name, typ in alters:
        if name not in existing:
            db.execute(f"ALTER TABLE mp_works ADD COLUMN {name} {typ}")


def upsert_wechat_published(db, account, *, msgid, article_id="", title="",
                            url="", publish_date="", media_id=""):
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    db.execute(
        """INSERT INTO wechat_published_articles(
            account,msgid,article_id,title,url,publish_date,media_id,updated_at)
           VALUES(?,?,?,?,?,?,?,?)
           ON CONFLICT(account,msgid) DO UPDATE SET
             article_id=CASE WHEN excluded.article_id!='' THEN excluded.article_id
                             ELSE wechat_published_articles.article_id END,
             title=CASE WHEN excluded.title!='' THEN excluded.title
                        ELSE wechat_published_articles.title END,
             url=CASE WHEN excluded.url!='' THEN excluded.url
                      ELSE wechat_published_articles.url END,
             publish_date=CASE WHEN excluded.publish_date!='' THEN excluded.publish_date
                               ELSE wechat_published_articles.publish_date END,
             media_id=CASE WHEN excluded.media_id!='' THEN excluded.media_id
                           ELSE wechat_published_articles.media_id END,
             updated_at=excluded.updated_at""",
        (account, msgid, article_id or "", title or "", url or "",
         publish_date or "", media_id or "", now),
    )


def upsert_wechat_daily_stats(db, account, *, msgid, stat_date, read_user=None,
                              share_user=None, sources=None, raw=None):
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    db.execute(
        """INSERT INTO wechat_article_daily_stats(
            account,msgid,stat_date,read_user,share_user,sources_json,raw_json,updated_at)
           VALUES(?,?,?,?,?,?,?,?)
           ON CONFLICT(account,msgid,stat_date) DO UPDATE SET
             read_user=COALESCE(excluded.read_user, wechat_article_daily_stats.read_user),
             share_user=COALESCE(excluded.share_user, wechat_article_daily_stats.share_user),
             sources_json=CASE WHEN excluded.sources_json IS NOT NULL
                               THEN excluded.sources_json
                               ELSE wechat_article_daily_stats.sources_json END,
             raw_json=CASE WHEN excluded.raw_json IS NOT NULL THEN excluded.raw_json
                           ELSE wechat_article_daily_stats.raw_json END,
             updated_at=excluded.updated_at""",
        (account, msgid, stat_date, read_user, share_user,
         json.dumps(sources, ensure_ascii=False) if sources is not None else None,
         json.dumps(raw, ensure_ascii=False) if raw is not None else None, now),
    )


def upsert_wechat_detail_snapshot(db, account, *, msgid, stat_date, metrics):
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    db.execute(
        """INSERT INTO wechat_article_detail_snapshots(
            account,msgid,stat_date,metrics_json,updated_at)
           VALUES(?,?,?,?,?)
           ON CONFLICT(account,msgid,stat_date) DO UPDATE SET
             metrics_json=excluded.metrics_json, updated_at=excluded.updated_at""",
        (account, msgid, stat_date, json.dumps(metrics, ensure_ascii=False), now),
    )


def upsert_wechat_biz_summary(db, account, *, stat_date, metrics):
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    db.execute(
        """INSERT INTO wechat_biz_daily_summary(account,stat_date,metrics_json,updated_at)
           VALUES(?,?,?,?)
           ON CONFLICT(account,stat_date) DO UPDATE SET
             metrics_json=excluded.metrics_json, updated_at=excluded.updated_at""",
        (account, stat_date, json.dumps(metrics, ensure_ascii=False), now),
    )


def list_wechat_publish_dates(db, account, *, since_date: str):
    rows = db.execute(
        """SELECT DISTINCT publish_date FROM wechat_published_articles
           WHERE account=? AND publish_date IS NOT NULL AND publish_date!=''
             AND publish_date>=?
           ORDER BY publish_date""",
        (account, since_date),
    ).fetchall()
    return [r["publish_date"] for r in rows]


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def upsert_mp_work(db, account, *, work_id, publish_date, title, **fields):
    cols = {
        "publish_time": fields.get("publish_time"),
        "format": fields.get("format"),
        "url": fields.get("url"),
        "is_push": fields.get("is_push"),
        "project_id": fields.get("project_id"),
        "category": fields.get("category"),
        "angle": fields.get("angle"),
        "title_group": fields.get("title_group"),
        "note": fields.get("note"),
        "msgid": fields.get("msgid"),
        "article_id": fields.get("article_id"),
        "image_count": fields.get("image_count"),
        "format_source": fields.get("format_source"),
        "format_confidence": fields.get("format_confidence"),
        "format_verified_at": fields.get("format_verified_at"),
    }
    now = _now()
    # format 显式传入（含空串）时覆盖；未传则保留。体裁溯源字段同理。
    format_provided = "format" in fields
    image_count_provided = "image_count" in fields
    source_provided = "format_source" in fields
    conf_provided = "format_confidence" in fields
    verified_provided = "format_verified_at" in fields
    db.execute(
        """INSERT INTO mp_works(
            account,work_id,publish_date,publish_time,title,format,url,is_push,
            project_id,category,angle,title_group,note,msgid,article_id,
            image_count,format_source,format_confidence,format_verified_at,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(account,work_id) DO UPDATE SET
             publish_date=CASE WHEN excluded.publish_date!='' THEN excluded.publish_date
                               ELSE mp_works.publish_date END,
             publish_time=COALESCE(excluded.publish_time, mp_works.publish_time),
             title=CASE WHEN excluded.title!='' THEN excluded.title ELSE mp_works.title END,
             format=CASE WHEN ? THEN excluded.format ELSE mp_works.format END,
             url=COALESCE(excluded.url, mp_works.url),
             is_push=COALESCE(excluded.is_push, mp_works.is_push),
             project_id=COALESCE(mp_works.project_id, excluded.project_id),
             category=COALESCE(mp_works.category, excluded.category),
             angle=COALESCE(mp_works.angle, excluded.angle),
             title_group=COALESCE(mp_works.title_group, excluded.title_group),
             note=COALESCE(excluded.note, mp_works.note),
             msgid=COALESCE(excluded.msgid, mp_works.msgid),
             article_id=COALESCE(excluded.article_id, mp_works.article_id),
             image_count=CASE WHEN ? THEN excluded.image_count ELSE mp_works.image_count END,
             format_source=CASE WHEN ? THEN excluded.format_source ELSE mp_works.format_source END,
             format_confidence=CASE WHEN ? THEN excluded.format_confidence
                                    ELSE mp_works.format_confidence END,
             format_verified_at=CASE WHEN ? THEN excluded.format_verified_at
                                     ELSE mp_works.format_verified_at END,
             updated_at=excluded.updated_at""",
        (
            account, work_id, publish_date or "", cols["publish_time"], title or "",
            cols["format"], cols["url"], cols["is_push"], cols["project_id"],
            cols["category"], cols["angle"], cols["title_group"], cols["note"],
            cols["msgid"], cols["article_id"],
            cols["image_count"], cols["format_source"], cols["format_confidence"],
            cols["format_verified_at"], now,
            1 if format_provided else 0,
            1 if image_count_provided else 0,
            1 if source_provided else 0,
            1 if conf_provided else 0,
            1 if verified_provided else 0,
        ),
    )


def upsert_mp_alias(db, account, *, alias_kind, alias_value, work_id):
    """写入别名。已存在且指向其他 work_id 时不覆盖（保持首次映射稳定）。"""
    db.execute(
        """INSERT INTO mp_work_aliases(account,alias_kind,alias_value,work_id,updated_at)
           VALUES(?,?,?,?,?)
           ON CONFLICT(account,alias_kind,alias_value) DO UPDATE SET
             updated_at=excluded.updated_at
             WHERE mp_work_aliases.work_id=excluded.work_id""",
        (account, alias_kind, alias_value, work_id, _now()),
    )


def lookup_mp_alias(db, account, *, alias_kind, alias_value):
    row = db.execute(
        """SELECT work_id FROM mp_work_aliases
           WHERE account=? AND alias_kind=? AND alias_value=?""",
        (account, alias_kind, alias_value),
    ).fetchone()
    return row["work_id"] if row else None


def next_work_seq(db, account, publish_date):
    """publish_date YYYY-MM-DD → next NN for wx_YYYYMMDD_NN."""
    day = publish_date.replace("-", "")
    prefix = f"wx_{day}_"
    rows = db.execute(
        """SELECT work_id FROM mp_works WHERE account=? AND work_id LIKE ?""",
        (account, prefix + "%"),
    ).fetchall()
    max_n = 0
    for r in rows:
        wid = r["work_id"]
        try:
            max_n = max(max_n, int(wid.rsplit("_", 1)[-1]))
        except ValueError:
            continue
    return max_n + 1


def upsert_mp_snapshot(db, account, row: dict):
    now = _now()
    keys = (
        "work_id", "stat_date", "window", "captured_at", "cutoff_at", "read_uv",
        "stay_sec", "listen_uv", "follow_uv", "share_uv", "wow_uv", "like_uv",
        "save_uv", "reward_fen", "comments", "delivery_uv", "message_uv",
        "first_share_uv", "total_share_uv", "share_read_uv", "exposure_uv",
        "finish_rate", "active_sec", "word_count", "read_pv", "note", "metrics_hash",
    )
    vals = [row.get(k) for k in keys]
    db.execute(
        f"""INSERT INTO mp_snapshots(account,{','.join(keys)},updated_at)
            VALUES({','.join('?' for _ in range(len(keys)+2))})
            ON CONFLICT(account,work_id,stat_date,window) DO UPDATE SET
              captured_at=COALESCE(excluded.captured_at, mp_snapshots.captured_at),
              cutoff_at=COALESCE(excluded.cutoff_at, mp_snapshots.cutoff_at),
              read_uv=COALESCE(excluded.read_uv, mp_snapshots.read_uv),
              stay_sec=COALESCE(excluded.stay_sec, mp_snapshots.stay_sec),
              listen_uv=COALESCE(excluded.listen_uv, mp_snapshots.listen_uv),
              follow_uv=COALESCE(excluded.follow_uv, mp_snapshots.follow_uv),
              share_uv=COALESCE(excluded.share_uv, mp_snapshots.share_uv),
              wow_uv=COALESCE(excluded.wow_uv, mp_snapshots.wow_uv),
              like_uv=COALESCE(excluded.like_uv, mp_snapshots.like_uv),
              save_uv=COALESCE(excluded.save_uv, mp_snapshots.save_uv),
              reward_fen=COALESCE(excluded.reward_fen, mp_snapshots.reward_fen),
              comments=COALESCE(excluded.comments, mp_snapshots.comments),
              delivery_uv=COALESCE(excluded.delivery_uv, mp_snapshots.delivery_uv),
              message_uv=COALESCE(excluded.message_uv, mp_snapshots.message_uv),
              first_share_uv=COALESCE(excluded.first_share_uv, mp_snapshots.first_share_uv),
              total_share_uv=COALESCE(excluded.total_share_uv, mp_snapshots.total_share_uv),
              share_read_uv=COALESCE(excluded.share_read_uv, mp_snapshots.share_read_uv),
              exposure_uv=COALESCE(excluded.exposure_uv, mp_snapshots.exposure_uv),
              finish_rate=COALESCE(excluded.finish_rate, mp_snapshots.finish_rate),
              active_sec=COALESCE(excluded.active_sec, mp_snapshots.active_sec),
              word_count=COALESCE(excluded.word_count, mp_snapshots.word_count),
              read_pv=COALESCE(excluded.read_pv, mp_snapshots.read_pv),
              note=COALESCE(excluded.note, mp_snapshots.note),
              metrics_hash=excluded.metrics_hash,
              updated_at=excluded.updated_at""",
        (account, *vals, now),
    )


def upsert_mp_daily_channel(db, account, row: dict):
    now = _now()
    db.execute(
        """INSERT INTO mp_daily_channels(
            account,work_id,stat_date,channel,read_uv,share_uv,metrics_hash,updated_at)
           VALUES(?,?,?,?,?,?,?,?)
           ON CONFLICT(account,work_id,stat_date,channel) DO UPDATE SET
             read_uv=COALESCE(excluded.read_uv, mp_daily_channels.read_uv),
             share_uv=COALESCE(excluded.share_uv, mp_daily_channels.share_uv),
             metrics_hash=excluded.metrics_hash, updated_at=excluded.updated_at""",
        (
            account, row["work_id"], row["stat_date"], row["channel"],
            row.get("read_uv"), row.get("share_uv"), row.get("metrics_hash"), now,
        ),
    )


def upsert_mp_audience(db, account, row: dict):
    now = _now()
    db.execute(
        """INSERT INTO mp_audience(
            account,work_id,stat_date,dimension,segment,ratio,metrics_hash,updated_at)
           VALUES(?,?,?,?,?,?,?,?)
           ON CONFLICT(account,work_id,stat_date,dimension,segment) DO UPDATE SET
             ratio=COALESCE(excluded.ratio,mp_audience.ratio), metrics_hash=excluded.metrics_hash,
             updated_at=excluded.updated_at""",
        (
            account, row["work_id"], row["stat_date"], row["dimension"],
            row["segment"], row.get("ratio"), row.get("metrics_hash"), now,
        ),
    )


def upsert_mp_account_daily(db, account, row: dict):
    now = _now()
    cols = (
        "read_uv", "recommend_uv", "search_uv", "message_uv", "chat_uv",
        "moments_uv", "home_uv", "other_uv", "share_uv", "original_uv",
        "save_uv", "publish_count", "metrics_hash",
    )
    db.execute(
        f"""INSERT INTO mp_account_daily(account,stat_date,{','.join(cols)},updated_at)
            VALUES(?,?,{','.join('?' for _ in cols)},?)
            ON CONFLICT(account,stat_date) DO UPDATE SET
              read_uv=COALESCE(excluded.read_uv, mp_account_daily.read_uv),
              recommend_uv=COALESCE(excluded.recommend_uv, mp_account_daily.recommend_uv),
              search_uv=COALESCE(excluded.search_uv, mp_account_daily.search_uv),
              message_uv=COALESCE(excluded.message_uv, mp_account_daily.message_uv),
              chat_uv=COALESCE(excluded.chat_uv, mp_account_daily.chat_uv),
              moments_uv=COALESCE(excluded.moments_uv, mp_account_daily.moments_uv),
              home_uv=COALESCE(excluded.home_uv, mp_account_daily.home_uv),
              other_uv=COALESCE(excluded.other_uv, mp_account_daily.other_uv),
              share_uv=COALESCE(excluded.share_uv, mp_account_daily.share_uv),
              original_uv=COALESCE(excluded.original_uv, mp_account_daily.original_uv),
              save_uv=COALESCE(excluded.save_uv, mp_account_daily.save_uv),
              publish_count=COALESCE(excluded.publish_count, mp_account_daily.publish_count),
              metrics_hash=excluded.metrics_hash, updated_at=excluded.updated_at""",
        (account, row["stat_date"], *[row.get(c) for c in cols], now),
    )


def upsert_mp_fans_daily(db, account, row: dict):
    now = _now()
    db.execute(
        """INSERT INTO mp_fans_daily(
            account,stat_date,total_followers,new_followers,unfollows,net_followers,
            captured_at,note,metrics_hash,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(account,stat_date) DO UPDATE SET
             total_followers=COALESCE(excluded.total_followers, mp_fans_daily.total_followers),
             new_followers=COALESCE(excluded.new_followers, mp_fans_daily.new_followers),
             unfollows=COALESCE(excluded.unfollows, mp_fans_daily.unfollows),
             net_followers=COALESCE(excluded.net_followers, mp_fans_daily.net_followers),
             captured_at=excluded.captured_at,
             note=COALESCE(excluded.note, mp_fans_daily.note),
             metrics_hash=excluded.metrics_hash, updated_at=excluded.updated_at""",
        (
            account, row["stat_date"], row.get("total_followers"), row.get("new_followers"),
            row.get("unfollows"), row.get("net_followers"), row["captured_at"],
            row.get("note"), row.get("metrics_hash"), now,
        ),
    )


def upsert_mp_follow_source(db, account, row: dict):
    now = _now()
    db.execute(
        """INSERT INTO mp_follow_sources(
            account,stat_date,source,new_followers,source_ratio,captured_at,note,
            metrics_hash,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?)
           ON CONFLICT(account,stat_date,source) DO UPDATE SET
             new_followers=COALESCE(excluded.new_followers, mp_follow_sources.new_followers),
             source_ratio=COALESCE(excluded.source_ratio, mp_follow_sources.source_ratio),
             captured_at=excluded.captured_at,
             note=COALESCE(excluded.note, mp_follow_sources.note),
             metrics_hash=excluded.metrics_hash, updated_at=excluded.updated_at""",
        (
            account, row["stat_date"], row["source"], row.get("new_followers"),
            row.get("source_ratio"), row["captured_at"], row.get("note"),
            row.get("metrics_hash"), now,
        ),
    )


def upsert_mp_follow_source_period(db, account, row: dict):
    now = _now()
    db.execute(
        """INSERT INTO mp_follow_sources_period(
            account,period_start,period_end,source,new_followers,source_ratio,
            captured_at,note,raw_json,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(account,period_start,period_end,source) DO UPDATE SET
             new_followers=COALESCE(excluded.new_followers, mp_follow_sources_period.new_followers),
             source_ratio=COALESCE(excluded.source_ratio, mp_follow_sources_period.source_ratio),
             captured_at=excluded.captured_at,
             note=COALESCE(excluded.note, mp_follow_sources_period.note),
             raw_json=COALESCE(excluded.raw_json, mp_follow_sources_period.raw_json),
             updated_at=excluded.updated_at""",
        (
            account, row["period_start"], row["period_end"], row["source"],
            row.get("new_followers"), row.get("source_ratio"), row["captured_at"],
            row.get("note"), row.get("raw_json"), now,
        ),
    )


def enqueue_mp_pending_sync(db, account, *, sheet_name, record_key, payload):
    now = _now()
    db.execute(
        """INSERT INTO mp_pending_sync(
            account,sheet_name,record_key,payload_json,status,attempts,created_at,updated_at)
           VALUES(?,?,?,?, 'pending', 0, ?, ?)""",
        (account, sheet_name, record_key, json.dumps(payload, ensure_ascii=False), now, now),
    )


def set_mp_sync_state(db, account, *, sheet_name, record_key, metrics_hash,
                      sync_status, sheet_row=None, captured_at=None, cutoff_at=None,
                      last_error=None):
    now = _now()
    db.execute(
        """INSERT INTO mp_sync_state(
            account,sheet_name,record_key,metrics_hash,captured_at,cutoff_at,
            sync_status,sheet_row,last_error,updated_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(account,sheet_name,record_key) DO UPDATE SET
             metrics_hash=excluded.metrics_hash,
             captured_at=COALESCE(excluded.captured_at, mp_sync_state.captured_at),
             cutoff_at=COALESCE(excluded.cutoff_at, mp_sync_state.cutoff_at),
             sync_status=excluded.sync_status,
             sheet_row=COALESCE(excluded.sheet_row, mp_sync_state.sheet_row),
             last_error=excluded.last_error,
             updated_at=excluded.updated_at""",
        (
            account, sheet_name, record_key, metrics_hash, captured_at, cutoff_at,
            sync_status, sheet_row, last_error, now,
        ),
    )


def add_mp_review(db, account, *, kind, payload):
    now = _now()
    db.execute(
        """INSERT INTO mp_review_queue(account,kind,payload_json,status,created_at,updated_at)
           VALUES(?,?,?,'open',?,?)""",
        (account, kind, json.dumps(payload, ensure_ascii=False), now, now),
    )


def record(db, key, title, status, details):
    db.execute("""INSERT INTO tasks(platform,account,item,title,status,details,updated_at)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(platform,account,item) DO UPDATE SET
        title=excluded.title,status=excluded.status,details=excluded.details,
        updated_at=excluded.updated_at WHERE tasks.details != excluded.details
        OR tasks.status != excluded.status OR tasks.title != excluded.title""",
        (*key, title, status, json.dumps(details, ensure_ascii=False),
         datetime.now().astimezone().isoformat(timespec="seconds")))


def save_batch(platform, path, payload):
    atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=2))
    index_batch(platform, path, payload)


def index_batch(platform, path, payload):
    with database() as db:
        for pid, post in payload["posts"].items():
            key = (platform, payload["account_alias"], payload["content_date"] + "/" + pid)
            record(db, key, post.get("title", ""), post["status"], dict(post, state_path=str(path.resolve())))


def read_batch(platform, folder, date, account):
    path = batch_path(folder, date, account)
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("account_alias", "deve") != account or data.get("content_date", date) != date:
            raise ValueError("状态文件账号或日期不匹配")
        return data
    if not db_path().exists():
        return None
    with database() as db:
        rows = db.execute("""SELECT details FROM tasks
            WHERE platform=? AND account=? AND item LIKE ?""",
            (platform, account, date + "/%")).fetchall()
    posts = {}
    for row in rows:
        post = json.loads(row["details"])
        post.pop("state_path", None)
        posts[post["post_id"]] = post
    if posts:
        return {"content_date": date, "account_alias": account, "posts": posts}
    return None


def batch_path(folder, date, account):
    if datetime.strptime(date, "%Y-%m-%d").date().isoformat() != date:
        raise ValueError("日期格式应为 YYYY-MM-DD")
    legacy = folder / f"{date}.json"
    if legacy.exists():
        owner = json.loads(legacy.read_text(encoding="utf-8")).get("account_alias", "deve")
        if owner == account:
            return legacy
    elif account == "deve" and not (folder / digest(account) / f"{date}.json").exists():
        return legacy
    return folder / digest(account) / f"{date}.json"


@contextmanager
def submission(key, title, *, database=database, exclusive=exclusive):
    """Only confirmed failures may be retried. A crash leaves a durable hold."""
    with exclusive(*key):
        with database() as db:
            old = db.execute("SELECT * FROM tasks WHERE platform=? AND account=? AND item=?", key).fetchone()
            if old and old["status"] != "failed":
                raise RuntimeError(f"任务 #{old['id']} 已记录为 {old['status']}，请先核对，禁止重复提交")
            record(db, key, title, "needs_manual_check", {})
        def finish(status, **details):
            with database() as db:
                record(db, key, title, status, details)
        yield finish


def resolve(task_id, status, remote_id=None):
    with database() as db:
        row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not row:
        raise ValueError("任务不存在")
    if row["platform"] == "xhs":
        raise ValueError("Xiaohongshu records are read-only.")
    key = tuple(row[k] for k in ("platform", "account", "item"))
    if status not in ("failed", "submitted"):
        raise ValueError("核对结果无效")
    if row["platform"] in ("douyin", "xhs"):
        date, pid = row["item"].split("/", 1)
        path = Path(json.loads(row["details"])["state_path"])
        with exclusive(row["platform"], date):
            payload = json.loads(path.read_text(encoding="utf-8"))
            post = payload["posts"][pid]
            if (payload.get("account_alias", "deve") != row["account"] or
                    payload["content_date"] != date or post["status"] != "needs_manual_check"
                    or row["status"] != post["status"] or
                    dict(post, state_path=str(path)) != json.loads(row["details"])):
                raise ValueError("当前状态已变化，请重新核对")
            post["status"] = status
            post["error"] = None
            payload["updated_at"] = datetime.now().astimezone().isoformat()
            save_batch(row["platform"], path, payload)
        return
    if status == "submitted" and row["platform"].startswith("wechat") and not remote_id:
        raise ValueError("请提供草稿 --remote-id")
    with exclusive(*key), database() as db:
        cur = db.execute("""UPDATE tasks SET status=?,details=?,updated_at=?
            WHERE id=? AND status='needs_manual_check'""",
            (status, json.dumps({"media_id": remote_id, "manual": True}),
             datetime.now().astimezone().isoformat(), task_id))
        if not cur.rowcount:
            raise ValueError("仅可处理待核对任务")


def pack_hash(pack):
    images = [file_hash(img) for img in pack.images]
    return digest(pack.title, pack.body, pack.tags, images)


def account_suffix(account):
    if not re.fullmatch(r"[\w.-]+", account) or account in (".", ".."):
        raise ValueError("计划任务账号仅支持文字、数字、下划线、点和短横线")
    return "" if account == "deve" else "-" + digest(account)[:16]


def job_dir(folder, account):
    return folder if account == "deve" else folder / digest(account)


def duplicate_post(posts, current):
    """Catch a renamed post in the same account and daily batch."""
    for other in posts.values():
        if (other.post_id != current.post_id and current.content_hash
                and other.content_hash == current.content_hash
                and other.status in {"submitted", "verified", "needs_manual_check"}):
            return other.post_id
    return None

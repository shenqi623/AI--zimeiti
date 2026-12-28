"""导入 + 模拟 Sheets 同步 + 粉丝口径（不写正式表）。"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from publisher_store import database, upsert_mp_alias, upsert_mp_work
from wechat_mp_publisher.core.analytics.fans import seven_day_summary, validate_fans_rows
from wechat_mp_publisher.core.analytics.parsers import parse_article_detail_xls
from wechat_mp_publisher.core.analytics.pipeline import (
    ensure_works_from_publish_meta,
    import_paths,
    sync_sheets,
)
from wechat_mp_publisher.core.analytics.schema import SHEET_01, SHEET_05, SHEET_10
from wechat_mp_publisher.core.analytics.sheets import MockSheetBackend, upsert_records

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ACCOUNT = "test_mp_analytics"


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    dbfile = tmp_path / "test.db"
    monkeypatch.setenv("PUBLISHER_DB", str(dbfile))
    # 触发建表
    with database() as db:
        assert db is not None
    yield dbfile


def test_import_and_work_aliases(isolated_db):
    files = [
        FIXTURES / "article_buy_plane.xls",
        FIXTURES / "article_ruibao.xls",
        FIXTURES / "tendency_sample.xls",
        FIXTURES / "user_analysis.xls",
    ]
    result = import_paths(files, account=ACCOUNT)
    assert result.ok, result.errors
    assert result.snapshots >= 2
    assert result.account_days >= 20
    assert result.fans_days >= 20
    with database() as db:
        ids = {
            r["work_id"]
            for r in db.execute(
                "SELECT work_id, title FROM mp_works WHERE account=?", (ACCOUNT,)
            )
        }
        assert "wx_20261210_01" in ids
        assert "wx_20261216_01" in ids
        # 幂等：再导一次不新增同 ID
        import_paths(files[:2], account=ACCOUNT)
        ids2 = {
            r["work_id"]
            for r in db.execute(
                "SELECT work_id FROM mp_works WHERE account=?", (ACCOUNT,)
            )
        }
        assert "wx_20261210_01" in ids2
        n = db.execute(
            "SELECT COUNT(*) AS c FROM mp_snapshots WHERE account=? AND work_id=?",
            (ACCOUNT, "wx_20261210_01"),
        ).fetchone()["c"]
        assert n >= 1


def test_mock_sheets_idempotent(isolated_db):
    files = [
        FIXTURES / "article_buy_plane.xls",
        FIXTURES / "tendency_sample.xls",
        FIXTURES / "user_analysis.xls",
    ]
    assert import_paths(files, account=ACCOUNT).ok
    with database() as db:
        upsert_mp_work(
            db, ACCOUNT,
            work_id="wx_20261210_01",
            publish_date="2026-12-10",
            title="这么多年，大家为什么还没有买飞机",
            format="长文",
            project_id="KEEP_ME",
            category="HUMAN",
        )
    backend = MockSheetBackend()
    rows = [
        {
            "work_id": "wx_20261210_01",
            "publish_date": "2026-12-10",
            "title": "这么多年，大家为什么还没有买飞机",
            "format": "长文",
            "project_id": "KEEP_ME",
            "category": "HUMAN",
        }
    ]
    s1 = upsert_records(backend, SHEET_01, rows)
    s2 = upsert_records(backend, SHEET_01, rows)
    s3 = upsert_records(backend, SHEET_01, rows)
    assert s1.added == 1
    assert s2.unchanged == 1
    assert s3.unchanged == 1
    assert len(backend.read_all(SHEET_01)) == 2
    r = sync_sheets(account=ACCOUNT, mock=True)
    assert r.ok, r.message


def test_manual_fields_preserved():
    backend = MockSheetBackend(
        seed={
            SHEET_01: [
                [
                    "work_id", "publish_date", "publish_time", "title", "format", "url",
                    "is_push", "project_id", "category", "angle", "title_group", "note",
                ],
                [
                    "wx_20261210_01", "2026-12-10", "", "这么多年，大家为什么还没有买飞机",
                    "长文", "", "", "P007", "CAT", "A1", "G1", "人工备注",
                ],
            ]
        }
    )
    st = upsert_records(
        backend,
        SHEET_01,
        [{
            "work_id": "wx_20261210_01",
            "publish_date": "2026-12-10",
            "title": "这么多年，大家为什么还没有买飞机",
            "format": "长文",
            "project_id": "SHOULD_NOT_OVERWRITE",
            "category": "X",
            "url": "https://example.com",
        }],
    )
    assert st.updated == 1 or st.unchanged == 1 or st.added == 0
    row = backend.read_all(SHEET_01)[1]
    # project_id / category 保留
    assert row[7] == "P007"
    assert row[8] == "CAT"
    assert row[5] == "https://example.com"  # url 可更新


def test_account_daily_sorted_on_backfill():
    backend = MockSheetBackend()
    upsert_records(
        backend,
        SHEET_05,
        [
            {"stat_date": "2026-12-16", "read_uv": 10},
            {"stat_date": "2026-12-10", "read_uv": 5},
        ],
    )
    rows = backend.read_all(SHEET_05)[1:]
    dates = [r[0] for r in rows if r[0]]
    assert dates == sorted(dates)


def test_fans_offline_sample_section4():
    """任务书 §4 离线 JSON 样例口径（仅模拟，不写正式表）。"""
    rows = [
        {
            "stat_date": "2026-12-15",
            "total_followers": 100,
            "captured_at": "2026-12-16 09:30:00",
        },
        {
            "stat_date": "2026-12-16",
            "total_followers": 98,
            "new_followers": 3,
            "unfollows": 5,
            "net_followers": None,
            "captured_at": "2026-12-17 09:30:00",
        },
    ]
    alerts = validate_fans_rows(rows)
    # 有累计差额可核对：100+3-5=98
    assert not any("累计差额核对失败" in a for a in alerts)
    backend = MockSheetBackend()
    st = upsert_records(backend, SHEET_10, rows)
    assert st.added == 2
    data = backend.read_all(SHEET_10)[1:]
    # net 列保持空白
    assert data[1][4] == "" or data[1][4] is None


def test_seven_day_summary_rules():
    rows = []
    from datetime import date, timedelta

    end = date(2026, 12, 16)
    for i in range(7):
        d = (end - timedelta(days=6 - i)).isoformat()
        rows.append(
            {
                "stat_date": d,
                "new_followers": 1,
                "unfollows": 2,
                "net_followers": -1,
                "total_followers": 100 + i,
            }
        )
    s = seven_day_summary(rows, end_date="2026-12-16")
    assert s["complete"] is True
    assert s["new_followers"] == 7
    assert s["unfollows"] == 14
    assert s["net_followers"] == -7
    # 删一天取消数据且无后台净增 → 留空
    rows[3]["unfollows"] = None
    rows[3]["net_followers"] = None
    s2 = seven_day_summary(rows, end_date="2026-12-16")
    assert s2["unfollows"] is None
    assert s2["net_followers"] is None


def test_bound_import_empty_date_and_original_suffix(isolated_db, tmp_path):
    src = FIXTURES / "article_buy_plane.xls"
    folder = tmp_path / "dl"
    folder.mkdir()
    dest = folder / src.name
    shutil.copy(src, dest)
    parsed = parse_article_detail_xls(dest)
    msgid = "2247489999_1"
    with database() as db:
        upsert_mp_work(
            db, ACCOUNT,
            work_id="wx_20261210_01",
            publish_date="2026-12-10",
            title=parsed.title,
            msgid=msgid,
            publish_time="2026-12-10 12:00:00",
        )
        upsert_mp_alias(db, ACCOUNT, alias_kind="msgid", alias_value=msgid, work_id="wx_20261210_01")
    (folder / "articles_manifest.json").write_text(
        json.dumps([{
            "file": dest.name,
            "account": ACCOUNT,
            "msgid": msgid,
            "title": parsed.title + " 原创",
            "publish_date": "",
            "publish_time": "2026-12-10 12:00:00",
        }], ensure_ascii=False),
        encoding="utf-8",
    )
    result = import_paths([dest], account=ACCOUNT)
    assert result.ok, result.errors
    assert result.snapshots >= 1
    with database() as db:
        row = db.execute(
            "SELECT work_id, publish_date, title FROM mp_works WHERE account=? AND msgid=?",
            (ACCOUNT, msgid),
        ).fetchone()
        assert row["work_id"] == "wx_20261210_01"
        assert row["publish_date"] == "2026-12-10"
        n = db.execute(
            "SELECT COUNT(*) AS c FROM mp_snapshots WHERE account=? AND work_id=?",
            (ACCOUNT, "wx_20261210_01"),
        ).fetchone()["c"]
        assert n >= 1


def test_ensure_sameday_title_only_meta_does_not_abort(isolated_db, tmp_path, monkeypatch):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    title = "“啥也不会跟学不会”，是真的吗？"
    (downloads / "publish_index.json").write_text(
        json.dumps([
            {"title": title, "publish_date": "2026-11-29"},
            {"title": title, "publish_date": "2026-11-29"},
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "wechat_mp_publisher.core.analytics.pipeline.downloads_dir",
        lambda: downloads,
    )
    with database() as db:
        for wid, msgid, ptime in (
            ("wx_20261129_01", "2247484449_1", "2026-11-29 13:13:21"),
            ("wx_20261129_02", "2247484427_1", "2026-11-29 13:00:13"),
        ):
            upsert_mp_work(
                db, ACCOUNT, work_id=wid, publish_date="2026-11-29",
                title=title, msgid=msgid, publish_time=ptime,
            )
            upsert_mp_alias(db, ACCOUNT, alias_kind="msgid", alias_value=msgid, work_id=wid)
    stats = ensure_works_from_publish_meta(account=ACCOUNT)
    assert stats["created"] == 0
    with database() as db:
        ids = [r["work_id"] for r in db.execute(
            "SELECT work_id FROM mp_works WHERE account=? AND title=? ORDER BY work_id",
            (ACCOUNT, title),
        )]
        assert ids == ["wx_20261129_01", "wx_20261129_02"]


def test_ensure_sameday_msgid_keeps_both_works(isolated_db, tmp_path, monkeypatch):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    title = "“啥也不会跟学不会”，是真的吗？"
    (downloads / "publish_index.json").write_text(
        json.dumps([
            {
                "title": title, "publish_date": "2026-11-29",
                "publish_time": "2026-11-29 13:13:21", "msgid": "2247484449_1",
            },
            {
                "title": title, "publish_date": "",
                "publish_time": "2026-11-29 13:00:13", "msgid": "2247484427_1",
            },
            {"title": title, "publish_date": "2026-11-29"},
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "wechat_mp_publisher.core.analytics.pipeline.downloads_dir",
        lambda: downloads,
    )
    with database() as db:
        for wid, msgid, ptime in (
            ("wx_20261129_01", "2247484449_1", "2026-11-29 13:13:21"),
            ("wx_20261129_02", "2247484427_1", "2026-11-29 13:00:13"),
        ):
            upsert_mp_work(
                db, ACCOUNT, work_id=wid, publish_date="2026-11-29",
                title=title, msgid=msgid, publish_time=ptime,
            )
            upsert_mp_alias(db, ACCOUNT, alias_kind="msgid", alias_value=msgid, work_id=wid)
    stats = ensure_works_from_publish_meta(account=ACCOUNT)
    assert stats["created"] == 0
    assert stats["updated"] == 2
    with database() as db:
        rows = {
            r["msgid"]: r["work_id"]
            for r in db.execute(
                "SELECT work_id, msgid FROM mp_works WHERE account=? AND title=?",
                (ACCOUNT, title),
            )
        }
        assert rows == {"2247484449_1": "wx_20261129_01", "2247484427_1": "wx_20261129_02"}


def test_ensure_does_not_blank_verified_identity(isolated_db, tmp_path, monkeypatch):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    (downloads / "publish_meta.json").write_text(
        json.dumps([
            {
                "title": "担心被AI替代的客服，后来去教AI",
                "publish_date": "2026-11-28",
                "msgid": "2247484419_1",
            }
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "wechat_mp_publisher.core.analytics.pipeline.downloads_dir",
        lambda: downloads,
    )
    with database() as db:
        upsert_mp_work(
            db, ACCOUNT, work_id="wx_20261128_01", publish_date="2026-11-28",
            title="担心被AI替代的客服，后来去教AI", msgid="2247484419_1",
            publish_time="2026-11-28 13:18:17",
            url="https://mp.weixin.qq.com/s/E0pipTHaJ9t74MOBR1Zo5A",
        )
        upsert_mp_alias(db, ACCOUNT, alias_kind="msgid", alias_value="2247484419_1", work_id="wx_20261128_01")
    ensure_works_from_publish_meta(account=ACCOUNT)
    with database() as db:
        row = db.execute(
            "SELECT publish_time, url, msgid FROM mp_works WHERE work_id=?",
            ("wx_20261128_01",),
        ).fetchone()
        assert row["publish_time"] == "2026-11-28 13:18:17"
        assert row["url"] == "https://mp.weixin.qq.com/s/E0pipTHaJ9t74MOBR1Zo5A"
        assert row["msgid"] == "2247484419_1"

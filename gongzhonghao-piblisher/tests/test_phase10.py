import sqlite3

from wechat_mp_publisher.core.analytics import classification as cls
from wechat_mp_publisher.core.analytics import phase6_sheets as p6
from wechat_mp_publisher.core.analytics import phase7_schema as schema7
from wechat_mp_publisher.core.analytics.classification_sync import (
    apply_row,
    detect_conflict,
    identity_issues,
    production_sync,
    refresh_sheet20,
)
from wechat_mp_publisher.core.analytics.sheets import MockSheetBackend


COMPLETE = {
    "content_category": "C09",
    "content_subcategory": "动物行为",
    "topic_angle": "尾巴当围巾",
    "hotspot_type": "动物观察",
}


def memory():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE mp_works (
        account TEXT, work_id TEXT, publish_date TEXT, publish_time TEXT, title TEXT,
        category TEXT, angle TEXT, note TEXT, msgid TEXT, PRIMARY KEY(account, work_id))""")
    schema7.migrate(db)
    return db


def backend_for(rows20, rows01=None):
    seed = {
        p6.SHEET_20: [p6.cn_headers(p6.SHEET_20)] + rows20,
        "01 作品": [["work_id", "publish_date", "publish_time", "title", "format", "url",
                    "is_push", "project_id", "category", "angle", "title_group", "note", "采集备注"]]
        + (rows01 or []),
        "08 字段字典": [["输入表", "列", "字段名", "中文名", "类型", "要求", "说明"]] + p6.DICT_ROWS,
        "09 接入说明": [["接入顺序", "位置 / 唯一键", "约定"]] + p6.NOTE_ROWS,
    }
    return MockSheetBackend(seed)


def add_work(db, wid, title, date="2026-12-19", msgid="mid-1", note=""):
    db.execute(
        "INSERT INTO mp_works VALUES(?,?,?,?,?,?,?,?,?)",
        ("wx", wid, date, date + " 11:00:00", title, "", "", note, msgid),
    )


def row20(wid, title, **extra):
    item = {
        "work_id": wid, "platform_work_id": extra.get("platform_work_id", "mid-1"),
        "title": title, "publish_date": extra.get("publish_date", "2026-12-19"),
        "publish_time": "", "content_category": extra.get("content_category", "C09"),
        "content_subcategory": extra.get("content_subcategory", "动物行为"),
        "topic_angle": extra.get("topic_angle", "尾巴当围巾"),
        "visual_feature": extra.get("visual_feature", ""),
        "hotspot_type": extra.get("hotspot_type", "动物观察"),
        "classification_source": "sheets_20", "classification_status": "待确认",
        "missing_fields": "", "pending_reason": "", "classified_at": "", "handle_status": "待确认",
    }
    return [item[k] for k in p6.headers(p6.SHEET_20)]


def test_hotspot_required_visual_optional():
    row = {**COMPLETE, "visual_feature": ""}
    assert cls.missing_fields(row) == []
    assert cls.weight_eligible({"classification_status": "已确认", **row, "work_id": "w1"}) is True
    incomplete = {**COMPLETE, "hotspot_type": ""}
    assert "hotspot_type" in cls.missing_fields(incomplete)


def test_empty_visual_audit_not_incomplete():
    db = memory()
    add_work(db, "w1", "雪豹")
    cls.upsert(db, "wx", "w1", {**COMPLETE, "visual_feature": ""}, source="sheets_20", manual=True)
    missing = cls.audit(db, "wx", {"w1": {"title": "雪豹"}}, "2026-12-23")
    assert missing == []
    saved = db.execute("SELECT classification_status, visual_feature FROM mp_classifications").fetchone()
    assert saved["classification_status"] == "已确认"
    assert not saved["visual_feature"]


def test_manual_sheet_fill_not_overwritten_by_empty_db():
    db = memory()
    add_work(db, "w1", "雪豹")
    online = backend_for([row20("w1", "雪豹", visual_feature="雪地特写")])
    production_sync(db, "wx", online, apply=True)
    apply_row(db, "wx", "w1", {"content_category": "", "visual_feature": ""}, source="sheets_01", manual=False)
    saved = db.execute("SELECT content_category, visual_feature, classification_status FROM mp_classifications").fetchone()
    assert saved["content_category"] == "C09"
    assert saved["visual_feature"] == "雪地特写"
    grid = online.read_all(p6.SHEET_20)
    assert grid[1][5] == "C09"
    assert grid[1][8] == "雪地特写"


def test_classification_conflict_isolated_others_continue():
    db = memory()
    add_work(db, "w1", "雪豹", msgid="mid-1")
    add_work(db, "w2", "白虎", msgid="mid-2")
    cls.upsert(db, "wx", "w1", {**COMPLETE, "content_category": "C01"}, source="import", manual=True)
    backend = backend_for([
        row20("w1", "雪豹", content_category="C09"),
        row20("w2", "白虎", platform_work_id="mid-2"),
    ], rows01=[
        ["w1", "2026-12-19", "", "雪豹", "", "", "", "", "C01", "", "", "", ""],
        ["w2", "2026-12-19", "", "白虎", "", "", "", "", "", "", "", "", ""],
    ])
    stats = production_sync(db, "wx", backend, apply=True)
    assert stats["conflict"] == 1
    assert stats["synced"] == 1
    one = db.execute("SELECT content_category FROM mp_classifications WHERE work_id='w1'").fetchone()
    two = db.execute("SELECT content_category, classification_status FROM mp_classifications WHERE work_id='w2'").fetchone()
    assert one["content_category"] == "C01"
    assert two["content_category"] == "C09" and two["classification_status"] == "已确认"


def test_identity_pending_can_sync_when_work_id_unique():
    db = memory()
    add_work(db, "w1", "雪豹", msgid="")
    backend = backend_for([row20("w1", "雪豹", platform_work_id="")])
    stats = production_sync(db, "wx", backend, apply=True)
    saved = db.execute("SELECT classification_status, pending_reason FROM mp_classifications").fetchone()
    assert stats["synced"] == 1
    assert stats["identity_pending"] == 1
    assert saved["classification_status"] == "已确认"
    assert "平台身份待核验" in (saved["pending_reason"] or "")


def test_identity_conflict_skips_only_that_work():
    db = memory()
    add_work(db, "w1", "雪豹", msgid="mid-1")
    add_work(db, "w2", "白虎", msgid="mid-2")
    backend = backend_for([
        row20("w1", "另一标题"),
        row20("w2", "白虎", platform_work_id="mid-2"),
    ])
    stats = production_sync(db, "wx", backend, apply=True)
    assert stats["identity_conflict"] == 1
    assert stats["synced"] == 1
    assert db.execute("SELECT 1 FROM mp_classifications WHERE work_id='w1'").fetchone() is None
    assert db.execute("SELECT classification_status FROM mp_classifications WHERE work_id='w2'").fetchone()[0] == "已确认"


def test_resync_is_idempotent():
    db = memory()
    add_work(db, "w1", "雪豹")
    backend = backend_for(
        [row20("w1", "雪豹", visual_feature="")],
        rows01=[["w1", "2026-12-19", "", "雪豹", "", "", "", "", "C09", "", "", "", ""]],
    )
    first = production_sync(db, "wx", backend, apply=True)
    classified = db.execute("SELECT classified_at FROM mp_classifications").fetchone()[0]
    second = production_sync(db, "wx", backend, apply=True)
    assert first["synced"] == 1
    assert second["synced"] == 1
    assert second["conflict"] == 0
    assert db.execute("SELECT classified_at FROM mp_classifications").fetchone()[0] == classified
    assert db.execute("SELECT COUNT(*) FROM mp_classifications").fetchone()[0] == 1
    assert backend.read_all(p6.SHEET_20)[1][8] == ""


def test_new_work_enters_pending_list():
    db = memory()
    add_work(db, "w1", "雪豹")
    add_work(db, "w2", "新作品", msgid="mid-2")
    backend = backend_for([row20("w1", "雪豹")])
    stats = production_sync(db, "wx", backend, apply=True)
    assert "w2" in stats["pending_ids"]
    titles = [row[0] for row in backend.read_all(p6.SHEET_20)[1:]]
    assert "w2" in titles
    pending = db.execute("SELECT classification_status FROM mp_classifications WHERE work_id='w2'").fetchone()
    assert pending["classification_status"] == "待确认"


def test_isolated_work_excluded_from_weight():
    db = memory()
    add_work(db, "wx_20261207_03", "错号", note="ISOLATED_DUP:错号")
    add_work(db, "w1", "雪豹")
    backend = backend_for([
        row20("wx_20261207_03", "错号"),
        row20("w1", "雪豹"),
    ])
    stats = production_sync(db, "wx", backend, apply=True)
    assert stats["isolated"] >= 1
    isolated = db.execute(
        "SELECT classification_status FROM mp_classifications WHERE work_id='wx_20261207_03'"
    ).fetchone()
    assert isolated is None or isolated["classification_status"] != "已确认"
    assert cls.weight_eligible({
        "work_id": "wx_20261207_03", "note": "ISOLATED_DUP:错号",
        "classification_status": "已确认", **COMPLETE,
    }) is False
    assert stats["synced"] == 1


def test_refresh_keeps_manual_fill_when_db_empty():
    backend = backend_for([row20("w1", "雪豹", content_category="C09", visual_feature="")])
    refresh_sheet20(backend, [{
        "work_id": "w1", "content_category": "", "content_subcategory": "",
        "topic_angle": "", "visual_feature": "", "hotspot_type": "",
        "classification_status": "已确认", "handle_status": "完整",
    }])
    row = backend.read_all(p6.SHEET_20)[1]
    assert row[5] == "C09"
    assert row[8] == ""


def test_docs_mark_visual_optional():
    backend = backend_for([row20("w1", "雪豹")])
    p6.patch_classification_docs(backend)
    visual = [row for row in backend.read_all("08 字段字典") if len(row) > 2 and row[2] == "visual_feature"][0]
    hotspot = [row for row in backend.read_all("08 字段字典") if len(row) > 2 and row[2] == "hotspot_type"][0]
    notes = {row[0] for row in backend.read_all("09 接入说明")[1:]}
    assert visual[5] == "辅助选填"
    assert hotspot[5] == "核心必填"
    assert "分类完整性" in notes
    assert "每日分类同步" in notes


def test_identity_issues_detect_title_mismatch():
    issues = identity_issues({"title": "A", "publish_date": "2026-12-19"}, {"title": "B", "publish_date": "2026-12-19"})
    assert "标题不一致" in issues
    assert detect_conflict({"content_category": "C01", "manual": 1}, {"content_category": "C09"}) == ["content_category"]

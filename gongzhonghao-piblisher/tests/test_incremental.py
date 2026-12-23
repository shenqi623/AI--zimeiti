from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from wechat_mp_publisher.core.analytics import daily, incremental as inc, parsers, pipeline
from wechat_mp_publisher.core.analytics.sheets import MockSheetBackend, upsert_records
from wechat_mp_publisher.core.analytics.schema import SHEET_05

FIX = Path(__file__).parent / "fixtures"
REAL = Path.home() / "Downloads/tendency_1797556638_1797643038.xls"
if not REAL.is_file():
    REAL = FIX.parents[1] / ".wechat-mp-data/audit-dec20/verified-trend.xls"
NOW = datetime(2026, 12, 20, 1, tzinfo=ZoneInfo("Asia/Shanghai"))
CFG = inc.Settings(collection_mode="incremental", pause_seconds=0)
WORK = dict(title="A", publish_date="2026-12-06", msgid="1_1")


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("PUBLISHER_DB", str(tmp_path / "isolated.db"))
    with pipeline.database() as conn:
        inc.migrate(conn)
        inc.migrate(conn)
        yield conn


@pytest.mark.skipif(not REAL.is_file(), reason="未提供真实两日样本")
def test_real():
    t = inc.validate(REAL, inc.window(NOW.date(), CFG))
    assert len(t.source_catalog) == 48
    assert len({(r["publish_date"], r["title"]) for r in t.source_catalog}) == 19
    assert any(r["publish_date"] == "2026-12-06" and r["channel"] == "搜一搜"
               and r["read_uv"] == 1 for r in t.source_catalog)
    with pytest.raises(ValueError):
        inc.validate(REAL, inc.window(NOW.date()-timedelta(days=1), CFG))


def test_reordered_single(monkeypatch):
    path = FIX / "tendency_sample.xls"
    grid = parsers._load_biff_grid(path)
    reordered = [list(reversed(r)) for r in grid[2:4]]
    monkeypatch.setattr(parsers, "_load_biff_grid", lambda p: [[], [], [], *reordered])
    t = parsers.parse_tendency_xls(path)
    assert len(t.account_daily) == len(t.source_catalog) == 1
    reordered[0][0] = "changed"
    with pytest.raises(ValueError):
        parsers.parse_tendency_xls(path)


def test_month():
    t = inc.validate(FIX/"tendency_sample.xls", inc.window(datetime(2026,12,17).date(), replace(CFG,trend_window_days=30)))
    assert len(t.daily_misc) == 30
    assert inc.window(NOW.date(), CFG) == ["2026-12-18", "2026-12-19"]


@pytest.mark.parametrize("value", [b"<html>login</html>", b"broken"])
def test_bad(tmp_path, value):
    p = tmp_path/"bad.xls"
    p.write_bytes(value)
    with pytest.raises(ValueError):
        parsers.parse_tendency_xls(p)


def test_identity():
    other = dict(WORK, publish_date="2026-12-07", msgid="2_1")
    works = {"w": WORK, "x":other}
    assert inc.match(works, {}, dict(WORK,msgid=None)) == "w"
    with pytest.raises(ValueError):
        inc.match(works, {"1_1":"x"}, WORK)
    with pytest.raises(ValueError):
        inc.match(works, {}, dict(WORK,msgid="9_1"))
    with pytest.raises(ValueError):
        inc.match({"w":WORK, "x":WORK}, {}, WORK)


def test_schedule():
    works = dict.fromkeys("abcdef", WORK)
    states = {k:{"success":"2026-12-10"} for k in "abc"}
    states["e"] = {"success":"2026-12-19"}
    states["f"] = {"success":"2026-12-20"}
    plan, backlog = inc.schedule(works, states, {"a","e","f"}, NOW, replace(CFG, daily_limit=1, checkpoints=()))
    assert plan["a"] == {"priority":1, "reasons":["活跃","周期"]}
    assert plan["d"]["priority"] == 0 and plan["e"]["priority"] == 1
    assert plan["b"]["priority"] == 2 and backlog == ["c"] and "f" not in plan


def test_delta():
    old = {"read_uv":10, "like_uv":1, "save_uv":3, "share_uv":0, "follow_uv":0}
    merged, changes, h = inc.compare(old, {"like_uv":0})
    assert merged["read_uv"] == 10 and changes == {"like_uv":[1,0]}
    assert inc.compare(merged, {})[2] == h
    result = inc.evaluate({}, {"a": dict(status="成功", comparable=list(old),changes=changes,seconds=1)})
    assert result["遗漏"]["a"]["like_uv"] == [1,0]
    assert result["遗漏新增"]["follow_uv"] == 0
    partial = inc.evaluate({}, {"a": dict(status="成功", comparable=["read_uv","like_uv","save_uv"],changes=changes,seconds=1)})
    assert partial["未知"] == ["a"] and partial["遗漏新增"]["follow_uv"] is None


class Replay:
    calls = 0

    def inventory(self):
        return [dict(WORK, title="这么多年，大家为什么还没有买飞机", publish_date="2026-12-10")]

    def trend(self, days):
        raise ValueError("offline")

    def detail(self, meta, index):
        self.calls += 1
        return FIX/"article_buy_plane.xls"

    def fans(self):
        return FIX/"user_analysis.xls"


@pytest.mark.parametrize("mode", ["incremental","full","shadow"])
def test_replay(db, mode):
    replay = Replay()
    cfg = replace(CFG, collection_mode=mode)
    for i in range(2):
        r = daily.collect(db, "test", NOW, cfg, replay)
        assert r["状态"] == {"成功":1}, r
    assert replay.calls == 1
    assert db.execute("SELECT count(*) FROM mp_snapshots").fetchone()[0] == 1
    if mode == "shadow":
        assert "success" not in inc.json.loads(db.execute("SELECT state FROM mp_inc_state WHERE lane='production'").fetchone()[0])


def test_interrupt(db, monkeypatch):
    source = Replay()
    with monkeypatch.context() as m:
        m.setattr(source, "detail", Mock(side_effect=KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            daily.collect(db,"test",NOW,CFG,source)
    assert db.execute("SELECT status FROM mp_inc_jobs").fetchone()[0] == "待采集"
    assert daily.collect(db,"test",NOW,CFG,source)["状态"] == {"成功":1}


def test_sync(db, monkeypatch):
    mock = Mock(side_effect=[RuntimeError(), pipeline.SyncResult(True, "ok")])
    monkeypatch.setattr(pipeline,"sync_sheets",mock)
    report = {}
    for ok in (False, True):
        daily.sync("test",db,("test","sync","2026-12-20"),report)
        assert report["表格"]["ok"] is ok
    assert report["上次同步成功"]


def test_diff(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    backend = MockSheetBackend()
    data = [{"stat_date":"2026-12-18","read_uv":1}]
    upsert_records(backend,SHEET_05,data,diff_only=True)
    orig = backend.read_all(SHEET_05)
    backend.update_rows = Mock()
    result = upsert_records(backend,SHEET_05,data,diff_only=True)
    assert result.unchanged == 1 and len(orig) == 2
    backend.update_rows.assert_not_called()


def test_late_and_retry():
    old = {"success":"2026-12-19", "error":"failed", "retry_at":(NOW+timedelta(hours=1)).isoformat()}
    assert inc.schedule({"a":WORK}, {"a":old}, {"a"}, NOW, CFG)[0] == {}
    task = inc.schedule({"a":WORK}, {"a":old}, set(), NOW+timedelta(hours=2), CFG)[0]["a"]
    assert task["priority"] == 0 and "重试" in task["reasons"]


def test_seven_days(db):
    assert "暂不" in inc.assessment(db,"test",NOW.date(),CFG)["建议"]
    for i in range(7):
        day = str(NOW.date()-timedelta(days=i))
        report = {"完成":True, "方案对比":{"全量可比较":True}, "告警":[], "核验":[], "未知":[], "有效作品":10,
                  "关键任务":2, "关键成功":2, "遗漏新增":{"read_uv":0, "follow_uv":0},
                  "已确认新增阅读":3, "变化作品":1, "预计减少下载":6, "遗漏":{}}
        daily.persist(db, ("test","shadow",day), report)
    assert "达到" in inc.assessment(db,"test",NOW.date(),CFG)["建议"]


def test_disabled_and_retry(db, monkeypatch):
    source = Replay()
    with monkeypatch.context() as m:
        m.setattr(source, "detail", Mock(side_effect=LookupError("等待出数")))
        r = daily.collect(db,"test",NOW,CFG,source)
        assert r["状态"] == {"等待出数":1}
        assert not db.execute("SELECT 1 FROM mp_snapshots").fetchone()
    r = daily.collect(db,"test",NOW+timedelta(hours=3),CFG,source)
    assert r["状态"] == {"成功":1}


def test_bad_account():
    for account in ("default","archived_default",""):
        with pytest.raises(ValueError):
            daily.run(account, None, None, None, True, True, [], False)


def test_degrade(db):
    replay = Replay()
    daily.collect(db,"test", NOW, CFG, replay)
    row = db.execute("SELECT * FROM mp_snapshots").fetchone()
    assert row["read_uv"] == 864
    replay.detail = Mock(side_effect=ValueError("错误"))
    r = daily.collect(db,"test",NOW, CFG, replay, forced=[row["work_id"]])
    assert r["失败"] == 1
    assert db.execute("SELECT read_uv FROM mp_snapshots").fetchone()[0] == 864


def test_shadow_miss():
    result = inc.evaluate({}, {"a":dict(status="成功", comparable=["read_uv","like_uv","save_uv","share_uv","follow_uv"],
                          changes={"like_uv":[1,3],"follow_uv":[0,1]},seconds=3)})
    assert result["遗漏新增"]["like_uv"] == 2 and result["遗漏新增"]["follow_uv"] == 1
    assert result["阅读覆盖率"] == "不适用"
    assert result["变化覆盖率"] == 0
    waiting = inc.evaluate({},{"b":{"status":"等待出数"}})
    assert waiting["阅读覆盖率"] == "不适用" and waiting["未知"] == []


def test_shadow_freezes(db, monkeypatch):
    replay = Replay()
    cfg = replace(CFG, collection_mode="shadow")
    with monkeypatch.context() as m:
        m.setattr(replay,"detail",Mock(side_effect=KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            daily.collect(db,"test",NOW,cfg,replay)
    original = inc.json.loads(db.execute("SELECT report FROM mp_inc_runs").fetchone()[0])
    monkeypatch.setattr(inc,"schedule",lambda *args: ({},[]))
    r = daily.collect(db,"test",NOW,cfg,replay)
    assert r["计划"] == original["计划"] and r["计划数"] == 1


def test_backup_and_readonly(db):
    db.commit()
    path = daily.db_path()
    before = path.read_bytes()
    daily.run("test","incremental",None,None,True,True,[],False)
    assert path.read_bytes() == before
    inc.backup()
    assert not list(path.parent.glob("*.bak"))


def test_period_and_signals():
    states = {"a":{"success":"2026-12-19", "changed_signal":True},
              "b":{"success":"2026-12-12"}, "c":{"success":"2026-12-19","verify":True}}
    tasks, _ = inc.schedule(dict.fromkeys("abc",WORK), states,set(),NOW,CFG)
    assert tasks["a"]["priority"] == 1 and tasks["c"]["priority"] == 0
    assert "复盘D+7" in tasks["b"]["reasons"]


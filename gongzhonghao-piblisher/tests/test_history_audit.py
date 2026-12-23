"""Offline phase-two checks. No browser, API, or live scheduling."""
import copy
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from publisher_store import upsert_mp_work, upsert_mp_snapshot
from wechat_mp_publisher.core.analytics import daily, history, incremental as inc, pipeline, sheets
from wechat_mp_publisher.core.analytics.schema import SHEET_02, HEADERS

NOW = datetime(2026, 12, 20, 9, tzinfo=ZoneInfo("Asia/Shanghai"))
CFG = inc.Settings(collection_mode="incremental")
ACCOUNT = "official"
A = "wx_20261206_01"
B = "wx_20261206_02"
TODAY = "2026-12-20 08:00:00"


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("PUBLISHER_DB", str(tmp_path/"isolated.db"))
    with pipeline.database() as db:
        inc.migrate(db)
        for wid in (A,B):
            upsert_mp_work(db, ACCOUNT, work_id=wid, publish_date="2026-12-06", title=wid)
        yield db


def sample():
    return {"id":"sheet","account":ACCOUNT,
            "1":[["work_id","title","publish_date","note"],[A,A,"2026-12-06",""],[B,B,"2026-12-06","ISOLATED:移出"]],
            "2":[["work_id","stat_date","captured_at","window","read_uv"],
                 [A,"2026-12-18","2026-12-19 08:00:00","calendar",1],
                 [A,"2026-12-19",TODAY,"calendar",0]],
            "inventory":[dict(title=w,msgid=str(i)+"_1",publish_date="2026-12-06") for i,w in enumerate((A,B))]}


def test_partial_lane_never_erases_existing_zero(db):
    inc.save_state(db, ACCOUNT, "production", A, {})
    for wid in (A,B):
        upsert_mp_snapshot(db, ACCOUNT, dict(work_id=wid, stat_date="2026-12-19", window="calendar",
                                            captured_at=TODAY, read_uv=0))
    states = inc.baseline(db,ACCOUNT,"production")
    assert states[A]["success"] == states[B]["success"] == TODAY
    assert states[B]["values"]["read_uv"] == 0
    assert not inc.schedule({A: {}, B: {}},states,set(),NOW,CFG)[0]


def test_filtered_snapshots(db):
    for account, window, read in [(ACCOUNT,"24h",50),("archived_default","calendar",7),(ACCOUNT,"calendar",None)]:
        upsert_mp_snapshot(db,account,dict(work_id=A,stat_date="2026-12-19",window=window,
                                           captured_at=TODAY,read_uv=read))
    assert A not in inc.baseline(db,ACCOUNT,"production")


def test_bootstrap_repeat_and_change(db):
    for i in range(2):
        n=db.total_changes
        audit=history.initialize(db,ACCOUNT,NOW,CFG,sample(),"sheet")
        if i:
            assert db.total_changes==n
    assert audit["有阅读作品"]==1 and audit["隔离"]=={B:"ISOLATED"}
    states=inc.baseline(db,ACCOUNT,"production")
    assert states[A]["success"]==states[A]["changed_at"]==TODAY
    assert states[A]["values"]["read_uv"]==0
    assert states[A]["next_collect_at"] and states[A]["fingerprint"]
    assert not db.execute("SELECT * FROM mp_snapshots").fetchone()
    assert not inc.schedule({A:{},B:{}},states,set(),NOW,CFG)[0]


def test_missing_time_not_first(db):
    source=sample()
    source["2"]=source["2"][:2]
    source["2"][1][2]=None
    history.initialize(db,ACCOUNT,NOW,CFG,source,"sheet")
    states=inc.baseline(db,ACCOUNT,"production")
    assert not states[A].get("success") and states[A]["changed_at"] is None
    tasks,_=inc.schedule({A:{"publish_date":"2026-12-06"}},states,set(),NOW,CFG)
    assert "历史采集时间待核" in tasks[A]["reasons"]
    assert "缺少有效历史基线" in tasks[A]["reasons"]
    assert "首次" not in tasks[A]["reasons"]
    assert "新发表且已出数" not in tasks[A]["reasons"]


@pytest.mark.parametrize("problem", ["id","account","duplicate","title","duplicate_mid"])
def test_fail_closed(db, problem):
    source=sample()
    if problem in ("id","account"):
        source[problem]="wrong"
    elif problem=="duplicate":
        source["2"].append(source["2"][1])
    elif problem=="title":
        source["1"][1][1]="other"
    else:
        source["inventory"][1]["msgid"]=source["inventory"][0]["msgid"]
    if problem in ("title","duplicate_mid"):
        assert A in history.initialize(db,ACCOUNT,NOW,CFG,source,"sheet")["隔离"]
    else:
        with pytest.raises(ValueError):
            history.initialize(db,ACCOUNT,NOW,CFG,source,"sheet")
        assert not db.execute("SELECT * FROM mp_inc_state").fetchone()


def test_nbsp_and_same_day_conflict(db):
    rows=[dict(title="题目\u00a0一",msgid="123_1",publish_date="2026-12-06")]
    assert inc.match({A:dict(rows[0],title="题目 一")},{},rows[0])==A
    rows.append(dict(rows[0],msgid="124_1",title="题目 一"))
    review=[]
    _,_,live=daily.reconcile(db,ACCOUNT,rows,review)
    assert len(review)==2 and not live


def test_diff_retry_and_zeros(monkeypatch):
    monkeypatch.setattr(sheets.time,"sleep",lambda _:None)
    backend=sheets.MockSheetBackend()
    sample_row=dict(work_id=A,stat_date="2026-12-19",window="calendar",read_uv=12,like_uv=3,captured_at=TODAY)
    batch=[sample_row,copy.deepcopy(sample_row)]
    original=backend.append_rows
    def lost_response(sheet, rows):
        original(sheet,rows)
        raise TimeoutError
    backend.append_rows=lost_response
    with pytest.raises(TimeoutError):
        sheets.upsert_records(backend,SHEET_02,batch,diff_only=True)
    backend.append_rows=original
    assert sheets.upsert_records(backend,SHEET_02,batch,diff_only=True).unchanged==1
    backend.data[SHEET_02][-1].append("已有备注")
    sheets.upsert_records(backend,SHEET_02,[dict(sample_row,like_uv=0,read_uv=None)],diff_only=True)
    assert len(backend.data[SHEET_02])==2
    values=backend.data[SHEET_02][-1]
    row=dict(zip(HEADERS[SHEET_02],values))
    assert row["read_uv"]==12 and row["like_uv"]==0 and values[-1]=="已有备注"
    assert not sheets.upsert_records(backend,SHEET_02,[dict(sample_row,read_uv=1,captured_at="2026-12-18")],diff_only=True).updated


def test_retry_reads_and_no_blind_append(monkeypatch):
    from unittest.mock import Mock
    monkeypatch.setattr(sheets.time, "sleep", lambda _: None)
    client = object.__new__(sheets.GSpreadBackend)
    ws = Mock()
    client._ws = {"test":ws}
    ws.get_all_values.side_effect = [RuntimeError("429"), [["ok"]]]
    assert client.read_all("test") == [["ok"]]
    ws.append_rows.side_effect = RuntimeError("Remote end closed")
    with pytest.raises(RuntimeError):
        client.append_rows("test", [[1]])
    ws.append_rows.assert_called_once()


def test_disputed_key_is_excluded_before_seeding(db):
    source=sample()
    source["disputed_keys"]=[[A,"2026-12-19","calendar"]]
    result=history.initialize(db,ACCOUNT,NOW,CFG,source,"sheet")
    assert result["排除争议快照"]==1
    assert inc.baseline(db,ACCOUNT,"production")[A]["values"]["read_uv"]==1


def test_copy_refuses_overwrite(db, tmp_path):
    db.commit()
    source=daily.db_path()
    before=source.read_bytes()
    dest=tmp_path/"stage.db"
    history.prepare_copy(source,dest,ACCOUNT,sample(),"sheet",NOW,CFG)
    for path in (source,dest):
        with pytest.raises(FileExistsError):
            history.prepare_copy(source,path,ACCOUNT,sample(),"sheet",NOW,CFG)
    assert source.read_bytes()==before


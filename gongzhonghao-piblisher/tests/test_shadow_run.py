from datetime import date, timedelta
import pytest
from wechat_mp_publisher.core.analytics import shadow_run as s


def sample(day):
    works={k:dict(title=k,publish_date="2026-12-01") for k in "abc"}
    plan={"a":dict(priority=0,reasons=["首次"])}
    rows={w:dict(status="成功",comparable=s.METRICS,changes={},seconds=1) for w in works}
    rows["a"]["changes"]={"read_uv":[1,3]}
    return dict(works=works,day=day,frozen=dict(plan=plan),rows=rows,errors=[],legacy=2,elapsed=1,calls=3,quota=0)


def test_wait_does_not_fail_day():
    data=sample(date(2026,12,21))
    data["rows"]["a"]=dict(status="等待出数")
    r=s.evaluate(**data)
    assert r["合格"] and r["等待出数"]==1 and r["关键任务成功率"]==1
    assert r["不可核验样本"]=={} and r["增量预计实际下载"]==0
    assert r["相对理论全量计划节省"] is not None


def test_first_observe_is_archive():
    data=sample(date(2026,12,21))
    data["rows"]["b"]=dict(status="成功",comparable=[],changes={"read_uv":[None,8]},seconds=1)
    r=s.evaluate(**data)
    assert r["合格"] and r["首次建档"]==1 and "b" in r["首次建档作品"]
    assert r["不可核验样本"]=={}


def test_stale_cutoff_keeps_comparable_metrics():
    data=sample(date(2026,12,21))
    data["rows"]["b"]["stale"]=True
    data["rows"]["b"]["cutoff"]="2026-12-10"
    r=s.evaluate(**data)
    assert r["合格"] and r["不可核验样本"]=={}


def test_partial_metrics_still_unknown():
    data=sample(date(2026,12,21))
    data["rows"]["b"]["comparable"]=["read_uv","like_uv"]
    r=s.evaluate(**data)
    assert not r["合格"] and r["不可核验样本"]=={"b":"缺少可比指标"}


def test_missed_follow():
    data=sample(date(2026,12,21))
    data["rows"]["b"]["changes"]={"follow_uv":[1,2]}
    r=s.evaluate(**data)
    assert r["遗漏作品"]=={"b":"b"}
    assert not r["合格"] and r["遗漏新增"]["关注"]==1


def test_streak_gap_and_final(tmp_path,monkeypatch):
    monkeypatch.setattr(s,"BASE",tmp_path)
    state=dict(days=[])
    for i in [0,2,3,4,5,6,7,8]:
        day=date(2026,12,21)+timedelta(days=i)
        folder=tmp_path/str(day)
        folder.mkdir()
        r=s.evaluate(**sample(day))
        s.publish(folder,r,state)
        if i<8:
            assert not (tmp_path/"final.json").exists()
    assert len(state["days"])==7
    assert "禁止自动切换" in s.load(tmp_path/"final.json")["生产模式"]


def test_frozen_plan_not_replaced(tmp_path):
    s.save(tmp_path/"plan.json",{"plan":{"w":1}})
    s.freeze(None,tmp_path,{})
    assert s.load(tmp_path/"plan.json")["plan"]=={"w":1}


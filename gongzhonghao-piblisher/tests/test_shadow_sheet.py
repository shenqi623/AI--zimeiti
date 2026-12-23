import pytest
from wechat_mp_publisher.core.analytics import shadow_sheet as s
from .test_shadow_run import sample
from wechat_mp_publisher.core.analytics.shadow_run import evaluate
from datetime import date


def test_shadow_interactions():
    data=sample(date(2026,12,21))
    data["rows"]["a"]["changes"]["save_uv"]=[1,4]
    data["rows"]["b"]["changes"]["like_uv"]=[2,3]
    report=evaluate(**data)
    row=s.row(report)
    assert len(row)==len(s.HEAD)==23
    assert row[12:15]==[0,0.25,0]
    assert not s.changes([s.HEAD,[],row],[report])
    report["限频次数"]=2
    assert s.changes([s.HEAD,[],row],[report])[0]["range"]=="A3:W3"
    with pytest.raises(ValueError):
        s.changes([s.HEAD,row,row],[report])


def test_no_guessing():
    data=sample(date(2026,12,21))
    data["rows"]["a"]=dict(status="等待出数")
    row=s.row(evaluate(**data))
    assert row[1]=="合格" and row[15]==1
    assert not s.changes([s.HEAD],[])
    with pytest.raises(ValueError):
        s.changes([["wrong"]],[])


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


def test_isolated_shadow_cannot_target_production_sheet(monkeypatch, tmp_path):
    monkeypatch.setenv("WECHAT_SHADOW_HOME", str(tmp_path / "shadow5"))
    monkeypatch.setenv("WECHAT_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("SPREADSHEET_ID", "1PyhDGjrGgdfupD90cJUzy6PYxl4DTYHfFsiP-1JIpGI")
    with pytest.raises(ValueError, match="隔离 Shadow 禁止写入生产验收表"):
        s.target_spreadsheet_id()
    monkeypatch.setenv("SPREADSHEET_ID", "1r9nE3ThqD4XHYodv_CfbDL9ZOicDwLrRLgKEaiSjA9I")
    assert s.target_spreadsheet_id() == "1r9nE3ThqD4XHYodv_CfbDL9ZOicDwLrRLgKEaiSjA9I"


def test_production_shadow_targets_production_sheet(monkeypatch):
    monkeypatch.delenv("WECHAT_SHADOW_HOME", raising=False)
    monkeypatch.delenv("WECHAT_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("SPREADSHEET_ID", raising=False)
    assert s.target_spreadsheet_id() == "1PyhDGjrGgdfupD90cJUzy6PYxl4DTYHfFsiP-1JIpGI"


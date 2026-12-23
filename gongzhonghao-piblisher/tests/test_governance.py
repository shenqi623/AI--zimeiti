import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from wechat_mp_publisher.core import storage
from wechat_mp_publisher.core.mp_stats_scrape import downloaded_ids
from wechat_mp_publisher.core.analytics import governance as g, shadow, sheet_migration


def test_fail_closed(monkeypatch, tmp_path):
    monkeypatch.delenv("PUBLISHER_DB", raising=False)
    monkeypatch.delenv("WECHAT_MP_ACCOUNT", raising=False)
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "missing.db"
    monkeypatch.setattr(storage, "PRODUCTION", path)
    with pytest.raises(FileNotFoundError):
        storage.startup()
    assert not path.exists()
    for name in ("relative.db", str(storage.REFERENCE)):
        monkeypatch.setenv("PUBLISHER_DB", name)
        with pytest.raises(ValueError):
            storage.startup()


def test_download_identity(tmp_path):
    folder = tmp_path / "run"
    folder.mkdir()
    (folder / "a.xls").touch()
    (folder / "articles_manifest.json").write_text(json.dumps([
        dict(account=a, day=d, msgid=m, file=f, title="same")
        for a,d,m,f in [("a","d","1","a.xls"),("b","d","2","a.xls"),
                        ("a","y","3","a.xls"),("a","d","4","missing.xls")]
    ]))
    assert downloaded_ids(tmp_path,"a","d")=={"1"}


def test_shadow_unknown():
    works={"old":{"publish_date":"2026-12-01"},"new":{"publish_date":"2026-12-19"}}
    metrics=list(shadow.METRICS)
    observed={"new":dict(status="成功",comparable=metrics,changes={})}
    def report():
        return shadow.compare(date(2026,12,20),works,{"new"},observed,{"old"},1,{"new"})
    assert not report()["历史遗漏率可核验"]
    observed["old"]=dict(status="成功",comparable=metrics,changes={"read_uv":2})
    assert report()["原7天遗漏阅读变化"]=={"old":2}
    assert report()["初始化补采"]["候选"]==1
    assert report()["常规任务"]["候选"]==0


def test_sheet_replay():
    ops=[dict(sheet="s",row=1,before=[None],after=[0])]
    assert sheet_migration.check(ops,{"s":[]})==ops
    assert not sheet_migration.check(ops,{"s":[[0]]})
    assert sheet_migration.check(ops,{"s":[[0]]},True)==ops
    with pytest.raises(ValueError):
        sheet_migration.check(ops,{"s":[[1]]})


def test_local_rehearsal(tmp_path):
    base=Path(__file__).resolve().parents[1]/".wechat-mp-data/phase3"
    if not (base/"db-plan.json").exists():
        pytest.skip("Local evidence unavailable")
    path=tmp_path/"test.db"
    shutil.copyfile(base/"production.bak",path)
    for reverse in (False, False, True, True):
        g.execute(base,path,reverse)


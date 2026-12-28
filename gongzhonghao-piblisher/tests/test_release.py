import json
from datetime import date
import pytest
from wechat_mp_publisher.core.analytics import release, shadow, governance as g


def test_grid_fingerprint():
    a=release.normalize({"02":[[0.0,51.0],[],["x",None]]})
    b=release.normalize({"02":[[0,51],[],["x"]]})
    assert a==b and g.digest(a)==g.digest(b)
    assert a!=release.normalize({"02":[["",51],[],["x"]]})
    assert a!=release.normalize({"02":[[0,51],["x"]]})


def test_rollback_refuses_later_data():
    states={"before":g.digest([1]),"after":g.digest([2])}
    assert release.identify([2],states)=="after"
    with pytest.raises(ValueError):
        release.identify([2,3],states)


def test_reuse_export(tmp_path):
    folder=tmp_path/"20261220_090004"
    folder.mkdir()
    day=date(2026,12,20)
    row=dict(msgid="12_1",publish_date="2026-12-19",publish_time="2026-12-19 10:01:01")
    meta=dict(**row,account="account",day=str(day),file="one.xls")
    (folder/"articles_manifest.json").write_text(json.dumps([meta]))
    saved=folder/"one.xls"
    saved.touch()
    assert shadow.reuse(tmp_path,"account",day,row)==saved
    with pytest.raises(LookupError):
        shadow.reuse(tmp_path,"another",day,row)
    with pytest.raises(ValueError):
        shadow.reuse(tmp_path,"account",day,dict(row,publish_time=""))
    assert shadow.reuse(tmp_path,"account",day,dict(row,msgid="old",publish_date="2026-11-29")) is None
    again=tmp_path/"20261220_151414"
    again.mkdir()
    copied=again/"one.xls"
    copied.write_bytes(saved.read_bytes())
    (again/"articles_manifest.json").write_text(json.dumps([dict(meta,file="one.xls")]))
    assert shadow.reuse(tmp_path,"account",day,row)==copied
    copied.write_bytes(b"different")
    with pytest.raises(ValueError):
        shadow.reuse(tmp_path,"account",day,row)


def test_blank_rows_and_zero():
    n="02"
    a={n:[["work_id","value"],[],["a",4]]}
    b={n:[["work_id","value"],[],["a",0],["b",5]]}
    for k in ("01","03","04"):
        a[k]=b[k]=[["work_id"]]
    ops=release.patch(a,b)
    assert [x["row"] for x in ops]==[3,4]
    assert ops[0]["after"]==["a",0]


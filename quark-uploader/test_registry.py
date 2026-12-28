import sys
from unittest.mock import Mock
import pytest
import batch
import registry as r


def test_timeout_replay(monkeypatch):
    monkeypatch.setattr(r,"layout",Mock())
    client=Mock()
    item={("壁纸","2026-12-28","a"):["2026-12-28","A","link","永久有效"]}
    grid=[r.HEAD]
    client.get.return_value.json.side_effect=lambda:{"valueRanges":[{"values":grid}]}
    def lost(*args,**kwargs):
        grid.append(kwargs["json"]["data"][0]["values"][0])
        raise TimeoutError
    client.post.side_effect=lost
    with pytest.raises(TimeoutError):
        r.sync(item,session=client)
    assert r.sync(item,session=client)==0
    assert client.post.call_count==1
    grid[1]=grid[1][:2]+["different","永久有效"]
    assert r.sync(item,session=client)==2
    assert client.post.call_count==1
    grid.append(grid[1])
    with pytest.raises(ValueError):
        r.sync(item,session=client)


@pytest.mark.parametrize("kind",["emoji","wallpaper"])
def test_twice(kind,tmp_path,monkeypatch):
    monkeypatch.setattr(r,"layout",Mock())
    home=tmp_path/"ledger"
    folder=tmp_path/"root"/"A"
    folder.mkdir(parents=True)
    (folder/"img.png").write_bytes(b"x")
    remote={batch.PARENT:[dict(filename=r.TABS[kind],fid="cat",file_type="0")],
            "cat":[dict(filename="2026-12-28",fid="date",file_type="0")],"date":[],
            "child":[dict(filename="img.png",size=1,file_type="1")]}
    actions=[]
    def run(cmd,*args):
        actions.append(cmd)
        if cmd=="upload":
            assert args[-1]=="date"
            remote["date"].append(dict(filename="A",file_type="0",fid="child"))
        else:
            return dict(share_url="https://pan.quark.cn/s/demo",passcode="aBc1")
    monkeypatch.setattr(batch,"HOME",home)
    monkeypatch.setattr(batch,"browse",remote.get)
    monkeypatch.setattr(batch,"call",run)
    client=Mock()
    grid=[r.HEAD]
    client.get.return_value.json.side_effect=lambda:{"valueRanges":[{"values":grid}]}
    def write(*args,**kwargs):
        row=kwargs["json"]["data"][0]
        assert r.TABS[kind] in row["range"]
        grid.extend(row["values"])
        return Mock()
    client.post.side_effect=write
    monkeypatch.setattr(r,"connect",lambda:client)
    monkeypatch.setattr(sys,"argv",["batch.py",str(folder.parent),"--type",kind,"--date","2026-12-28","--apply"])
    assert batch.main()==batch.main()==0
    monkeypatch.setattr(sys,"argv",["batch.py","--sync-only"])
    assert batch.main()==0
    assert actions==["upload","share"] and client.post.call_count==1
    assert grid[1][2]=="链接：https://pan.quark.cn/s/demo  提取码：aBc1"


def test_layout_latest_first():
    def row(values, color):
        return {"values":[dict(userEnteredValue=dict(stringValue=v),
                               userEnteredFormat={"backgroundColorStyle":{"tag":color}} if color else {})
                          for v in values]}
    grid=[row(r.HEAD,"header"),row(["2026-12-27","A","url-a","ok"],"green"),
          row(["2026-12-26","B","","pending"],"yellow"),
          row(["2026-12-28","C","url-c","ok"],None)]
    ops,rows=r.layout_plan({"properties":{"sheetId":1},"data":[{"rowData":grid}]})
    assert rows[0]==("2026-12-28","C","url-c","ok")
    assert ops[0]["sortRange"]["range"]["startRowIndex"]==1
    update=ops[1]["updateCells"]
    assert update["fields"]=="userEnteredFormat"
    assert [line["values"][3]["userEnteredFormat"]["backgroundColorStyle"]["tag"]
            for line in update["rows"]]==["green","green","yellow"]

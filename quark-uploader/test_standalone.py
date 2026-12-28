from unittest.mock import Mock
import pytest
import standalone as drive
from probe import scan


def test_pages():
    api = Mock()
    def page(fid):
        return {"metadata":{"_total":2}, "data":{"list":[
            dict(fid=fid, file_name=fid, dir=True)]}}
    api.list_files.side_effect = [page("a"), page("b")]
    assert [r["fid"] for r in drive.listing(api, "root")["file_list"]] == ["a","b"]
    api.list_files.side_effect = [page("a"), page("a")]
    with pytest.raises(ValueError):
        drive.listing(api, "root")


def test_zero_total_with_real_entries():
    api = Mock()
    api.list_files.side_effect = [
        {"metadata": {"_total": 0}, "data": {"list": items}}
        for items in ([dict(fid="a", file_name="A", dir=True)],
                      [dict(fid="b", file_name="B", dir=True)], [])
    ]
    assert drive.listing(api, "root")["total"] == 2
    assert api.list_files.call_count == 3


def test_tree_and_private_share(tmp_path, monkeypatch):
    api = Mock()
    monkeypatch.setattr(drive, "connection", lambda: api)
    monkeypatch.setattr(drive, "SESSION", tmp_path)
    root = tmp_path / "album"
    child = root / "nested"
    child.mkdir(parents=True)
    file = child / "photo.jpg"
    file.write_bytes(b"image")
    api.create_folder.side_effect = [{"data":{"fid":"album-id"}},{"data":{"fid":"nested-id"}}]
    drive.call("upload", str(root), scan(root), "--parent-fid", "day")
    api.create_folder.assert_called_with("nested", "album-id")
    api.upload_file.assert_called_once_with(str(file), parent_folder_id="nested-id")
    api.create_share.return_value = dict(passcode="1234", share_url="https://pan.quark.cn/s/example")
    assert drive.call("share","album-id","--title","album")["passcode"] == "1234"
    params = api.create_share.call_args
    assert params.args == (["album-id"],)
    assert params.kwargs["expire_days"] == 0 and len(params.kwargs["password"]) == 4


def test_missing_login(tmp_path, monkeypatch):
    monkeypatch.setattr(drive, "SESSION", tmp_path / "missing")
    with pytest.raises(RuntimeError, match="--login"):
        drive.call("browse", "--parent-fid", "parent")


def test_login_separate_from_destination(monkeypatch):
    ctx = Mock()
    ctx.cookies.return_value = [dict(name="test", value="dummy")]
    api = Mock()
    api.list_files.return_value = {"status":200, "data":{"list":[]}}
    monkeypatch.setattr(drive, "client", lambda cookie: api)
    assert drive.verify_session(ctx)[1] is api
    api.list_files.assert_called_once_with("0", page=1, size=50)
    api.list_files.side_effect = ValueError("private")
    with pytest.raises(drive.LoginError, match="My Drive") as error:
        drive.verify_session(ctx)
    assert "private" not in str(error.value)
    ctx.cookies.return_value = []
    with pytest.raises(drive.LoginError, match="No Quark session"):
        drive.verify_session(ctx)

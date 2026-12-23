import pytest


@pytest.fixture(autouse=True)
def isolated_tasks(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLISHER_DB", str(tmp_path / "test.db"))

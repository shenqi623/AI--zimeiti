import subprocess
from datetime import date
from pathlib import Path

from wechat_mp_publisher.core.analytics import shadow_run as s
from wechat_mp_publisher.core.analytics import shadow_sheet as sheet


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "daily_scrape_sync.ps1"


def test_powershell_native_stderr_not_failure():
    proc = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(SCRIPT),
            "-SelfTest",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
    assert "SELFTEST ok" in proc.stdout
    assert "PASS stderr0 exit=0" in proc.stdout
    assert "PASS fail1 exit=1" in proc.stdout
    assert "PASS chinese exit=0" in proc.stdout
    assert "PASS log utf-8 no mixed nul" in proc.stdout


def test_shadow_freeze_failure_writes_report(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "BASE", tmp_path)
    day = date(2026, 12, 21)
    folder = tmp_path / str(day)
    report = s.write_failure(folder, day, "freeze", ValueError("freeze boom"))
    assert report["合格"] is False
    assert report["实际完成阶段"] == "freeze"
    assert "freeze boom" in report["不合格原因"][0]
    row = sheet.row(report)
    assert row[1] == "未执行"
    assert row[12:15] == ["", "", ""]


def test_shadow_sync_failure_row_keeps_unknown_blank():
    report = dict(验证日期="2026-12-21", 合格=False, 不合格原因=["observe: FileNotFoundError"], 有效作品=None)
    row = sheet.row(report)
    assert row[1] == "未执行"
    assert row[5] == ""
    assert row[15] == ""

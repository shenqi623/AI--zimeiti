from xhs_publisher.verifier import _status_from_text


def test_status_prefers_scheduled_when_also_reviewing():
    text = "审核中\n定时发布\n布拉格把娃的画做成圣诞灯✨\n2026-12-13 10:54"
    assert _status_from_text(text) == "定时发布"


def test_status_review_only():
    assert _status_from_text("审核中\n某标题") == "审核中"


def test_status_published():
    assert _status_from_text("已发布\n某标题\n2026-12-12 16:14") == "已发布"

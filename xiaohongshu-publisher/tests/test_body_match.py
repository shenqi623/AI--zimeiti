from xhs_publisher.publisher import _body_matches


def test_body_matches_exact():
    text = "你好\n\n世界\n\n#话题一 #话题二"
    assert _body_matches(text, text)


def test_body_matches_topic_rich_text_longer():
    expected = "正文一段\n\n#圣诞布置 #布拉格"
    # 平台读回时话题可能带额外装饰/重复，导致更长
    actual = "正文一段\n\n#圣诞布置 圣诞布置 #布拉格 布拉格"
    assert _body_matches(expected, actual)


def test_body_rejects_main_mismatch():
    assert not _body_matches("正文A\n\n#t1", "正文B\n\n#t1")

from pathlib import Path

from wechat_mp_publisher.core.content import (
    extract_digest_from_markdown,
    prepare_markdown_body,
    rewrite_images,
)


SAMPLE = """# 冬至过后，为什么日落晚了，日出也晚了？

冬至过后，傍晚还没黑，早上太阳却出得更晚。拿香港两天的日出日落时间一算，就看懂了。

12月22日，香港的日出是06:59，日落是17:45。
"""


def test_digest_keeps_opening_paragraph_in_body():
    digest = extract_digest_from_markdown(SAMPLE)
    body = prepare_markdown_body(SAMPLE)
    assert digest.startswith("冬至过后，傍晚还没黑")
    assert "冬至过后，傍晚还没黑" in body
    assert "12月22日，香港的日出是06:59" in body
    assert not body.lstrip().startswith("#")


def test_explicit_digest_label_is_not_copied_into_body():
    text = """# 标题

**简介：** 这是摘要。

正文第一段。
"""
    assert extract_digest_from_markdown(text) == "这是摘要。"
    body = prepare_markdown_body(text)
    assert "这是摘要。" not in body
    assert "正文第一段。" in body


def test_source_block_is_left_aligned_without_letter_spacing():
    text = """# 标题

开篇。

正文。

## 资料来源

- 香港天文台：《二十四节气的日期及时间资料》 https://www.weather.gov.hk/sc/gts/astronomy/Solar_Term.htm
- 香港天文台：《2026年12月年历》 https://www.weather.gov.hk/en/gts/astron2026/files/2026cal12.pdf
"""
    html = rewrite_images(
        prepare_markdown_body(text),
        fmt="markdown",
        base_dir=Path("."),
        upload=lambda p: "https://example.invalid/" + p.name,
    )
    assert "香港天文台" in html
    assert "text-align:left" in html
    assert "letter-spacing:0" in html
    assert "<br>香港天文台" not in html
    assert html.count("香港天文台") == 2

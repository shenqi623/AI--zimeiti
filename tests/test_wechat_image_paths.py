from wechat_mp_publisher.core.content import _resolve_local_path, rewrite_images


def test_image_spaces_and_optional_title(tmp_path, monkeypatch):
    base = tmp_path / "文章版"
    image = base / "封面与配图/01 研学团队有序登车.jpg"
    image.parent.mkdir(parents=True)
    image.touch()
    monkeypatch.chdir(tmp_path)
    src = image.relative_to(base).as_posix()
    for value in [src, src.replace(" ", "%20"), f'{src} "说明 1"', f"<{src}>"]:
        assert _resolve_local_path(value, base) == image
    assert _resolve_local_path(src + " missing", base) is None
    html = rewrite_images(f"![图一]({src})", fmt="markdown", base_dir=base,
                          upload=lambda path: "https://example.org/01.jpg")
    assert "https://example.org/01.jpg" in html

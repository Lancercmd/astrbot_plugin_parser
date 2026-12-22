"""Test candidate image rendering for parser search results."""

from io import BytesIO

import blitz_py
import pytest
from PIL import Image

from data.plugins.astrbot_plugin_parser.core.models import (
    Author,
    ImageContent,
    MediaSource,
    Platform,
    Post,
)
from data.plugins.astrbot_plugin_parser.core.renderer import SearchCandidateRenderer


@pytest.mark.asyncio
async def test_render_places_all_candidates_in_numbered_grid(
    make_parser_config,
    plugin_dir,
    monkeypatch,
):
    config = make_parser_config("bilibili")
    config.font_path = plugin_dir / "resources" / "HYSongYunLangHeiW-1.ttf"
    renderer = SearchCandidateRenderer(config)
    documents = []
    render_jpeg = blitz_py.render_jpeg

    def capture_markup(document, **options):
        documents.append(document)
        return render_jpeg(document, **options)

    monkeypatch.setattr(blitz_py, "render_jpeg", capture_markup)
    results = [
        Post(
            Platform("bilibili", "Bilibili"),
            contents=None,
            source_id=f"BV1xx411c7m{index}",
            title=f"Video {index}",
            url=f"https://www.bilibili.com/video/BV1xx411c7m{index}",
            author=Author("Creator"),
            duration=201,
            view_count=12000,
        )
        for index in range(4)
    ]

    image_bytes = await renderer.render(dict(enumerate(results, 1)), thumbnails={})

    (document,) = documents
    assert document.count("3:21") == len(results)
    assert document.count("1.2万") == len(results)
    assert document.count('<span class="subtitle">Creator</span>') == len(results)
    assert all(
        f'<span class="index">{index}</span>' in document for index in range(1, 5)
    )
    with Image.open(BytesIO(image_bytes)) as image:
        assert image.format == "JPEG"
        assert image.size == (964, 564)


@pytest.mark.asyncio
async def test_search_card_preserves_literal_title_and_video_subtitle(
    make_parser_config, monkeypatch, plugin_dir
):
    config = make_parser_config("bilibili")
    config.font_path = plugin_dir / "resources" / "HYSongYunLangHeiW-1.ttf"
    renderer = SearchCandidateRenderer(config)
    documents = []
    render_jpeg = blitz_py.render_jpeg

    def capture_markup(document, **options):
        documents.append(document)
        return render_jpeg(document, **options)

    monkeypatch.setattr(blitz_py, "render_jpeg", capture_markup)
    result = Post(
        Platform("douban", "Douban"),
        contents=None,
        source_id="movie:1292052",
        title="Map<T> & Python",
        url="https://movie.douban.com/subject/1292052/",
        summary="电影 · 1994",
        author=Author("The Shawshank Redemption"),
        duration=201,
    )
    zero = Post(
        result.platform, title="Zero values", contents=None, duration=0, view_count=0
    )
    await renderer.render({1: result, 2: zero}, thumbnails={})

    (document,) = documents
    assert "电影 · 1994" in document
    assert "The Shawshank Redemption" not in document
    assert "Map&lt;T&gt; &amp; Python" in document
    assert "3:21" in document
    assert document.count('class="video-meta"') == 1
    assert "0:00" not in document
    assert '<span class="index">1</span>' in document


@pytest.mark.asyncio
async def test_local_thumbnail_fills_cover(make_parser_config, tmp_path, plugin_dir):
    config = make_parser_config("bilibili")
    config.font_path = plugin_dir / "resources" / "HYSongYunLangHeiW-1.ttf"
    renderer = SearchCandidateRenderer(config)
    path = tmp_path / "cover.png"
    with Image.new("RGB", (20, 40), "#ed4637") as thumbnail:
        thumbnail.save(path)
    source = MediaSource.from_path(path)
    result = Post(
        Platform("bilibili", "Bilibili"),
        contents=None,
        source_id="BV1xx411c7mD",
        title="Example",
        url="https://www.bilibili.com/video/BV1xx411c7mD",
        cover=ImageContent(source),
    )

    rendered = await renderer.render({1: result}, thumbnails={source: path})
    with Image.open(BytesIO(rendered)) as image:
        for x in (21, 166, 310):
            red, green, blue = image.getpixel((x, 100))
            assert red > 210 and green < 105 and blue < 90


@pytest.mark.asyncio
async def test_search_theme_css_controls_output_size(make_parser_config, plugin_dir):
    config = make_parser_config("bilibili")
    config.font_path = plugin_dir / "resources" / "HYSongYunLangHeiW-1.ttf"
    config.resource_dir = config.temp_dir
    theme = config.resource_dir / "themes" / "default"
    theme.mkdir(parents=True)
    default_theme = plugin_dir / "resources" / "themes" / "default"
    (theme / "search.html").write_bytes((default_theme / "search.html").read_bytes())
    css = (default_theme / "search.css").read_text(encoding="utf-8")
    (theme / "search.css").write_text(
        css + "\n.grid { --columns: 4; --card-width: 360px; --card-height: 260px; }\n",
        encoding="utf-8",
    )
    renderer = SearchCandidateRenderer(config)
    result = Post(
        Platform("bilibili", "Bilibili"),
        contents=None,
        source_id="1",
        title="Example",
        url="",
        duration=0,
        view_count=0,
    )

    rendered = await renderer.render({1: result}, thumbnails={})
    with Image.open(BytesIO(rendered)) as image:
        assert image.size == (1520, 292)

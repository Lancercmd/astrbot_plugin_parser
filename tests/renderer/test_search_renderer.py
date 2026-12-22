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
async def test_render_keeps_numbered_grid_when_thumbnail_is_unavailable(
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
            like_count=2300,
        )
        for index in range(4)
    ]
    results[0].cover = ImageContent(
        MediaSource.from_path(config.temp_dir / "cover.jpg")
    )

    image_bytes = await renderer.render(dict(enumerate(results, 1)), thumbnails={})

    (document,) = documents
    assert document.count("3:21") == len(results)
    assert document.count("1.2万") == len(results)
    assert document.count("2.3k") == len(results)
    assert document.count("<svg ") == 3 * len(results)
    assert document.count('class="cover-placeholder"') == len(results)
    for card in document.split("<article")[1:]:
        assert card.index('title="播放量"') < card.index('title="点赞量"')
    assert document.count('<span class="subtitle">Creator</span>') == len(results)
    assert all(
        f'<span class="index">{index}</span>' in document for index in range(1, 5)
    )
    with Image.open(BytesIO(image_bytes)) as image:
        assert image.format == "JPEG"
        assert image.size == (952, 542)


@pytest.mark.asyncio
async def test_search_card_preserves_literal_title_and_shows_author_before_summary(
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
        cover=ImageContent(MediaSource.from_path(config.temp_dir / "cover.jpg")),
    )
    zero = Post(
        result.platform, title="Zero plays", contents=None, duration=0, view_count=0
    )
    likes_only = Post(result.platform, title="Likes only", contents=None, like_count=12)
    no_stats = Post(result.platform, title="No stats", contents=None)
    await renderer.render(
        {1: result, 2: zero, 3: likes_only, 4: no_stats}, thumbnails={}
    )

    (document,) = documents
    assert (
        '<span class="subtitle">The Shawshank Redemption · 电影 · 1994</span>'
        in document
    )
    assert "Map&lt;T&gt; &amp; Python" in document
    assert "3:21" in document
    duration_card, plays_card, likes_card, empty_card = document.split("<article")[1:]
    assert 'class="video-count"' not in duration_card
    assert 'title="播放量"' in plays_card and "<span>0</span>" in plays_card
    assert 'title="点赞量"' not in plays_card
    assert 'title="点赞量"' in likes_card and "<span>12</span>" in likes_card
    assert 'title="播放量"' not in likes_card
    assert 'class="video-meta"' not in empty_card
    assert "0:00" not in document
    assert '<span class="index">1</span>' in document


@pytest.mark.asyncio
async def test_render_lists_candidates_when_none_provide_covers(
    make_parser_config, plugin_dir, monkeypatch
):
    config = make_parser_config("github")
    config.font_path = plugin_dir / "resources" / "HYSongYunLangHeiW-1.ttf"
    renderer = SearchCandidateRenderer(config)
    documents = []
    render_jpeg = blitz_py.render_jpeg

    def capture_markup(document, **options):
        documents.append(document)
        return render_jpeg(document, **options)

    monkeypatch.setattr(blitz_py, "render_jpeg", capture_markup)
    platform = Platform("github", "GitHub")
    summary = "Repository description. " * 50
    results = {
        3: Post(
            platform,
            title="First",
            summary=summary,
            author=Author("Owner"),
        ),
        5: Post(platform, title="Second"),
    }

    image_bytes = await renderer.render(results, thumbnails={})

    (document,) = documents
    first, second = document.split('<article class="text-result">')[1:]
    assert '<span class="text-result-number">3</span>' in first
    assert f'<div class="text-result-summary">{summary}</div>' in first
    assert "<span>Owner</span>" in first
    assert '<span class="text-result-number">5</span>' in second
    assert "text-result-summary" not in second and "text-result-meta" not in second
    with Image.open(BytesIO(image_bytes)) as image:
        assert image.width == 752
        assert image.height < 250


@pytest.mark.asyncio
@pytest.mark.parametrize("with_cover", [False, True])
async def test_author_avatar_is_next_to_name_in_search_results(
    make_parser_config, plugin_dir, tmp_path, monkeypatch, with_cover
):
    config = make_parser_config("github")
    config.font_path = plugin_dir / "resources" / "HYSongYunLangHeiW-1.ttf"
    renderer = SearchCandidateRenderer(config)
    path = tmp_path / "avatar.png"
    Image.new("RGB", (32, 32), "red").save(path)
    source = MediaSource.from_path(path)
    author = Author("Owner", avatar=source)
    platform = Platform("github", "GitHub")
    results = {
        1: Post(
            platform,
            title="One",
            author=author,
            cover=ImageContent(source) if with_cover else None,
        ),
        2: Post(
            platform,
            title="Two",
            author=Author(
                "Other", avatar=MediaSource.from_path(tmp_path / "missing.png")
            ),
        ),
    }
    render_jpeg = blitz_py.render_jpeg

    def check_avatar(document, **options):
        assert '<img class="search-avatar" src="avatar-1.png" alt="">Owner' in document
        assert "avatar-1.png" in options["resources"]
        assert "avatar-2.png" not in document
        assert ">Other</span>" in document
        return render_jpeg(document, **options)

    monkeypatch.setattr(blitz_py, "render_jpeg", check_avatar)
    await renderer.render(results, thumbnails={source: path})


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
        cover=ImageContent(MediaSource.from_path(config.temp_dir / "cover.jpg")),
    )

    rendered = await renderer.render({1: result}, thumbnails={})
    with Image.open(BytesIO(rendered)) as image:
        assert image.size == (1502, 292)
